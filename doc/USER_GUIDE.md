# QMT 多账户并发交易系统 — 使用手册

> 本手册以一个完整场景为主线：从环境准备、配置券商账户、启动系统、到成功买入一只股票，帮助你快速上手。

---

## 目录

1. [环境准备](#1-环境准备)
2. [安装依赖](#2-安装依赖)
3. [配置券商账户](#3-配置券商账户)
4. [初始化数据库](#4-初始化数据库)
5. [启动系统 & 连接券商](#5-启动系统--连接券商)
6. [执行买入交易](#6-执行买入交易)
7. [查看交易结果](#7-查看交易结果)
8. [其他常用操作](#8-其他常用操作)
9. [日志与排查](#9-日志与排查)

---

## 1. 环境准备

### 1.1 前提条件

| 项目 | 要求 |
|------|------|
| 操作系统 | Windows（QMT 客户端仅支持 Windows） |
| Python | 3.9+ |
| QMT 客户端 | 已安装并登录（每家券商一个独立的 QMT 客户端） |
| miniQMT 权限 | 已开通（向券商申请） |
| xtquant SDK | 已安装（从 QMT 安装目录 `Lib/site-packages/xtquant` 复制到 Python 环境） |

### 1.2 确认 QMT 客户端就绪

在执行本系统之前，请确保：

1. **每家券商的 QMT 客户端已启动并登录**
2. QMT 客户端开启了 miniQMT 模式（托盘图标右键可确认）
3. 记住每个客户端的安装路径中 `userdata_mini` 的完整路径，例如：
   ```
   D:\中信建投QMT\userdata_mini
   E:\华泰QMT\userdata_mini
   F:\招商QMT\userdata_mini
   ```

---

## 2. 安装依赖

```bash
# 进入项目目录
cd Stock

# 安装 Python 依赖
pip install -r requirements.txt
```

`requirements.txt` 包含以下包：
- `pydantic` / `pydantic-settings` — 配置和数据校验
- `loguru` — 日志
- `APScheduler` — 定时任务（盘后清算）
- `PyYAML` — 配置文件解析
- `eval_type_backport` — Python 3.9 类型兼容

> **注意：** `xtquant` 不在 PyPI 上，需从 QMT 安装目录手动复制。

---

## 3. 配置券商账户

### 3.1 创建 `.env` 文件

```bash
cp .env.example .env
```

`.env` 中一般使用默认值即可。如需修改，常见调整项：

```bash
# 生产环境切换
ENV=production

# 降低日志输出级别
LOG_LEVEL=INFO

# 调整全局单笔金额上限（元）
GLOBAL_MAX_SINGLE_AMOUNT=1000000.0
```

### 3.2 配置券商账户 — `config/accounts.yaml`

这是**最关键**的配置文件。打开 `config/accounts.yaml`，按实际情况修改每家券商的信息：

```yaml
brokers:
  - broker_id: "cjt"                          # 券商简称（自定义，全局唯一）
    broker_name: "中信建投"                     # 券商名称（用于日志展示）
    account_id: "88888001"                     # ★ 改为你的真实资金账号
    account_type: "STOCK"                      # STOCK=普通账户
    qmt_path: "D:\\中信建投QMT\\userdata_mini"  # ★ 改为你的 QMT 安装路径
    session_id: 101                            # ★ 会话 ID（每家券商不同，随意填但不重复）
    is_active: true                            # 是否启用

    # 风控参数（可按需调整）
    risk:
      max_single_amount: 500000.0    # 单笔最大委托金额（元）
      max_daily_amount: 5000000.0    # 日内最大累计交易额（元）
      max_consecutive_rejects: 3     # 连续废单 3 次触发熔断
      max_slippage_rate: 0.02        # 最大允许滑点 2%
      circuit_break_duration: 1800   # 熔断持续 30 分钟
      auto_recover: true             # 熔断后自动恢复
      trading_start: "09:30"         # 交易开始时间
      trading_end: "14:57"           # 交易截止时间
```

**必须修改的 3 个字段：**
- `account_id` — 你在该券商的资金账号
- `qmt_path` — QMT 客户端的 `userdata_mini` 路径
- `session_id` — 3 个券商必须不重复（如 101、102、103）

> 如果只有 2 家券商，删掉第 3 个配置块即可。如果只有 1 家，保留 1 个即可。

---

## 4. 初始化数据库

首次使用时，运行数据库初始化脚本：

```bash
python init_db.py
```

成功输出示例：

```
2026-03-16 09:00:00.123 | INFO | 开始初始化数据库...
2026-03-16 09:00:00.200 | INFO | 数据库已创建: data/trade.db (WAL 模式)
2026-03-16 09:00:00.250 | INFO | 6 张表创建完成
2026-03-16 09:00:00.280 | INFO | 券商种子数据已写入
2026-03-16 09:00:00.300 | INFO | 数据库初始化完成 ✅
```

此步骤会在 `data/` 目录下创建 `trade.db` 文件，包含 6 张表：
- `broker_account` — 券商账户
- `fund_snapshot` — 资金快照
- `order_log` — 委托记录
- `position` — 持仓
- `daily_settlement` — 每日清算
- `risk_event` — 风控事件

---

## 5. 启动系统 & 连接券商

### 5.1 查看系统状态（不执行交易）

```bash
python -m src.main
```

系统将自动执行以下步骤：

```
🚀 QMT 多账户并发交易系统启动 (env=development)
📦 数据库初始化完成
🛡️ 风控初始化完成: 3 个账户
✅ 中信建投 (cjt) 连接成功, session=101
✅ 华泰证券 (ht) 连接成功, session=102
✅ 招商证券 (zs) 连接成功, session=103
券商连接完成: 3/3 成功 — ['cjt', 'ht', 'zs']
💰 资金查询完成: cjt=¥5,000,000.00, ht=¥3,000,000.00, zs=¥2,000,000.00
```

随后显示当前系统状态：

```
环境: development
已连接券商: ['cjt', 'ht', 'zs']
资金快照: 3 个
  cjt: 可用=¥5,000,000.00, 总资产=¥5,000,000.00
  ht:  可用=¥3,000,000.00, 总资产=¥3,000,000.00
  zs:  可用=¥2,000,000.00, 总资产=¥2,000,000.00
```

> 如果看到 `❌ 没有成功连接的券商`，请检查：
> 1. QMT 客户端是否已启动并登录
> 2. `accounts.yaml` 中的 `qmt_path` 路径是否正确
> 3. `session_id` 是否与已有连接冲突

### 5.2 连接流程说明

系统启动时自动完成以下动作：
1. 加载 `.env` 和 `accounts.yaml` 配置
2. 初始化日志到 `logs/` 目录
3. 打开 SQLite 数据库
4. 为每家券商创建风控状态（独立计数器、独立熔断）
5. **逐家连接券商** — 创建 `XtQuantTrader` → 注册回调 → `connect()`
6. 连接成功后启动后台健康检查线程（每 10 秒心跳一次）
7. 首次查询所有账户的可用资金作为连接验证

---

## 6. 执行买入交易

### 6.1 基本买入命令

```bash
python -m src.main trade --stock 601398.SH --price 5.00 --percentage 0.10
```

**参数说明：**

| 参数 | 含义 | 示例 |
|------|------|------|
| `--stock` | 股票代码（必须带市场后缀） | `601398.SH`（上海）、`000858.SZ`（深圳） |
| `--price` | 委托价格（元） | `5.00` |
| `--direction` | 交易方向，默认 `BUY` | `BUY` 或 `SELL` |
| `--percentage` | 买入比例，0.0~1.0，默认 `1.0`（全仓） | `0.10` = 每个账户用 10% 可用资金 |

### 6.2 完整执行过程

以上命令的含义是：**每个券商账户用 10% 的可用资金，以 ¥5.00 的价格买入工商银行（601398.SH）**。

系统内部执行流程：

```
📋 开始交易: 601398.SH @5.00 BUY buy_pct=10% request_id=a1b2c3d4

── 步骤 1: 查询实时资金 ──
💰 资金查询完成: cjt=¥5,000,000.00, ht=¥3,000,000.00, zs=¥2,000,000.00

── 步骤 2: 各账户独立计算 ──
📊 独立计算完成: 601398.SH @5.00 buy_pct=10%
   → cjt=100,000股  (投入 ¥500,000 = 5,000,000 × 10%)
   → ht=60,000股    (投入 ¥300,000 = 3,000,000 × 10%)
   → zs=40,000股    (投入 ¥200,000 = 2,000,000 × 10%)

── 步骤 3: 风控校验（逐账户） ──
   ✅ cjt: 通过
   ✅ ht:  通过
   ✅ zs:  通过

── 步骤 4: 并发极速下单 ──
⚡ 并发下单完成: 3/3路成功, 耗时 18ms

── 步骤 5: 订单追踪（双重确认） ──
✅ 追踪完成: cjt=SUCCEEDED ht=SUCCEEDED zs=SUCCEEDED (耗时 1500ms)

── 步骤 6: 成交后风控检查 ──
   滑点检查均通过

🏁 交易完成: 601398.SH 成功=3/3 总成交额=¥1,000,250.00
```

终端输出结果：

```
  cjt: order_id=1001 status=SUCCEEDED traded=100000@5.01
  ht:  order_id=2001 status=SUCCEEDED traded=60000@5.00
  zs:  order_id=3001 status=SUCCEEDED traded=40000@5.02
```

### 6.3 更多买入示例

```bash
# 全仓买入贵州茅台（每个账户用 100% 可用资金）
python -m src.main trade --stock 600519.SH --price 1800.00

# 各账户用 5% 资金买入五粮液
python -m src.main trade --stock 000858.SZ --price 165.00 --percentage 0.05

# 各账户用 50% 资金买入
python -m src.main trade --stock 601398.SH --price 5.00 --percentage 0.50
```

### 6.4 买入计算规则

每个账户**独立计算**，互不影响：

```
投入金额 = 可用资金 × buy_percentage
可买股数 = floor(投入金额 / 委托价格 / 100) × 100
```

- 结果自动向下取整到 100 股（1 手）
- 某账户计算结果不足 1 手 → 该账户自动跳过，不影响其他账户
- 各账户之间没有资金汇总、没有余数再分配

---

## 7. 查看交易结果

### 7.1 终端输出

每次交易完成后，终端直接显示各账户的成交结果：

```
  cjt: order_id=1001 status=SUCCEEDED traded=100000@5.01
  ht:  order_id=2001 status=SUCCEEDED traded=60000@5.00
  zs:  order_id=3001 status=SUCCEEDED traded=40000@5.02
```

各字段含义：
- `order_id` — QMT 返回的委托编号
- `status` — 终态（SUCCEEDED=全部成交, PART_CANCEL=部分成交, JUNK=废单, CANCELLED=已撤）
- `traded` — 实际成交量 @ 成交均价

### 7.2 审计日志

所有交易操作记录在 `logs/trade.log`：

```
2026-03-16 10:15:30.020 | INFO | [ORDER] broker=cjt stock=601398.SH dir=BUY vol=100000 price=5.00 order_id=1001
2026-03-16 10:15:30.021 | INFO | [ORDER] broker=ht  stock=601398.SH dir=BUY vol=60000  price=5.00 order_id=2001
2026-03-16 10:15:30.022 | INFO | [ORDER] broker=zs  stock=601398.SH dir=BUY vol=40000  price=5.00 order_id=3001
2026-03-16 10:15:31.500 | INFO | [FILLED] broker=cjt order=1001 traded=100000@5.01 slippage=+0.200%
2026-03-16 10:15:31.510 | INFO | [FILLED] broker=ht  order=2001 traded=60000@5.00  slippage=0.000%
2026-03-16 10:15:31.520 | INFO | [FILLED] broker=zs  order=3001 traded=40000@5.02  slippage=+0.400%
```

### 7.3 数据库记录

所有委托记录持久化在 `data/trade.db` 的 `order_log` 表中，可使用 SQLite 客户端查询：

```sql
-- 查看今日所有委托
SELECT broker_id, stock_code, direction, order_volume, traded_volume,
       traded_price, status_name, confirmed_by
FROM order_log
WHERE date(created_at) = date('now', 'localtime')
ORDER BY created_at DESC;
```

---

## 8. 其他常用操作

### 8.1 撤销所有进行中的委托

```bash
python -m src.main cancel
```

### 8.2 手动执行盘后清算

```bash
python -m src.main settle
```

输出示例：

```
══════════════════════════════════════════════════
盘后清算报告 — 2026-03-16
══════════════════════════════════════════════════

【综合汇总】
  总资产:       ¥10,500,000.00
  可用资金:     ¥3,200,000.00
  持仓市值:     ¥7,300,000.00
  当日盈亏:     ¥    +85,000.00 (+0.82%)
  当日委托:     12 笔

──────────────────────────────────────────────────
【中信建投】cjt
  可用: ¥1,600,000.00 | 市值: ¥3,600,000.00 | 总资产: ¥5,200,000.00
  盈亏: ¥+42,000.00 (+0.80%)
  委托: 5笔 (成交4 / 废单1)
  持仓:
    600519.SH 贵州茅台 2800股 成本¥1780.00 现价¥1800.00 盈亏¥+56,000.00(+1.12%)
    000858.SZ 五粮液   1000股 成本¥165.00  现价¥162.00  盈亏¥-3,000.00(-1.82%)
...
══════════════════════════════════════════════════
```

### 8.3 常驻服务模式

让系统在后台持续运行，等待定时任务自动触发：

```bash
python -m src.main serve
```

系统进入常驻模式后：
- **15:30** 自动执行盘后清算
- **00:00** 自动重置风控计数器
- **03:00** 自动清理 30 天前的资金快照

按 `Ctrl+C` 安全退出。

### 8.4 查看帮助

```bash
python -m src.main --help
python -m src.main trade --help
```

---

## 9. 日志与排查

### 9.1 日志文件

| 文件 | 内容 | 保留 |
|------|------|------|
| `logs/app.log` | 全量日志（DEBUG 及以上） | 30 天 |
| `logs/error.log` | 仅 ERROR 及以上 | 30 天 |
| `logs/trade.log` | 交易审计日志（下单/成交/撤单） | 90 天 |
| `logs/settlement.log` | 清算报告 | 365 天 |

每个日志文件到 10MB 自动轮转，旧文件压缩为 `.gz`。

### 9.2 常见问题

| 现象 | 原因 | 解决方案 |
|------|------|---------|
| `❌ 没有成功连接的券商` | QMT 客户端未启动或路径错误 | 检查 QMT 是否已登录；核对 `accounts.yaml` 的 `qmt_path` |
| `xtquant SDK 未安装` | Python 环境中没有 xtquant | 从 QMT 安装目录复制 `xtquant` 到 `site-packages` |
| `所有账户投入金额均不足 1 手` | 资金不足或比例太低 | 提高 `--percentage` 或选择价格更低的股票 |
| `风控拦截: single amount exceed` | 单笔金额超过了 `max_single_amount` | 在 `accounts.yaml` 中调高限额 |
| `风控拦截: outside trading hours` | 非交易时间下单 | 在交易时段（默认 09:30-14:57）内操作 |
| `账户熔断 (fused)` | 连续废单触发了熔断保护 | 等待自动恢复（默认 30 分钟），或排查废单原因 |
| 某账户下单失败，其他成功 | 单个券商通道异常 | 已成功的委托正常追踪，失败的记为废单，不影响其他账户 |

### 9.3 风控参数速查

以下参数在 `config/accounts.yaml` 的 `risk:` 区块中配置，每个券商独立：

| 参数 | 默认值 | 含义 |
|------|--------|------|
| `max_single_amount` | 500,000 | 单笔最大委托金额（元） |
| `max_daily_amount` | 5,000,000 | 日内最大累计交易额（元） |
| `max_consecutive_rejects` | 3 | 连续废单 N 次触发熔断 |
| `max_slippage_rate` | 0.02 | 最大允许滑点 2% |
| `circuit_break_duration` | 1800 | 熔断持续时间（秒） |
| `auto_recover` | true | 熔断后是否自动恢复 |
| `max_daily_fuses` | 3 | 日内最多自动恢复次数 |
| `trading_start` | 09:30 | 允许下单的开始时间 |
| `trading_end` | 14:57 | 允许下单的截止时间 |
