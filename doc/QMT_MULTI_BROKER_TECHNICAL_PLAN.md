# QMT 多账户并发交易系统 — 技术方案

## 📋 文档信息

- **创建日期**: 2026-03-16
- **版本**: v1.0
- **目标**: 基于 Python + miniQMT (xtquant) 框架，构建跨券商多账户并发交易系统，实现中信建投、华泰证券、招商证券 3 家券商的统一资金监测、用户指定资金比例各账户独立买入、极速并发下单与订单全生命周期闭环管理
- **核心策略**: 无幻觉资金监测、用户输入买入比例各券商独立计算买入量、ThreadPoolExecutor 并发下单、主动轮询+回调双重确认、独立风控熔断

---

## 核心架构原则

本系统的设计、实现与运行必须绝对遵循以下四条底层法则。任何模块的代码逻辑均不得违反：

| # | 原则 | 约束 |
|---|------|------|
| 1 | **禁止幻觉，可证伪** | 系统仅服从严密的代码规律与接口逻辑。所有资金状态、订单状态的流转必须有确切的 API 返回值作为支撑，推论必须完全可证伪，绝不可基于超时或无响应进行主观猜测 |
| 2 | **独立决策与边界认知** | 承认网络与接口的物理认知边界，自主承担订单生命周期的管理。拒绝将交易状态的确认外包给概率或异步的虚无，必须建立主动轮询与底层事件驱动相结合的双重确认机制 |
| 3 | **结果闭环与校正** | 系统设计必须权责对等，不为废单或漏单找外部网络借口。必须将任何一笔 API 调用失败、部分成交或滑点异常，视为校正系统运行状态的反馈，立刻触发相应的补偿或撤单逻辑 |
| 4 | **生存与风控策略** | 在市场中尊重绝对的力量对比，在隐忍（严格的风控与并发限制）中寻找逻辑执行的绝对正确性 |

---

## 1. 需求描述

### 1.1 业务需求

构建一套 Python 多账户并发交易系统，通过 miniQMT（xtquant SDK）跨进程调用已登录的 QMT/PTrade 客户端，统一管理 3 家券商账户的交易全流程。

#### 模块一：账户管理与多柜台接入

1. **券商终端接管** — 通过 miniQMT 的 `XtQuantTrader` 跨进程连接到 3 个独立运行的 QMT 客户端实例（中信建投、华泰证券、招商证券），每个客户端已在 Windows 机器上登录就绪
2. **动态启停** — 支持在运行时动态启用/禁用特定券商通道，不影响其他通道正常交易
3. **独立风控** — 每个账户配置独立的风控熔断参数（单笔上限、日累计上限、连续废单阈值、滑点阈值），触发后仅熔断该账户

#### 模块二：无幻觉资金监测

1. **真实资金获取** — 通过 `xt_trader.query_stock_asset()` API 获取每个账户的底层真实可用资金（cash），拒绝使用任何缓存或推算值
2. **快照校验** — 每次拆单前必须刷新资金快照，且与上一次快照做波动校验（如 5 秒内资金突变超过 10% 则告警暂停）
3. **零信任** — 如果任一账户的资金查询 API 调用失败或返回异常值（负数、None、超时），该账户立即从本轮拆单中剔除，绝不猜测

#### 模块三：按比例独立买入与极速执行

1. **接收输入** — 用户输入：股票代码（如 `600519.SH`）、委托价格（或价格区间上下限）、买卖方向、**买入资金比例**（如 10% 表示每个账户使用自身可用资金的 10%）
2. **独立计算** — 每个券商账户根据用户指定的买入比例，独立计算 `投入金额 = 本账户可用资金 × 买入比例`，再计算 `可买股数 = floor(投入金额 / 价格 / 100) × 100`
3. **不足1手处理** — 若某账户计算出的可买股数不足 1 手（100 股），则该账户本轮不参与下单，不影响其他账户
4. **并发下单** — 通过 `ThreadPoolExecutor` 向各 QMT 终端同时提交买入/卖出指令，毫秒级并发
5. **确切状态** — 下单后必须返回每一路委托的最终确切交易状态（已报 `SUBMITTED`、部成 `PARTIAL_FILLED`、全成 `FILLED`、废单 `REJECTED`、已撤 `CANCELLED`）

#### 模块四：盘后数据清算

1. **自动触发** — 每交易日 15:30 自动执行盘后清算
2. **数据拉取** — 通过 `query_stock_asset()` + `query_stock_positions()` + `query_stock_orders()` 拉取当日全量数据
3. **综合汇总** — 输出 3 家券商的合计盈亏、合计资金余额、合计持仓市值
4. **独立明细** — 每家券商独立输出：当日盈亏、可用资金、逐只股票持仓（代码、名称、数量、成本价、现价、盈亏额、盈亏比例）

### 1.2 技术要求

| 要求项 | 说明 |
|--------|------|
| 开发语言 | Python 3.10+（type hints、match-case 完整支持） |
| 交易通道 | miniQMT (xtquant SDK)，跨进程调用已登录的 QMT 客户端 |
| 部署环境 | Windows 10/11（QMT 客户端仅支持 Windows） |
| 并发模型 | `ThreadPoolExecutor`（xtquant 是同步阻塞 API，不适用 asyncio） |
| 持久化存储 | SQLite 3（轻量单文件，无需额外部署数据库服务） |
| 内存缓存 | Python `dict` 内存缓存（单进程场景无需 Redis） |
| 代码架构 | models（数据实体）→ services（业务逻辑）→ repositories（数据库操作），三层结构 |
| 日志系统 | loguru，分级输出、文件轮转、审计日志独立 |
| 配置管理 | python-dotenv (.env) + YAML (accounts.yaml) |
| 进程管理 | Windows 计划任务 / NSSM 服务 / 手动启动 |

### 1.3 QMT 终端部署拓扑

```
Windows 开发/交易机
├── QMT 客户端 #1 — 中信建投（已登录账号 A，开启 miniQMT 模式）
│     └── 监听端口: 随机分配（通过 session_id 标识）
├── QMT 客户端 #2 — 华泰证券（已登录账号 B，开启 miniQMT 模式）
│     └── 监听端口: 随机分配
├── QMT 客户端 #3 — 招商证券（已登录账号 C，开启 miniQMT 模式）
│     └── 监听端口: 随机分配
└── Python 控制脚本（本系统）
      └── 通过 xtquant SDK 跨进程连接上述 3 个 QMT 实例
```

> **关键前提**: 每个 QMT 客户端必须事先手动启动并登录，开启 miniQMT 极速交易模式。Python 脚本通过 `XtQuantTrader(path, session_id)` 连接到指定的 QMT 安装路径。

---

## 2. 技术选型

### 2.1 核心依赖

