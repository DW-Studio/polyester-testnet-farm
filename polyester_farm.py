#!/usr/bin/env python3
"""
Polyester Testnet farm bot (https://testnet.polyester.com)

What it does
  1. (with an API key) claims the daily paper-asset reward from code.
  2. farms interactions: for each enabled spot pair, places a post-only limit BUY
     ~10% below last price and a post-only limit SELL ~10% above last price, then
     cancels both. Post-only + far-from-market => never fills => no balance risk.
     Repeats for N rounds. Every place/cancel counts as an interaction.

Requirements
  pip install "polyester-sdk==0.33.0"        (Python 3.11+)

Setup (ONE-TIME, manual, in the browser — the SDK cannot create keys):
  1. Sign up at https://testnet.polyester.com  (wallet / Google / email).
  2. Verify X or Discord (needed for the daily claim).
  3. API (sidebar) -> create a key -> "Generate in browser"; copy the key id (`ak_...`)
     and the 64-hex private key NOW (shown once).
  4. Key Permissions: enable Spot trading for the pairs you farm, set a max order size
     that covers it; also grant read/claim of daily rewards (READ_DAILY_CLAIMS +
     CLAIM_DAILY_REWARD) if you want the bot to claim.
  5. Copy your Account ID from Profile.

Run
  export POLYESTER_API_KEY_ID="ak_..."
  export POLYESTER_API_PRIVATE_KEY="<64 hex>"
  export POLYESTER_ACCOUNT_ID="<account id>"
  python polyester_farm.py --rounds 20 --interval 30

  python polyester_farm.py --dry-run            # public-only: shows pairs + intended orders
"""
import os
import re
import sys
import time
import uuid
import asyncio
import argparse
from decimal import Decimal, ROUND_DOWN, ROUND_UP

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT
from polyester.models import ClientOrderId
from polyester.gen.claims.v1.claims_connect import ClaimsServiceClient
from polyester.gen.claims.v1 import claims_pb2 as pb

KEY_ID = os.environ.get("POLYESTER_API_KEY_ID")
KEY = os.environ.get("POLYESTER_API_PRIVATE_KEY")
ACCT = os.environ.get("POLYESTER_ACCOUNT_ID")
KEY_FILE = os.environ.get("POLYESTER_KEY_FILE", r"C:\Users\DW\Desktop\polyester.txt")


def load_creds():
    """Read key id + private key from env, else from the desktop key file (label-formatted)."""
    kid, priv, acct = KEY_ID, KEY, ACCT
    if (not kid or not priv) and os.path.exists(KEY_FILE):
        try:
            raw = open(KEY_FILE, encoding="utf-8", errors="replace").read()
            m1 = re.search(r"Private key:\s*([0-9a-fA-F]{64})", raw)
            m2 = re.search(r"key ID:\s*(ak_[A-Za-z0-9_\-]+)", raw)
            m3 = re.search(r"Account ID:\s*([A-Za-z0-9_\-]+)", raw)
            if m1 and not priv:
                priv = m1.group(1)
            if m2 and not kid:
                kid = m2.group(1)
            if m3 and not acct:
                acct = m3.group(1)
        except Exception:
            pass
    return kid, priv, acct


async def resolve_account(kid, priv):
    """Auth with the key and read the root account id (so the user needn't copy it)."""
    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT,
                              api_key_id=kid, api_private_key=priv) as c:
        me = await c.auth.me()
        return getattr(me, "account_id", None)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def snap(px: Decimal, tick: str, up: bool) -> Decimal:
    t = Decimal(tick)
    return (px / t).to_integral_value(ROUND_UP if up else ROUND_DOWN) * t


def qty_for(price: Decimal, step: str, min_qty: str, min_notional: str) -> Decimal:
    s = Decimal(step)
    q = (Decimal(min_notional) / price)
    q = (q / s).to_integral_value(ROUND_UP) * s
    return max(q, Decimal(min_qty))


def enabled_pairs(client, want=None):
    """Return list of enabled spot pair configs (dicts) with last price handled later."""
    pairs = client.catalogs.spot_config.get("pairs") or []
    out = []
    for p in pairs:
        status = str(p.get("status") or p.get("pairStatus") or "")
        if "ACTIVE" not in status and "ENABLED" not in status:
            continue  # skip DISABLED pairs
        if want and p.get("symbol") not in want:
            continue
        out.append(p)
    return out


