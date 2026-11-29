#!/usr/bin/env python3
"""
Polyester Testnet — mixed "realistic trader" volume farmer.

Simulates a human trader on the Polyester testnet (paper money, no real value):
  * rotates several spot pairs (stable USDC-USDT + volatile SOL-USDC / ETH-USDC),
  * randomizes order sizes and timing,
  * sometimes BUYS and HOLDS 30-120s before selling (real price exposure, not instant
    round-trips), which is the single biggest tell that separates this from a pure
    wash-spin bot,
  * every leg is a taker market order, so fills are real and the on-chain/trade volume
    is genuine (not cancelled orders).

Credentials: an Ed25519 API key created in the Polyester app (API -> Create key ->
"Generate in browser"). Put the key id (`ak_...`) and the 64-hex private key in a file,
either labelled ("Private key:<hex>" / "key ID:ak_..." — the app's copy format) or plain.
The account id is auto-resolved from the key.

Usage:
  export POLYESTER_KEY_FILE=./key.txt      # or place key.txt next to this script
  python polyester_trader.py               # run forever (Ctrl+C to stop)
  python polyester_trader.py --dry-run     # preview intended actions, place nothing
  python polyester_trader.py --rounds 50   # bounded run

DISCLAIMER: testnet only, paper assets. No points/airdrop is announced for Polyester;
there is no guarantee that any activity here will ever be rewarded. Use at your own risk.
"""
import os
import re
import sys
import time
import uuid
import random
import asyncio
import argparse
from decimal import Decimal, ROUND_DOWN, ROUND_UP

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT
from polyester.gen.claims.v1.claims_connect import ClaimsServiceClient
from polyester.gen.claims.v1 import claims_pb2 as pb

HERE = os.path.dirname(os.path.abspath(__file__))


def _default_key_file():
    if os.environ.get("POLYESTER_KEY_FILE"):
        return os.environ["POLYESTER_KEY_FILE"]
    for cand in (os.path.join(HERE, "key.txt"), os.path.expanduser("~/polyester.txt")):
        if os.path.exists(cand):
            return cand
    return os.path.join(HERE, "key.txt")


# (symbol, weight, volatile?) — USDC-USDT carries most of the cheap volume, SOL/ETH add realism
DEFAULT_PAIRS = [("USDC-USDT", 55, False), ("SOL-USDC", 25, True), ("ETH-USDC", 20, True)]

STATS = {"fills": 0, "volume": 0.0, "errors": 0}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def snap(px, tick, up):
    t = Decimal(tick)
    return (Decimal(px) / t).to_integral_value(ROUND_UP if up else ROUND_DOWN) * t


def load_creds(path):
    """Parse key id + private key from a file. Accepts labelled or plain formats."""
    p = path
    if not os.path.exists(p):
        raise SystemExit(f"key file not found: {p}\n  set POLYESTER_KEY_FILE or create key.txt "
                         f"with your 'key ID:ak_...' and 'Private key:<64 hex>'")
    raw = open(p, encoding="utf-8", errors="replace").read()
    kid = re.search(r"ak_[A-Za-z0-9_\-]{8,}", raw)
    priv = re.search(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])", raw)
    if not (kid and priv):
        raise SystemExit(f"could not parse a key id (ak_...) + 64-hex private key from {p}")
    return kid.group(0), priv.group(0)


async def balances_map(client):
    """{asset_code: Decimal available}. Handles int/str asset ids."""
    b = await client.balances.list()
    amap = {str(a.get("ledgerId")): a.get("asset") for a in (client.catalogs.spot_config.get("assets") or [])}
    out = {}
    for x in b.balances:
        code = amap.get(str(x.asset_id))
        if code and x.available:
            out[code] = Decimal(str(x.available)) / (Decimal(10) ** 18)
    return out