| 组件 | 选型 | 版本 | 说明 |
|------|------|------|------|
| 交易 SDK | **[xtquant](http://docs.thinktrader.net/pages/198696/)** | ≥ 随 QMT 发行版 | 迅投官方 Python SDK，miniQMT 跨进程极速交易 |
| 并发框架 | **concurrent.futures.ThreadPoolExecutor** | 标准库 | xtquant 同步阻塞 API，线程池并发最优解 |
| 数据实体 | **[pydantic](https://github.com/pydantic/pydantic)** | ≥2.0 | 类型安全、运行时校验、JSON 序列化 |
| 持久化存储 | **SQLite 3** | 标准库 | 单文件数据库，零部署，事务安全 |
| 配置管理 | **[python-dotenv](https://github.com/theskumar/python-dotenv)** | ≥1.0 | .env 环境变量加载 |
| YAML 解析 | **[PyYAML](https://github.com/yaml/pyyaml)** | ≥6.0 | 券商账户配置文件解析 |
| 日志系统 | **[loguru](https://github.com/Delgan/loguru)** | ≥0.7 | 零配置日志，支持轮转、分级、结构化 |
| 定时调度 | **[APScheduler](https://github.com/agronholm/apscheduler)** | ≥3.10 | 盘后清算定时触发 |
| 数据分析 | **[pandas](https://github.com/pandas-dev/pandas)** | ≥2.0 | 持仓/盈亏报表生成 |
| Python | **3.10+** | — | match-case、type hints 完整支持 |

### 2.2 选型理由

#### 为什么用 miniQMT (xtquant) 而不是其他交易通道？

| 对比维度 | miniQMT (xtquant) | PTrade (恒生) | 直连柜台 (CTP/XTP) |
|---------|-------------------|---------------|-------------------|
| 合规性 | ✅ 券商官方支持，合规通道 | ✅ 券商官方支持 | ⚠️ 需券商单独开通，门槛高 |
| 接入方式 | 跨进程调用已登录 QMT 客户端 | 云端策略脚本运行 | 直连交易所柜台 |
| 部署复杂度 | 低 — 本地安装 QMT + Python | 中 — 需在 PTrade 平台内编写策略 | 高 — 需柜台授权 + 证书 |
| A 股覆盖 | ✅ 沪深全市场 | ✅ 沪深全市场 | ✅ 沪深全市场 |
| Python 支持 | ✅ xtquant SDK 原生支持 | ⚠️ 受限于 PTrade 内置 Python 环境 | ✅ 但需自行封装 |
| 多账户支持 | ✅ 一台机器多实例，session_id 隔离 | ❌ 每个账户独立 PTrade 实例 | ✅ 原生多账户 |
| 交易延迟 | < 50ms（本地进程间通信） | 100~500ms（云端网络） | < 10ms（直连柜台） |
| 适用券商 | 中信建投 ✅ 华泰 ✅ 招商 ✅ | 华泰 ✅ 招商 ✅ 中信建投 ❌ | 需逐券商申请 |
| **本项目结论** | **✅ 首选** | ❌ 中信建投不支持 | ❌ 门槛过高 |

**决定因素**: 3 家目标券商（中信建投、华泰、招商）均支持 QMT，且 miniQMT 的 xtquant SDK 提供统一的 Python API，是唯一能同时覆盖 3 家券商的合规通道。

#### 为什么用 ThreadPoolExecutor 而不是 asyncio？

```
xtquant API 特性分析：
├── xt_trader.query_stock_asset()      → 同步阻塞调用，无 async 变体
├── xt_trader.order_stock()            → 同步阻塞调用
├── xt_trader.query_stock_orders()     → 同步阻塞调用
└── xt_trader.query_stock_positions()  → 同步阻塞调用

结论：xtquant 全系 API 均为同步阻塞，asyncio 无法提升并发能力。
      ThreadPoolExecutor 是对同步阻塞 API 并发调用的最优解。
```

| 对比维度 | ThreadPoolExecutor | asyncio | multiprocessing |
|---------|-------------------|---------|-----------------|
| xtquant 兼容 | ✅ 完美兼容同步 API | ❌ 需 `run_in_executor` 包装，多此一举 | ✅ 但资源开销大 |
| 并发开销 | 极低（线程切换微秒级） | 不适用（IO 多路复用对同步 API 无意义） | 高（进程创建 + IPC 开销） |
| 共享状态 | ✅ 线程间共享内存 | — | ❌ 需序列化/IPC |
| 3 路并发 | 3 个线程，资源可忽略 | — | 3 个进程，资源浪费 |
| **本项目结论** | **✅ 首选** | ❌ 不适用 | ❌ 过度设计 |

#### 为什么用 SQLite 而不是 MySQL/PostgreSQL？

| 对比维度 | SQLite | MySQL 8 | PostgreSQL |
|---------|--------|---------|------------|
| 部署复杂度 | ✅ 零部署，Python 标准库内置 | ❌ 需安装服务 + 配置 | ❌ 需安装服务 + 配置 |
| 适用场景 | 单进程，中低频写入 | 高并发，多进程 | 高并发，复杂查询 |
| 写入频率 | ✅ 交易系统日写入量 < 1000 条 | 过度设计 | 过度设计 |
| 数据安全 | ✅ WAL 模式，ACID 事务 | ✅ | ✅ |
| 备份便利 | ✅ 复制单文件即可 | ❌ 需 mysqldump | ❌ 需 pg_dump |
| **本项目结论** | **✅ 首选** | ❌ 过度设计 | ❌ 过度设计 |

**决定因素**: 本系统为单进程单机运行（Windows + QMT 客户端），日交易量有限，SQLite 完全满足需求，且零部署开销。

#### 为什么用内存 dict 而不是 Redis？

| 对比维度 | Python dict 内存缓存 | Redis |
|---------|---------------------|-------|
| 部署 | ✅ 零部署 | ❌ 需安装 Redis 服务（Windows 非官方支持） |
| 延迟 | ✅ 纳秒级 | ~0.1ms（本地 TCP 往返） |
| 适用场景 | 单进程内缓存 | 多进程共享/分布式 |
| 本系统特征 | 单进程，3 个账户 | — |
| **结论** | **✅ 首选** | ❌ 过度设计 |

---

## 3. 系统架构

### 3.1 整体架构图

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        用户/外部控制脚本                                  │
│                 (命令行输入 / API 调用 / 定时调度)                        │
│         输入：股票代码 600519.SH，委托价格 1800.00，方向 BUY              │
└──────────────────────────────┬──────────────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                      TradeCoordinator 交易协调器                         │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐               │
│  │ FundMon  │  │ SplitEng │  │ ExecEng  │  │ OrdTrack │               │
│  │ 资金监测  │→│ 拆单引擎  │→│ 下单引擎  │→│ 状态追踪  │               │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘               │
│       ↕              ↕             ↕             ↕                      │
│  ┌─────────────────────────────────────────────────────┐               │
│  │           RiskController 风控熔断层                   │               │
│  │  pre_check() ──── 下单前校验 ──── post_check()       │               │
│  └─────────────────────────────────────────────────────┘               │
└──────────┬──────────────────┬──────────────────┬───────────────────────┘
           │                  │                  │
           ▼                  ▼                  ▼
┌────────────────┐  ┌────────────────┐  ┌────────────────┐
│  BrokerClient  │  │  BrokerClient  │  │  BrokerClient  │
│  中信建投 #1    │  │  华泰证券 #2    │  │  招商证券 #3    │
│                │  │                │  │                │
│ XtQuantTrader  │  │ XtQuantTrader  │  │ XtQuantTrader  │
│ session: cjt01 │  │ session: ht01  │  │ session: zs01  │
│ path: D:\QMT\  │  │ path: E:\QMT\  │  │ path: F:\QMT\  │
│ account: A     │  │ account: B     │  │ account: C     │
└───────┬────────┘  └───────┬────────┘  └───────┬────────┘
        │ 跨进程调用         │ 跨进程调用         │ 跨进程调用
        │ (共享内存/管道)     │                   │
        ▼                   ▼                   ▼
┌────────────────┐  ┌────────────────┐  ┌────────────────┐
│  QMT Client    │  │  QMT Client    │  │  QMT Client    │
│  中信建投       │  │  华泰证券       │  │  招商证券       │
│  (已登录运行中) │  │  (已登录运行中) │  │  (已登录运行中) │
└───────┬────────┘  └───────┬────────┘  └───────┬────────┘
        │                   │                   │
        └───────────┬───────┴───────┬───────────┘
                    │               │
                    ▼               ▼
          ┌──────────────┐  ┌──────────────┐
          │  上交所柜台   │  │  深交所柜台   │
          │  SSE         │  │  SZSE        │
          └──────────────┘  └──────────────┘
```

### 3.2 核心数据流图

```
用户输入（股票代码 + 价格 + 方向）
  │
  ▼
┌───────────────────────────────────────────┐
│  1. FundMonitor.query_all_funds()          │
│     ┌──────────────────────────┐          │
│     │ ThreadPoolExecutor(3)    │          │
│     │ ├─ T1: query(中信建投)    │          │
│     │ ├─ T2: query(华泰证券)    │          │
│     │ └─ T3: query(招商证券)    │          │
│     └──────────────────────────┘          │
│     返回: {                                │
│       "cjt": AccountFund(cash=500万),      │
│       "ht":  AccountFund(cash=300万),      │
│       "zs":  AccountFund(cash=200万)       │
│     }                                      │
│     → 快照校验（与上次对比，异常波动告警）    │
│     → 写入 fund_snapshot 表                 │
└──────────────────┬────────────────────────┘
                   │ 可用资金 dict
                   ▼
┌───────────────────────────────────────────┐
│  2. SplitEngine.calculate_split()          │
│     用户指定买入比例: 10% (buy_percentage)  │
│     价格: 5.00 元/股（如 工商银行）         │
│     ┌──────────────────────────────────┐  │
│     │ 各账户独立计算:                    │  │
│     │                                   │  │
│     │ 中信建投: cash=500万               │  │
│     │   投入金额 = 500万×10% = 50万      │  │
│     │   可买股数 = floor(50万/5/100)×100 │  │
│     │           = 100,000 股 (1000手)    │  │
│     │                                   │  │
│     │ 华泰证券: cash=300万               │  │
│     │   投入金额 = 300万×10% = 30万      │  │
│     │   可买股数 = floor(30万/5/100)×100 │  │
│     │           = 60,000 股 (600手)      │  │
│     │                                   │  │
│     │ 招商证券: cash=200万               │  │
│     │   投入金额 = 200万×10% = 20万      │  │
│     │   可买股数 = floor(20万/5/100)×100 │  │
│     │           = 40,000 股 (400手)      │  │
│     │                                   │  │
│     │ 各账户独立，无跨账户汇总或再分配    │  │
│     └──────────────────────────────────┘  │
└──────────────────┬────────────────────────┘
                   │ list[SplitAllocation]
                   ▼
┌───────────────────────────────────────────┐
│  3. RiskController.pre_check()             │
│     逐账户校验:                             │
│     ├─ 单笔金额 ≤ 账户上限？              │
│     ├─ 日累计交易额 ≤ 日上限？             │
│     ├─ 连续废单次数 < 阈值？               │
│     └─ 账户未被熔断？                      │
│     → 校验通过：进入下单                    │
│     → 校验失败：剔除该账户，其余账户不受影响 │
└──────────────────┬────────────────────────┘
                   │
                   ▼
┌───────────────────────────────────────────┐
│  4. ExecutionEngine.execute_concurrent()   │
│     ┌──────────────────────────┐          │
│     │ ThreadPoolExecutor(3)    │          │
│     │ ├─ T1: order(中信,100000股)│ ←─ 毫秒级并发 │
│     │ ├─ T2: order(华泰,60000股) │          │
│     │ └─ T3: order(招商,40000股) │          │
│     └──────────────────────────┘          │
│     每路返回 order_id                      │
└──────────────────┬────────────────────────┘
                   │ list[order_id]
                   ▼
┌───────────────────────────────────────────┐
│  5. OrderTracker.track_orders()            │
│     双重确认机制:                           │
│     ├─ 事件驱动: XtQuantTraderCallback     │
│     │   on_order_stock_async_response()    │
│     │   on_order_deal()                    │
│     └─ 主动轮询: query_stock_orders()      │
│        每 500ms 查询一次，最多 60 秒        │
│                                            │
│     状态机: SUBMITTED → PARTIAL → FILLED   │
│                      → REJECTED            │
│                      → CANCELLED           │
│                                            │
│     部分成交 + 价格脱离区间 → 自动撤单      │
│     废单 → 记录原因，触发校正               │
└──────────────────┬────────────────────────┘
                   │ list[OrderResult] (终态)
                   ▼
┌───────────────────────────────────────────┐
│  6. 结果汇总 + 持久化                      │
│     ├─ 写入 order_log 表                   │
│     ├─ 更新 position 表                    │
│     ├─ RiskController.post_check()         │
│     └─ 返回用户: 每路最终状态               │
└───────────────────────────────────────────┘
```

### 3.3 三层架构详解

参照 TGMONITOR 项目的三层架构模式：

| 层级 | 职责 | 本系统对应 | 说明 |
|------|------|-----------|------|
| **数据实体层 (Models)** | 定义数据结构，类型校验 | `src/models/*.py` | pydantic BaseModel，字段映射，序列化/反序列化 |
| **业务逻辑层 (Services)** | 业务逻辑处理，缓存管理 | `src/services/*.py` | 拆单算法、清算汇总、风控判定 |
| **数据库操作层 (Repositories)** | 纯 SQL CRUD | `src/repositories/*.py` | SQLite 操作，事务管理，参数化查询 |

**核心引擎层 (Core)** 独立于三层架构之上，直接驱动交易流程：

| 核心模块 | 职责 |
|---------|------|
| `core/broker_manager.py` | 管理 3 个 XtQuantTrader 实例的生命周期 |
| `core/fund_monitor.py` | 无幻觉资金监测，并发查询 + 快照校验 |
| `core/split_engine.py` | 按用户指定比例各账户独立计算买入量 |
| `core/execution_engine.py` | ThreadPoolExecutor 并发极速下单 |
| `core/order_tracker.py` | 订单状态双重确认闭环 |
| `core/risk_controller.py` | 独立账户风控熔断 |

#### 数据流向

```
用户输入 → TradeCoordinator 编排全流程
               ↓
         Core 层执行交易逻辑
               ↓
         Service 层处理业务（拆单/清算/风控）
               ↓
         Repository 层持久化到 SQLite
```

### 3.4 内存缓存设计

系统使用 Python 进程内 `dict` 作为缓存层（单进程场景无需 Redis）：

```python
# 缓存结构设计

CACHE = {
    # 资金快照缓存（最新一次查询结果）
    "fund_snapshot": {
        "cjt": AccountFund(...),       # 中信建投最新资金快照
        "ht":  AccountFund(...),       # 华泰最新资金快照
        "zs":  AccountFund(...),       # 招商最新资金快照
        "_timestamp": 1710000000.0,    # 快照时间戳
    },

    # 账户连接状态
    "broker_status": {
        "cjt": "connected",           # connected / disconnected / error
        "ht":  "connected",
        "zs":  "disconnected",
    },

    # 今日累计交易记录（用于风控统计）
    "daily_orders": {
        "cjt": [OrderResult(...), ...],
        "ht":  [...],
        "zs":  [...],
    },

    # 风控熔断状态
    "circuit_breaker": {
        "cjt": {"fused": False, "fuse_time": None, "reason": None},
        "ht":  {"fused": False, "fuse_time": None, "reason": None},
        "zs":  {"fused": False, "fuse_time": None, "reason": None},
    },

    # 进行中的订单（等待终态确认）
    "pending_orders": {
        "order_id_1": {"broker_id": "cjt", "status": "SUBMITTED", "last_check": ...},
        ...
    },
}
```

**缓存策略**:
- 资金快照：每次交易前强制刷新，不信任缓存
- 连接状态：由健康检查循环每 10 秒更新
- 日内订单：当日有效，次日 00:00 自动清空
- 风控状态：熔断后 30 分钟自动解除（可配置）

---

## 4. 目录结构

```
QMTMultiBroker/
├── doc/
│   └── QMT_MULTI_BROKER_TECHNICAL_PLAN.md  # 本文档
├── src/
│   ├── main.py                              # 入口：初始化并启动系统
│   ├── trade_coordinator.py                 # 交易协调器：编排完整交易流程
│   │
│   ├── config/                              # 配置模块
│   │   ├── __init__.py
│   │   ├── settings.py                      # 全局配置（从 .env 加载）
│   │   ├── database.py                      # SQLite 连接管理（连接池 + WAL 模式）
│   │   └── accounts.py                      # 多券商账户配置加载（从 accounts.yaml）
│   │
│   ├── models/                              # 数据实体层
│   │   ├── __init__.py
│   │   ├── broker_account.py                # BrokerAccount 券商账户实体
│   │   ├── account_fund.py                  # AccountFund 资金快照实体
│   │   ├── order.py                         # OrderRequest 下单请求 + OrderResult 委托结果
│   │   ├── split_allocation.py              # SplitAllocation 拆单分配结果实体
│   │   ├── position.py                      # Position 持仓实体
│   │   ├── settlement.py                    # DailySettlement 盘后清算实体
│   │   ├── risk_config.py                   # RiskConfig 风控配置实体
│   │   └── enums.py                         # 枚举定义（OrderStatus、OrderDirection、BrokerStatus 等）
│   │
│   ├── core/                                # 核心交易引擎
│   │   ├── __init__.py
│   │   ├── broker_manager.py                # 券商账户管理器（3 个 XtQuantTrader 实例生命周期管理）
│   │   ├── fund_monitor.py                  # 无幻觉资金监测（并发查询 + 快照校验 + 异常剔除）
│   │   ├── split_engine.py                  # 按比例独立买入引擎（各账户独立计算 + 不足 1 手过滤 + 边界校验）
│   │   ├── execution_engine.py              # 并发极速下单引擎（ThreadPoolExecutor + xtquant 调用）
│   │   ├── order_tracker.py                 # 订单状态闭环监控器（主动轮询 + 回调双重确认）
│   │   ├── risk_controller.py               # 风控熔断模块（独立账户熔断 + 滑点检测 + 自动恢复）
│   │   └── callback_handler.py              # xtquant 回调处理器（XtQuantTraderCallback 实现）
│   │
│   ├── services/                            # 业务逻辑层
│   │   ├── __init__.py
│   │   ├── trade_service.py                 # 交易业务逻辑（调用 Core 层 + 持久化）
│   │   ├── settlement_service.py            # 盘后清算业务逻辑（数据拉取 + 汇总 + 报表）
│   │   ├── fund_service.py                  # 资金管理业务逻辑（快照存储 + 历史查询）
│   │   └── risk_service.py                  # 风控业务逻辑（风控事件记录 + 统计分析）
│   │
│   ├── repositories/                        # 数据库操作层
│   │   ├── __init__.py
│   │   ├── order_repository.py              # order_log 表 CRUD
│   │   ├── fund_repository.py               # fund_snapshot 表 CRUD
│   │   ├── position_repository.py           # position 表 CRUD
│   │   ├── settlement_repository.py         # daily_settlement 表 CRUD
│   │   └── risk_repository.py               # risk_event 表 CRUD
│   │
│   └── utils/                               # 工具模块
│       ├── __init__.py
│       ├── logger.py                        # 日志配置（loguru：分级、轮转、审计日志独立）
│       ├── stock_utils.py                   # A 股工具函数（代码校验、交易时段判断、涨跌停价计算）
│       └── time_utils.py                    # 时间工具（交易日历、是否交易时间、盘后时间判断）
│
├── data/                                    # 数据目录
│   └── trade.db                             # SQLite 数据库文件（.gitignore）
├── logs/                                    # 日志文件目录
│   ├── app.log                              # 全量日志
│   ├── error.log                            # 错误日志
│   ├── trade.log                            # 交易操作审计日志
│   └── settlement.log                       # 清算日志
├── config/                                  # 外部配置目录
│   └── accounts.yaml                        # 券商账户配置（.gitignore）
├── .env                                     # 环境变量（.gitignore）
├── .env.example                             # 环境变量模板
├── requirements.txt                         # Python 依赖
├── init_db.py                               # 数据库初始化脚本（建表 + 索引）
└── .gitignore
```

---

## 5. xtquant API 关键接口索引

> 本节列出系统所依赖的 xtquant SDK 核心 API，作为后续代码骨架的接口参照。

### 5.1 连接与会话管理

```python
from xtquant import xtdata
from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
from xtquant.xttype import StockAccount

# 创建交易实例（连接到指定路径的 QMT 客户端）
trader = XtQuantTrader(
    path=r"D:\国金QMT交易端\userdata_mini",   # QMT 安装路径下的 userdata_mini 目录
    session_id=101                              # 会话 ID（同一机器多实例须不同）
)

# 注册回调
trader.register_callback(MyCallback())

# 启动交易线程
trader.start()

# 建立连接（阻塞直到连接成功或超时）
connect_result = trader.connect()  # 返回 0 表示成功

# 用券商账号做订阅登记
account = StockAccount(account_id="8888888888", account_type="STOCK")
subscribe_result = trader.subscribe(account)  # 返回 0 表示成功
```

### 5.2 资金查询

```python
# 查询账户资产（同步阻塞）
asset = trader.query_stock_asset(account)
# 返回 XtAsset 对象:
#   asset.account_id      — 账户 ID
#   asset.cash            — 可用资金（float）★ 拆单计算的唯一基数
#   asset.frozen_cash     — 冻结资金
#   asset.market_value    — 持仓市值
#   asset.total_asset     — 总资产
```

### 5.3 下单

```python
# 股票下单（同步，返回委托序号）
order_id = trader.order_stock(
    account=account,                # StockAccount 对象
    stock_code="600519.SH",         # 股票代码（沪市 .SH / 深市 .SZ）
    order_type=xtconstant.STOCK_BUY,  # 买入
    order_volume=100,               # 委托数量（股，必须为 100 整数倍）
    price_type=xtconstant.FIX_PRICE,  # 限价单
    price=1800.00,                  # 委托价格
    strategy_name="multi_broker",   # 策略名称（标识来源）
    order_remark="split_cjt_01"     # 备注（用于追踪拆单来源）
)
# order_id: int，正数为委托成功的序号，负数为失败错误码
#   -1: 网络问题
#   -2: 未登录
#   -3: 其他错误
```

### 5.4 委托查询

```python
# 查询当日委托（同步阻塞）
orders = trader.query_stock_orders(account, cancelable_only=False)
# 返回 list[XtOrder]:
#   order.order_id        — 委托序号
#   order.stock_code      — 股票代码
#   order.order_volume    — 委托数量
#   order.traded_volume   — 已成交数量
#   order.traded_price    — 成交均价
#   order.order_status    — 委托状态码
#     xtconstant.ORDER_UNREPORTED    = 0  未报
#     xtconstant.ORDER_WAIT_REPORTING = 1  待报
#     xtconstant.ORDER_REPORTED      = 2  已报
#     xtconstant.ORDER_REPORTED_CANCEL = 3 已报待撤
#     xtconstant.ORDER_PARTSUCC_CANCEL = 4 部成待撤
#     xtconstant.ORDER_PART_CANCEL    = 5  部撤
#     xtconstant.ORDER_CANCELED       = 6  已撤
#     xtconstant.ORDER_PART_SUCC      = 7  部成
#     xtconstant.ORDER_SUCCEEDED      = 8  已成
#     xtconstant.ORDER_JUNK           = 9  废单
#   order.order_sysid     — 柜台委托编号
#   order.order_remark    — 备注
```

### 5.5 持仓查询

```python
# 查询持仓（同步阻塞）
positions = trader.query_stock_positions(account)
# 返回 list[XtPosition]:
#   pos.stock_code        — 股票代码
#   pos.volume            — 持仓数量
#   pos.can_use_volume    — 可卖数量
#   pos.open_price        — 成本价
#   pos.market_value      — 市值
```

### 5.6 撤单

```python
# 撤单（同步，返回撤单委托序号）
cancel_id = trader.cancel_order_stock(account, order_id)
# cancel_id: 正数为撤单请求成功，负数为失败
```

### 5.7 回调接口

```python
class XtQuantTraderCallback:
    def on_disconnected(self):
        """连接断开回调"""

    def on_stock_order(self, order: XtOrder):
        """委托状态变化回调（推送）"""

    def on_stock_deal(self, deal: XtDeal):
        """成交回调（推送）"""

    def on_order_error(self, order_error: XtOrderError):
        """报单失败错误回调"""

    def on_cancel_error(self, cancel_error: XtCancelError):
        """撤单失败错误回调"""

    def on_order_stock_async_response(self, response: XtOrderResponse):
        """异步下单响应回调"""

    def on_account_status(self, status: XtAccountStatus):
        """账户状态变化回调"""
```

---

<!-- 第 1 部分结束 -->

## 6. 数据实体定义

### 6.1 枚举定义 — enums.py

```python
from enum import Enum, IntEnum


class OrderDirection(str, Enum):
    """交易方向"""
    BUY = "BUY"                    # 买入
    SELL = "SELL"                   # 卖出


class OrderStatus(IntEnum):
    """
    委托状态枚举
    映射自 xtconstant 的 ORDER_* 常量，确保与底层 API 一一对应
    """
    UNREPORTED = 0                 # 未报
    WAIT_REPORTING = 1             # 待报
    REPORTED = 2                   # 已报（已被交易所接受）
    REPORTED_CANCEL = 3            # 已报待撤
    PARTSUCC_CANCEL = 4            # 部成待撤
    PART_CANCEL = 5                # 部撤（部分成交后撤销剩余）
    CANCELLED = 6                  # 已撤
    PART_SUCC = 7                  # 部成（部分成交，仍在挂单）
    SUCCEEDED = 8                  # 已成（全部成交）
    JUNK = 9                       # 废单（被交易所/柜台拒绝）

    @property
    def is_terminal(self) -> bool:
        """是否为终态（不会再变化的状态）"""
        return self in (
            OrderStatus.PART_CANCEL,
            OrderStatus.CANCELLED,
            OrderStatus.SUCCEEDED,
            OrderStatus.JUNK,
        )

    @property
    def is_active(self) -> bool:
        """是否为活跃状态（仍在等待成交或撤单）"""
        return not self.is_terminal


class BrokerStatus(str, Enum):
    """券商通道连接状态"""
    CONNECTED = "connected"        # 已连接
    DISCONNECTED = "disconnected"  # 未连接
    CONNECTING = "connecting"      # 连接中
    ERROR = "error"                # 连接异常
    FUSED = "fused"                # 已熔断（风控触发）


class PriceType(str, Enum):
    """委托价格类型"""
    LIMIT = "LIMIT"                # 限价单（FIX_PRICE）
    MARKET_SH_5 = "MARKET_SH_5"   # 沪市最优五档即时成交剩余撤销
    MARKET_SZ_5 = "MARKET_SZ_5"   # 深市最优五档即时成交剩余撤销
    MARKET_PEER = "MARKET_PEER"    # 对手方最优价格


class RiskEventType(str, Enum):
    """风控事件类型"""
    AMOUNT_EXCEED = "amount_exceed"           # 单笔金额超限
    DAILY_EXCEED = "daily_exceed"             # 日累计交易额超限
    CONSECUTIVE_REJECT = "consecutive_reject" # 连续废单
    SLIPPAGE_EXCEED = "slippage_exceed"       # 滑点超限
    FUND_ANOMALY = "fund_anomaly"             # 资金异常波动
    CONNECTION_LOST = "connection_lost"       # 连接断开
    CIRCUIT_BREAK = "circuit_break"           # 熔断触发
    CIRCUIT_RECOVER = "circuit_recover"       # 熔断恢复
```

### 6.2 BrokerAccount — 券商账户实体

**对应数据库表**: `broker_account`

```python
from pydantic import BaseModel
from datetime import datetime


class BrokerAccount(BaseModel):
    """
    券商账户实体
    对应数据库表: broker_account
    每个 QMT 终端实例对应一条记录
    """
    # 数据库主键
    id: int | None = None

    # 账户标识
    broker_id: str                    # 券商简码（唯一标识）: "cjt" / "ht" / "zs"
    broker_name: str                  # 券商全称: "中信建投" / "华泰证券" / "招商证券"
    account_id: str                   # 券商资金账号（登录 QMT 的账号）
    account_type: str = "STOCK"       # 账户类型: STOCK（普通股票）/ CREDIT（两融）

    # QMT 连接参数
    qmt_path: str                     # QMT 安装路径（userdata_mini 目录）
    session_id: int                   # miniQMT 会话 ID（同一机器多实例须唯一）

    # 连接状态
    status: str = "disconnected"      # 连接状态: connected / disconnected / connecting / error / fused
    last_connected_at: datetime | None = None   # 最后一次成功连接时间
    last_error: str | None = None     # 最近一次错误信息
    reconnect_count: int = 0          # 累计重连次数（当日）

    # 风控参数（每个账户独立配置）
    max_single_amount: float = 500000.0     # 单笔最大委托金额（元）
    max_daily_amount: float = 5000000.0     # 日内最大累计交易额（元）
    max_consecutive_rejects: int = 3        # 连续废单触发熔断的次数
    max_slippage_rate: float = 0.02         # 最大允许滑点率（2%）
    circuit_break_duration: int = 1800      # 熔断持续时间（秒，默认 30 分钟）

    # 管理字段
    is_active: bool = True            # 是否启用（False 则不参与交易）
    note: str | None = None           # 备注

    created_at: datetime | None = None
    updated_at: datetime | None = None
```

### 6.3 AccountFund — 账户资金快照实体

**对应数据库表**: `fund_snapshot`

```python
class AccountFund(BaseModel):
    """
    账户资金快照实体
    对应数据库表: fund_snapshot
    每次资金查询产生一条快照记录，作为拆单计算的唯一绝对基数
    """
    id: int | None = None

    # 关联账户
    broker_id: str                    # 券商简码: "cjt" / "ht" / "zs"

    # 核心资金数据（来自 xt_trader.query_stock_asset() 的原始返回值）
    cash: float                       # ★ 可用资金（元）— 拆单计算的唯一基数
    frozen_cash: float                # 冻结资金（已委托未成交部分冻结）
    market_value: float               # 持仓市值（所有持仓的当前市值合计）
    total_asset: float                # 总资产 = cash + frozen_cash + market_value

    # 快照元数据
    snapshot_time: datetime           # 快照获取时间（精确到毫秒）
    query_latency_ms: float           # API 调用耗时（毫秒），用于监控通道质量
    is_valid: bool = True             # 是否有效（False 表示查询失败或返回异常值）
    invalid_reason: str | None = None # 无效原因（如 "API returned None" / "cash < 0"）

    # 波动校验（与上一次快照对比）
    prev_cash: float | None = None    # 上一次快照的可用资金
    cash_change_rate: float | None = None  # 资金变化率 = (cash - prev_cash) / prev_cash

    created_at: datetime | None = None
```

### 6.4 OrderRequest — 下单请求实体

```python
class OrderRequest(BaseModel):
    """
    下单请求实体（用户输入 → 系统处理后的标准化请求）
    不对应数据库表，仅作为内存传递对象
    """
    # 股票信息
    stock_code: str                   # 股票代码（如 "600519.SH"、"000858.SZ"）
    stock_name: str | None = None     # 股票名称（可选，用于日志显示）

    # 委托参数
    direction: OrderDirection         # 买卖方向: BUY / SELL
    price: float                      # 委托价格（限价单价格）
    price_upper: float | None = None  # 价格上限（可选，用于区间判断）
    price_lower: float | None = None  # 价格下限（可选，用于区间判断）
    price_type: PriceType = PriceType.LIMIT  # 价格类型，默认限价

    # 买入比例控制
    buy_percentage: float = 1.0        # 买入资金比例（0.0~1.0），如 0.10 表示每个账户使用自身可用资金的 10%

    # 元数据
    strategy_name: str = "multi_broker"  # 策略名称（写入 QMT order_remark）
    request_id: str | None = None     # 请求唯一 ID（UUID，用于全链路追踪）
    created_at: datetime | None = None
```

### 6.5 OrderResult — 委托结果实体

**对应数据库表**: `order_log`

```python
class OrderResult(BaseModel):
    """
    委托结果实体
    对应数据库表: order_log
    记录每一笔委托从下单到终态的完整生命周期
    """
    id: int | None = None

    # 关联信息
    broker_id: str                    # 券商简码
    request_id: str | None = None     # 关联的请求 ID（追踪 OrderRequest）

    # 委托标识
    order_id: int                     # xtquant 返回的委托序号（本地序号）
    order_sysid: str | None = None    # 柜台/交易所委托编号（全局唯一）

    # 股票信息
    stock_code: str                   # 股票代码
    direction: str                    # 交易方向: BUY / SELL

    # 委托参数
    order_price: float                # 委托价格
    order_volume: int                 # 委托数量（股）

    # 成交结果
    traded_volume: int = 0            # 已成交数量（股）
    traded_price: float = 0.0         # 成交均价
    traded_amount: float = 0.0        # 成交金额 = traded_volume × traded_price

    # 状态
    status: int                       # 委托状态码（OrderStatus 枚举值）
    status_name: str = ""             # 状态中文名（已报/部成/全成/废单/已撤）
    reject_reason: str | None = None  # 废单/拒绝原因

    # 滑点记录
    slippage: float | None = None     # 滑点 = (traded_price - order_price) / order_price
    slippage_amount: float | None = None  # 滑点金额 = (traded_price - order_price) × traded_volume

    # 时间线
    submit_time: datetime | None = None   # 提交时间
    first_deal_time: datetime | None = None  # 首次成交时间
    terminal_time: datetime | None = None    # 到达终态时间
    tracking_duration_ms: float | None = None  # 追踪耗时（毫秒）

    # 确认方式
    confirmed_by: str | None = None   # 终态确认方式: "callback" / "polling" / "both"

    created_at: datetime | None = None
    updated_at: datetime | None = None
```

### 6.6 SplitAllocation — 拆单分配结果实体

```python
class SplitAllocation(BaseModel):
    """
    拆单分配结果实体
    不对应数据库表，作为 SplitEngine → ExecutionEngine 的传递对象
    拆单完成后随 OrderResult 一同持久化到 order_log
    """
    # 账户标识
    broker_id: str                    # 券商简码
    account_id: str                   # 券商资金账号

    # 资金信息
    available_cash: float             # 该账户可用资金
    buy_percentage: float             # 用户指定的买入比例（0.0~1.0），如 0.10 表示 10%

    # 分配结果（各账户独立计算: invest_amount = available_cash × buy_percentage）
    invest_amount: float              # 投入金额 = available_cash × buy_percentage
    allocated_volume: int             # 分配的股数 = floor(invest_amount / price / 100) × 100
    allocated_amount: float           # 分配金额 = allocated_volume × price

    # 分配状态
    is_skipped: bool = False          # 是否被跳过（投入金额不足 1 手 / 风控拦截）
    skip_reason: str | None = None    # 跳过原因
```

### 6.7 Position — 持仓实体

**对应数据库表**: `position`

```python
class Position(BaseModel):
    """
    持仓实体
    对应数据库表: position
    每日盘后全量快照，记录各账户各股票的持仓状态
    """
    id: int | None = None

    # 关联信息
    broker_id: str                    # 券商简码
    trade_date: str                   # 交易日期: "2026-03-16"

    # 股票信息
    stock_code: str                   # 股票代码
    stock_name: str | None = None     # 股票名称

    # 持仓数据（来自 xt_trader.query_stock_positions() 的原始返回值）
    volume: int                       # 持仓数量（股）
    can_use_volume: int               # 可卖数量（股）— T+1 规则下今买不可卖
    frozen_volume: int = 0            # 冻结数量（股）

    # 成本与市值
    open_price: float                 # 成本价（元/股）
    market_price: float               # 最新价（元/股）
    market_value: float               # 市值 = volume × market_price

    # 盈亏
    profit_loss: float                # 盈亏金额 = (market_price - open_price) × volume
    profit_loss_rate: float           # 盈亏比例 = (market_price - open_price) / open_price

    created_at: datetime | None = None
```

### 6.8 DailySettlement — 盘后清算实体

**对应数据库表**: `daily_settlement`

```python
class DailySettlement(BaseModel):
    """
    盘后清算实体
    对应数据库表: daily_settlement
    每交易日收盘后每个账户一条记录
    """
    id: int | None = None

    # 关联信息
    broker_id: str                    # 券商简码
    broker_name: str                  # 券商名称
    trade_date: str                   # 交易日期: "2026-03-16"

    # 资金概况
    total_asset: float                # 总资产
    cash: float                       # 可用资金
    frozen_cash: float                # 冻结资金
    market_value: float               # 持仓市值

    # 当日盈亏
    daily_profit_loss: float          # 当日盈亏金额（与昨日总资产对比）
    daily_profit_loss_rate: float     # 当日盈亏比例

    # 当日交易统计
    total_buy_amount: float = 0.0     # 当日买入总额
    total_sell_amount: float = 0.0    # 当日卖出总额
    total_orders: int = 0             # 当日委托笔数
    filled_orders: int = 0            # 成交笔数
    rejected_orders: int = 0          # 废单笔数

    # 持仓明细（JSON 嵌套）
    positions: list[Position] = []    # 当日持仓明细列表

    # 清算元数据
    settlement_time: datetime | None = None  # 清算执行时间
    data_source: str = "xtquant"      # 数据来源

    created_at: datetime | None = None
```

### 6.9 RiskConfig — 风控配置实体

```python
class RiskConfig(BaseModel):
    """
    风控配置实体
    不对应独立数据库表，内嵌于 BrokerAccount 的风控字段
    可从 accounts.yaml 加载覆盖
    """
    # 金额限制
    max_single_amount: float = 500000.0     # 单笔最大委托金额（元）
    max_daily_amount: float = 5000000.0     # 日内最大累计交易额（元）
    max_position_ratio: float = 0.8         # 单只股票最大仓位占比（相对可用资金）

    # 废单控制
    max_consecutive_rejects: int = 3        # 连续废单次数触发熔断
    reject_count_reset_interval: int = 300  # 废单计数重置间隔（秒）

    # 滑点控制
    max_slippage_rate: float = 0.02         # 最大允许滑点率（2%）
    slippage_action: str = "cancel"         # 滑点超限动作: "cancel"(撤单) / "warn"(告警继续)

    # 熔断参数
    circuit_break_duration: int = 1800      # 熔断持续时间（秒，默认 30 分钟）
    auto_recover: bool = True               # 是否自动恢复
    max_daily_fuses: int = 3                # 日内最大熔断次数，超过则当日不再恢复

    # 资金异常检测
    fund_anomaly_threshold: float = 0.10    # 资金快照异常波动阈值（10%）
    fund_anomaly_window: int = 5            # 异常检测时间窗口（秒）

    # 交易时间控制
    allow_pre_market: bool = False          # 是否允许集合竞价时段下单
    trading_start: str = "09:30"            # 交易开始时间
    trading_end: str = "14:57"              # 交易截止时间（尾盘 3 分钟不下单）
```

### 6.10 RiskEvent — 风控事件实体

**对应数据库表**: `risk_event`

```python
class RiskEvent(BaseModel):
    """
    风控事件实体
    对应数据库表: risk_event
    每次风控规则触发时写入一条记录，用于事后审计与统计
    """
    id: int | None = None

    # 关联信息
    broker_id: str                    # 券商简码
    trade_date: str                   # 交易日期

    # 事件信息
    event_type: str                   # 事件类型（RiskEventType 枚举值）
    event_detail: str                 # 事件详情（JSON 格式的详细描述）
    severity: str = "warning"         # 严重级别: info / warning / critical

    # 触发上下文
    trigger_order_id: int | None = None    # 触发事件的委托序号（如有）
    trigger_stock_code: str | None = None  # 触发事件的股票代码（如有）
    trigger_amount: float | None = None    # 触发事件的相关金额（如有）

    # 处置动作
    action_taken: str | None = None   # 已采取的动作: "circuit_break" / "cancel_order" / "skip" / "alert"
    action_result: str | None = None  # 动作执行结果: "success" / "failed"

    created_at: datetime | None = None
```

---

## 7. 数据库表设计

### 7.1 broker_account — 券商账户表

```sql
CREATE TABLE IF NOT EXISTS broker_account (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id               TEXT NOT NULL UNIQUE                      -- 券商简码: cjt / ht / zs
        CHECK(broker_id IN ('cjt', 'ht', 'zs')),
    broker_name             TEXT NOT NULL                             -- 券商全称: 中信建投 / 华泰证券 / 招商证券
        CHECK(broker_name IN ('中信建投', '华泰证券', '招商证券')),
    account_id              TEXT NOT NULL                             -- 券商资金账号
        CHECK(length(account_id) > 0),
    account_type            TEXT NOT NULL DEFAULT 'STOCK'             -- 账户类型: STOCK / CREDIT
        CHECK(account_type IN ('STOCK', 'CREDIT')),

    -- QMT 连接参数
    qmt_path                TEXT NOT NULL                             -- QMT 安装路径 (userdata_mini 目录)
        CHECK(length(qmt_path) > 0),
    session_id              INTEGER NOT NULL                          -- miniQMT 会话 ID
        CHECK(session_id > 0),

    -- 连接状态
    status                  TEXT NOT NULL DEFAULT 'disconnected'      -- 连接状态
        CHECK(status IN ('connected', 'disconnected', 'connecting', 'error', 'fused')),
    last_connected_at       TEXT DEFAULT NULL                         -- 最后连接时间 (ISO 8601)
    last_error              TEXT DEFAULT NULL                         -- 最近错误信息
    reconnect_count         INTEGER NOT NULL DEFAULT 0               -- 累计重连次数

    -- 风控参数
    max_single_amount       REAL NOT NULL DEFAULT 500000.0            -- 单笔最大委托金额 (元)
        CHECK(max_single_amount > 0),
    max_daily_amount        REAL NOT NULL DEFAULT 5000000.0           -- 日内最大累计交易额 (元)
        CHECK(max_daily_amount > 0),
    max_consecutive_rejects INTEGER NOT NULL DEFAULT 3                -- 连续废单触发熔断次数
        CHECK(max_consecutive_rejects > 0),
    max_slippage_rate       REAL NOT NULL DEFAULT 0.02                -- 最大允许滑点率
        CHECK(max_slippage_rate > 0 AND max_slippage_rate < 1),
    circuit_break_duration  INTEGER NOT NULL DEFAULT 1800             -- 熔断持续时间 (秒)
        CHECK(circuit_break_duration > 0),

    -- 管理字段
    is_active               INTEGER NOT NULL DEFAULT 1                -- 是否启用 (0/1)
        CHECK(is_active IN (0, 1)),
    note                    TEXT DEFAULT NULL                         -- 备注

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    -- 唯一约束
    UNIQUE(account_id, broker_id)
);

-- 索引
CREATE INDEX IF NOT EXISTS idx_broker_account_status ON broker_account(status);
CREATE INDEX IF NOT EXISTS idx_broker_account_active ON broker_account(is_active);
```

### 7.2 fund_snapshot — 资金快照表

```sql
CREATE TABLE IF NOT EXISTS fund_snapshot (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id               TEXT NOT NULL                             -- 券商简码

    -- 核心资金数据 (来自 query_stock_asset 原始返回)
    cash                    REAL NOT NULL                             -- ★ 可用资金 (元)
    frozen_cash             REAL NOT NULL DEFAULT 0.0                 -- 冻结资金
    market_value            REAL NOT NULL DEFAULT 0.0                 -- 持仓市值
    total_asset             REAL NOT NULL DEFAULT 0.0                 -- 总资产

    -- 快照元数据
    snapshot_time           TEXT NOT NULL                             -- 快照时间 (ISO 8601, 精确到毫秒)
    query_latency_ms        REAL DEFAULT NULL                        -- API 调用耗时 (毫秒)
    is_valid                INTEGER NOT NULL DEFAULT 1               -- 是否有效 (0/1)
        CHECK(is_valid IN (0, 1)),
    invalid_reason          TEXT DEFAULT NULL                        -- 无效原因

    -- 波动校验
    prev_cash               REAL DEFAULT NULL                        -- 上一次快照可用资金
    cash_change_rate        REAL DEFAULT NULL                        -- 资金变化率

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

-- 索引：按券商+时间查询
CREATE INDEX IF NOT EXISTS idx_fund_snapshot_broker_time ON fund_snapshot(broker_id, snapshot_time);
CREATE INDEX IF NOT EXISTS idx_fund_snapshot_valid ON fund_snapshot(is_valid);
-- 按日期分区清理用
CREATE INDEX IF NOT EXISTS idx_fund_snapshot_created ON fund_snapshot(created_at);
```

### 7.3 order_log — 委托记录表

```sql
CREATE TABLE IF NOT EXISTS order_log (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    -- 关联信息
    broker_id               TEXT NOT NULL                             -- 券商简码
    request_id              TEXT DEFAULT NULL                         -- 请求 ID (UUID，一次拆单共享同一 request_id)

    -- 委托标识
    order_id                INTEGER NOT NULL                          -- xtquant 委托序号 (本地序号)
    order_sysid             TEXT DEFAULT NULL                         -- 柜台委托编号 (全局唯一)

    -- 股票信息
    stock_code              TEXT NOT NULL                             -- 股票代码
        CHECK(length(stock_code) > 0),
    direction               TEXT NOT NULL                             -- 交易方向: BUY / SELL
        CHECK(direction IN ('BUY', 'SELL')),

    -- 委托参数
    order_price             REAL NOT NULL                             -- 委托价格
        CHECK(order_price > 0),
    order_volume            INTEGER NOT NULL                          -- 委托数量 (股)
        CHECK(order_volume > 0 AND order_volume % 100 = 0),

    -- 成交结果
    traded_volume           INTEGER NOT NULL DEFAULT 0                -- 已成交数量 (股)
        CHECK(traded_volume >= 0),
    traded_price            REAL NOT NULL DEFAULT 0.0                 -- 成交均价
        CHECK(traded_price >= 0),
    traded_amount           REAL NOT NULL DEFAULT 0.0                 -- 成交金额
        CHECK(traded_amount >= 0),

    -- 状态
    status                  INTEGER NOT NULL                          -- 委托状态码 (OrderStatus 枚举)
        CHECK(status BETWEEN 0 AND 9),
    status_name             TEXT NOT NULL DEFAULT ''                  -- 状态中文名
    reject_reason           TEXT DEFAULT NULL                         -- 废单原因

    -- 滑点记录
    slippage                REAL DEFAULT NULL                         -- 滑点率
    slippage_amount         REAL DEFAULT NULL                         -- 滑点金额

    -- 拆单审计
    buy_percentage          REAL DEFAULT NULL                         -- 用户指定买入资金比例（0.0~1.0）
    invest_amount           REAL DEFAULT NULL                         -- 该账户投入金额 = cash × buy_percentage
    allocated_volume        INTEGER DEFAULT NULL                      -- 拆单分配的股数

    -- 时间线
    submit_time             TEXT DEFAULT NULL                         -- 提交时间
    first_deal_time         TEXT DEFAULT NULL                         -- 首次成交时间
    terminal_time           TEXT DEFAULT NULL                         -- 到达终态时间
    tracking_duration_ms    REAL DEFAULT NULL                         -- 追踪耗时 (毫秒)

    -- 确认方式
    confirmed_by            TEXT DEFAULT NULL                         -- 终态确认方式: callback / polling / both
        CHECK(confirmed_by IS NULL OR confirmed_by IN ('callback', 'polling', 'both')),

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

-- 索引
CREATE INDEX IF NOT EXISTS idx_order_log_broker ON order_log(broker_id);
CREATE INDEX IF NOT EXISTS idx_order_log_request ON order_log(request_id);
CREATE INDEX IF NOT EXISTS idx_order_log_stock ON order_log(stock_code);
CREATE INDEX IF NOT EXISTS idx_order_log_status ON order_log(status);
CREATE INDEX IF NOT EXISTS idx_order_log_submit_time ON order_log(submit_time);
CREATE UNIQUE INDEX IF NOT EXISTS idx_order_log_broker_order ON order_log(broker_id, order_id);
```

### 7.4 position — 持仓表

```sql
CREATE TABLE IF NOT EXISTS position (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    -- 关联信息
    broker_id               TEXT NOT NULL                             -- 券商简码
    trade_date              TEXT NOT NULL                             -- 交易日期 (YYYY-MM-DD)
        CHECK(length(trade_date) = 10),

    -- 股票信息
    stock_code              TEXT NOT NULL                             -- 股票代码
    stock_name              TEXT DEFAULT NULL                         -- 股票名称

    -- 持仓数据 (来自 query_stock_positions 原始返回)
    volume                  INTEGER NOT NULL                          -- 持仓数量 (股)
        CHECK(volume >= 0),
    can_use_volume          INTEGER NOT NULL DEFAULT 0                -- 可卖数量 (股)
        CHECK(can_use_volume >= 0),
    frozen_volume           INTEGER NOT NULL DEFAULT 0                -- 冻结数量
        CHECK(frozen_volume >= 0),

    -- 成本与市值
    open_price              REAL NOT NULL                             -- 成本价 (元/股)
        CHECK(open_price > 0),
    market_price            REAL NOT NULL                             -- 最新价 (元/股)
        CHECK(market_price > 0),
    market_value            REAL NOT NULL                             -- 市值

    -- 盈亏
    profit_loss             REAL NOT NULL DEFAULT 0.0                 -- 盈亏金额
    profit_loss_rate        REAL NOT NULL DEFAULT 0.0                 -- 盈亏比例

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    -- 同一天同一券商同一股票只有一条记录
    UNIQUE(broker_id, trade_date, stock_code),
    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

-- 索引
CREATE INDEX IF NOT EXISTS idx_position_broker_date ON position(broker_id, trade_date);
CREATE INDEX IF NOT EXISTS idx_position_stock ON position(stock_code);
CREATE INDEX IF NOT EXISTS idx_position_date ON position(trade_date);
```

### 7.5 daily_settlement — 盘后清算表

```sql
CREATE TABLE IF NOT EXISTS daily_settlement (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    -- 关联信息
    broker_id               TEXT NOT NULL                             -- 券商简码
    broker_name             TEXT NOT NULL                             -- 券商名称
    trade_date              TEXT NOT NULL                             -- 交易日期 (YYYY-MM-DD)

    -- 资金概况
    total_asset             REAL NOT NULL                             -- 总资产
    cash                    REAL NOT NULL                             -- 可用资金
    frozen_cash             REAL NOT NULL DEFAULT 0.0                 -- 冻结资金
    market_value            REAL NOT NULL DEFAULT 0.0                 -- 持仓市值

    -- 当日盈亏
    daily_profit_loss       REAL NOT NULL DEFAULT 0.0                 -- 当日盈亏金额
    daily_profit_loss_rate  REAL NOT NULL DEFAULT 0.0                 -- 当日盈亏比例

    -- 当日交易统计
    total_buy_amount        REAL NOT NULL DEFAULT 0.0                 -- 买入总额
    total_sell_amount       REAL NOT NULL DEFAULT 0.0                 -- 卖出总额
    total_orders            INTEGER NOT NULL DEFAULT 0                -- 委托笔数
    filled_orders           INTEGER NOT NULL DEFAULT 0                -- 成交笔数
    rejected_orders         INTEGER NOT NULL DEFAULT 0                -- 废单笔数

    -- 持仓明细 (JSON)
    positions_json          TEXT DEFAULT '[]'                         -- 持仓列表 JSON

    -- 清算元数据
    settlement_time         TEXT DEFAULT NULL                         -- 清算执行时间
    data_source             TEXT NOT NULL DEFAULT 'xtquant'           -- 数据来源

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    -- 同一天同一券商只清算一次
    UNIQUE(broker_id, trade_date),
    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

-- 索引
CREATE INDEX IF NOT EXISTS idx_settlement_date ON daily_settlement(trade_date);
CREATE INDEX IF NOT EXISTS idx_settlement_broker ON daily_settlement(broker_id);
```

### 7.6 risk_event — 风控事件表

```sql
CREATE TABLE IF NOT EXISTS risk_event (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    -- 关联信息
    broker_id               TEXT NOT NULL                             -- 券商简码
    trade_date              TEXT NOT NULL                             -- 交易日期

    -- 事件信息
    event_type              TEXT NOT NULL                             -- 事件类型 (RiskEventType 枚举)
        CHECK(event_type IN (
            'amount_exceed', 'daily_exceed', 'consecutive_reject',
            'slippage_exceed', 'fund_anomaly', 'connection_lost',
            'circuit_break', 'circuit_recover'
        )),
    event_detail            TEXT NOT NULL DEFAULT '{}'                -- 事件详情 (JSON)
    severity                TEXT NOT NULL DEFAULT 'warning'           -- 严重级别
        CHECK(severity IN ('info', 'warning', 'critical')),

    -- 触发上下文
    trigger_order_id        INTEGER DEFAULT NULL                     -- 触发的委托序号
    trigger_stock_code      TEXT DEFAULT NULL                        -- 触发的股票代码
    trigger_amount          REAL DEFAULT NULL                        -- 相关金额

    -- 处置动作
    action_taken            TEXT DEFAULT NULL                        -- 已采取动作
    action_result           TEXT DEFAULT NULL                        -- 动作结果

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

-- 索引
CREATE INDEX IF NOT EXISTS idx_risk_event_broker_date ON risk_event(broker_id, trade_date);
CREATE INDEX IF NOT EXISTS idx_risk_event_type ON risk_event(event_type);
CREATE INDEX IF NOT EXISTS idx_risk_event_severity ON risk_event(severity);
CREATE INDEX IF NOT EXISTS idx_risk_event_created ON risk_event(created_at);
```

### 7.7 表关系

```
broker_account (1) ──── (N) fund_snapshot       一个券商账户产生多条资金快照
broker_account (1) ──── (N) order_log           一个券商账户产生多条委托记录
broker_account (1) ──── (N) position            一个券商账户在多个交易日有多条持仓
broker_account (1) ──── (N) daily_settlement    一个券商账户每交易日一条清算记录
broker_account (1) ──── (N) risk_event          一个券商账户产生多条风控事件

order_log (N) ──── (1) request_id 分组          一次拆单请求产生 N 条委托记录 (N ≤ 3)
daily_settlement (1) ──── (N) position          一条清算记录关联当日该账户的所有持仓
```

### 7.8 数据库初始化种子数据

```sql
-- 插入 3 家券商账户（实际值从 accounts.yaml 加载后 upsert）
INSERT OR IGNORE INTO broker_account
    (broker_id, broker_name, account_id, qmt_path, session_id) VALUES
    ('cjt', '中信建投', '88888001', 'D:\中信建投QMT\userdata_mini', 101),
    ('ht',  '华泰证券', '88888002', 'E:\华泰QMT\userdata_mini',     102),
    ('zs',  '招商证券', '88888003', 'F:\招商QMT\userdata_mini',     103);
```

---

<!-- 第 2 部分结束 -->

## 8. 核心模块详细设计

### 8.1 config/settings.py — 全局配置

```python
"""
全局配置模块
职责：
1. 从 .env 文件加载环境变量
2. 从 accounts.yaml 加载券商账户配置
3. 提供全局单例 settings 对象
"""
from pydantic_settings import BaseSettings
from pathlib import Path


class Settings(BaseSettings):
    """全局配置，字段值优先从环境变量/.env 加载"""

    # ==================== 系统配置 ====================
    ENV: str = "development"                         # 运行环境: development / production
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent  # 项目根目录

    # ==================== 数据库配置 ====================
    DB_PATH: str = "data/trade.db"                   # SQLite 数据库文件路径（相对项目根目录）
    DB_WAL_MODE: bool = True                         # 是否启用 WAL 模式（提升并发读写性能）
    DB_BUSY_TIMEOUT: int = 5000                      # 数据库忙等超时（毫秒）

    # ==================== 日志配置 ====================
    LOG_LEVEL: str = "DEBUG"                         # 日志级别
    LOG_DIR: str = "logs"                            # 日志目录
    LOG_ROTATION: str = "10 MB"                      # 单文件轮转大小
    LOG_RETENTION: str = "30 days"                   # 日志保留时间

    # ==================== 交易配置 ====================
    THREAD_POOL_SIZE: int = 3                        # 并发下单线程池大小
    ORDER_TRACK_INTERVAL_MS: int = 500               # 订单状态轮询间隔（毫秒）
    ORDER_TRACK_TIMEOUT_S: int = 60                  # 订单状态追踪超时（秒）
    FUND_QUERY_TIMEOUT_S: int = 10                   # 资金查询超时（秒）

    # ==================== 风控全局配置 ====================
    GLOBAL_MAX_SINGLE_AMOUNT: float = 1000000.0      # 全局单笔上限（元）
    FUND_ANOMALY_THRESHOLD: float = 0.10             # 资金异常波动阈值（10%）

    # ==================== 清算配置 ====================
    SETTLEMENT_TIME: str = "15:30"                   # 盘后清算触发时间
    SETTLEMENT_RETRY: int = 3                        # 清算数据拉取失败重试次数

    # ==================== accounts.yaml 路径 ====================
    ACCOUNTS_CONFIG_PATH: str = "config/accounts.yaml"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


# 全局单例
settings = Settings()
```

### 8.2 config/database.py — SQLite 连接管理

```python
"""
SQLite 数据库管理模块
职责：
1. 创建和管理 SQLite 连接（WAL 模式）
2. 提供线程安全的连接获取/释放
3. 建表初始化
"""
import sqlite3
import threading
from contextlib import contextmanager


class DatabaseManager:
    """
    SQLite 连接管理器
    关键设计：
    - 使用 check_same_thread=False 允许多线程访问
    - 开启 WAL 模式提升并发读写性能
    - 提供 @contextmanager 自动管理事务提交/回滚
    """

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        """单例模式"""
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def initialize(self, db_path: str, wal_mode: bool = True) -> None:
        """
        初始化数据库连接
        流程：
        1. 创建数据目录（如不存在）
        2. 连接 SQLite 文件
        3. 开启 WAL 模式
        4. 设置 busy_timeout
        5. 开启外键约束
        6. 执行建表 SQL
        """

    @contextmanager
    def get_connection(self):
        """
        获取数据库连接的上下文管理器
        使用方式：
            with db.get_connection() as conn:
                cursor = conn.execute("SELECT ...")
        自动处理：成功则 commit，异常则 rollback
        """

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """执行单条 SQL（自动提交）"""

    def executemany(self, sql: str, params_list: list[tuple]) -> None:
        """批量执行 SQL"""

    def _create_tables(self) -> None:
        """执行第 7 节定义的全部 CREATE TABLE SQL"""

    def close(self) -> None:
        """关闭数据库连接"""


# 全局单例
db = DatabaseManager()
```

### 8.3 core/broker_manager.py — 券商账户管理器

```python
"""
券商账户管理器
职责：
1. 管理 3 个 XtQuantTrader 实例的完整生命周期（创建 → 连接 → 健康检查 → 断开）
2. 每个实例通过 miniQMT 跨进程连接到对应券商的 QMT 客户端
3. 支持动态启停特定券商通道
4. 连接失败时使用指数退避重试
5. 周期性健康检查（每 10 秒）
"""
import threading
import time
from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
from xtquant.xttype import StockAccount


class BrokerManager:
    """
    券商账户管理器

    属性：
        _traders:  dict[str, XtQuantTrader]    broker_id → 交易实例
        _accounts: dict[str, StockAccount]     broker_id → 券商账号对象
        _configs:  dict[str, BrokerAccount]    broker_id → 账户配置
        _callbacks: dict[str, CallbackHandler] broker_id → 回调处理器
        _health_thread: threading.Thread       健康检查线程
        _stop_event: threading.Event           停止信号
    """

    BACKOFF_SCHEDULE = [5, 10, 30, 60, 120]  # 指数退避秒数序列

    def __init__(self):
        self._traders: dict[str, XtQuantTrader] = {}
        self._accounts: dict[str, StockAccount] = {}
        self._configs: dict[str, BrokerAccount] = {}
        self._callbacks: dict[str, CallbackHandler] = {}
        self._stop_event = threading.Event()
        self._health_thread: threading.Thread | None = None
        self._backoff_counters: dict[str, int] = {}  # broker_id → 当前退避级别

    def connect_all(self) -> dict[str, bool]:
        """
        连接所有启用的券商终端

        流程（对每个启用的 broker）：
        1. 从 accounts.yaml 加载 BrokerAccount 配置
        2. 创建 XtQuantTrader(path=config.qmt_path, session=config.session_id)
        3. 创建并注册 CallbackHandler（绑定 broker_id）
        4. trader.start() 启动交易线程
        5. trader.connect() 建立与 QMT 客户端的跨进程连接
           - 返回 0: 连接成功
           - 返回非 0: 连接失败，进入指数退避重试
        6. 创建 StockAccount(account_id, account_type)
        7. trader.subscribe(account) 订阅账户
        8. 更新 broker_account 表状态为 connected
        9. 启动健康检查线程

        返回: dict[broker_id, success: bool]
        """

    def connect_single(self, broker_id: str) -> bool:
        """
        连接单个券商终端（供动态启用 / 重连使用）

        与 connect_all 相同的连接流程，但仅操作指定 broker_id。
        如果该 broker 已连接，先 disconnect_single 再重连。

        指数退避策略：
        - 首次失败等待 5 秒
        - 第 2 次等 10 秒
        - 第 3 次等 30 秒
        - 第 4 次等 60 秒
        - 第 5 次及以后等 120 秒
        - 连接成功后重置退避计数器

        返回: bool 是否连接成功
        """

    def disconnect_single(self, broker_id: str) -> None:
        """
        断开单个券商终端

        流程：
        1. 检查该 broker 是否存在活跃连接
        2. trader.stop() 停止交易线程
        3. 从 _traders/_accounts/_callbacks 字典中移除
        4. 更新 broker_account 表状态为 disconnected
        """

    def disconnect_all(self) -> None:
        """
        断开所有券商终端并停止健康检查

        流程：
        1. _stop_event.set() 通知健康检查线程退出
        2. 逐个调用 disconnect_single()
        3. _health_thread.join() 等待健康检查线程结束
        """

    def get_trader(self, broker_id: str) -> XtQuantTrader | None:
        """获取指定券商的交易实例（用于 FundMonitor/ExecutionEngine 调用）"""

    def get_account(self, broker_id: str) -> StockAccount | None:
        """获取指定券商的账号对象"""

    def get_connected_brokers(self) -> list[str]:
        """获取当前所有已连接的 broker_id 列表"""

    def _health_check_loop(self) -> None:
        """
        健康检查循环（独立线程，每 10 秒执行一次）

        逻辑：
        1. 遍历所有应连接的 broker
        2. 尝试 trader.query_stock_asset(account) 作为心跳
           - 成功: 重置退避计数器
           - 失败/超时: 标记为 disconnected
        3. 对断开的 broker 启动指数退避重连
        4. 每次检查结果写入日志
        """

    def _connect_with_backoff(self, broker_id: str) -> bool:
        """
        带指数退避的连接尝试

        返回 True 表示连接成功，False 表示达到最大退避仍失败
        """


# 全局单例
broker_manager = BrokerManager()
```

### 8.4 core/fund_monitor.py — 无幻觉资金监测模块

```python
"""
无幻觉资金监测模块
职责：
1. 并发查询 3 家券商的真实可用资金余额
2. 快照校验（与上一次快照对比，检测异常波动）
3. 零信任原则：API 失败或返回异常值的账户立即剔除
4. 每次查询结果持久化到 fund_snapshot 表
"""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed


class FundMonitor:
    """
    无幻觉资金监测器

    核心原则：
    - 每次拆单前必须调用 query_all_funds() 获取最新资金
    - 绝不使用缓存值作为计算基数
    - 任何账户查询失败则自动剔除，不猜测其资金状态

    属性：
        _last_snapshots: dict[str, AccountFund]  上一次成功的快照（用于波动校验）
        _executor: ThreadPoolExecutor             并发查询线程池
    """

    def __init__(self):
        self._last_snapshots: dict[str, AccountFund] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=3,
            thread_name_prefix="fund_query"
        )

    def query_all_funds(self) -> dict[str, AccountFund]:
        """
        并发查询所有已连接券商的可用资金

        流程：
        1. 获取所有已连接的 broker_id 列表
        2. ThreadPoolExecutor 并发提交 _query_single_fund()
        3. as_completed() 收集结果：
           - 成功且有效 → 加入结果字典
           - 失败或无效 → 记录日志，剔除该账户
        4. 对有效结果执行快照校验 _validate_snapshot()
        5. 更新 _last_snapshots 缓存
        6. 全部快照写入 fund_snapshot 表
        7. 返回 dict[broker_id, AccountFund]（仅包含有效账户）

        返回: dict[str, AccountFund] — 键为 broker_id，值为资金快照
              仅包含查询成功且通过校验的账户
        """

    def _query_single_fund(self, broker_id: str) -> AccountFund:
        """
        查询单个券商的资金（线程池内执行）

        流程：
        1. broker_manager.get_trader(broker_id) 获取交易实例
        2. broker_manager.get_account(broker_id) 获取账号对象
        3. start_time = time.perf_counter()
        4. asset = trader.query_stock_asset(account)
           - 返回 None → raise ValueError("query_stock_asset returned None")
        5. latency = (time.perf_counter() - start_time) * 1000
        6. 校验返回值：
           - asset.cash < 0 → 标记为 invalid，reason="negative cash"
           - asset.total_asset < 0 → 标记为 invalid
        7. 构建 AccountFund 对象并返回

        异常处理：
        - 任何异常均被捕获，返回 is_valid=False 的 AccountFund
        - 绝不抛出异常到上层（确保不影响其他账户的查询）
        """

    def _validate_snapshot(self, broker_id: str, current: AccountFund) -> bool:
        """
        快照波动校验

        逻辑：
        1. 如果没有上一次快照（首次查询），通过校验
        2. 计算 cash_change_rate = |current.cash - prev.cash| / prev.cash
        3. 如果 cash_change_rate > settings.FUND_ANOMALY_THRESHOLD (10%):
           - 二次确认：立即重新查询一次该账户资金
           - 二次查询结果与 current 一致（误差 < 1%）→ 通过（确实发生了大额变动）
           - 二次查询结果与 current 不一致 → 不通过，标记为 invalid
           - 二次查询失败 → 不通过
        4. 记录 risk_event（fund_anomaly 类型）

        为什么做二次确认而不是直接拒绝：
          大额转入/转出、大单成交确实会导致资金突变。
          二次查询的目的是排除 API 返回脏数据的可能。

        返回: bool 是否通过校验
        """

    def get_last_snapshots(self) -> dict[str, AccountFund]:
        """获取上一次成功的快照缓存（仅用于日志/展示，不可用于拆单计算）"""


# 全局单例
fund_monitor = FundMonitor()
```

### 8.5 core/split_engine.py — 按比例独立买入引擎 ★

```python
"""
按比例独立买入引擎（核心算法模块）
职责：
1. 接收可用资金字典 + 股票代码 + 委托价格 + 用户指定的买入比例
2. 每个账户独立计算: 投入金额 = 该账户可用资金 × 买入比例
3. 每个账户独立计算: 可买股数 = floor(投入金额 / 价格 / 100) × 100
4. 不足 1 手的账户自动跳过
5. 无跨账户汇总、无余数再分配
"""
import math


class SplitEngine:
    """
    按比例独立买入引擎

    核心算法（以买入为例）：

    ─── 数学定义 ───

    设:
      N  = 参与分配的账户数量
      Fᵢ = 第 i 个账户的可用资金（元）
      P  = 委托价格（元/股）
      L  = 100（A 股最小交易单位，1 手 = 100 股）
      R  = 用户指定的买入比例（0.0~1.0），如 0.10 表示 10%

    步骤 1 - 各账户独立计算投入金额:
      Iᵢ = Fᵢ × R

    步骤 2 - 各账户独立计算可买股数:
      Qᵢ = floor(Iᵢ / P / L) × L

    步骤 3 - 过滤不足 1 手的账户:
      如果 Qᵢ < L（即 Iᵢ < P × L）→ 该账户跳过，标记 is_skipped=True

    步骤 4 - 最终校验:
      - 每个 Qᵢ % L == 0（100 股整数倍）
      - 每个 Qᵢ × P ≤ Iᵢ（不超过投入金额）
      - 每个 Qᵢ × P ≤ Fᵢ（不超过可用资金）

    ─── 边界条件 ───

    - R = 0 → 所有账户投入金额为 0，返回空列表
    - R = 1.0 → 全仓买入，各账户使用全部可用资金
    - 某账户 Fᵢ × R < P × L（投入金额不足 1 手）→ 该账户跳过
    - 所有账户投入金额均不足 1 手 → 返回空列表，日志记录
    - 仅 1 个账户有效 → 正常执行，无需特殊处理
    - N = 0（全部无效）→ 返回空列表

    ─── 核心特点 ───

    各账户完全独立计算，互不影响：
    - 无跨账户资金汇总（不存在 F_total）
    - 无跨账户比例计算（不存在 rᵢ = Fᵢ/ΣFᵢ）
    - 无余数再分配（不存在 Q_remainder）
    - 某账户被跳过不影响其他账户的买入量
    """

    LOT_SIZE = 100  # A 股最小交易单位（股）

    def calculate_split(
        self,
        stock_code: str,
        price: float,
        funds: dict[str, AccountFund],
        direction: OrderDirection = OrderDirection.BUY,
        buy_percentage: float = 1.0,
    ) -> list[SplitAllocation]:
        """
        各账户按指定比例独立计算买入量

        参数:
            stock_code: 股票代码（如 "600519.SH"）
            price: 委托价格（元）
            funds: 各账户资金快照 {broker_id: AccountFund}
            direction: 交易方向（买入/卖出）
            buy_percentage: 买入资金比例（0.0~1.0），如 0.10 表示 10%

        返回:
            list[SplitAllocation] — 每个参与分配的账户一条记录
            列表为空表示所有账户投入金额均不足 1 手

        异常:
            ValueError: price <= 0 或 funds 为空字典 或 buy_percentage 不在 (0.0, 1.0] 范围内
        """

    def _filter_eligible_accounts(
        self,
        price: float,
        funds: dict[str, AccountFund],
        buy_percentage: float,
    ) -> dict[str, AccountFund]:
        """
        过滤有资格参与分配的账户

        剔除条件：
        1. cash <= 0
        2. cash × buy_percentage < price × LOT_SIZE（投入金额不足 1 手）
        3. is_valid == False（资金快照无效）

        返回: 过滤后的 funds 字典
        """

    def _independent_calculate(
        self,
        price: float,
        eligible_funds: dict[str, AccountFund],
        buy_percentage: float,
    ) -> list[SplitAllocation]:
        """
        各账户独立计算买入量（核心算法）

        实现：
        对每个账户 i:
        1. 计算投入金额 Iᵢ = Fᵢ × buy_percentage
        2. 计算可买股数 Qᵢ = floor(Iᵢ / price / LOT_SIZE) × LOT_SIZE
        3. 构建 SplitAllocation（包含 invest_amount、allocated_volume 等）
        4. 校验 _verify_single_allocation()
        """

    def _verify_single_allocation(
        self,
        allocation: SplitAllocation,
        price: float,
    ) -> bool:
        """
        单账户分配校验

        校验项：
        1. allocated_volume % LOT_SIZE == 0（100 股整数倍）
        2. allocated_volume × price ≤ invest_amount（不超过投入金额）
        3. allocated_volume × price ≤ available_cash（不超过可用资金）
        4. allocated_volume > 0（非零分配）

        返回: bool 校验是否通过
        """


# 全局单例
split_engine = SplitEngine()
```

### 8.6 core/execution_engine.py — 并发极速下单引擎

```python
"""
并发极速下单引擎
职责：
1. 接收 SplitAllocation 列表
2. 通过 ThreadPoolExecutor 向 3 个 QMT 终端并发提交委托
3. 收集每路委托的即时返回（order_id）
4. 将委托结果交给 OrderTracker 追踪终态
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from xtquant import xtconstant


class ExecutionEngine:
    """
    并发极速下单引擎

    关键设计：
    - 使用 ThreadPoolExecutor(max_workers=3) 并发下单
    - 每路下单是独立线程，互不阻塞
    - xt_trader.order_stock() 是同步调用，平均耗时 5~20ms
    - 3 路并发总耗时 ≈ max(单路耗时) ≈ 20ms

    属性：
        _executor: ThreadPoolExecutor  下单线程池
    """

    def __init__(self):
        self._executor = ThreadPoolExecutor(
            max_workers=settings.THREAD_POOL_SIZE,
            thread_name_prefix="order_exec"
        )

    def execute_concurrent(
        self,
        request: OrderRequest,
        allocations: list[SplitAllocation],
    ) -> list[OrderResult]:
        """
        并发向多个券商提交委托

        流程：
        1. 为本次拆单生成唯一 request_id (UUID)
        2. 过滤掉 is_skipped=True 的分配项
        3. ThreadPoolExecutor.submit() 并发提交 _submit_single_order()
        4. as_completed() 等待全部返回（超时 = FUND_QUERY_TIMEOUT_S）
        5. 收集结果：
           - order_id > 0: 委托成功，状态初始化为 UNREPORTED
           - order_id < 0: 委托失败，状态设为 JUNK，记录错误码
        6. 将初始 OrderResult 列表写入 order_log 表
        7. 返回 list[OrderResult]

        返回: list[OrderResult] — 每个分配项对应一条，包含 order_id 和初始状态
        """

    def _submit_single_order(
        self,
        broker_id: str,
        request: OrderRequest,
        allocation: SplitAllocation,
        request_id: str,
    ) -> OrderResult:
        """
        向单个券商提交委托（线程池内执行）

        流程：
        1. trader = broker_manager.get_trader(broker_id)
        2. account = broker_manager.get_account(broker_id)
        3. 确定 xtquant 常量：
           - direction=BUY → xtconstant.STOCK_BUY
           - direction=SELL → xtconstant.STOCK_SELL
           - price_type=LIMIT → xtconstant.FIX_PRICE
        4. order_id = trader.order_stock(
               account=account,
               stock_code=request.stock_code,
               order_type=xt_direction,
               order_volume=allocation.allocated_volume,
               price_type=xtconstant.FIX_PRICE,
               price=request.price,
               strategy_name=request.strategy_name,
               order_remark=f"split_{broker_id}_{request_id[:8]}"
           )
        5. 检查 order_id:
           - order_id > 0: 提交成功
           - order_id == -1: 网络异常
           - order_id == -2: 未登录
           - order_id == -3: 其他错误
        6. 构建并返回 OrderResult

        异常处理：
        - 所有异常捕获后返回 status=JUNK 的 OrderResult
        - 绝不抛出异常到上层
        """

    def cancel_order(self, broker_id: str, order_id: int) -> bool:
        """
        撤销单笔委托

        流程：
        1. trader.cancel_order_stock(account, order_id)
        2. 返回值 > 0: 撤单请求成功
        3. 返回值 < 0: 撤单失败，记录日志
        """


# 全局单例
execution_engine = ExecutionEngine()
```

### 8.7 core/order_tracker.py — 订单状态闭环监控器

```python
"""
订单状态闭环监控器
职责：
1. 对已提交的委托执行双重确认（主动轮询 + 回调事件驱动）
2. 确保每笔委托都达到确切的终态
3. 部分成交后价格脱离区间 → 自动撤单
4. 绝不基于超时进行状态猜测
"""
import threading
import time


class OrderTracker:
    """
    订单状态闭环监控器

    双重确认机制：
    ┌────────────────────────────────┐
    │  回调事件驱动（被动接收）        │
    │  CallbackHandler.on_stock_order │──→ 更新 _order_states
    │  CallbackHandler.on_stock_deal  │
    └────────────────────────────────┘
                    ↕ 互相校验
    ┌────────────────────────────────┐
    │  主动轮询（定时查询）           │
    │  trader.query_stock_orders()   │──→ 更新 _order_states
    │  每 500ms 查询一次              │
    └────────────────────────────────┘

    终态判定规则：
    - 回调先到 + 轮询确认 → 以回调状态为准，confirmed_by="both"
    - 仅回调到达（轮询超时）→ 以回调状态为准，confirmed_by="callback"
    - 仅轮询到达（回调未到）→ 以轮询状态为准，confirmed_by="polling"
    - 两者都未到达（超时 60s）→ 标记为 UNKNOWN，触发人工介入告警
      ★ 绝不猜测状态。UNKNOWN 不等于失败，必须等人工确认。

    属性：
        _order_states: dict[str, dict]  
            key = f"{broker_id}:{order_id}"
            value = {
                "callback_status": OrderStatus | None,
                "polling_status": OrderStatus | None,
                "final_status": OrderStatus | None,
                "confirmed_by": str | None,
                "traded_volume": int,
                "traded_price": float,
                "updated_at": float,
            }
        _lock: threading.Lock  状态字典的线程安全锁
    """

    def __init__(self):
        self._order_states: dict[str, dict] = {}
        self._lock = threading.Lock()

    def track_orders(
        self,
        order_results: list[OrderResult],
        request: OrderRequest,
    ) -> list[OrderResult]:
        """
        追踪一批委托直到全部达到终态

        流程：
        1. 初始化 _order_states（每个 order 一项）
        2. 启动轮询循环：
           a. 每 500ms 调用 _poll_order_status()
           b. 检查是否所有订单都达到终态
           c. 检查价格区间（部分成交时）
              - 如果 request.price_upper/lower 有值
              - 且订单状态为 PART_SUCC
              - 且当前市场价脱离区间 → 触发撤单
           d. 如果全部终态 → 跳出循环
           e. 如果超过 ORDER_TRACK_TIMEOUT_S → 标记未终态的为 UNKNOWN
        3. 合并回调结果和轮询结果，确定 final_status
        4. 更新 order_log 表
        5. 返回更新后的 list[OrderResult]

        超时处理（★核心原则：禁止幻觉）：
        - 超时不等于失败，不主观猜测
        - 记录 risk_event(event_type="tracking_timeout")
        - 日志输出告警，等待人工介入
        - OrderResult.status 保持最后已知状态，不篡改
        """

    def _poll_order_status(self, broker_id: str, order_id: int) -> OrderStatus | None:
        """
        主动查询单笔委托状态

        流程：
        1. trader = broker_manager.get_trader(broker_id)
        2. orders = trader.query_stock_orders(account)
        3. 在 orders 列表中查找 order_id 匹配的记录
        4. 返回该记录的 order_status（映射为 OrderStatus 枚举）
        5. 如果未找到 → 返回 None（可能查询过早，下一轮再查）
        """

    def update_from_callback(
        self,
        broker_id: str,
        order_id: int,
        status: OrderStatus,
        traded_volume: int = 0,
        traded_price: float = 0.0,
    ) -> None:
        """
        接收回调事件更新（由 CallbackHandler 调用）

        线程安全：使用 _lock 保护 _order_states 写操作
        """

    def _check_price_range(
        self,
        order_result: OrderResult,
        request: OrderRequest,
    ) -> bool:
        """
        检查是否需要因价格脱离区间而撤单

        条件（全部满足才撤单）：
        1. request 设置了 price_upper 或 price_lower
        2. 当前成交均价超出区间
        3. 订单状态为 PART_SUCC（部分成交中）

        返回: bool 是否需要撤单
        """

    def _determine_final_status(self, key: str) -> tuple[OrderStatus, str]:
        """
        根据双重确认结果确定最终状态

        优先级：
        1. 两者一致 → 该状态，confirmed_by="both"
        2. 仅回调有终态 → 回调状态，confirmed_by="callback"
        3. 仅轮询有终态 → 轮询状态，confirmed_by="polling"
        4. 两者不一致且都是终态 → 取 traded_volume 较大者（更保守）
        5. 都没有终态 → 保持当前状态，不判定

        返回: (final_status, confirmed_by)
        """


# 全局单例
order_tracker = OrderTracker()
```

### 8.8 core/risk_controller.py — 风控熔断模块

```python
"""
风控熔断模块
职责：
1. 下单前校验（pre_check）：拦截违反风控规则的委托
2. 下单后校验（post_check）：检测成交结果异常
3. 每个账户独立的熔断机制：触发后仅停该账户
4. 自动恢复：熔断持续 N 秒后自动解除（可配置）
"""
import time
import threading


class RiskController:
    """
    风控熔断控制器

    每个账户独立维护以下状态：
    - consecutive_rejects: int    连续废单计数
    - daily_traded_amount: float  日内累计交易额
    - is_fused: bool              是否已熔断
    - fuse_time: float | None     熔断触发时间
    - fuse_reason: str | None     熔断原因
    - daily_fuse_count: int       日内熔断次数

    属性：
        _states: dict[str, dict]  broker_id → 风控状态
        _configs: dict[str, RiskConfig]  broker_id → 风控配置
        _lock: threading.Lock
    """

    def __init__(self):
        self._states: dict[str, dict] = {}
        self._configs: dict[str, RiskConfig] = {}
        self._lock = threading.Lock()

    def initialize(self, broker_configs: dict[str, BrokerAccount]) -> None:
        """
        初始化各账户的风控状态和配置
        从 BrokerAccount 的风控字段提取 RiskConfig
        """

    def pre_check(
        self,
        broker_id: str,
        stock_code: str,
        price: float,
        volume: int,
        direction: OrderDirection,
    ) -> tuple[bool, str | None]:
        """
        下单前风控校验

        校验项（按顺序，任一不通过则拒绝）：
        1. 账户是否已熔断 → reject "account fused: {reason}"
        2. 是否在交易时段内 → reject "outside trading hours"
        3. 单笔金额 = price × volume ≤ max_single_amount → reject "single amount exceed"
        4. 日累计 + 本笔 ≤ max_daily_amount → reject "daily amount exceed"
        5. 连续废单次数 < max_consecutive_rejects → reject "consecutive rejects"

        返回: (passed: bool, reason: str | None)
                passed=True: 校验通过
                passed=False: 校验不通过，reason 说明原因
        """

    def post_check(
        self,
        broker_id: str,
        order_result: OrderResult,
    ) -> None:
        """
        下单后风控校验

        逻辑：
        1. 如果 status == SUCCEEDED 或 PART_SUCC:
           a. 累加 daily_traded_amount += traded_amount
           b. 重置 consecutive_rejects = 0
           c. 检查滑点: |slippage| > max_slippage_rate → 记录 risk_event

        2. 如果 status == JUNK (废单):
           a. consecutive_rejects += 1
           b. 如果 consecutive_rejects >= max_consecutive_rejects:
              → 触发熔断 _trigger_circuit_break()

        3. 如果 status == CANCELLED:
           → 仅记录日志，不影响风控计数
        """

    def _trigger_circuit_break(self, broker_id: str, reason: str) -> None:
        """
        触发熔断

        流程：
        1. 设置 is_fused = True, fuse_time = now, fuse_reason = reason
        2. daily_fuse_count += 1
        3. 记录 risk_event(event_type="circuit_break")
        4. 更新 broker_account.status = "fused"
        5. 如果 auto_recover=True 且 daily_fuse_count < max_daily_fuses:
           → 启动定时器，circuit_break_duration 秒后调用 _auto_recover()
        6. 如果 daily_fuse_count >= max_daily_fuses:
           → 日内不再自动恢复，需人工介入
        """

    def _auto_recover(self, broker_id: str) -> None:
        """
        自动恢复

        流程：
        1. 检查是否仍在熔断状态
        2. 重置 is_fused = False, consecutive_rejects = 0
        3. 记录 risk_event(event_type="circuit_recover")
        4. 更新 broker_account.status = "connected"（如果连接正常）
        """

    def is_fused(self, broker_id: str) -> bool:
        """检查指定账户是否已熔断"""

    def get_available_brokers(self) -> list[str]:
        """获取当前可用（未熔断且已连接）的 broker_id 列表"""

    def reset_daily(self) -> None:
        """
        每日重置（次日 00:00 调用）
        重置所有账户的：
        - daily_traded_amount = 0
        - consecutive_rejects = 0
        - daily_fuse_count = 0
        - is_fused = False（新的一天重新开始）
        """


# 全局单例
risk_controller = RiskController()
```

### 8.9 core/callback_handler.py — xtquant 回调处理器

```python
"""
xtquant 回调处理器
职责：
1. 实现 XtQuantTraderCallback 接口
2. 将回调事件转发给 OrderTracker（双重确认的事件驱动端）
3. 处理连接断开事件
4. 每个 broker 一个独立的 CallbackHandler 实例
"""
from xtquant.xttrader import XtQuantTraderCallback


class CallbackHandler(XtQuantTraderCallback):
    """
    xtquant 回调处理器

    每个 BrokerClient 注册一个独立的 CallbackHandler 实例，
    通过构造器绑定 broker_id，实现回调事件与券商账户的关联。
    """

    def __init__(self, broker_id: str):
        self._broker_id = broker_id

    def on_disconnected(self) -> None:
        """
        连接断开回调

        处理：
        1. 更新 broker_account.status = "disconnected"
        2. 记录 risk_event(event_type="connection_lost")
        3. 通知 BrokerManager 启动重连
        """

    def on_stock_order(self, order) -> None:
        """
        委托状态变化回调

        处理：
        1. 提取 order.order_id, order.order_status, order.traded_volume, order.traded_price
        2. 映射 order_status → OrderStatus 枚举
        3. 调用 order_tracker.update_from_callback(
               broker_id, order_id, status, traded_volume, traded_price
           )
        4. 记录审计日志
        """

    def on_stock_deal(self, deal) -> None:
        """
        成交回调（每笔成交推送一次）

        处理：
        1. 提取 deal.order_id, deal.traded_volume, deal.traded_price
        2. 更新 OrderTracker 中对应订单的成交明细
        3. 记录审计日志
        """

    def on_order_error(self, order_error) -> None:
        """
        报单失败错误回调

        处理：
        1. 记录错误详情到日志和 risk_event
        2. 更新 OrderTracker 状态为 JUNK
        3. 触发 RiskController.post_check() 废单计数
        """

    def on_cancel_error(self, cancel_error) -> None:
        """
        撤单失败回调

        处理：
        1. 记录错误日志
        2. 如果是因为已全部成交导致的撤单失败 → 正常，不告警
        3. 其他原因 → 告警，可能需要人工介入
        """

    def on_account_status(self, status) -> None:
        """
        账户状态变化回调

        处理：
        1. 更新 broker_account 状态
        2. 记录日志
        """
```

### 8.10 trade_coordinator.py — 交易协调器

```python
"""
交易协调器
职责：
1. 编排完整的交易流程（资金查询 → 拆单 → 风控 → 下单 → 追踪）
2. 作为外部调用的唯一入口
3. 处理各环节之间的异常传递和回滚
"""


class TradeCoordinator:
    """
    交易协调器 — 系统对外暴露的唯一交易入口

    使用方式：
        coordinator = TradeCoordinator()
        results = coordinator.execute_trade(
            stock_code="601398.SH",
            price=5.00,
            direction="BUY",
            buy_percentage=0.10  # 每个账户使用 10% 可用资金买入
        )
    """

    def execute_trade(
        self,
        stock_code: str,
        price: float,
        direction: str = "BUY",
        price_upper: float | None = None,
        price_lower: float | None = None,
        buy_percentage: float = 1.0,
    ) -> list[OrderResult]:
        """
        执行完整的多账户独立比例交易

        完整流程：
        ┌─────────────────────────────────────────────┐
        │ 1. 构建 OrderRequest                         │
        │ 2. fund_monitor.query_all_funds()            │
        │    → 获取真实可用资金（无幻觉）               │
        │    → 查询失败的账户已被自动剔除               │
        │ 3. split_engine.calculate_split()            │
        │    → 各账户独立计算: cash × buy_percentage    │
        │    → 不足 1 手的账户自动跳过                  │
        │ 4. risk_controller.pre_check() × N           │
        │    → 逐账户风控校验                          │
        │    → 不通过的账户直接剔除，不影响其他账户      │
        │ 5. execution_engine.execute_concurrent()     │
        │    → ThreadPoolExecutor 并发下单              │
        │ 6. order_tracker.track_orders()              │
        │    → 双重确认追踪至终态                      │
        │ 7. risk_controller.post_check() × N          │
        │    → 成交后风控检查（滑点/废单计数）          │
        │ 8. 持久化 + 返回结果                         │
        └─────────────────────────────────────────────┘

        风控拦截后的处理逻辑：
        - 如果 pre_check 拦截了某账户：
          1. 从 allocations 中移除该账户
          2. 其余账户的分配不受影响（因为各账户独立计算）
          3. 无需重新拆单

        返回: list[OrderResult] 每路委托的最终确切状态
        """

    def cancel_all_pending(self) -> list[OrderResult]:
        """撤销所有进行中的委托"""

    def get_trade_summary(self, request_id: str) -> dict:
        """获取指定交易请求的汇总信息"""


# 全局单例
trade_coordinator = TradeCoordinator()
```

---

<!-- 第 3 部分结束 -->

### 8.11 services/settlement_service.py — 盘后数据清算模块

```python
"""
盘后数据清算模块
职责：
1. 每交易日 15:30 自动触发（由 APScheduler 调度）
2. 并发拉取 3 家券商的资产、持仓、当日成交数据
3. 计算当日盈亏（与前一交易日总资产对比）
4. 生成综合汇总 + 各券商独立明细
5. 持久化到 daily_settlement + position 表
"""
from concurrent.futures import ThreadPoolExecutor, as_completed


class SettlementService:
    """
    盘后清算服务

    调度方式（在 main.py 中配置 APScheduler）：
        scheduler.add_job(
            settlement_service.run_daily_settlement,
            trigger='cron', hour=15, minute=30,
            day_of_week='mon-fri',
            misfire_grace_time=3600  # 错过后 1 小时内仍执行
        )
    """

    def __init__(self):
        self._executor = ThreadPoolExecutor(
            max_workers=3,
            thread_name_prefix="settlement"
        )

    def run_daily_settlement(self) -> dict:
        """
        执行每日盘后清算（主入口）

        流程：
        1. 检查当日是否为交易日（非交易日跳过）
        2. 并发调用 _fetch_single_broker() 拉取各券商数据
        3. 调用 _calculate_daily_pnl() 计算当日盈亏
        4. 调用 _aggregate_all() 生成综合汇总
        5. 持久化:
           - 每个券商 → daily_settlement 表（upsert）
           - 每只持仓 → position 表（upsert）
        6. 生成清算报告（文本格式）写入 settlement.log
        7. 返回汇总数据 dict

        失败重试：
        - 单个券商数据拉取失败 → 重试最多 SETTLEMENT_RETRY 次
        - 全部重试失败 → 记录 risk_event，该券商标记为 data_source="failed"
        - 其他券商不受影响，仍正常出具报告

        返回:
        {
            "trade_date": "2026-03-16",
            "aggregate": {
                "total_asset": 10500000.0,
                "total_cash": 3200000.0,
                "total_market_value": 7300000.0,
                "daily_pnl": 85000.0,
                "daily_pnl_rate": 0.0082,
            },
            "brokers": {
                "cjt": DailySettlement(...),
                "ht":  DailySettlement(...),
                "zs":  DailySettlement(...),
            }
        }
        """

    def _fetch_single_broker(self, broker_id: str) -> DailySettlement:
        """
        拉取单个券商的盘后数据

        流程：
        1. asset = trader.query_stock_asset(account)
           → cash, frozen_cash, market_value, total_asset
        2. positions = trader.query_stock_positions(account)
           → 逐只股票: stock_code, volume, can_use_volume, open_price, market_value
        3. orders = trader.query_stock_orders(account)
           → 统计当日: total_orders, filled_orders, rejected_orders
           → 统计金额: total_buy_amount, total_sell_amount
        4. 获取各持仓的最新价（用于盈亏计算）:
           - 从 positions 的 market_value / volume 反算
           - 或通过 xtdata.get_full_tick() 获取实时价
        5. 构建 Position 列表和 DailySettlement 对象
        """

    def _calculate_daily_pnl(self, broker_id: str, current: DailySettlement) -> None:
        """
        计算当日盈亏

        算法：
        1. 从 daily_settlement 表查询前一交易日的 total_asset
        2. daily_pnl = current.total_asset - prev_total_asset
        3. daily_pnl_rate = daily_pnl / prev_total_asset
        4. 如果无前一日数据（首次运行）→ daily_pnl = 0
        5. 写入 current.daily_profit_loss / daily_profit_loss_rate
        """

    def _aggregate_all(self, settlements: dict[str, DailySettlement]) -> dict:
        """
        生成综合汇总

        汇总字段:
        - total_asset = Σ broker.total_asset
        - total_cash = Σ broker.cash
        - total_market_value = Σ broker.market_value
        - daily_pnl = Σ broker.daily_profit_loss
        - daily_pnl_rate = daily_pnl / yesterday_total_asset
        - total_orders = Σ broker.total_orders
        - total_positions = 合并去重的持仓列表
        """

    def generate_report(self, settlement_data: dict) -> str:
        """
        生成纯文本清算报告

        输出格式:
        ═══════════════════════════════════════════════
        盘后清算报告 — 2026-03-16
        ═══════════════════════════════════════════════

        【综合汇总】
        总资产:       ¥10,500,000.00
        可用资金:     ¥3,200,000.00
        持仓市值:     ¥7,300,000.00
        当日盈亏:     ¥+85,000.00 (+0.82%)
        当日委托:     12 笔（成交 10 / 废单 2）

        ───────────────────────────────────────────────
        【中信建投】账号: 88888001
        可用资金: ¥1,600,000.00 | 市值: ¥3,600,000.00
        当日盈亏: ¥+42,000.00 (+0.80%)
        持仓明细:
          600519.SH 贵州茅台    2800股 成本¥1,780.00 现价¥1,800.00 盈亏¥+56,000(+1.12%)
          000858.SZ 五粮液      1000股 成本¥165.00   现价¥162.00   盈亏¥-3,000(-1.82%)

        ───────────────────────────────────────────────
        【华泰证券】...
        【招商证券】...
        ═══════════════════════════════════════════════
        """


# 全局单例
settlement_service = SettlementService()
```

### 8.12 utils/logger.py — 日志系统

```python
"""
日志系统
职责：
1. 基于 loguru 的分级日志输出
2. 文件轮转（10MB/文件，保留 30 天）
3. 独立审计日志（trade.log）记录所有交易操作
4. 独立错误日志（error.log）
"""
import sys
from loguru import logger


def setup_logger() -> None:
    """
    初始化日志系统

    日志文件结构:
    logs/
    ├── app.log           # 全量日志 (DEBUG 及以上)
    ├── error.log         # 仅 ERROR 及以上
    ├── trade.log         # 交易审计日志 (下单/成交/撤单/拆单)
    └── settlement.log    # 清算报告日志
    """
    # 移除默认 handler
    logger.remove()

    # 控制台输出（开发环境彩色，生产环境关闭）
    logger.add(
        sys.stderr,
        level=settings.LOG_LEVEL,
        format="<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
               "<level>{level: <8}</level> | "
               "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
               "<level>{message}</level>",
        colorize=True,
    )

    # 全量日志文件
    logger.add(
        f"{settings.LOG_DIR}/app.log",
        level="DEBUG",
        rotation=settings.LOG_ROTATION,    # 10 MB
        retention=settings.LOG_RETENTION,   # 30 days
        compression="gz",
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}",
    )

    # 错误日志
    logger.add(
        f"{settings.LOG_DIR}/error.log",
        level="ERROR",
        rotation=settings.LOG_ROTATION,
        retention=settings.LOG_RETENTION,
        compression="gz",
    )

    # 交易审计日志（通过 bind(audit=True) 过滤）
    logger.add(
        f"{settings.LOG_DIR}/trade.log",
        level="INFO",
        rotation=settings.LOG_ROTATION,
        retention="90 days",  # 审计日志保留更久
        filter=lambda record: record["extra"].get("audit") is True,
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {message}",
    )

    # 清算报告日志
    logger.add(
        f"{settings.LOG_DIR}/settlement.log",
        level="INFO",
        rotation="1 day",
        retention="365 days",
        filter=lambda record: record["extra"].get("settlement") is True,
    )


# 审计日志快捷函数
audit_logger = logger.bind(audit=True)
settlement_logger = logger.bind(settlement=True)
```

**日志格式示例：**

```
# app.log — 全量日志
2026-03-16 09:30:01.123 | INFO     | broker_manager:connect_all:45 | ✅ 中信建投 connected (session=101, latency=12ms)
2026-03-16 09:30:01.135 | INFO     | broker_manager:connect_all:45 | ✅ 华泰证券 connected (session=102, latency=8ms)
2026-03-16 09:30:01.140 | INFO     | broker_manager:connect_all:45 | ✅ 招商证券 connected (session=103, latency=15ms)
2026-03-16 10:15:30.001 | INFO     | fund_monitor:query_all_funds:32 | 💰 资金查询完成: cjt=¥5,000,000 ht=¥3,000,000 zs=¥2,000,000
2026-03-16 10:15:30.005 | INFO     | split_engine:calculate_split:78 | 📊 独立计算完成: 601398.SH @¥5.00 buy_pct=10% → cjt=100000股 ht=60000股 zs=40000股
2026-03-16 10:15:30.025 | INFO     | execution_engine:execute_concurrent:55 | ⚡ 并发下单完成: 3路耗时 18ms
2026-03-16 10:15:31.500 | INFO     | order_tracker:track_orders:90 | ✅ 全部终态: cjt=全成 ht=全成 zs=全成 (追踪耗时 1475ms)

# trade.log — 审计日志
2026-03-16 10:15:30.020 | INFO     | [ORDER] broker=cjt stock=601398.SH dir=BUY vol=100000 price=5.00 order_id=1001
2026-03-16 10:15:30.021 | INFO     | [ORDER] broker=ht  stock=601398.SH dir=BUY vol=60000  price=5.00 order_id=2001
2026-03-16 10:15:30.022 | INFO     | [ORDER] broker=zs  stock=601398.SH dir=BUY vol=40000  price=5.00 order_id=3001
2026-03-16 10:15:31.500 | INFO     | [FILLED] broker=cjt order=1001 traded=100000@5.01 slippage=+0.200%
2026-03-16 10:15:31.510 | INFO     | [FILLED] broker=ht  order=2001 traded=60000@5.00  slippage=0.000%
2026-03-16 10:15:31.520 | INFO     | [FILLED] broker=zs  order=3001 traded=40000@5.02  slippage=+0.400%

# error.log — 错误日志
2026-03-16 14:05:00.100 | ERROR    | fund_monitor:_query_single_fund:65 | ❌ 招商证券资金查询失败: Connection timeout after 10s
2026-03-16 14:05:00.101 | ERROR    | risk_controller:_trigger_circuit_break:120 | 🔴 中信建投熔断: consecutive_rejects=3
```

---

## 9. 业务流程

### 9.1 系统启动流程

```
main.py 启动
  │
  ├── 1. 加载 .env 配置 (Settings)
  ├── 2. 初始化日志系统 (setup_logger)
  ├── 3. 初始化 SQLite 数据库 (db.initialize)
  │       ├── 创建/打开 data/trade.db
  │       ├── 开启 WAL 模式
  │       └── 执行建表 SQL (6 张表)
  ├── 4. 加载券商账户配置 (accounts.yaml)
  │       └── 解析 3 家券商的 QMT 路径、账号、会话 ID
  ├── 5. 初始化风控控制器 (risk_controller.initialize)
  │       └── 为每个账户加载独立的风控参数
  ├── 6. 连接券商终端 (broker_manager.connect_all)
  │       ├── 创建 XtQuantTrader × 3
  │       ├── 注册 CallbackHandler × 3
  │       ├── trader.start() × 3
  │       ├── trader.connect() × 3（失败则指数退避重试）
  │       ├── trader.subscribe(account) × 3
  │       └── 启动健康检查线程（每 10 秒）
  ├── 7. 验证连接 (fund_monitor.query_all_funds)
  │       └── 首次资金查询作为连接验证
  ├── 8. 配置定时任务 (APScheduler)
  │       ├── 盘后清算: 15:30 触发 settlement_service.run_daily_settlement
  │       ├── 风控日重置: 00:00 触发 risk_controller.reset_daily
  │       └── 数据清理: 03:00 清理 30 天前的 fund_snapshot
  └── 9. 系统就绪，等待交易指令
          └── trade_coordinator.execute_trade() 可通过命令行/API 调用
```

### 9.2 核心交易执行流程

```
用户输入: stock_code="601398.SH", price=5.00, direction="BUY", buy_percentage=0.10
  │
  ▼
trade_coordinator.execute_trade()
  │
  ├── 1. 构建 OrderRequest
  │       ├── request_id = UUID
  │       ├── 校验 stock_code 格式（.SH/.SZ）
  │       ├── 校验 price > 0
  │       └── 校验 buy_percentage ∈ (0.0, 1.0]
  │
  ├── 2. 获取真实资金（无幻觉）
  │       │  fund_monitor.query_all_funds()
  │       │
  │       ├── ThreadPoolExecutor(3) 并发查询
  │       │   ├─ T1: trader_cjt.query_stock_asset() → cash=5,000,000
  │       │   ├─ T2: trader_ht.query_stock_asset()  → cash=3,000,000
  │       │   └─ T3: trader_zs.query_stock_asset()  → cash=2,000,000
  │       │
  │       ├── 逐账户校验:
  │       │   ├─ API 返回 None? → 剔除
  │       │   ├─ cash < 0?     → 剔除
  │       │   └─ 波动 > 10%?   → 二次确认
  │       │
  │       └── 写入 fund_snapshot 表
  │
  ├── 3. 各账户独立计算买入量
  │       │  split_engine.calculate_split(buy_percentage=0.10)
  │       │
  │       ├── 中信建投: cash=5,000,000
  │       │   投入金额 = 5,000,000 × 10% = 500,000
  │       │   可买股数 = floor(500,000 / 5.00 / 100) × 100 = 100,000 股 (1000手)
  │       │
  │       ├── 华泰证券: cash=3,000,000
  │       │   投入金额 = 3,000,000 × 10% = 300,000
  │       │   可买股数 = floor(300,000 / 5.00 / 100) × 100 = 60,000 股 (600手)
  │       │
  │       └── 招商证券: cash=2,000,000
  │           投入金额 = 2,000,000 × 10% = 200,000
  │           可买股数 = floor(200,000 / 5.00 / 100) × 100 = 40,000 股 (400手)
  │
  ├── 4. 风控校验（逐账户）
  │       │  risk_controller.pre_check() × 3
  │       │
  │       ├─ cjt: 金额=500,000 ≤ 单笔限额? ✅
  │       ├─ ht:  金额=300,000 ≤ 单笔限额? ✅
  │       └─ zs:  金额=200,000 ≤ 单笔限额? ✅
  │       （若某账户被拦截，直接剔除，其余账户不受影响，无需重新计算）
  │
  ├── 5. 并发极速下单
  │       │  execution_engine.execute_concurrent()
  │       │
  │       ├── ThreadPoolExecutor(3) 并发提交
  │       │   ├─ T1: trader_cjt.order_stock(vol=100000, price=5.00) → order_id=1001
  │       │   ├─ T2: trader_ht.order_stock(vol=60000, price=5.00)   → order_id=2001
  │       │   └─ T3: trader_zs.order_stock(vol=40000, price=5.00)   → order_id=3001
  │       │
  │       ├── 并发耗时: ~18ms
  │       └── 返回 [OrderResult(id=1001, UNREPORTED), OrderResult(id=2001, UNREPORTED), OrderResult(id=3001, UNREPORTED)]
  │
  ├── 6. 订单状态闭环追踪
  │       │  order_tracker.track_orders()
  │       │
  │       ├── 双重确认循环（最长 60 秒）:
  │       │   │
  │       │   ├─ 回调事件端:
  │       │   │   ├─ on_stock_order(1001, REPORTED)     → 0.2s
  │       │   │   ├─ on_stock_deal(1001, vol=50000)     → 0.5s
  │       │   │   ├─ on_stock_deal(1001, vol=100000)    → 0.8s
  │       │   │   └─ on_stock_order(1001, SUCCEEDED)    → 0.8s
  │       │   │
  │       │   └─ 轮询确认端（每 500ms）:
  │       │       ├─ poll @0.5s: 1001=PART_SUCC, 2001=REPORTED, 3001=REPORTED
  │       │       ├─ poll @1.0s: 1001=SUCCEEDED ✅, 2001=SUCCEEDED ✅, 3001=PART_SUCC
  │       │       └─ poll @1.5s: 3001=SUCCEEDED ✅
  │       │
  │       ├── 终态确认:
  │       │   ├─ 1001: callback=SUCCEEDED, polling=SUCCEEDED → confirmed_by="both"
  │       │   ├─ 2001: callback=SUCCEEDED, polling=SUCCEEDED → confirmed_by="both"
  │       │   └─ 3001: callback=SUCCEEDED, polling=SUCCEEDED → confirmed_by="both"
  │       │
  │       └── 追踪总耗时: 1500ms
  │
  ├── 7. 成交后风控检查
  │       │  risk_controller.post_check() × 3
  │       │
  │       ├─ cjt: SUCCEEDED, slippage=+0.200% < 2.0% ✅
  │       ├─ ht:  SUCCEEDED, slippage=+0.000% < 2.0% ✅
  │       └─ zs:  SUCCEEDED, slippage=+0.400% < 2.0% ✅
  │
  └── 8. 结果汇总 + 持久化
          ├── 更新 order_log 表（终态 + 成交数据）
          └── 返回 [
                OrderResult(broker=cjt, status=SUCCEEDED, traded=100000@5.01),
                OrderResult(broker=ht,  status=SUCCEEDED, traded=60000@5.00),
                OrderResult(broker=zs,  status=SUCCEEDED, traded=40000@5.02),
              ]
```

### 9.3 订单状态闭环监控流程

```
                      订单状态机流转图

                    ┌──────────────┐
                    │  UNREPORTED  │ (0) 未报
                    │  order_stock │     ← 调用 order_stock() 后初始状态
                    │  return > 0  │
                    └──────┬───────┘
                           │ QMT 内部处理
                           ▼
                    ┌──────────────┐
                    │ WAIT_REPORT  │ (1) 待报
                    │   ING        │     ← QMT 正在向柜台发送
                    └──────┬───────┘
                           │ 柜台接受
                           ▼
                    ┌──────────────┐
                    │  REPORTED    │ (2) 已报
                    │              │     ← 委托已被交易所接受，等待撮合
                    └──────┬───────┘
                           │
                ┌──────────┼──────────┬──────────┐
                │          │          │          │
                ▼          ▼          ▼          ▼
         ┌──────────┐ ┌────────┐ ┌────────┐ ┌────────┐
         │ 请求撤单  │ │部分成交│ │全部成交│ │ 废单   │
         │REPORTED_ │ │PART_   │ │SUCCEED │ │ JUNK   │
         │CANCEL (3)│ │SUCC (7)│ │ED (8)  │ │ (9)    │
         └────┬─────┘ └───┬────┘ └─ ★终态 ┘ └─ ★终态 ┘
              │            │
              │     ┌──────┴──────┐
              │     │             │
              ▼     ▼             ▼
       ┌──────────┐ ┌────────┐ ┌──────────────┐
       │ 已撤     │ │ 部撤   │ │ 部成后请求撤单│
       │CANCELLED │ │PART_   │ │PARTSUCC_     │
       │(6)★终态  │ │CANCEL  │ │CANCEL (4)    │
       └──────────┘ │(5)★终态│ └──────┬───────┘
                    └────────┘        │
                                      ▼
                               ┌──────────┐
                               │ 部撤     │
                               │PART_     │
                               │CANCEL    │
                               │(5) ★终态 │
                               └──────────┘

★终态 = is_terminal = True 的状态（不会再变化）：
  - SUCCEEDED  (8): 全部成交
  - JUNK       (9): 废单（被拒绝）
  - CANCELLED  (6): 已撤单（未成交就撤了）
  - PART_CANCEL(5): 部撤（部分成交后撤剩余）

每种终态的后续动作:
┌─────────────┬────────────────────────────────────────────────────────┐
│ 终态        │ 后续动作                                               │
├─────────────┼────────────────────────────────────────────────────────┤
│ SUCCEEDED   │ post_check() 检查滑点，累加日内交易额，重置废单计数     │
│ JUNK        │ post_check() 废单计数+1，检查是否触发熔断              │
│ CANCELLED   │ 记录日志，如果是系统主动撤单则检查撤单原因              │
│ PART_CANCEL │ 已成交部分按 SUCCEEDED 处理，未成交部分按 CANCELLED 处理│
└─────────────┴────────────────────────────────────────────────────────┘

双重确认时序:
┌──────────┬─────────────────────────────────────────────────┐
│ 时间     │ 事件                                            │
├──────────┼─────────────────────────────────────────────────┤
│ T+0ms    │ order_stock() 返回 order_id                     │
│ T+100ms  │ [回调] on_stock_order: REPORTED                 │
│ T+300ms  │ [回调] on_stock_deal: traded_vol=500            │
│ T+500ms  │ [轮询] query_stock_orders: PART_SUCC            │
│ T+800ms  │ [回调] on_stock_deal: traded_vol=2300           │
│ T+800ms  │ [回调] on_stock_order: SUCCEEDED                │
│ T+1000ms │ [轮询] query_stock_orders: SUCCEEDED → 双重确认 │
│ T+1000ms │ → final_status=SUCCEEDED, confirmed_by="both"   │
└──────────┴─────────────────────────────────────────────────┘
```

### 9.4 盘后清算流程

```
15:30 APScheduler 触发
  │
  ├── 1. 检查是否交易日
  │       ├── 是 → 继续
  │       └── 否 → 跳过，记录日志
  │
  ├── 2. 并发拉取 3 家券商数据
  │       │  ThreadPoolExecutor(3)
  │       │
  │       ├─ T1: 中信建投
  │       │   ├─ query_stock_asset()  → 资产总览
  │       │   ├─ query_stock_positions() → 持仓明细
  │       │   └─ query_stock_orders()    → 当日委托统计
  │       │
  │       ├─ T2: 华泰证券 （同上）
  │       │
  │       └─ T3: 招商证券 （同上）
  │
  ├── 3. 计算当日盈亏
  │       ├─ 查询前一交易日 total_asset
  │       └─ daily_pnl = today_total_asset - yesterday_total_asset
  │
  ├── 4. 生成综合汇总
  │       ├─ 3 家合计: 总资产 / 可用资金 / 持仓市值 / 盈亏
  │       └─ 合并持仓（同一股票跨券商汇总）
  │
  ├── 5. 持久化
  │       ├─ daily_settlement 表 × 3（upsert）
  │       └─ position 表 × N（upsert）
  │
  └── 6. 生成清算报告
          ├─ 写入 settlement.log
          └─ 返回汇总 dict
```

---

## 10. 异常处理与校正策略

### 10.1 异常场景总览

| # | 异常场景 | 检测方式 | 严重级别 | 发生频率 |
|---|---------|---------|---------|---------|
| 1 | QMT 终端连接断开 / 穿透失败 | 回调 `on_disconnected` + 健康检查心跳 | CRITICAL | 低 |
| 2 | 报单被拒（资金不足/涨跌停/停牌/非交易时间） | `order_stock()` 返回负数 + 回调 `on_order_error` | HIGH | 中 |
| 3 | 部分成交后价格脱离用户指定区间 | `OrderTracker` 轮询时检查成交价 vs 价格区间 | MEDIUM | 中 |
| 4 | 网络超时导致委托状态不确定 | 轮询 + 回调均未在超时窗口内返回终态 | CRITICAL | 低 |
| 5 | 多账户中某一路下单失败，其他路已成功 | `execute_concurrent` 收集结果时检测 | HIGH | 中 |
| 6 | 滑点超出预设阈值 | `post_check()` 对比成交均价与委托价 | MEDIUM | 高 |
| 7 | QMT 回调丢失（事件驱动失效） | 轮询结果与回调不一致 / 回调长时间未到 | HIGH | 低 |
| 8 | 连续废单触发熔断 | `RiskController` 废单计数器 | HIGH | 低 |

### 10.2 各场景详细处理策略

#### 场景 1: QMT 终端连接断开 / 穿透失败

```
检测方式:
  ├─ 被动: CallbackHandler.on_disconnected() 回调
  └─ 主动: 健康检查每 10 秒尝试 query_stock_asset()，失败 → 标记断开

处理逻辑:
  1. 立即标记 broker_status = "disconnected"
  2. 记录 risk_event(event_type="connection_lost", severity="critical")
  3. 如有该 broker 的进行中委托:
     a. 不撤单（撤单请求也可能因断线失败）
     b. 标记这些委托为 "tracking_paused"
     c. 日志告警："委托 {order_id} 状态追踪暂停，等待重连确认"
  4. 启动指数退避重连 (5→10→30→60→120s)
  5. 重连成功后:
     a. 立即 query_stock_orders() 补查所有 paused 委托的最终状态
     b. 更新 order_log 表
     c. 恢复正常追踪

代码级应对:
  - broker_manager._health_check_loop() 中检测
  - 重连使用 _connect_with_backoff()
  - 重连后调用 order_tracker.reconcile_orders(broker_id) 补查
```

#### 场景 2: 报单被拒

```
检测方式:
  ├─ 同步: order_stock() 返回值 < 0（-1 网络 / -2 未登录 / -3 其他）
  └─ 异步: CallbackHandler.on_order_error() 回调（柜台拒单）

拒绝原因分类与处理:
┌──────────────────┬──────────────────────────────────────────┐
│ 拒绝原因          │ 处理逻辑                                 │
├──────────────────┼──────────────────────────────────────────┤
│ 资金不足          │ 该账户标记 JUNK，其他账户的委托不受影响    │
│                  │ （各账户独立计算，无需重新拆单）            │
├──────────────────┼──────────────────────────────────────────┤
│ 涨停/跌停无法成交 │ 全部券商同步撤单（该股票所有账户都无法成交）│
│                  │ 返回全部 CANCELLED，通知用户               │
├──────────────────┼──────────────────────────────────────────┤
│ 股票停牌          │ 同涨跌停处理                              │
├──────────────────┼──────────────────────────────────────────┤
│ 非交易时间        │ RiskController.pre_check() 应已拦截       │
│                  │ 如果漏过，记录为系统 BUG，记录 risk_event  │
├──────────────────┼──────────────────────────────────────────┤
│ 网络问题 (-1)     │ 立即重试 1 次（间隔 1 秒）               │
│                  │ 重试仍失败 → JUNK，触发 post_check 废单计数│
├──────────────────┼──────────────────────────────────────────┤
│ 未登录 (-2)       │ 触发该 broker 重连流程                    │
│                  │ 重连成功后决定是否补单（人工确认）          │
└──────────────────┴──────────────────────────────────────────┘
```

#### 场景 3: 部分成交后价格脱离用户指定区间

```
检测方式:
  OrderTracker 每 500ms 轮询时检查:
  if order.status == PART_SUCC
     and request.price_upper is not None
     and order.traded_price > request.price_upper:
       → 触发撤单

处理逻辑:
  1. 调用 execution_engine.cancel_order(broker_id, order_id)
  2. 撤单成功 → 最终状态变为 PART_CANCEL (5)
     - 已成交部分保留（不可逆）
     - 未成交部分取消
  3. 撤单失败（可能已全部成交）→ 查询最终状态
  4. 记录 risk_event(event_type="slippage_exceed")
  5. 更新 order_log：记录实际成交量和撤单原因

关键原则：
  - 已成交的部分不可回滚（A 股 T+1，无法当日卖出今日买入的股票）
  - 撤单仅影响未成交部分
  - 不自动补单（价格已脱离用户预期，需用户重新决策）
```

#### 场景 4: 网络超时导致委托状态不确定

```
检测方式:
  OrderTracker 追踪超时:
  if elapsed > ORDER_TRACK_TIMEOUT_S (60s)
     and order.final_status is None:
       → 状态不确定

处理逻辑（★核心原则：禁止幻觉，绝不猜测）:
  1. 不将超时等同于失败
  2. 不将超时等同于成功
  3. 保持最后已知状态不变
  4. 记录 risk_event(event_type="tracking_timeout", severity="critical")
  5. 日志输出：
     "⚠️ 委托 {broker_id}:{order_id} 追踪超时 60s，"
     "最后已知状态={last_status}，需人工确认。"
     "绝不基于超时猜测委托状态。"
  6. 该 broker 后续操作暂停，直到人工确认
  7. 人工确认入口:
     trade_coordinator.confirm_order_status(broker_id, order_id, actual_status)
     → 更新 order_log + 恢复 broker 操作
```

#### 场景 5: 多账户中某一路下单失败，其他路已成功

```
检测方式:
  execute_concurrent() 收集结果时:
  if any(result.order_id < 0 for result in results):
    → 存在下单失败

处理逻辑:
  ┌────────────────────────────────────────────────────────┐
  │ 核心策略: 不回滚已成功的委托                            │
  │                                                        │
  │ 理由:                                                  │
  │ 1. 已提交给交易所的委托可能已经成交，撤单不一定成功     │
  │ 2. 撤+重下会引入额外延迟和不确定性                     │
  │ 3. 部分成交比全部不成交更接近用户意图                   │
  └────────────────────────────────────────────────────────┘

  实际处理:
  1. 成功的委托 → 正常进入 OrderTracker 追踪
  2. 失败的委托 → 记录 JUNK 到 order_log
  3. 触发 risk_controller.post_check() 对失败账户做废单计数
  4. 返回结果中清晰标注哪些成功、哪些失败
  5. 日志：
     "⚠️ 拆单 {request_id}: ht=成功(2001), zs=成功(3001), cjt=失败(-1 网络异常)"
     "已成功委托继续追踪，失败账户不补单。"
```

#### 场景 6: 滑点超出预设阈值

```
检测方式:
  risk_controller.post_check() 中:
  slippage = (traded_price - order_price) / order_price
  if abs(slippage) > config.max_slippage_rate:
    → 滑点超限

处理逻辑（分 slippage_action 配置）:
  ┌────────────────────────────────────────────────────────┐
  │ slippage_action = "cancel" (默认):                     │
  │   如果订单仍在交易中 (PART_SUCC) → 立即撤销剩余       │
  │   如果订单已终态 (SUCCEEDED) → 仅记录告警（木已成舟）   │
  ├────────────────────────────────────────────────────────┤
  │ slippage_action = "warn":                              │
  │   仅记录 risk_event + 日志告警，不中断交易              │
  └────────────────────────────────────────────────────────┘

  记录:
  1. risk_event(event_type="slippage_exceed",
       detail={"order_price": 1800.00, "traded_price": 1838.00, "slippage": 0.021})
  2. 如果同一只股票连续 3 笔滑点超限 → 额外告警
```

#### 场景 7: QMT 回调丢失（事件驱动失效的兜底）

```
检测方式:
  OrderTracker._determine_final_status() 中:
  if polling_status.is_terminal and callback_status is None:
    → 回调可能丢失

处理逻辑:
  1. 以轮询结果为准（轮询是主动查询，可靠性更高）
  2. confirmed_by = "polling"（标注确认来源）
  3. 记录 risk_event(event_type="callback_lost",
       detail={"order_id": ..., "polling_status": "SUCCEEDED"})
  4. 不影响后续操作

为什么轮询优先于回调:
  - 轮询是主动调用 query_stock_orders()，获取柜台的确切状态
  - 回调依赖推送机制，存在丢失可能（网络抖动、QMT 内部队列溢出）
  - 但回调更快（被动接收），所以双重确认的意义在于：
    回调提供速度，轮询提供兜底保障
```

#### 场景 8: 连续废单触发熔断

```
检测方式:
  risk_controller.post_check() 中:
  if consecutive_rejects >= max_consecutive_rejects:
    → 触发熔断

处理逻辑:
  1. _trigger_circuit_break(broker_id, reason="consecutive_rejects=3")
  2. 该账户标记为 fused，后续 pre_check 直接拒绝
  3. 如有该账户的进行中委托 → 不主动撤单（可能是之前的正常委托）
  4. 记录 risk_event(severity="critical")
  5. 自动恢复机制:
     a. auto_recover=True → 30 分钟后自动解除
     b. daily_fuse_count < max_daily_fuses → 允许解除
     c. 超过日上限 → 当日不再恢复

  熔断期间:
  - 该账户不参与拆单
  - 该账户不参与资金查询
  - 其他账户正常运作

  恢复后:
  - consecutive_rejects 重置为 0
  - 首笔委托仍需通过 pre_check
```

---

<!-- 第 4 部分结束 -->

## 11. 配置文件设计

### 11.1 .env 文件

```bash
# ==================== QMT 多账户并发交易系统配置 ====================

# 运行环境
ENV=development

# ==================== 数据库配置 ====================
DB_PATH=data/trade.db
DB_WAL_MODE=true
DB_BUSY_TIMEOUT=5000

# ==================== 日志配置 ====================
LOG_LEVEL=DEBUG
LOG_DIR=logs
LOG_ROTATION=10 MB
LOG_RETENTION=30 days

# ==================== 交易配置 ====================
# 并发下单线程池（通常等于券商数量）
THREAD_POOL_SIZE=3

# 订单追踪轮询间隔（毫秒）
ORDER_TRACK_INTERVAL_MS=500

# 订单追踪超时（秒）— 超时后不猜测状态，标记为 UNKNOWN
ORDER_TRACK_TIMEOUT_S=60

# 资金查询超时（秒）
FUND_QUERY_TIMEOUT_S=10

# ==================== 风控全局配置 ====================
# 全局单笔金额上限（元）— 各券商独立限额在 accounts.yaml 中配置
GLOBAL_MAX_SINGLE_AMOUNT=1000000.0

# 资金快照异常波动阈值（10%）— 超过则二次确认
FUND_ANOMALY_THRESHOLD=0.10

# ==================== 清算配置 ====================
# 盘后清算触发时间（HH:MM）
SETTLEMENT_TIME=15:30

# 清算数据拉取失败重试次数
SETTLEMENT_RETRY=3

# ==================== accounts.yaml 路径 ====================
ACCOUNTS_CONFIG_PATH=config/accounts.yaml
```

### 11.2 config/accounts.yaml — 券商账户配置

```yaml
# ==================== 券商账户配置 ====================
# 每个 QMT 客户端对应一个配置块
# 修改后重启系统生效

brokers:
  # ────────────── 中信建投 ──────────────
  - broker_id: "cjt"
    broker_name: "中信建投"
    account_id: "88888001"           # 券商资金账号
    account_type: "STOCK"            # STOCK=普通 / CREDIT=两融
    qmt_path: "D:\\中信建投QMT\\userdata_mini"  # QMT 安装路径
    session_id: 101                  # miniQMT 会话 ID（同机唯一）
    is_active: true                  # 是否启用

    # 独立风控参数
    risk:
      max_single_amount: 500000.0    # 单笔最大委托金额（元）
      max_daily_amount: 5000000.0    # 日内最大累计交易额（元）
      max_position_ratio: 0.8        # 单只股票最大仓位占比
      max_consecutive_rejects: 3     # 连续废单触发熔断次数
      max_slippage_rate: 0.02        # 最大允许滑点率（2%）
      slippage_action: "cancel"      # 滑点超限动作: cancel / warn
      circuit_break_duration: 1800   # 熔断持续时间（秒）
      auto_recover: true             # 是否自动恢复
      max_daily_fuses: 3             # 日内最大熔断次数（超过当日不恢复）
      allow_pre_market: false        # 是否允许集合竞价下单
      trading_start: "09:30"         # 交易开始时间
      trading_end: "14:57"           # 交易截止时间

  # ────────────── 华泰证券 ──────────────
  - broker_id: "ht"
    broker_name: "华泰证券"
    account_id: "88888002"
    account_type: "STOCK"
    qmt_path: "E:\\华泰QMT\\userdata_mini"
    session_id: 102
    is_active: true
    risk:
      max_single_amount: 500000.0
      max_daily_amount: 5000000.0
      max_position_ratio: 0.8
      max_consecutive_rejects: 3
      max_slippage_rate: 0.02
      slippage_action: "cancel"
      circuit_break_duration: 1800
      auto_recover: true
      max_daily_fuses: 3
      allow_pre_market: false
      trading_start: "09:30"
      trading_end: "14:57"

  # ────────────── 招商证券 ──────────────
  - broker_id: "zs"
    broker_name: "招商证券"
    account_id: "88888003"
    account_type: "STOCK"
    qmt_path: "F:\\招商QMT\\userdata_mini"
    session_id: 103
    is_active: true
    risk:
      max_single_amount: 300000.0    # 招商额度较小
      max_daily_amount: 3000000.0
      max_position_ratio: 0.8
      max_consecutive_rejects: 3
      max_slippage_rate: 0.02
      slippage_action: "cancel"
      circuit_break_duration: 1800
      auto_recover: true
      max_daily_fuses: 3
      allow_pre_market: false
      trading_start: "09:30"
      trading_end: "14:57"
```

### 11.3 .env.example

与 `.env` 内容相同但所有路径和账号为占位符，供新环境参考。

### 11.4 .gitignore

```
# 敏感文件
.env
config/accounts.yaml

# 数据
data/
logs/

# Python
__pycache__/
*.pyc
*.pyo
.venv/
venv/

# IDE
.idea/
.vscode/
*.swp
```

---

## 12. 风险评估与缓解

### 12.1 潜在风险

| # | 风险 | 影响 | 概率 | 缓解措施 |
|---|------|------|------|---------|
| 1 | QMT 客户端崩溃或被杀 | 高 — 对应券商无法交易 | 中 | 健康检查每 10 秒检测；崩溃后自动重连指数退避；其他券商不受影响继续交易 |
| 2 | 券商柜台限流/拒绝 | 中 — 当次委托失败 | 低 | pre_check 限制下单频率；连续废单触发熔断防止雪崩；重试间隔不低于 1 秒 |
| 3 | 网络延迟/超时 | 高 — 委托状态不确定 | 低 | 双重确认机制（轮询+回调）；超时不猜测，标记 UNKNOWN 等人工确认 |
| 4 | 资金数据不一致 | 高 — 计算基数错误 | 低 | 每次交易前强制刷新资金；二次确认异常波动；无效账户自动剔除 |
| 5 | 并发下单竞争条件 | 中 — 重复下单 | 极低 | request_id 全局唯一；order_log 表 UNIQUE(broker_id, order_id) 防重 |
| 6 | SQLite 数据库锁/损坏 | 中 — 数据丢失 | 低 | WAL 模式减少锁冲突；busy_timeout=5s；每日备份 .db 文件 |
| 7 | miniQMT session 冲突 | 高 — 连接紊乱 | 低 | 每个 broker 配置不同的 session_id；代码层面校验唯一性 |
| 8 | 涨跌停/停牌导致全部废单 | 低 — 资金闲置 | 中 | 废单后通知用户；不自动重试同一股票；日志记录废单原因 |
| 9 | 各账户计算结果偏差 | 不适用 — 各账户独立计算 | 极低 | 各账户独立计算 invest_amount = cash × buy_percentage，无跨账户分配，不存在偏差问题 |
| 10 | 盘后清算数据不全 | 中 — 报表不准 | 低 | 失败重试 3 次；单券商失败不影响其他；标记 data_source="failed" |
| 11 | QMT 回调丢失 | 中 — 状态确认延迟 | 低 | 轮询作为兜底；回调丢失不影响最终状态正确性 |
| 12 | Python 进程 OOM | 高 — 系统中断 | 极低 | fund_snapshot 定期清理（30 天前）；内存缓存仅存当日数据 |

### 12.2 回滚计划

| 场景 | 回滚方案 |
|------|---------|
| 代码缺陷 | Git revert，重启 Python 进程 |
| 数据库异常 | 恢复每日备份的 trade.db 文件 |
| 误下单 | trade_coordinator.cancel_all_pending() 撤销全部进行中委托 |
| 单券商通道异常 | broker_manager.disconnect_single() 禁用该通道，不影响其他 |
| 全局风控异常 | 所有账户 is_active=false → 重启后不建立任何连接 |
| 配置错误 | accounts.yaml 恢复备份，重启系统 |

---

## 13. 实施步骤

### 阶段 1: 基础设施搭建

- [ ] **步骤 1.1**: 创建目录结构
  - 按照第 4 节创建所有目录和 `__init__.py` 文件
  - 创建 `.env`、`.env.example`、`requirements.txt`、`.gitignore`

- [ ] **步骤 1.2**: 实现配置模块
  - `config/settings.py` — 从 .env 加载全局配置
  - `config/database.py` — SQLite 连接管理器（WAL 模式）
  - `config/accounts.py` — 从 accounts.yaml 加载券商账户配置

- [ ] **步骤 1.3**: 实现日志系统
  - `utils/logger.py` — loguru 配置（4 个输出通道）

- [ ] **步骤 1.4**: 创建数据库表
  - 执行第 7 节的 6 张建表 SQL
  - 插入 3 家券商的种子数据
  - 编写 `init_db.py` 初始化脚本

- [ ] **步骤 1.5**: 实现数据实体层
  - `models/enums.py` — 所有枚举定义
  - `models/broker_account.py` — BrokerAccount
  - `models/account_fund.py` — AccountFund
  - `models/order.py` — OrderRequest + OrderResult
  - `models/split_allocation.py` — SplitAllocation
  - `models/position.py` — Position
  - `models/settlement.py` — DailySettlement
  - `models/risk_config.py` — RiskConfig + RiskEvent

### 阶段 2: 券商接入层

- [ ] **步骤 2.1**: 实现回调处理器
  - `core/callback_handler.py` — XtQuantTraderCallback 实现
  - 验证所有回调事件正确转发

- [ ] **步骤 2.2**: 实现券商管理器
  - `core/broker_manager.py` — 连接/断开/健康检查
  - 单券商测试：连接 1 个 QMT 终端
  - 多券商测试：连接 3 个 QMT 终端
  - 验证指数退避重连逻辑

- [ ] **步骤 2.3**: 实现资金监测模块
  - `core/fund_monitor.py` — 并发查询 + 快照校验
  - 验证 query_stock_asset() 返回值正确性
  - 测试异常场景（超时、返回 None、负数）

- [ ] **步骤 2.4**: 实现 Repository 层
  - `repositories/order_repository.py`
  - `repositories/fund_repository.py`
  - `repositories/position_repository.py`
  - `repositories/settlement_repository.py`
  - `repositories/risk_repository.py`
  - 编写单元测试验证 CRUD 正确

### 阶段 3: 核心交易引擎

- [ ] **步骤 3.1**: 实现按比例独立买入引擎
  - `core/split_engine.py` — 各账户独立计算 + 不足 1 手过滤
  - 单元测试覆盖所有边界条件：
    - 正常 3 账户独立计算
    - 1 账户投入金额不足 1 手
    - 全部不足 1 手
    - buy_percentage = 1.0（全仓）
    - buy_percentage = 0.01（极小比例）
    - 仅 1 个有效账户

- [ ] **步骤 3.2**: 实现下单引擎
  - `core/execution_engine.py` — ThreadPoolExecutor 并发下单
  - 模拟盘测试：验证 order_stock() 调用
  - 验证并发耗时 < 50ms

- [ ] **步骤 3.3**: 实现订单追踪器
  - `core/order_tracker.py` — 双重确认机制
  - 测试正常流程（回调+轮询）
  - 测试回调丢失（仅轮询确认）
  - 测试超时处理

- [ ] **步骤 3.4**: 实现交易协调器
  - `trade_coordinator.py` — 全流程编排
  - 端到端测试：输入 → 拆单 → 下单 → 追踪 → 结果

### 阶段 4: 风控与异常处理

- [ ] **步骤 4.1**: 实现风控模块
  - `core/risk_controller.py` — pre_check + post_check + 熔断
  - 测试单笔超限拦截
  - 测试日累计超限拦截
  - 测试连续废单触发熔断
  - 测试自动恢复

- [ ] **步骤 4.2**: 异常场景测试
  - 模拟 QMT 断线 → 验证重连
  - 模拟报单被拒 → 验证废单计数
  - 模拟部分成交 → 验证价格区间撤单
  - 模拟超时 → 验证不猜测状态

### 阶段 5: 盘后清算与报告

- [ ] **步骤 5.1**: 实现清算服务
  - `services/settlement_service.py`
  - 验证数据拉取正确性
  - 验证盈亏计算逻辑
  - 验证报表格式

- [ ] **步骤 5.2**: 配置定时任务
  - APScheduler 配置 15:30 清算
  - 测试定时触发

### 阶段 6: 集成测试与模拟盘验证

- [ ] **步骤 6.1**: 模拟盘全流程测试
  - QMT 模拟盘环境完整走通
  - 多股票多次拆单下单
  - 盘后清算报表验证

- [ ] **步骤 6.2**: 压力测试
  - 连续 100 次拆单+下单
  - 验证内存/数据库稳定性

- [ ] **步骤 6.3**: 实盘小额验证
  - 3 家券商各 1 手小额股票
  - 验证全流程真实性

- [ ] **步骤 6.4**: 正式上线
  - 配置实盘参数
  - 启用全部风控
  - 观察运行 3 个交易日

---

## 14. 前后对比

### 14.1 能力对比

| 能力 | 引入前（手工操作） | 引入后（本系统） |
|------|-------------------|-----------------|
| 多账户下单 | ❌ 逐个登录 QMT 手动下单 | ✅ 一条命令并发 3 路 |
| 资金分配 | ❌ 人工计算各账户买多少股 | ✅ 用户指定比例，各账户独立计算 |
| 下单速度 | 慢 — 手工操作 3~5 分钟 | ✅ 并发下单 < 50ms |
| 不足 1 手处理 | ❌ 手工取整，经常出错 | ✅ 自动向下取整，不足 1 手自动跳过 |
| 订单追踪 | ❌ 手动刷新 QMT 查看 | ✅ 自动追踪至终态，双重确认 |
| 风控 | ❌ 无，全靠人工判断 | ✅ 独立账户熔断，滑点检测 |
| 盘后清算 | ❌ 手动记录 Excel | ✅ 自动汇总 3 家券商报表 |
| 异常处理 | ❌ 发现问题才处理 | ✅ 8 类异常自动检测+校正 |
| 操作审计 | ❌ 无记录 | ✅ 全量审计日志 |

### 14.2 技术指标

| 指标 | 预期值 |
|------|--------|
| 并发下单延迟 | < 50ms（3 路并发总耗时） |
| 单路 API 调用延迟 | < 20ms（miniQMT 本地进程间通信） |
| 订单终态确认延迟 | < 3s（正常市场条件） |
| 资金查询并发延迟 | < 100ms（3 路并发） |
| 拆单计算耗时 | < 1ms（纯内存计算） |
| 支持券商数量 | 设计支持 N 家，当前 3 家 |
| 日内订单处理量 | > 1000 笔 |
| 内存占用 | < 100MB（单进程） |
| 数据库日增 | < 5MB（fund_snapshot + order_log） |
| 清算报表生成 | < 10s |

---

## 15. 后续扩展方向

| 扩展方向 | 实现方式 | 涉及模块 |
|---------|---------|---------|
| 卖出拆单 | SplitEngine 增加按持仓比例分配卖出逻辑 | `core/split_engine.py` |
| Web 管理界面 | 新增 FastAPI 层，提供 REST API | 新建 `api/` 目录 |
| 实时行情展示 | 通过 xtdata 获取行情，WebSocket 推送前端 | `core/` + `api/` |
| 策略交易 | 新增策略引擎，自动触发 TradeCoordinator | 新建 `strategy/` 目录 |
| 多股票批量拆单 | TradeCoordinator 改为接收股票列表，串行/并行执行 | `trade_coordinator.py` |
| 告警通知 | 接入钉钉/微信机器人，风控事件实时推送 | 新建 `utils/notify.py` |
| 两融支持 | 账户类型切换为 CREDIT，API 调用切换为融资融券 | `core/broker_manager.py` |
| 更多券商接入 | accounts.yaml 新增配置块，安装对应 QMT 客户端 | `config/accounts.yaml` |
| 历史分析仪表盘 | 读取 daily_settlement 表做聚合分析 + 可视化 | 新建 `analytics/` |
| 自动打新 | 新增打新模块，盘前自动委托 | 新建 `services/ipo_service.py` |

---

## 16. 检查清单

### 开发前检查

- [ ] Python 3.10+ 已安装
- [ ] xtquant SDK 已安装（从 QMT 安装目录获取）
- [ ] 3 个 QMT 客户端已安装在 Windows 机器上
- [ ] 3 个券商账户已开通 miniQMT 权限
- [ ] 各 QMT 客户端能手动登录正常交易
- [ ] 各 QMT 客户端的 userdata_mini 路径已确认
- [ ] session_id 三者不重复

### 开发中检查

- [ ] 每个 Core 模块有独立的单元测试
- [ ] SplitEngine 覆盖所有边界条件测试
- [ ] RiskController 覆盖熔断+恢复测试
- [ ] OrderTracker 覆盖双重确认+超时测试
- [ ] SQLite 建表 SQL 执行无报错
- [ ] accounts.yaml 已加入 .gitignore
- [ ] .env 已加入 .gitignore
- [ ] trade.log 审计日志格式正确
- [ ] 所有 order_stock() 调用有返回值检查
- [ ] 所有 query_stock_asset() 调用有 None 检查

### 部署前检查

- [ ] 模拟盘全流程测试通过
- [ ] 3 家券商连接测试通过
- [ ] 资金查询返回值正确
- [ ] 拆单结果数学验证正确
- [ ] 日志文件轮转正常
- [ ] 清算报表格式正确

### 实盘切换前检查

- [ ] 风控参数已配置合理值
- [ ] 单笔金额上限已设置
- [ ] 日累计上限已设置
- [ ] 首次实盘用最小金额（1 手低价股）验证
- [ ] 确认 3 家券商都能正常成交
- [ ] 确认清算报表数据与券商 APP 一致
- [ ] 确认熔断机制能正常触发和恢复
- [ ] 制定紧急回滚方案

---

<!-- 全部 5 部分输出完毕 -->
