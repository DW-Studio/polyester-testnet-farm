# Polyester 测试网 · 混合刷量脚本

一个用官方 Python SDK 写的 Polyester 测试网小机器人（本地运行，无需大模型）：在 [testnet.polyester.com](https://testnet.polyester.com)
上刷**真实成交**的成交量，同时尽量让自己看起来像个人在交易。

Polyester 是 Polygon 背书的跨链现货 DEX，测试网用的是**纸钱（paper assets，无真实价值）**。它刚好
开放了 REST/ConnectRPC API 和官方 Python SDK，所以能脚本化。

> ⚠️ **只跑测试网，全是纸钱。** Polyester **没有公布任何积分/空投计划**，这里做的事**不保证**未来有
> 任何回报。风险自担。

---

## 机制

普通刷量脚本：盯一个交易对、秒级买进卖出反复刷——这是最典型的机器人特征，很容易被识别。
这个脚本换了个思路，模拟真人：

1. **轮换交易对**：`USDC-USDT`（点差最小，刷量最便宜，承担大部分量）+ 波动的 `SOL-USDC` / `ETH-USDC`（制造真实价格暴露）。
2. **随机金额、随机间隔**：每单 20–60 USDC 随机，两次操作间隔 2–6 秒随机。
3. **偶尔"买入持有"**：约 30% 的概率会买入 SOL/ETH 然后**持有 30–120 秒再卖**，吃真实（纸钱）价格波动。
4. **只用市价单（taker）**：保证真实成交，成交量是实打实的，不是挂单又撤单。

## 快速开始

### 1. 装依赖

需要 Python 3.11+。

```bash
pip install -r requirements.txt      
```

### 2. 拿 API Key（必须在网页手动做，脚本建不了）

1. 打开 <https://testnet.polyester.com> 注册（钱包 / Google / 邮箱都行）。
2. **验证 X 或 Discord**（领每日纸钱奖励要用，做一次就行）。
3. 侧栏 **API → 新建 Key → "Generate in browser"**，复制 **Key ID（`ak_...`）** 和 **64 位私钥**（只显示一次，务必存好）。
4. 给这个 Key 权限：**Spot trading** + **Balances**；想让它自动领每日资金再加 **READ_DAILY_CLAIMS + CLAIM_DAILY_REWARD**。

### 3. 建 `key.txt`

在脚本同目录建一个 `key.txt`，把值填进去。

```text
Private key:<你的64位私钥>
Public key:<你的公钥>
key ID:ak_xxxxxxxx
```


### 4. 跑

```bash
python polyester_trader.py                 # 一直跑（Ctrl+C 停）
```

### Windows 一键启动

把 `run.bat.example` 复制成 `run.bat`，改一下里面的 python 路径，双击就能跑（会开个控制台窗口，关窗口即停）。

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--rounds` | 0 | 轮数，0 = 无限跑 |
| `--key-file` | `./key.txt` | 密钥文件路径（也可用环境变量 `POLYESTER_KEY_FILE`） |
| `--dry-run` | 关 | 预览，不下单 |
| `--no-claim` | 关 | 跳过每日资金领取 |
| `--notional-min/max` | 20 / 60 | 每单金额范围（USDC） |
| `--hold-min/max` | 30 / 120 | 持有秒数范围 |
| `--sleep-min/max` | 2 / 6 | 间隔秒数范围 |
| `--max-holds` | 2 | 同时最多持有几个仓位 |

## 你会看到什么

```
15:07:11 connected: 7pWtVwPcNQP | LIVE
15:07:12 daily claim: CLAIM_CLAIMED
15:07:12 pairs: ['USDC-USDT', 'SOL-USDC', 'ETH-USDC']
15:07:13    HOLD buy 0.67316 SOL-USDC @~70.68 -> sell in 64s
15:07:13 iter 1 | fills=1 vol~48 holds=1 err=0
15:07:17    sell 0.60133 SOL-USDC @~70.68 (leg1)
15:07:20    buy 0.60133 SOL-USDC @~70.66 (leg2)
15:07:20 iter 2 | fills=3 vol~133 holds=1 err=0
```

`iter` 每行末尾是累计：成交笔数 / 成交量 / 当前持仓数 / 错误数。

## 安全

- 私钥**只存在你本机**的 `key.txt` 里，用来给 API 请求签名，不会外传。

## 免责声明

不构成投资建议。只用于测试网。Polyester 的空投**未公布、未承诺**。

## 许可

MIT，见 [LICENSE](LICENSE)。

---

# 附：实测成本模型与空投导向策略（2026-12 实测）

前面的 `polyester_trader.py` 追求「像真人」。下面的 `polyester_airdrop.py` 换了个优化目标：
**在花最少纸钱的前提下，换到最多、最容易被空投计分的合规交易量。**

## 一、先量清楚成本（实测，不是估算）

| 指标 | 实测值 |
|---|---|
| taker 手续费 | **0.135%**（24 个交易对完全一致） |
| maker 手续费 | 0.08%（**无返佣**，做市也要付费） |
| USDC-USDT 价差 | 0.10 bps，一档深度 11,772 / 17,882 |
| 单笔 150 回转实测 | 交易量 300，成本 0.4069 → **13.56 bps / 单位交易量** |

复现方式：`python measure_rt.py 150 USDC-USDT`

**两个关键推论：**

1. **成本由手续费主导，跟选哪个交易对几乎无关。** DOGE-USDT 价差 5 bps 看着比 USDC-USDT 的
   0.1 bps 贵很多，但摊到整个回转（双边 27 bps 手续费）里只多 18%。所以「死磕一个交易对」没有意义。
2. **挂单+撤单不产生任何交易量。** 订单从未成交，交易所不会计入。原 `farm_pair()` 的
   place/cancel 模式对空投指标贡献为零，只是制造了日志噪音。

## 二、策略：主仓刷量 + 广度轮换

既然成本跟交易对无关，空投最优解就是**在低成本对上加量，同时铺开交易对覆盖面**——
多数空投按「独立交易对数量 + 活跃天数 + 交易笔数」综合计分，纯量只是其中一项。

| 模块 | 做法 | 理由 |
|---|---|---|
| **主仓** | USDC-USDT 大额真实回转（taker 双边） | 价差 0.1 bps、深度充足、永远 1:1 无方向性风险 |
| **广度** | 每轮随机轮换 N 个交易对做小额回转 | 覆盖 symbol 数量，长期把 24 个对都跑到 |
| **库存守护** | 主仓只用 USDC 的 90% | 保证「卖出的腿一定买得回来」，不留单边敞口 |
| **余额守护** | USDC+USDT 低于阈值就暂停，每 10 分钟查一次 | 见底不空转报错，等每日纸钱到账后自动恢复 |
| **有 base 也能跑** | 优先用 quote 买；quote 不够就用持仓先卖后买 | 手上的 DOGE/AVAX 等现货也能参与广度 |

## 三、用法

```bash
# 默认配置：主仓 150 / 每轮 3 个广度对 / 间隔 300 秒 / 4 轮一个周期
python polyester_airdrop.py

# 只跑广度，不做主仓
python polyester_airdrop.py --no-main --breadth 5

# 自定义
python polyester_airdrop.py --notional 200 --breadth 4 --breadth-notional 30                             --rounds 6 --interval 180 --floor 20
```

| 参数 | 含义 |
|---|---|
| `--notional` | 主仓单腿名义金额（USDT），默认 150 |
| `--breadth` | 每轮额外覆盖几个交易对，0 = 关 |
| `--breadth-notional` | 广度对单腿名义金额，默认 25 |
| `--rounds` / `--interval` | 每周期轮数 / 轮间隔秒数 |
| `--floor` | USDC+USDT 低于此值就暂停等补给，默认 20 |

## 四、诊断工具

```bash
python probe_market.py    # 各对最优买卖价 / 价差 bps / 一档深度
python probe_edge.py      # 手续费与最近成交频率
python measure_rt.py 150 USDC-USDT   # 实测一笔回转的真实成本(bps)
```

三个都是**只读**，不会下单。

## 五、算一笔账

主仓 150 回转 = 交易量 300 / 成本 0.4069 USDT。
也就是说 **每 1000 交易量的手续费成本约 1.35 USDT**。
拿这个数乘上你每天能领到的纸钱，就是理论上的日交易量上限。

> 仍然只跑测试网纸钱；Polyester 未公布积分/空投计划，不保证任何回报。
