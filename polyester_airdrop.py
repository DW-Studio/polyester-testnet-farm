#!/usr/bin/env python3
"""
Polyester 空投导向策略（不是追求盈利，而是「单位成本换最多合规交易量」）

实测依据（2026-12-01）：
  * taker 0.135% / maker 0.08%，全交易对一致
  * USDC-USDT 价差 0.1 bps，盘口深度 ~1.2万/1.8万
  * 实测 150 回转 = 交易量 300，成本 0.4069 USDT → 13.56 bps/量
  * 结论：成本由手续费主导，与交易对无关；价差影响很小

策略：
  1) 主仓：USDC-USDT 大额真实回转（成本最低、无方向性风险、永远是 1:1）
  2) 广度：每轮轮换若干其他交易对做小额回转，覆盖尽可能多的 symbol
     —— 多数空投按「独立交易对数量 / 活跃天数 / 交易笔数」加分，不只是纯量
  3) 库存守护：只用可用余额的一部分，留足缓冲保证每条腿都能成交
     避免出现「卖掉了却买不回来」的单边敞口
"""
import argparse
import asyncio
import random
import sys
from decimal import Decimal, ROUND_DOWN

sys.path.insert(0, "/opt/farm/polyester")
import polyester_farm as pf

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT

MAIN_PAIR = "USDC-USDT"


def log(*a):
    pf.log(*a)


def qty_from_notional(notional: Decimal, price: Decimal, step: str, min_qty: Decimal) -> Decimal:
    """按名义金额算数量，并按 stepSize 向下取整"""
    if price <= 0:
        return Decimal(0)
    q = notional / price
    s = Decimal(step)
    q = (q / s).to_integral_value(ROUND_DOWN) * s
    return q if q >= min_qty else Decimal(0)


async def main():
    ap = argparse.ArgumentParser(description="Polyester 空投导向策略")
    ap.add_argument("--notional", type=float, default=150.0, help="主仓每腿名义金额(USDT)，默认 150")
    ap.add_argument("--rounds", type=int, default=6, help="每轮跑几次，默认 6")
    ap.add_argument("--interval", type=int, default=240, help="轮间隔秒数，默认 240")
    ap.add_argument("--breadth", type=int, default=3, help="每轮额外覆盖几个交易对，0=关，默认 3")
    ap.add_argument("--breadth-notional", type=float, default=25.0, help="广度对单腿名义金额，默认 25")
    ap.add_argument("--no-main", action="store_true", help="只做广度，不做主仓")
    ap.add_argument("--floor", type=float, default=20.0,
                    help="USDC+USDT 低于此值就暂停等待补充（默认 20）")
    args = ap.parse_args()

    kid = pf.KEY_ID or pf.load_creds()[0]
    priv = pf.KEY or pf.load_creds()[1]
    if not (kid and priv):
        log("缺少 API 凭据")
        return 1

    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT,
                              api_key_id=kid, api_private_key=priv) as c:
        await c.wait_for_catalogs()
        v = await c.get_version()
        log(f"connected: {v.environment} {v.release}")

        pairs = {p["symbol"]: p for p in pf.enabled_pairs(c)}
        log(f"可用交易对 {len(pairs)} 个")

        # 轮换池：排除主仓；每次进程启动打乱，保证长期能覆盖全部交易对
        rot = [s for s in pairs if s != MAIN_PAIR]
        random.shuffle(rot)
        rot_idx = 0
        total_vol = Decimal(0)
        total_cost = Decimal(0)

        for rnd in range(args.rounds):
            log(f"===== 第 {rnd+1}/{args.rounds} 轮 =====")

            # ---------- 1) 主仓大额回转 ----------
            if not args.no_main:
                b0 = await pf.balances_map(c)
                before = b0.get("USDC", Decimal(0)) + b0.get("USDT", Decimal(0))
                q = b0.get("USDC", Decimal(0))
                # 留 10% 缓冲，避免卖光买不回
                size = min(Decimal(str(args.notional)), (q * Decimal("0.9")).quantize(Decimal("0.01")))
                if size > 0:
                    r = await pf.real_roundtrip(c, MAIN_PAIR, size, False)
                    await asyncio.sleep(2.0)
                    b1 = await pf.balances_map(c)
                    after = b1.get("USDC", Decimal(0)) + b1.get("USDT", Decimal(0))
                    vol = size * 2
                    cost = before - after
                    total_vol += vol
                    total_cost += cost
                    log(f"  主仓 {MAIN_PAIR} size={size} -> {r}  量≈{vol} 成本≈{cost:.4f}"
                        f"  ({cost/vol*10000:.2f} bps)" if vol else f"  主仓失败 {r}")
                else:
                    log("  主仓跳过：USDC 不足")

            # ---------- 2) 广度轮换 ----------
            if args.breadth > 0:
                try:
                    ov = await c.market_overview.list(limit=60)
                    last = {m.symbol: m.last_price.as_decimal() for m in ov.markets if m.last_price}
                except Exception as e:
                    log("  价格获取失败:", type(e).__name__, str(e)[:80]); last = {}

                done = 0
                tries = 0
                while done < args.breadth and tries < len(rot):
                    sym = rot[rot_idx % len(rot)]
                    rot_idx += 1
                    tries += 1
                    p = pairs.get(sym)
                    px = last.get(sym)
                    if not p or not px:
                        continue
                    qty = qty_from_notional(Decimal(str(args.breadth_notional)), px,
                                            p["stepSize"], Decimal(p["minQtyBase"]))
                    if qty <= 0:
                        continue
                    bals = await pf.balances_map(c)
                    need = qty * px
                    have_q = bals.get(p["quoteAsset"], Decimal(0))
                    have_b = bals.get(p["baseAsset"], Decimal(0))
                    # 有 quote 就「先买后卖」，有 base 就「先卖后买」，两者都没有才跳过
                    if have_q < need and have_b < qty:
                        log(f"  广度 {sym} 跳过：{p['quoteAsset']}/{p['baseAsset']} 都不足")
                        continue
                    r = await asyncio.sleep(1.2)  # 让上一笔结算
                    del r
                    res = await pf.real_roundtrip(c, sym, qty, False)
                    log(f"  广度 {sym} qty={qty} -> {res}")
                    if res == "ok":
                        vol = qty * px * 2
                        total_vol += vol
                        done += 1

            log(f"  累计交易量 ≈ {total_vol:.0f}")

            # 余额守护：见底就暂停，等每天补给的纸钱到账后自动继续（不空转报错）
            try:
                bb = await pf.balances_map(c)
                avail = bb.get("USDC", Decimal(0)) + bb.get("USDT", Decimal(0))
                floor = Decimal(str(args.floor))
                if avail < floor:
                    log(f"  ⏸ 余额见底（USDC+USDT={avail:.2f} < {floor}），暂停刷量，每 10 分钟查一次")
                    while True:
                        await asyncio.sleep(600)
                        bb2 = await pf.balances_map(c)
                        a2 = bb2.get("USDC", Decimal(0)) + bb2.get("USDT", Decimal(0))
                        if a2 >= floor:
                            log(f"  ▶ 余额已恢复 {a2:.2f}，继续")
                            break
            except Exception as e:  # noqa: BLE001
                log("  余额检查失败:", type(e).__name__, str(e)[:80])

            if rnd + 1 < args.rounds:
                await asyncio.sleep(args.interval)

        log(f"DONE. 总交易量 ≈ {total_vol:.0f}，总成本 ≈ {total_cost:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
