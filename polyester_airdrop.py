#!/usr/bin/env python3
"""Polyester testnet farm v2 — 每日领取 + 匀速刷量 + 库存回收

设计依据（2026-12-02 实测）
  * taker 0.135%(VIP1) / maker 0.08%；VIP 由 30 天成交量或 30 天平均权益决定
  * 每日 paper reward ≈ $500（4 个资产各 ~$125），UTC 每天一次
  * 实测：主流对 13.56 bps/成交量；山寨对再加 ~5 bps 价差
  * 空投份额没有官方公式，但 Checkpoint 卡片记录：成交量 / 权益 / 最高 VIP /
    交易对广度 / 活跃天数 / 订单类型与工具使用

因此最优解不是「一把梭」，而是：
  1. 每天必须领取 reward —— 那是唯一的燃料来源（$500/天 ≈ 37 万美元免费成交量）
  2. 把闲置山寨资产换成 USDT 当周转金（本身就是成交量）
  3. 按 --daily-target 匀速刷 USDC-USDT（1:1，无方向风险，成本最低）
  4. 小额轮换其余交易对，覆盖广度（广度贵 37%，所以金额小、频率低）

用法
  python polyester_airdrop.py                      # 常驻，按默认目标匀速跑
  python polyester_airdrop.py --once               # 只跑一轮（含领取），用于验证
  python polyester_airdrop.py --dry-run            # 只看不交易
"""
import argparse
import asyncio
import random
import sys
import time
from decimal import Decimal, ROUND_DOWN

sys.path.insert(0, "/opt/farm/polyester")
import polyester_farm as pf

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT

MAIN_PAIR = "USDC-USDT"
STABLES = ("USDC", "USDT")


def log(*a):
    pf.log(*a)


def to_e18(amt):
    return amt


async def prices_map(c):
    try:
        ov = await c.market_overview.list(limit=100)
        return {m.symbol: m.last_price.as_decimal() for m in ov.markets if m.last_price}
    except Exception as e:
        log("  价格获取失败:", type(e).__name__, str(e)[:80])
        return {}


async def equity_usd(c, pairs):
    """按最新价把全部余额折成 USD"""
    bals = await pf.balances_map(c)
    px = await prices_map(c)
    total = Decimal(0)
    for asset, amt in bals.items():
        if asset in STABLES:
            total += amt
        else:
            p = px.get(f"{asset}-USDT")
            if p:
                total += amt * p
    return total, bals


