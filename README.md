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

## 六、v2（2026-12-02）：自动领取 + 预算驱动 + 库存回收

v1 真正跑上机器后暴露了三个问题，全部有实测证据：

| 问题 | 证据 |
|---|---|
| **完全没有领取逻辑** | 上线跑的 `polyester_airdrop.py`（v1）里没有 claim 调用；每日纸钱只有手跑 `polyester_farm.py` 时才领得到 |
| **87% 权益躺在山寨币里** | 权益 ≈ $2,970，USDC+USDT 只有 $243；`--notional 150` 成了隐形天花板，广度腿频繁 `no balance` 跳过 |
| **占空比极低** | 4 轮 × 300 秒、跑完退出 → 20 分钟只出 1,800 成交量；4 天实测共 22.7 万（均值 5.7 万/天） |

同时测出两件决定策略的事：

- 每日纸钱奖励约 **$500**（XAUT / ETC / POL / SHIB 各 ≈ $125，UTC 每天一次，北京时间 08:00 重置）
- 按 13.5 bps 算，$500 燃料对应 **≈ 37 万美元/天**的成交量上限 —— 之前只用了 20%

所以 v2 的核心改动是把「成交量」换成「预算」来驱动：

| 模块 | 做法 |
|---|---|
| **自动领取** | 状态机 `claim_policy=UTC_DAILY`，按 **UTC 日重置**：每次查完直接算出「下一个 UTC 零点 + 60 秒」再查，一天只请求 1 次（不是 288 次）。`--claim-every` 已不参与调度，仅保留兼容 |
| **预算驱动** | `目标量 = --daily-budget ÷ 实时 taker 费率`；每小时重读 `/v1/spot/fee-rates`，VIP 升级或费率下调后成交量自动变大、花费不变 |
| **库存回收** | 每 `--dump-every` 秒把一个闲置资产市价卖成 USDT —— 这一笔既是成交量，也是周转金 |
| **主仓** | USDC-USDT，两条腿同名义金额，按 `sleep = 86400 / (目标量 / (2×size))` 匀速；金额自动取稳定币余额的 90%。单边都不够名义金额时（例如 USDT 2987 而门槛 3000），自动降到较大边的 95% 继续回转，而不是直接跳过 —— 否则会死锁，把资金永久卡在 base 里 |
| **广度** | 每 N 次主仓做一次，$60 一腿，轮换覆盖全部 24 个交易对（广度含价差贵 ~35–40%，所以小额定频） |
| **分片等待** | 长间隔拆成 ≤30 秒的片，片间照常领取/回收；一个长 `sleep` 会把其他定时任务全饿死 |
| **常驻进程** | 不再「跑几轮就退出靠 RestartSec 拉起」，避免计数清零、连接抖动 |
| **余额护栏** | 每轮读一次稳定币余额，低于 `--low-balance`（默认 500）自动把预算压到 `--low-budget`（默认 400），恢复后自动调回。避免尾盘余额见底时服务还显示 active、实际一直在 `no balance` 空转 |

```bash
# 生产配置：把纸钱全部榨成成交量
python polyester_airdrop.py --daily-budget 1200 --breadth 4 --breadth-notional 80 \
  --breadth-every 1 --dump-every 120
```

> 实测参考（2026-12，余额 ~3,400 USDT、日流入 ~400）：`--daily-budget 1200` → 目标量 $1,142,857/天、
> 主仓每 442 秒一笔 6000。想跑得更久就调低预算：`800` ≈ 76 万/天，净消耗减半。

| 参数 | 含义 |
|---|---|
| `--daily-budget` | 每日手续费预算（纸钱）。目标量 = 预算 ÷ 实时 taker 费率；想留点权益增长就调低 |
| `--daily-target` | 不用预算模式时，直接固定日成交量 |
| `--notional` / `--max-notional` | 主仓单腿金额；0 = 自动取稳定币余额 90%，上限默认 3000 |
| `--breadth` / `--breadth-notional` / `--breadth-every` | 广度对数量 / 单腿金额 / 每 N 次主仓做一次 |
| `--claim-every` / `--dump-every` | 领取检查间隔（**已废弃**，实际按 UTC 零点调度）/ 回收间隔（秒，0 = 不回收） |
| `--low-balance` / `--low-budget` | 余额护栏：稳定币低于前者（默认 500）就把日预算压到后者（默认 400）；`--low-balance 0` 关闭 |
| `--once` / `--dry-run` | 跑一轮就退出 / 只看不下单 |

v1 的 `--rounds --interval --no-main --floor --pairs` 在 v2 里已删除（节奏由预算推算，不再手填轮数）。

`systemd/polyester.service.example` 是实际在用的单元文件（含 CPU/内存上限、`OOMScoreAdjust=800`，
保证与同机代理共存时永远先被杀的是它）。

## 七、协议到底记录什么（空投计分面）

**官方没有代币、没有积分计划、也没有公布任何分配公式。** 唯一公开的进度载体是每个 Deployment
结束时的 **Checkpoint 快照**（覆盖主账户和全部子账户）：成交量、Trading Account 权益、最高 VIP 等级，
以及「其他账户活动与统计」。Checkpoint 复盘页把「其他统计」摊开成了这些栏目：

| 栏目 | 记录内容 |
|---|---|
| Volume | 每日成交量、最大单日、成交笔数、**每活跃日均量**、最大单笔 |
| Trading hours | 星期×小时热力图、**最长连续活跃**、最活跃时段 |
| Markets | 各交易对占你成交量的份额 |
| Orders | 订单类型 / TIF / 成交与撤销 / maker vs taker，以及 post-only、改单、止损、止盈、追踪止损、TWAP、Ladder 的使用频率 |
| Portfolio | 权益曲线与峰值、出入金、快照时余额 |
| Funding | 测试网原生币的充提（用了才出现） |
| VIP | 快照时等级、峰值等级、升了几次 |

两条容易踩的规则：**权益只算 Trading Account**（留在 Funding Account 不计）；**测试网原生币没有
USD 价格，不计入任何 USD 合计**——从 faucet 搬 tBTC 之类撑不起权益门槛。

VIP 等级 = max(30 天成交量, 30 天平均权益) 取高者：$10 万 / $50 万 / $100 万 / $500 万 → VIP1–4；
对应 taker 0.135% / 0.12% / 0.105% / 0.09%。

「份额和成交量成什么关系」没有任何官方口径。同类测试网 DEX 的普遍做法是对数或平方根封顶 +
活跃天数/交易对广度加分 + 女巫过滤，但这属于**推断**，不是这份代码的前提：本脚本只做「把燃料
兑换成最多合规成交量」这一件事。