async def claim_daily(client):
    try:
        claims = client._transport.create_auth_client(ClaimsServiceClient)
        st = await claims.get_daily_claim_status(pb.GetDailyClaimStatusRequest())
        state = pb.DailyClaimState.Name(st.state) if hasattr(st, "state") else str(st.state)
        if state == "CLAIM_AVAILABLE":
            r = await claims.claim_daily_reward(pb.ClaimDailyRewardRequest())
            log("daily claim ->", pb.DailyClaimState.Name(r.state))
        else:
            log("daily claim:", state)
    except Exception as e:  # noqa: BLE001
        log("daily claim err:", type(e).__name__, str(e)[:140])


async def best_px(client, sym, side):
    ob = await client.orderbook.get(symbol=sym, depth=2)
    if not ob.bids or not ob.asks:
        return None
    lvl = ob.asks[0] if side == "buy" else ob.bids[0]
    return Decimal(str(lvl.price.as_decimal()))


async def market(client, sym, side, qty, dry):
    if dry:
        log(f"   [DRY] {side} {qty} {sym}")
        STATS["fills"] += 1
        return Decimal(str(qty))
    try:
        await client.orders.create(symbol=sym, side=side, order_type="market",
                                   qty=str(qty), client_order_id=f"mix-{uuid.uuid4().hex[:16]}")
        STATS["fills"] += 1
        return Decimal(str(qty))
    except Exception as e:  # noqa: BLE001
        STATS["errors"] += 1
        log(f"   {side} {qty} {sym} ERR {type(e).__name__}: {str(e)[:140]}")
        return None


def size_base(pair, notional, px):
    step, min_qty = pair["stepSize"], Decimal(pair["minQtyBase"])
    q = snap(Decimal(str(notional)) / px, step, up=False)
    return snap(min_qty, step, up=True) if q < min_qty else q


class Trader:
    def __init__(self, client, args):
        self.c = client
        self.args = args
        self.dry = args.dry_run
        self.pairs_by_sym = {p["symbol"]: p for p in (client.catalogs.spot_config.get("pairs") or [])}
        self.cfg = [(s, w, v) for s, w, v in DEFAULT_PAIRS if s in self.pairs_by_sym]
        self.avail = [s for s, w, v in self.cfg]
        self.weights = [w for s, w, v in self.cfg]
        self.holds = []

    async def roundtrip(self, sym):
        pair = self.pairs_by_sym[sym]
        base, quote = pair["baseAsset"], pair["quoteAsset"]
        bals = await balances_map(self.c)
        px = await best_px(self.c, sym, "buy")
        if px is None:
            return
        notional = random.uniform(self.args.notional_min, self.args.notional_max)
        q = size_base(pair, notional, px)
        first = "sell" if bals.get(base, Decimal(0)) >= q else (
            "buy" if bals.get(quote, Decimal(0)) >= q * px else None)
        if first is None:
            log(f"   skip {sym}: not enough {base}/{quote}")
            return
        if await market(self.c, sym, first, q, self.dry) is None:
            return
        STATS["volume"] += float(q * px)
        log(f"   {first} {q} {sym} @~{px} (leg1)")
        if not self.dry:
            await asyncio.sleep(1.2)  # settlement
        bals = await balances_map(self.c)
        px2 = await best_px(self.c, sym, "buy" if first == "sell" else "sell")
        if px2 is None:
            return
        if first == "sell":
            qb = snap(min(q, bals.get(quote, Decimal(0)) / px2 * Decimal("0.998")), pair["stepSize"], up=False)
            if qb >= Decimal(pair["minQtyBase"]) and await market(self.c, sym, "buy", qb, self.dry) is not None:
                STATS["volume"] += float(qb * px2)
                log(f"   buy {qb} {sym} @~{px2} (leg2)")
        else:
            qs = snap(min(bals.get(base, Decimal(0)) * Decimal("0.998"), q), pair["stepSize"], up=False)
            if qs >= Decimal(pair["minQtyBase"]) and await market(self.c, sym, "sell", qs, self.dry) is not None:
                STATS["volume"] += float(qs * px2)
                log(f"   sell {qs} {sym} @~{px2} (leg2)")

    async def open_hold(self, sym):
        pair = self.pairs_by_sym[sym]
        quote = pair["quoteAsset"]
        bals = await balances_map(self.c)
        px = await best_px(self.c, sym, "buy")
        if px is None:
            return
        q = size_base(pair, random.uniform(self.args.notional_min, self.args.notional_max), px)
        if bals.get(quote, Decimal(0)) < q * px:
            log(f"   skip hold {sym}: low {quote}"); return
        if await market(self.c, sym, "buy", q, self.dry) is None:
            return
        STATS["volume"] += float(q * px)
        held = random.uniform(self.args.hold_min, self.args.hold_max)
        self.holds.append({"sym": sym, "qty": q, "until": time.time() + held, "price": px})
        log(f"   HOLD buy {q} {sym} @~{px} -> sell in {held:.0f}s")

    async def close_hold(self, h):
        pair = self.pairs_by_sym[h["sym"]]
        bals = await balances_map(self.c)
        q = snap(min(bals.get(pair["baseAsset"], Decimal(0)) * Decimal("0.998"), h["qty"]),
                 pair["stepSize"], up=False)
        if q < Decimal(pair["minQtyBase"]) or q <= 0:
            self.holds.remove(h); return
        px = await best_px(self.c, h["sym"], "sell")
        if px is not None and await market(self.c, h["sym"], "sell", q, self.dry) is not None:
            STATS["volume"] += float(q * px)
            pnl = (px - h["price"]) * q
            log(f"   HOLD sell {q} {h['sym']} @~{px}  (pnl {pnl:+.4f})")
        self.holds.remove(h)

    async def run(self):
        i = 0
        while self.args.rounds == 0 or i < self.args.rounds:
            i += 1
            due = [h for h in self.holds if time.time() >= h["until"]]
            if due:
                await self.close_hold(due[0])
            else:
                r = random.random()
                if r < 0.30 and len(self.holds) < self.args.max_holds:
                    volatiles = [s for s, w, v in self.cfg if v]
                    if volatiles:
                        await self.open_hold(random.choice(volatiles))
                else:
                    await self.roundtrip(random.choices(self.avail, weights=self.weights, k=1)[0])
            log(f"iter {i} | fills={STATS['fills']} vol~{STATS['volume']:.0f} holds={len(self.holds)} err={STATS['errors']}")
            await asyncio.sleep(random.uniform(self.args.sleep_min, self.args.sleep_max))
        for h in list(self.holds):
            await self.close_hold(h)