def secs_to_utc_claim():
    """每日领取按 UTC 日重置（claim_policy=UTC_DAILY），
    所以下次尝试 = 下一个 UTC 零点 + 60s 缓冲，而不是固定轮询。"""
    import datetime as _dt
    now = _dt.datetime.now(_dt.timezone.utc)
    nxt = (now + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((nxt - now).total_seconds()) + 60


async def claim_if_available(c):
    """每轮先尝试领取当天 paper reward（状态机自己判断是否可领）"""
    await pf.claim_daily(c)


async def dump_one_asset(c, pairs, px, min_usd=Decimal(25)):
    """把一个闲置山寨资产市价卖成 USDT（顺带算成交量）"""
    bals = await pf.balances_map(c)
    cands = []
    for asset, amt in bals.items():
        if asset in STABLES or amt <= 0:
            continue
        p = px.get(f"{asset}-USDT")
        if p and amt * p >= min_usd:
            cands.append((amt * p, asset, amt, p))
    if not cands:
        return None
    cands.sort(reverse=True)
    _, asset, amt, p = cands[0]
    pair = pairs.get(f"{asset}-USDT")
    if not pair:
        return None
    step = Decimal(pair["stepSize"])
    min_qty = Decimal(pair["minQtyBase"])
    qty = (amt * Decimal("0.995") / step).to_integral_value(ROUND_DOWN) * step
    if qty < min_qty:
        return None
    try:
        res = await c.orders.create(symbol=f"{asset}-USDT", side="sell", order_type="market",
                                    qty=str(qty), client_order_id=f"dump-{random.getrandbits(48):012x}")
        notional = qty * p
        log(f"  回收 {asset} qty={qty} ≈ ${notional:.0f} -> {getattr(res, 'status', res)}")
        return notional
    except Exception as e:
        log(f"  回收 {asset} 失败 {type(e).__name__}: {str(e)[:120]}")
        return None


async def rt(c, sym, notional, pairs, dry=False):
    """精确的双腿回转：两条腿都用同一个名义金额（报价币计价）。
    返回 (status, 成交量估算)。"""
    pair = pairs.get(sym)
    if not pair:
        return "bad pair", Decimal(0)
    base, quote = pair["baseAsset"], pair["quoteAsset"]
    step = Decimal(pair["stepSize"])
    min_qty = Decimal(pair["minQtyBase"])
    notional = Decimal(str(notional))
    b0 = await pf.balances_map(c)
    pxb = b0.get(base, Decimal(0))
    pxq = b0.get(quote, Decimal(0))
    ob0 = await c.orderbook.get(symbol=sym, depth=1)
    if not ob0.bids or not ob0.asks:
        return "empty book", Decimal(0)
    ref = Decimal(str(ob0.bids[0].price.as_decimal()))
    # 防死锁：上一轮可能把钱卡在 base 里，两边单独都不到名义金额（如 USDT 2987 < 3000）
    # 时不要直接放弃，改用较大那一边能承载的金额继续回转，顺便把 stuck 的 base 卖掉。
    biggest = max(pxb * ref, pxq)
    if biggest > 0:
        notional = min(notional, (biggest * Decimal("0.95")).quantize(Decimal("0.01")))
    if pxb * ref >= notional:
        first = "sell"
    elif pxq >= notional:
        first = "buy"
    else:
        return "no balance", Decimal(0)

    vol = Decimal(0)
    for i, side in enumerate((first, "buy" if first == "sell" else "sell")):
        if i:
            await asyncio.sleep(1.2)
        ob = await c.orderbook.get(symbol=sym, depth=2)
        if not ob.bids or not ob.asks:
            return "empty book", vol
        px = Decimal(str(ob.bids[0].price.as_decimal() if side == "sell" else ob.asks[0].price.as_decimal()))
        qty = (notional / px / step).to_integral_value(ROUND_DOWN) * step
        if i == 1:
            avail = (await pf.balances_map(c)).get(base if side == "sell" else quote, Decimal(0))
            cap = avail * Decimal("0.998") if side == "sell" else avail / px * Decimal("0.998")
            qty = min(qty, (cap / step).to_integral_value(ROUND_DOWN) * step)
        if qty < min_qty:
            return "qty too small", vol
        if dry:
            log(f"  [DRY] market {side} {qty} {sym}")
            vol += qty * px
            continue
        try:
            res = await c.orders.create(symbol=sym, side=side, order_type="market",
                                        qty=str(qty),
                                        client_order_id=f"vol-{random.getrandbits(56):014x}")
            log(f"  {side} {qty} {sym} -> {getattr(res, 'status', res)}")
            vol += qty * px
        except Exception as e:
            log(f"  {side} {qty} {sym} ERR {type(e).__name__}: {str(e)[:120]}")
            return "leg err", vol
    return "ok", vol


async def main():
    ap = argparse.ArgumentParser(description="Polyester 空投导向策略 v2")
    ap.add_argument("--daily-target", type=float, default=300000.0, help="固定目标日成交量(USD)")
    ap.add_argument("--daily-budget", type=float, default=0.0,
                    help="按手续费预算自动定目标：目标量 = 预算 / 实际taker费率（推荐，如 450）")
    ap.add_argument("--notional", type=float, default=0.0, help="主仓每腿金额；0=自动取可用稳定币的 90%")
    ap.add_argument("--max-notional", type=float, default=3000.0, help="自动金额上限，默认 3000")
    ap.add_argument("--breadth", type=int, default=2, help="每次广度覆盖几个交易对，0=关")
    ap.add_argument("--breadth-notional", type=float, default=60.0, help="广度单腿金额")
    ap.add_argument("--breadth-every", type=int, default=2, help="每 N 次主仓做一次广度")
    ap.add_argument("--claim-every", type=int, default=900, help="多少秒检查一次领取状态")
    ap.add_argument("--dump-every", type=int, default=300, help="多少秒回收一个闲置资产，0=不回收")
    ap.add_argument("--low-balance", type=float, default=500.0,
                    help="稳定币余额低于此值时自动降预算（0=关闭护栏），默认 500")
    ap.add_argument("--low-budget", type=float, default=400.0,
                    help="触发护栏后的每日手续费预算，默认 400")
    ap.add_argument("--once", action="store_true", help="只跑一轮（含领取）后退出")
    ap.add_argument("--dry-run", action="store_true", help="只看不交易")
    args = ap.parse_args()

    kid, priv = pf.KEY_ID or pf.load_creds()[0], pf.KEY or pf.load_creds()[1]
    if not (kid and priv):
        log("缺少 API 凭据")
        return 1

    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT,
                              api_key_id=kid, api_private_key=priv) as c:
        await c.wait_for_catalogs()
        v = await c.get_version()
        log(f"connected: {v.environment} {v.release}  daily_target=${args.daily_target:.0f}")

        pairs = {p["symbol"]: p for p in pf.enabled_pairs(c)}
        rot = [s for s in pairs if s != MAIN_PAIR]
        random.shuffle(rot)
        log(f"可用交易对 {len(pairs)} 个")

        next_claim = 0.0
        next_dump = 0.0
        next_fee = 0.0
        base_budget = args.daily_budget
        throttled = False
        fee_rate = 0.00135
        target = args.daily_target
        rt_count = 0
        vol_total = Decimal(0)
        dump_total = Decimal(0)

        while True:
            now = time.time()

            # ---------- 余额护栏：低于阈值自动降速，避免尾盘空转 ----------
            eff_budget = base_budget
            if base_budget and args.low_balance > 0:
                try:
                    _bl = await pf.balances_map(c)
                    _stable = _bl.get("USDT", Decimal(0)) + _bl.get("USDC", Decimal(0))
                    if _stable < Decimal(str(args.low_balance)):
                        eff_budget = min(base_budget, float(args.low_budget))
                        if not throttled:
                            throttled = True
                            next_fee = 0.0
                            log(f"⚠️ 稳定币 {_stable:.0f} < 护栏 {args.low_balance:.0f} → 预算降到 {eff_budget:.0f}/天")
                    elif throttled:
                        throttled = False
                        next_fee = 0.0
                        log(f"✓ 稳定币回到 {_stable:.0f} → 预算恢复 {base_budget:.0f}/天")
                except Exception as e:
                    log("  余额护栏检查失败:", type(e).__name__, str(e)[:80])

            # ---------- 费率/目标（按预算自动换算成交量） ----------
            if now >= next_fee:
                if eff_budget:
                    try:
                        fr = await c.fees.get_spot_fee_rates()
                        for item in fr.fee_rates:
                            if item.symbol == MAIN_PAIR:
                                fee_rate = float(item.taker_fee_rate_percent) / 100
                                target = eff_budget / fee_rate
                                log(f"费率 {fee_rate*100:.3f}% (VIP{item.vip_tier}) -> 目标量 ${target:,.0f}/天")
                                break
                    except Exception as e:
                        log("  费率获取失败:", type(e).__name__, str(e)[:100])
                        target = args.daily_target
                next_fee = now + 3600

            # ---------- 0) 每天领取 ----------
            if now >= next_claim:
                await claim_if_available(c)
                next_claim = now + secs_to_utc_claim()   # 下次 UTC 零点
                import datetime as _dt2
                _nxt = _dt2.datetime.now() + _dt2.timedelta(seconds=next_claim - now)
                log(f"  下次检查领取：{_nxt:%m-%d %H:%M}（UTC 零点后）")

            # ---------- 1) 回收闲置资产 ----------
            px = await prices_map(c)
            if args.dump_every and now >= next_dump and not args.dry_run:
                got = await dump_one_asset(c, pairs, px)
                if got:
                    dump_total += got
                    vol_total += got
                next_dump = now + args.dump_every

            # ---------- 2) 主仓 ----------
            b = await pf.balances_map(c)
            stable = b.get("USDC", Decimal(0)) + b.get("USDT", Decimal(0))
            if args.notional > 0:
                size = Decimal(str(args.notional))
            else:
                size = min(stable * Decimal("0.9"), Decimal(str(args.max_notional)))
                size = size.quantize(Decimal("0.01"))
            if size <= 0:
                log("  主仓跳过：稳定币不足，等回收/领取")
                await asyncio.sleep(60)
                continue

            rt_vol = size * 2
            if args.dry_run:
                st, v = await rt(c, MAIN_PAIR, size, pairs, dry=True)
                log(f"  [DRY] 主仓 {MAIN_PAIR} size={size} -> {st}")
            else:
                st, v = await rt(c, MAIN_PAIR, size, pairs)
                if st == "ok":
                    vol_total += v
                else:
                    log(f"  主仓返回 {st}，稍后重试")
            rt_count += 1

            # ---------- 3) 广度 ----------
            if args.breadth > 0 and rt_count % max(1, args.breadth_every) == 0:
                done = 0
                tries = 0
                while done < args.breadth and tries < len(rot):
                    sym = rot.pop(0)
                    rot.append(sym)
                    tries += 1
                    p = pairs.get(sym)
                    if not p:
                        continue
                    qty_px = px.get(sym)
                    if not qty_px:
                        continue
                    quote = p["quoteAsset"]
                    notional = Decimal(str(args.breadth_notional))
                    if b.get(quote, Decimal(0)) < notional:
                        continue
                    step = Decimal(p["stepSize"])
                    qty = (notional / qty_px / step).to_integral_value(ROUND_DOWN) * step
                    if qty < Decimal(p["minQtyBase"]):
                        continue
                    if args.dry_run:
                        log(f"  [DRY] 广度 {sym} ≈${notional}")
                        done += 1
                    else:
                        st, v = await rt(c, sym, notional, pairs)
                        log(f"  广度 {sym} ≈${notional} -> {st}")
                        if st == "ok":
                            vol_total += v
                            done += 1

            log(f"  RT#{rt_count} 本次成交量≈{float(vol_total):.0f} 累计成本≈{float(vol_total) * fee_rate:.2f}")

            if args.once:
                break

            # ---------- 4) 匀速控制：分片等待，期间照常领取/回收 ----------
            need_per_day = max(1.0, target / float(rt_vol))
            sleep_s = max(45.0, 86400.0 / need_per_day - 12.0)
            log(f"  下次主仓 {sleep_s:.0f}s 后（目标 ${target:,.0f}/天，每轮 {float(rt_vol):.0f}，费率 {fee_rate*100:.3f}%）")
            deadline = time.time() + sleep_s
            while time.time() < deadline:
                await asyncio.sleep(min(30.0, max(1.0, deadline - time.time())))
                t = time.time()
                if t >= next_claim:
                    await claim_if_available(c)
                    next_claim = t + secs_to_utc_claim()     # 下次 UTC 零点
                if args.dump_every and t >= next_dump and not args.dry_run:
                    got = await dump_one_asset(c, pairs, await prices_map(c))
                    if got:
                        dump_total += got
                        vol_total += got
                    next_dump = t + args.dump_every

        log(f"DONE. 成交量≈{vol_total:.0f} 回收≈{dump_total:.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