async def claim_daily(client):
    """Claim the daily paper-asset reward via claims.v1.ClaimsService (needs API key)."""
    try:
        claims = client._transport.create_auth_client(ClaimsServiceClient)
        st = await claims.get_daily_claim_status(pb.GetDailyClaimStatusRequest())
        state = pb.DailyClaimState.Name(st.state) if hasattr(st, "state") else str(st.state)
        log("claim status:", state)
        if state in ("CLAIM_AVAILABLE",):
            r = await claims.claim_daily_reward(pb.ClaimDailyRewardRequest())
            rstate = pb.DailyClaimState.Name(r.state) if hasattr(r, "state") else str(r.state)
            log("claim ->", rstate, "rewards:", str(getattr(r, "rewards", ""))[:200])
        else:
            log("claim: not available now (reset_at/status). nothing to claim.")
    except Exception as e:  # noqa: BLE001
        log("claim err:", type(e).__name__, str(e)[:200])


async def balances_map(client):
    """{asset_code: Decimal available} from balances + catalog ledgerId→asset map."""
    b = await client.balances.list()
    amap = {a.get("ledgerId"): a.get("asset") for a in (client.catalogs.spot_config.get("assets") or [])}
    out = {}
    for x in b.balances:
        code = amap.get(x.asset_id)
        if code:
            out[code] = Decimal(str(x.available or "0")) / (Decimal(10) ** 18)
    return out


async def farm_pair(client, pair, last_px, bals, dry):
    """Place post-only buy (0.9x) if quote covers it, post-only sell (1.1x) if base covers it; cancel both."""
    sym, base, quote = pair["symbol"], pair["baseAsset"], pair["quoteAsset"]
    tick, step = pair["tickSize"], pair["stepSize"]
    min_qty, min_not = Decimal(pair["minQtyBase"]), Decimal(pair["minNotionalQuote"])
    base_bal = bals.get(base, Decimal(0))
    quote_bal = bals.get(quote, Decimal(0))
    for side, mult in (("buy", Decimal("0.90")), ("sell", Decimal("1.10"))):
        px = snap(last_px * mult, tick, up=(side == "sell"))
        qty = qty_for(px, step, str(min_qty), str(min_not))
        if side == "sell" and base_bal < qty:
            log(f"  skip sell {sym}: have {base_bal} {base} < {qty}"); continue
        if side == "buy" and quote_bal < qty * px:
            log(f"  skip buy {sym}: need {qty*px} {quote} have {quote_bal}"); continue
        cid = f"farm-{uuid.uuid4().hex[:16]}"
        if dry:
            log(f"  [DRY] {side} {sym} {qty} @ {px} (post-only)"); continue
        try:
            res = await client.orders.create(symbol=sym, side=side, order_type="limit", tif="gtc",
                                             qty=str(qty), price=str(px), post_only=True,
                                             client_order_id=cid)
            log(f"  ok {side} {sym} {qty} @ {px} -> {getattr(res,'status',res)}")
            await client.orders.cancel(key=ClientOrderId(cid))
            log(f"  cancelled {side} {sym}")
        except Exception as e:  # noqa: BLE001
            log(f"  {side} {sym} ERR {type(e).__name__}: {str(e)[:150]}")


