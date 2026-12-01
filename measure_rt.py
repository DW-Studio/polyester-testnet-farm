#!/usr/bin/env python3
"""
实测一次真实回转（buy+sell）的成本 —— 只跑 1 笔，用于算清"单位交易量成本"

输出：体积、手续费、价差损耗、总成本、每 1 USD 交易量的成本(bps)
"""
import asyncio
import os
import sys
from decimal import Decimal

sys.path.insert(0, "/opt/farm/polyester")
import polyester_farm as pf          # 复用已验证的 balances_map / real_roundtrip

from polyester import AsyncPolyester, POLYESTER_TESTNET_ENVIRONMENT


def val(b):
    """USDC + USDT 视作等值，用来衡量总资产变化"""
    return b.get("USDC", Decimal(0)) + b.get("USDT", Decimal(0))


async def main():
    kid = os.environ["POLYESTER_API_KEY_ID"]
    priv = os.environ["POLYESTER_API_PRIVATE_KEY"]
    size = Decimal(sys.argv[1]) if len(sys.argv) > 1 else Decimal("150")
    pair = sys.argv[2] if len(sys.argv) > 2 else "USDC-USDT"

    async with AsyncPolyester(environment=POLYESTER_TESTNET_ENVIRONMENT,
                              api_key_id=kid, api_private_key=priv) as c:
        await c.wait_for_catalogs()

        b0 = await pf.balances_map(c)
        before = val(b0)
        pf.log(f"BEFORE  USDC={b0.get('USDC')} USDT={b0.get('USDT')} 合计={before}")

        r = await pf.real_roundtrip(c, pair, size, dry=False)
        pf.log("round-trip 结果:", r)

        await asyncio.sleep(2.5)          # 等结算
        b1 = await pf.balances_map(c)
        after = val(b1)
        pf.log(f"AFTER   USDC={b1.get('USDC')} USDT={b1.get('USDT')} 合计={after}")

        volume = size * 2
        cost = before - after
        pf.log("")
        pf.log(f"成交交易量 ≈ {volume}  {pair}")
        pf.log(f"总成本     = {cost}")
        if volume > 0:
            bps = (cost / volume) * Decimal(10000)
            pf.log(f"单位成本   = {bps:.2f} bps  （即每 1 USD 交易量花 {cost/volume*100:.4f}%）")
            pf.log("")
            pf.log("参考：taker 双边理论成本 = 0.135% x 2 = 27 bps")
            pf.log("      若实测明显高于 27 bps，说明滑点/价差在吃钱")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