async def main():
    ap = argparse.ArgumentParser(description="Polyester testnet mixed volume farmer")
    ap.add_argument("--rounds", type=int, default=0, help="iterations (0 = forever)")
    ap.add_argument("--key-file", default=_default_key_file(), help="file with key id + private key")
    ap.add_argument("--dry-run", action="store_true", help="print intended actions, place nothing")
    ap.add_argument("--no-claim", action="store_true", help="skip the daily reward claim")
    ap.add_argument("--notional-min", type=float, default=20.0, dest="notional_min")
    ap.add_argument("--notional-max", type=float, default=60.0, dest="notional_max")
    ap.add_argument("--hold-min", type=float, default=30.0, dest="hold_min")
    ap.add_argument("--hold-max", type=float, default=120.0, dest="hold_max")
    ap.add_argument("--sleep-min", type=float, default=2.0, dest="sleep_min")
    ap.add_argument("--sleep-max", type=float, default=6.0, dest="sleep_max")
    ap.add_argument("--max-holds", type=int, default=2, dest="max_holds")
    args = ap.parse_args()

    kid, priv = load_creds(args.key_file)
    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT,
                              api_key_id=kid, api_private_key=priv) as client:
        await client.wait_for_catalogs()
        me = await client.auth.me()
        log(f"connected: {getattr(me,'account_id',None)} | {'DRY-RUN' if args.dry_run else 'LIVE'}")
        if not args.no_claim:
            await claim_daily(client)
        trader = Trader(client, args)
        log("pairs:", trader.avail)
        try:
            await trader.run()
        except KeyboardInterrupt:
            log("stopped by user")
            for h in list(trader.holds):
                await trader.close_hold(h)
        log(f"DONE | fills={STATS['fills']} volume~{STATS['volume']:.0f} errors={STATS['errors']}")


if __name__ == "__main__":
    asyncio.run(main())
