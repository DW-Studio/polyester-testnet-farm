#!/usr/bin/env python3
"""
Polyester 策略可行性探查（只读，绝不下单）

要回答三个问题：
  1. 手续费多少？做市返佣还是收费？—— 决定价差策略能不能覆盖成本
  2. 真实成交多频繁？—— 决定挂单能不能被吃到
  3. 波动率多大？—— 决定方向性策略和止损宽度
"""
import asyncio
import os
import sys
from collections import Counter
from decimal import Decimal

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT

KEY_ID = os.environ.get("POLYESTER_API_KEY_ID")
KEY = os.environ.get("POLYESTER_API_PRIVATE_KEY")


def log(*a):
    print(*a, flush=True)


async def show_fees(c):
    log("=== 1. 手续费 ===")
    try:
        f = await c.fees.list()
        s = str(f)
        log("  ", s[:600])
    except Exception as e:
        log("   fees.list 失败:", type(e).__name__, str(e)[:150])
        for attr in dir(c.fees):
            if not attr.startswith("_"):
                log("   可用方法:", attr)


async def show_trades(c, syms):
    log("")
    log("=== 2. 最近成交（判断挂单能不能被吃）===")
    for sym in syms:
        try:
            t = await c.trades.list(symbol=sym, limit=100)
            rows = getattr(t, "trades", t)
            n = len(rows)
            if n == 0:
                log(f"  {sym:<12} 0 笔成交（死盘）")
                continue
            # 时间跨度
            times = []
            sizes = []
            for r in rows:
                for k in ("ts", "timestamp", "time", "created_at"):
                    v = getattr(r, k, None)
                    if v is not None:
                        times.append(v)
                        break
                for k in ("qty", "quantity", "size", "amount", "base_qty"):
                    v = getattr(r, k, None)
                    if v is not None:
                        try:
                            sizes.append(float(str(v.as_decimal() if hasattr(v, "as_decimal") else v)))
                        except Exception:
                            pass
                        break
            span = ""
            if len(times) >= 2:
                try:
                    t0, t1 = times[0], times[-1]
                    if hasattr(t0, "timestamp"):
                        span = f" 跨度 {(t1.timestamp()-t0.timestamp()):.0f}s"
                except Exception:
                    pass
            avg = sum(sizes) / len(sizes) if sizes else 0
            log(f"  {sym:<12} {n} 笔{span}  平均单笔量 {avg:.4f}")
        except Exception as e:
            log(f"  {sym:<12} 读取失败 {type(e).__name__}: {str(e)[:90]}")


async def show_candles(c, syms, interval="1m", limit=60):
    log("")
    log(f"=== 3. 最近 {limit} 根 {interval} K 线（波动率）===")
    for sym in syms:
        try:
            cd = await c.candles.get_candles(symbol=sym, interval=interval, limit=limit)
            rows = getattr(cd, "candles", cd)
            closes = []
            highs, lows = [], []
            for r in rows:
                for k in ("close", "c"):
                    v = getattr(r, k, None)
                    if v is not None:
                        closes.append(float(str(v.as_decimal() if hasattr(v, "as_decimal") else v)))
                        break
                for k in ("high", "h"):
                    v = getattr(r, k, None)
                    if v is not None:
                        highs.append(float(str(v.as_decimal() if hasattr(v, "as_decimal") else v)))
                        break
                for k in ("low", "l"):
                    v = getattr(r, k, None)
                    if v is not None:
                        lows.append(float(str(v.as_decimal() if hasattr(v, "as_decimal") else v)))
                        break
            if len(closes) < 5:
                log(f"  {sym:<12} K 线不足 ({len(closes)})")
                continue
            rng = (max(highs) - min(lows)) / closes[-1] * 100 if highs and lows else 0
            # 简单收益率标准差
            rets = [(closes[i] - closes[i-1]) / closes[i-1] for i in range(1, len(closes)) if closes[i-1]]
            mean = sum(rets) / len(rets)
            sd = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5
            log(f"  {sym:<12} 收盘 {closes[-1]:.6f}  区间振幅 {rng:.3f}%  "
                f"单根波动 σ={sd*100:.3f}%  累计 {(closes[-1]/closes[0]-1)*100:+.3f}%")
        except Exception as e:
            log(f"  {sym:<12} 读取失败 {type(e).__name__}: {str(e)[:90]}")


async def main():
    kw = {}
    if KEY_ID and KEY:
        kw = dict(api_key_id=KEY_ID, api_private_key=KEY)
    syms = ["USDC-USDT", "ETH-USDC", "DOGE-USDT", "SOL-USDT", "ETH-USDT"]

    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT, **kw) as c:
        await c.wait_for_catalogs()
        await show_fees(c)
        await show_trades(c, syms)
        await show_candles(c, syms, "1m", 60)
        await show_candles(c, syms, "1h", 48)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
