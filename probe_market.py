#!/usr/bin/env python3
"""
Polyester 测试网盘口探查（只读，绝不下单）

用途：在写任何策略之前，先量清楚市场结构
  - 各交易对的 最优买卖价 / 价差(bps) / 盘口挂单量
  - 最近成交情况（如果有接口）
  - 判断做市策略有没有生存空间

运行：/opt/farm/venv/bin/python -u probe_market.py
"""
import asyncio
import os
import re
import sys
from decimal import Decimal

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT

KEY_ID = os.environ.get("POLYESTER_API_KEY_ID")
KEY = os.environ.get("POLYESTER_API_PRIVATE_KEY")


def log(*a):
    print(*a, flush=True)


def bps(a: Decimal, b: Decimal) -> Decimal:
    """价差基点 (b-a)/mid*10000"""
    mid = (a + b) / 2
    if mid == 0:
        return Decimal(0)
    return (b - a) / mid * Decimal(10000)


async def inspect_namespaces(client):
    """列出 SDK 暴露的命名空间，找有没有 trades / candles 接口"""
    log("=== 可用命名空间 ===")
    names = [n for n in dir(client) if not n.startswith("_")]
    log("  ", ", ".join(names))
    for ns in ("trades", "candles", "klines", "market_data", "stats"):
        if hasattr(client, ns):
            obj = getattr(client, ns)
            meths = [m for m in dir(obj) if not m.startswith("_")]
            log(f"  [{ns}] 方法: {', '.join(meths[:12])}")


async def main():
    kw = {}
    if KEY_ID and KEY:
        kw = dict(api_key_id=KEY_ID, api_private_key=KEY)

    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT, **kw) as c:
        await c.wait_for_catalogs()
        v = await c.get_version()
        log(f"connected: {v.environment} {v.release}\n")

        await inspect_namespaces(c)
        log("")

        pairs = c.catalogs.spot_config.get("pairs") or []
        active = [p for p in pairs
                  if "ACTIVE" in str(p.get("status") or "") or "ENABLED" in str(p.get("status") or "")]
        log(f"=== 交易对 {len(active)} 个 ===")

        ov = await c.market_overview.list(limit=60)
        last = {m.symbol: m.last_price.as_decimal() for m in ov.markets if m.last_price}

        # 只看我们真正有余额、或最主流的几个
        focus = ["USDC-USDT", "ETH-USDT", "BTC-USDT", "ETH-USDC", "SOL-USDT",
                 "DOGE-USDT", "XRP-USDT", "BNB-USDT"]
        log("")
        log(f"{'交易对':<12} {'最优买':>12} {'最优卖':>12} {'价差bps':>9} {'买1量':>12} {'卖1量':>12} {'中间价USD':>12}")
        log("-" * 90)

        rows = []
        for sym in focus:
            try:
                ob = await c.orderbook.get(symbol=sym, depth=5)
            except Exception as e:
                log(f"{sym:<12} 盘口读取失败 {type(e).__name__}: {str(e)[:40]}")
                continue
            if not ob.bids or not ob.asks:
                log(f"{sym:<12} 空盘口")
                continue
            bid = Decimal(str(ob.bids[0].price.as_decimal()))
            ask = Decimal(str(ob.asks[0].price.as_decimal()))
            bsz = Decimal(str(ob.bids[0].qty.as_decimal() if hasattr(ob.bids[0], "qty") else "0"))
            asz = Decimal(str(ob.asks[0].qty.as_decimal() if hasattr(ob.asks[0], "qty") else "0"))
            sp = bps(bid, ask)
            rows.append((sym, bid, ask, sp, bsz, asz))
            log(f"{sym:<12} {bid:>12.6f} {ask:>12.6f} {sp:>9.2f} {bsz:>12.4f} {asz:>12.4f}")

        log("")
        log("=== 价差最小的前 3（做市候选）===")
        for sym, bid, ask, sp, bsz, asz in sorted(rows, key=lambda r: r[3])[:3]:
            log(f"  {sym}: 价差 {sp:.2f} bps = {sp/10000*100:.4f}%，"
                f"挂一档 买{bsz:.2f}/卖{asz:.2f}")

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
