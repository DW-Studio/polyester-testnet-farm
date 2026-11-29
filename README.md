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