async def real_roundtrip(client, sym, size, dry):
    """Two real taker legs (a round-trip). Re-reads balances + waits settlement between legs."""
    pairs = {p["symbol"]: p for p in (client.catalogs.spot_config.get("pairs") or [])}
    pair = pairs.get(sym)
    if not pair:
        return "bad pair"
    base, quote = pair["baseAsset"], pair["quoteAsset"]
    step, min_qty = pair["stepSize"], Decimal(pair["minQtyBase"])
    b0 = await balances_map(client)
    first = "sell" if b0.get(base, Decimal(0)) >= size else ("buy" if b0.get(quote, Decimal(0)) >= size else None)
    if first is None:
        return "no balance"
    sides = [first, "buy" if first == "sell" else "sell"]
    for i, side in enumerate(sides):
        if i > 0:
            await asyncio.sleep(1.2)  # let the first leg settle
        bals = await balances_map(client)
        base_bal = bals.get(base, Decimal(0))
        quote_bal = bals.get(quote, Decimal(0))
        ob = await client.orderbook.get(symbol=sym, depth=2)
        if not ob.bids or not ob.asks:
            return "empty book"
        px = Decimal(str(ob.asks[0].price.as_decimal() if side == "buy" else ob.bids[0].price.as_decimal()))
        if side == "sell":
            qty = min(size, base_bal) if i == 0 else base_bal * Decimal("0.998")
        else:
            qty = min(size, quote_bal / px * Decimal("0.998"))
        qty = snap(qty, step, up=False)
        if qty < min_qty:
            return "qty too small"
        if dry:
            log(f"  [DRY] market {side} {qty} {sym}"); continue
        try:
            res = await client.orders.create(symbol=sym, side=side, order_type="market",
                                             qty=str(qty), client_order_id=f"vol-{uuid.uuid4().hex[:16]}")
            log(f"  {side} {qty} {sym} -> {getattr(res,'status',res)}")
        except Exception as e:  # noqa: BLE001
            log(f"  {side} {qty} {sym} ERR {type(e).__name__}: {str(e)[:150]}")
            return "leg err"
    return "ok"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=10, help="farm rounds (default 10)")
    ap.add_argument("--interval", type=int, default=30, help="seconds between rounds (default 30)")
    ap.add_argument("--pairs", default="", help="comma list of pairs; empty = all enabled")
    ap.add_argument("--no-claim", action="store_true", help="skip the daily claim")
    ap.add_argument("--dry-run", action="store_true", help="public-only; don't place orders")
    ap.add_argument("--real", action="store_true", help="REAL taker round-trips (volume) instead of place/cancel")
    ap.add_argument("--pair", default="USDC-USDT", help="pair for --real (default USDC-USDT)")
    ap.add_argument("--size", type=float, default=20.0, help="base qty per leg for --real (default 20)")
    args = ap.parse_args()

    kid, priv, acct = load_creds()
    have_key = bool(kid and priv)
    if not have_key and not args.dry_run:
        log("No API key. Put it at", KEY_FILE, "or set POLYESTER_API_KEY_ID / POLYESTER_API_PRIVATE_KEY,")
        log("or pass --dry-run for a public-only preview.")
        return 1
    if have_key and not acct:
        try:
            acct = await resolve_account(kid, priv)
            log("account resolved:", acct)
        except Exception as e:  # noqa: BLE001
            log("account resolve err:", type(e).__name__, str(e)[:160]); return 1

    kw = {}
    if have_key:
        kw = dict(api_key_id=kid, api_private_key=priv, default_account_id=acct)
    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT, **kw) as client:
        await client.wait_for_catalogs()
        v = await client.get_version()
        log("connected:", v.environment, v.release)

        if not args.no_claim and have_key:
            await claim_daily(client)
            try:
                bals = await client.balances.list()
                log("balances:", str(bals)[:300])
            except Exception as e:  # noqa: BLE001
                log("balances err:", type(e).__name__, str(e)[:160])

        want = [s.strip() for s in args.pairs.split(",") if s.strip()] or None
        pairs = enabled_pairs(client, want)
        log(f"enabled pairs to farm: {[p.get('symbol') for p in pairs]}")
        if not pairs:
            log("no enabled pairs matched; abort."); return 1

        if args.real:
            log(f"REAL round-trip: pair={args.pair} size={args.size} rounds={args.rounds}")
            vol = 0.0
            for rnd in range(args.rounds):
                r = await real_roundtrip(client, args.pair, Decimal(str(args.size)), args.dry_run)
                log(f"--- RT {rnd+1}/{args.rounds}: {r}")
                if r == "ok":
                    vol += args.size * 2
                if rnd + 1 < args.rounds and args.interval:
                    await asyncio.sleep(args.interval)
            log(f"DONE (real). est volume ~{vol:.0f}")
            return 0

        try:
            bals = await balances_map(client)
            log("balances:", {k: str(v) for k, v in bals.items() if v > 0})
        except Exception as e:  # noqa: BLE001
            log("balances err:", type(e).__name__, str(e)[:120]); bals = {}
        for rnd in range(args.rounds):
            ov = await client.market_overview.list(limit=50)
            last = {m.symbol: m.last_price.as_decimal() for m in ov.markets if m.last_price}
            log(f"--- round {rnd+1}/{args.rounds} ---")
            for p in pairs:
                sym = p.get("symbol")
                if sym not in last:
                    log("  skip (no last price):", sym); continue
                await farm_pair(client, p, last[sym], bals, args.dry_run)
            if rnd + 1 < args.rounds:
                await asyncio.sleep(args.interval)
        log("DONE.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
