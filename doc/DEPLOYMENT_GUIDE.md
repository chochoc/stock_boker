# QMT 多账户并发交易系统 — 部署技术方案

## 📋 文档信息

- **创建日期**: 2026-03-16
- **版本**: v1.0
- **关联文档**: `QMT_MULTI_BROKER_TECHNICAL_PLAN.md`（系统设计）、`USER_GUIDE.md`（使用手册）
- **目标**: 将 QMT 多账户并发交易系统从开发环境部署到 Windows 生产交易机，覆盖硬件准备、软件安装、配置、验证、投产、运维全流程

---

## 1. 部署架构

### 1.1 目标拓扑

```
┌─────────────────────────────────────────────────────────────────────────┐
│                      Windows 10/11 交易专用机                           │
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐   │
│  │                    QMT 客户端层（手动登录）                       │   │
│  │                                                                 │   │
│  │  ┌───────────────┐  ┌───────────────┐  ┌───────────────┐      │   │
│  │  │ QMT #1        │  │ QMT #2        │  │ QMT #3        │      │   │
│  │  │ 中信建投       │  │ 华泰证券       │  │ 招商证券       │      │   │
│  │  │ miniQMT 模式  │  │ miniQMT 模式  │  │ miniQMT 模式  │      │   │
│  │  │ session: 101  │  │ session: 102  │  │ session: 103  │      │   │
│  │  │ D:\cjt_qmt\   │  │ E:\ht_qmt\    │  │ F:\zs_qmt\    │      │   │
│  │  └───────┬───────┘  └───────┬───────┘  └───────┬───────┘      │   │
│  │          │ 跨进程通信          │                  │               │   │
│  └──────────┼────────────────────┼──────────────────┼───────────────┘   │
│             │                    │                  │                   │
│  ┌──────────┴────────────────────┴──────────────────┴───────────────┐   │
│  │                   Python 交易系统进程                              │   │
│  │                                                                   │   │
│  │  src/main.py  →  BrokerManager  →  XtQuantTrader × 3             │   │
│  │                                                                   │   │
│  │  ┌────────────┐  ┌────────────┐  ┌────────────┐                 │   │
│  │  │ APScheduler│  │ 健康检查   │  │ loguru     │                 │   │
│  │  │ 15:30 清算 │  │ 每10s心跳  │  │ 4通道日志  │                 │   │
│  │  │ 00:00 重置 │  │ 断线重连   │  │ 文件轮转   │                 │   │
│  │  └────────────┘  └────────────┘  └────────────┘                 │   │
│  └───────────────────────────────────────────────────────────────────┘   │
│                                                                         │
│  ┌───────────────────────────────┐  ┌─────────────────────────────┐   │
│  │ data/trade.db (SQLite WAL)    │  │ logs/ (app/error/trade/     │   │
│  │ 6张表 · 自动备份              │  │        settlement)          │   │
│  └───────────────────────────────┘  └─────────────────────────────┘   │
│                                                                         │
│  ┌───────────────────────────────────────────────────────────────────┐   │
│  │ NSSM 服务管理 — 开机自启、崩溃自动重启、日志重定向                  │   │
│  └───────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────┘
              │                    │                    │
              ▼                    ▼                    ▼
      ┌──────────────┐   ┌──────────────┐   ┌──────────────┐
      │  券商柜台      │   │  上交所       │   │  深交所       │
      └──────────────┘   └──────────────┘   └──────────────┘
```

### 1.2 部署模式

| 项目 | 选型 | 说明 |
|------|------|------|
| 操作系统 | Windows 10/11 专业版 | QMT 客户端仅支持 Windows |
| Python 运行方式 | NSSM 注册为 Windows 服务 | 开机自启、崩溃自动重启 |
| QMT 客户端 | 开机自启 + miniQMT 模式 | 通过 Windows 启动文件夹实现 |
| 数据库 | SQLite 嵌入式 | 零额外部署，单文件 |
| 网络 | 有线宽带 + 券商 VPN（如需） | 低延迟稳定连接 |
| 备份 | 每日自动备份 trade.db | Windows 计划任务 |
| 监控 | 日志 + 风控事件 | loguru 文件轮转 |

---

## 2. 硬件要求

### 2.1 最低配置

| 项目 | 最低要求 | 推荐配置 |
|------|---------|---------|
| CPU | Intel i5 / AMD Ryzen 5 | Intel i7 / AMD Ryzen 7 |
| 内存 | 8 GB | 16 GB |
| 硬盘 | 256 GB SSD | 512 GB SSD（系统盘）+ HDD（数据盘） |
| 网络 | 100 Mbps 有线宽带 | 千兆有线 + UPS 不间断电源 |
| 显示器 | 1 台（初始配置用） | 可选：部署完成后可 Remote Desktop 远程管理 |

### 2.2 资源占用估算

| 资源 | QMT × 3 | Python 交易系统 | 合计 |
|------|---------|----------------|------|
| 内存 | ~1.5 GB（每个 ~500 MB） | < 100 MB | ~1.6 GB |
| CPU | 低（空闲时 < 1%） | 低（交易时瞬间 < 5%） | < 6% |
| 磁盘 I/O | 低 | 低（SQLite WAL 写入 < 5 MB/日） | 低 |
| 网络 | 行情推送 ~50 KB/s | 委托指令 < 1 KB/次 | < 100 KB/s |

---

## 3. 软件清单

### 3.1 必装软件

| # | 软件 | 版本 | 用途 | 获取方式 |
|---|------|------|------|---------|
| 1 | Windows 10/11 | 专业版 | 操作系统 | — |
| 2 | Python | 3.9+ | 交易系统运行时 | https://www.python.org/downloads/ |
| 3 | QMT 客户端 ×3 | 各券商最新版 | miniQMT 交易通道 | 向券商申请后下载 |
| 4 | xtquant SDK | 随 QMT 版本 | Python 交易 API | QMT 安装目录内复制 |
| 5 | NSSM | 2.24+ | 将 Python 注册为 Windows 服务 | https://nssm.cc/download |
| 6 | Git | 最新版 | 代码部署与版本管理 | https://git-scm.com/ |

### 3.2 Python 依赖

```
pydantic>=2.0,<3.0
pydantic-settings>=2.0,<3.0
loguru>=0.7,<1.0
APScheduler>=3.10,<4.0
PyYAML>=6.0,<7.0
eval_type_backport>=0.2.0
```

### 3.3 券商 QMT 客户端获取

QMT 不公开下载，需通过券商渠道获取：

| 券商 | 申请方式 | 典型资产门槛 | 注意事项 |
|------|---------|-------------|---------|
| 中信建投 | 联系客户经理或在 APP 中申请"量化交易" | 因营业部而异 | 需签署量化交易补充协议 |
| 华泰证券 | "涨乐财富通" APP → 量化交易 → 申请 QMT | 因营业部而异 | 华泰同时支持 QMT 和 PTrade |
| 招商证券 | 联系客户经理申请 miniQMT 权限 | 因营业部而异 | 需开通独立 miniQMT 权限 |

> **关键**: 申请时明确要求开通 **miniQMT 极速交易模式**。普通 QMT 仅内置策略，无法被外部 Python 程序连接。

---

## 4. 目录规划

### 4.1 生产环境目录结构

```
C:\Trading\                         ← 交易系统根目录
├── Stock\                          ← 项目代码（从 Git 克隆）
│   ├── src\                        ← 源码
│   │   ├── config\
│   │   ├── core\
│   │   ├── models\
│   │   ├── repositories\
│   │   ├── services\
│   │   ├── utils\
│   │   ├── main.py
│   │   └── trade_coordinator.py
│   ├── config\
│   │   └── accounts.yaml           ← ★ 生产券商配置（不入 Git）
│   ├── data\
│   │   └── trade.db                ← SQLite 数据库（自动创建）
│   ├── logs\                       ← 日志目录（自动创建）
│   │   ├── app.log
│   │   ├── error.log
│   │   ├── trade.log
│   │   └── settlement.log
│   ├── .env                        ← ★ 生产环境变量（不入 Git）
│   ├── init_db.py
│   └── requirements.txt
│
├── backup\                         ← 数据库每日备份
│   ├── trade_20260316.db
│   └── trade_20260315.db
│
├── scripts\                        ← 运维脚本
│   ├── start_qmt.bat               ← 批量启动 QMT 客户端
│   ├── backup_db.bat               ← 数据库备份脚本
│   └── install_service.bat         ← NSSM 服务注册脚本
│
└── tools\
    └── nssm.exe                    ← NSSM 服务管理工具
```

### 4.2 QMT 安装路径规划

每家券商独占一个盘符/目录，避免路径冲突：

| 券商 | 安装路径 | userdata_mini 路径 |
|------|---------|-------------------|
| 中信建投 | `D:\中信建投QMT\` | `D:\中信建投QMT\userdata_mini` |
| 华泰证券 | `E:\华泰QMT\` | `E:\华泰QMT\userdata_mini` |
| 招商证券 | `F:\招商QMT\` | `F:\招商QMT\userdata_mini` |

> 如果只有 C 盘，可使用 `C:\QMT_CJT\`、`C:\QMT_HT\`、`C:\QMT_ZS\` 区分。

---

## 5. 部署执行步骤

### 阶段 1: 操作系统与基础环境（约 1 小时）

#### 步骤 1.1: Windows 初始化

```
- [ ] 安装 Windows 10/11 专业版（如果是新机器）
- [ ] 启用 Windows 自动更新，完成首次更新重启
- [ ] 关闭 Windows Defender 实时保护对交易目录的扫描（避免 I/O 延迟）
      → 设置 → Windows 安全中心 → 病毒防护 → 排除项 → 添加 C:\Trading\
- [ ] 关闭 Windows 自动休眠和屏幕关闭
      → 设置 → 系统 → 电源 → 屏幕和睡眠 → 全部设为"从不"
- [ ] 启用 Remote Desktop（用于远程管理）
      → 设置 → 系统 → 远程桌面 → 开启
- [ ] 设置自动登录（交易机需开机后自动进入桌面，QMT 才能启动）
      → 运行 netplwiz → 取消勾选"要使用本计算机，用户必须输入用户名和密码"
```

#### 步骤 1.2: 安装 Python

```bash
# 下载 Python 3.9+ 安装包（Windows installer 64-bit）
# 安装时勾选: ☑ Add Python to PATH   ☑ Install for all users

# 验证
python --version
# Python 3.9.x

pip --version
# pip 2x.x.x
```

#### 步骤 1.3: 安装 Git

```bash
# 下载安装 Git for Windows
# https://git-scm.com/download/win
# 安装时默认选项即可

# 验证
git --version
```

#### 步骤 1.4: 创建目录结构

```bash
mkdir C:\Trading
mkdir C:\Trading\backup
mkdir C:\Trading\scripts
mkdir C:\Trading\tools
```

---

### 阶段 2: 安装 QMT 客户端（约 2 小时）

#### 步骤 2.1: 安装 3 个 QMT 客户端

```
- [ ] 从中信建投官网/客户经理处获取 QMT 安装包
      → 安装到 D:\中信建投QMT\
      → 首次启动，登录中信建投账号
      → 确认能正常看到行情和持仓

- [ ] 从华泰证券官网获取 QMT 安装包
      → 安装到 E:\华泰QMT\
      → 首次启动，登录华泰账号
      → 确认能正常看到行情和持仓

- [ ] 从招商证券获取 QMT 安装包
      → 安装到 F:\招商QMT\
      → 首次启动，登录招商账号
      → 确认能正常看到行情和持仓
```

#### 步骤 2.2: 开启 miniQMT 模式

每个 QMT 客户端都需要切换到 miniQMT 模式：

```
- [ ] 中信建投 QMT:
      1. 正常登录 QMT 客户端
      2. 菜单栏 → 工具 → 极速模式 / miniQMT（各版本菜单位置可能不同）
      3. 或直接运行 QMT 安装目录下的 xtmini.exe
      4. 登录成功后最小化到系统托盘
      5. 确认 D:\中信建投QMT\userdata_mini 目录已生成

- [ ] 华泰证券 QMT: （同上流程）
      确认 E:\华泰QMT\userdata_mini 目录已生成

- [ ] 招商证券 QMT: （同上流程）
      确认 F:\招商QMT\userdata_mini 目录已生成
```

**验证 miniQMT 就绪的标志：**
1. 系统托盘有 QMT 图标
2. `userdata_mini` 目录存在且非空
3. 目录下有 `.session` 或类似会话文件

#### 步骤 2.3: 安装 xtquant SDK

xtquant 不在 PyPI 上，需从 QMT 安装目录手动复制：

```bash
# 找到 xtquant 所在位置（任一 QMT 安装目录中都有）
dir "D:\中信建投QMT\Lib\site-packages\xtquant"

# 复制到 Python 的 site-packages
xcopy /E /I "D:\中信建投QMT\Lib\site-packages\xtquant" ^
    "C:\Users\<用户名>\AppData\Local\Programs\Python\PythonXX\Lib\site-packages\xtquant"

# 验证
python -c "from xtquant.xttrader import XtQuantTrader; print('xtquant OK')"
```

> **注意**: 不同券商 QMT 的 xtquant 版本可能略有差异，建议使用最新版本的那个。

#### 步骤 2.4: 配置 QMT 开机自启

创建批处理脚本 `C:\Trading\scripts\start_qmt.bat`：

```bat
@echo off
echo 正在启动 QMT 客户端...

start "" "D:\中信建投QMT\xtmini.exe"
timeout /t 10 /nobreak > nul

start "" "E:\华泰QMT\xtmini.exe"
timeout /t 10 /nobreak > nul

start "" "F:\招商QMT\xtmini.exe"
timeout /t 10 /nobreak > nul

echo QMT 客户端启动完成
```

将此脚本的快捷方式放入 Windows 启动文件夹：
```bash
# 打开启动文件夹
shell:startup
# 将 start_qmt.bat 的快捷方式粘贴到此处
```

> **重要**: QMT 客户端首次登录需输入账号密码。部分券商支持自动登录/记住密码，请在首次手动登录时勾选。如果重启后 QMT 未自动登录，需在 bat 中加入自动登录参数（因券商而异）。

---

### 阶段 3: 部署交易系统代码（约 30 分钟）

#### 步骤 3.1: 克隆代码

```bash
cd C:\Trading
git clone <仓库地址> Stock
cd Stock
```

#### 步骤 3.2: 安装 Python 依赖

```bash
cd C:\Trading\Stock
pip install -r requirements.txt
```

验证：
```bash
python -c "import pydantic; import loguru; import apscheduler; import yaml; print('依赖安装成功')"
```

#### 步骤 3.3: 配置 .env

```bash
copy .env.example .env
```

编辑 `.env`，修改为生产配置：

```bash
# ==================== 关键修改项 ====================

# 切换为生产环境
ENV=production

# 日志级别调高（减少输出量）
LOG_LEVEL=INFO

# 其他保持默认即可
```

#### 步骤 3.4: 配置 accounts.yaml

```bash
copy config\accounts.yaml.example config\accounts.yaml
```

> 如果没有 `.example` 文件，直接编辑 `config\accounts.yaml`。

编辑 `config\accounts.yaml`，填入**真实**券商信息：

```yaml
brokers:
  - broker_id: "cjt"
    broker_name: "中信建投"
    account_id: "<你的中信建投资金账号>"        # ★ 真实账号
    account_type: "STOCK"
    qmt_path: "D:\\中信建投QMT\\userdata_mini"  # ★ 真实路径
    session_id: 101
    is_active: true
    risk:
      max_single_amount: 500000.0        # 按实际调整
      max_daily_amount: 5000000.0
      max_consecutive_rejects: 3
      max_slippage_rate: 0.02
      slippage_action: "cancel"
      circuit_break_duration: 1800
      auto_recover: true
      max_daily_fuses: 3
      allow_pre_market: false
      trading_start: "09:30"
      trading_end: "14:57"

  - broker_id: "ht"
    broker_name: "华泰证券"
    account_id: "<你的华泰资金账号>"              # ★ 真实账号
    account_type: "STOCK"
    qmt_path: "E:\\华泰QMT\\userdata_mini"       # ★ 真实路径
    session_id: 102
    is_active: true
    risk:
      max_single_amount: 500000.0
      max_daily_amount: 5000000.0
      max_consecutive_rejects: 3
      max_slippage_rate: 0.02
      slippage_action: "cancel"
      circuit_break_duration: 1800
      auto_recover: true
      max_daily_fuses: 3
      allow_pre_market: false
      trading_start: "09:30"
      trading_end: "14:57"

  - broker_id: "zs"
    broker_name: "招商证券"
    account_id: "<你的招商资金账号>"              # ★ 真实账号
    account_type: "STOCK"
    qmt_path: "F:\\招商QMT\\userdata_mini"       # ★ 真实路径
    session_id: 103
    is_active: true
    risk:
      max_single_amount: 300000.0
      max_daily_amount: 3000000.0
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

#### 步骤 3.5: 初始化数据库

```bash
cd C:\Trading\Stock
python init_db.py
```

预期输出：
```
开始初始化数据库...
数据库已创建: data/trade.db (WAL 模式)
6 张表创建完成
券商种子数据已写入
数据库初始化完成 ✅
```

验证：
```bash
# 确认数据库文件已创建
dir data\trade.db
```

---

### 阶段 4: 连接验证（约 30 分钟）

#### 步骤 4.1: 确认 QMT 客户端运行中

```
- [ ] 系统托盘确认 3 个 QMT 图标都在
- [ ] 每个 QMT 的 userdata_mini 目录存在
```

#### 步骤 4.2: 首次启动系统（状态查看模式）

```bash
cd C:\Trading\Stock
python -m src.main
```

预期输出：
```
🚀 QMT 多账户并发交易系统启动 (env=production)
📦 数据库初始化完成
🛡️ 风控初始化完成: 3 个账户
✅ 中信建投 (cjt) 连接成功, session=101
✅ 华泰证券 (ht) 连接成功, session=102
✅ 招商证券 (zs) 连接成功, session=103
券商连接完成: 3/3 成功 — ['cjt', 'ht', 'zs']
💰 资金查询完成: cjt=¥xxx, ht=¥xxx, zs=¥xxx

环境: production
已连接券商: ['cjt', 'ht', 'zs']
资金快照: 3 个
  cjt: 可用=¥xxx, 总资产=¥xxx
  ht:  可用=¥xxx, 总资产=¥xxx
  zs:  可用=¥xxx, 总资产=¥xxx
```

**异常排查清单:**

| 现象 | 排查步骤 |
|------|---------|
| `xtquant SDK 未安装` | `python -c "import xtquant"` 验证是否在 site-packages |
| `连接失败: connect() 返回非0` | 确认 QMT 已登录且处于 miniQMT 模式 |
| `未找到券商配置` | 检查 `accounts.yaml` 的 `broker_id` 拼写 |
| `qmt_path 路径错误` | 确认 `userdata_mini` 目录存在且路径用 `\\` 双反斜杠 |
| `session_id 冲突` | 确认 3 个券商的 `session_id` 互不相同 |
| 资金查询返回 0 | QMT 可能还在加载中，等待 30 秒后重试 |

#### 步骤 4.3: 资金查询验证

对比系统显示的资金与手机券商 APP 中的可用资金，确认一致：

```
- [ ] 中信建投: 系统显示 ¥_____ vs APP 显示 ¥_____ → 一致 ☐
- [ ] 华泰证券: 系统显示 ¥_____ vs APP 显示 ¥_____ → 一致 ☐
- [ ] 招商证券: 系统显示 ¥_____ vs APP 显示 ¥_____ → 一致 ☐
```

---

### 阶段 5: 模拟盘验证（约 1-2 小时）

> **如果券商支持 QMT 模拟盘**，建议先在模拟盘完成全流程验证。如果不支持，跳到阶段 6 的实盘小额验证。

#### 步骤 5.1: 模拟盘买入测试

```bash
# 各账户用 1% 资金买入低价股
python -m src.main trade --stock 601398.SH --price 5.00 --percentage 0.01
```

验证清单：
```
- [ ] 3 路委托均成功提交（order_id > 0）
- [ ] 终态确认正常（SUCCEEDED 或其他合理终态）
- [ ] trade.log 审计日志记录正确
- [ ] order_log 表数据已写入
```

#### 步骤 5.2: 模拟盘撤单测试

```bash
# 以极低价格下单（不会成交），然后撤单
python -m src.main trade --stock 601398.SH --price 0.01 --percentage 0.01
# 立即撤单
python -m src.main cancel
```

#### 步骤 5.3: 模拟盘清算测试

```bash
python -m src.main settle
```

验证清算报告内容是否与实际持仓一致。

---

### 阶段 6: 实盘小额验证（约 1 个交易日）

#### 步骤 6.1: 最小金额买入

在交易时间内（09:30-14:57），选择**最低价股票**、**最小比例**执行：

```bash
# 选择 1-2 元的低价股，每账户用 1% 资金（确保只买 1 手 = 100 股）
python -m src.main trade --stock 601398.SH --price <当前价> --percentage 0.01
```

验证清单：
```
- [ ] 终端输出: 每个 broker 的 order_id、status、traded 信息
- [ ] 审计日志: logs/trade.log 记录完整
- [ ] 数据库: data/trade.db → order_log 表有记录
- [ ] 手机 APP: 3 家券商 APP 均能看到对应的成交记录
- [ ] 金额核对: 成交金额与系统记录一致
- [ ] 滑点: slippage 在合理范围内（< 2%）
```

#### 步骤 6.2: 盘后清算验证

等到 15:30 或手动执行：

```bash
python -m src.main settle
```

```
- [ ] 清算报告中的持仓与手机 APP 一致
- [ ] 资金数据与手机 APP 一致
- [ ] daily_settlement 表已写入
- [ ] position 表已写入
```

#### 步骤 6.3: 连续运行验证

```bash
# 启动常驻模式运行 1 个完整交易日
python -m src.main serve
```

```
- [ ] 系统稳定运行 > 6 小时无崩溃
- [ ] 15:30 自动清算触发成功
- [ ] 健康检查无异常断线
- [ ] 内存占用稳定（无泄漏）
- [ ] 日志文件正常轮转
```

---

### 阶段 7: 注册 Windows 服务（约 30 分钟）

#### 步骤 7.1: 下载 NSSM

```bash
# 将 nssm.exe 放到 C:\Trading\tools\
# 下载地址: https://nssm.cc/download
```

#### 步骤 7.2: 创建服务注册脚本

创建 `C:\Trading\scripts\install_service.bat`：

```bat
@echo off
echo 正在注册 QMT 交易系统服务...

C:\Trading\tools\nssm.exe install QMT_Trading ^
    "C:\Users\<用户名>\AppData\Local\Programs\Python\PythonXX\python.exe" ^
    "-m src.main serve"

C:\Trading\tools\nssm.exe set QMT_Trading AppDirectory "C:\Trading\Stock"
C:\Trading\tools\nssm.exe set QMT_Trading DisplayName "QMT Multi-Broker Trading System"
C:\Trading\tools\nssm.exe set QMT_Trading Description "QMT 多账户并发交易系统"
C:\Trading\tools\nssm.exe set QMT_Trading Start SERVICE_DELAYED_AUTO_START
C:\Trading\tools\nssm.exe set QMT_Trading AppStdout "C:\Trading\Stock\logs\service_stdout.log"
C:\Trading\tools\nssm.exe set QMT_Trading AppStderr "C:\Trading\Stock\logs\service_stderr.log"
C:\Trading\tools\nssm.exe set QMT_Trading AppRotateFiles 1
C:\Trading\tools\nssm.exe set QMT_Trading AppRotateBytes 10485760
C:\Trading\tools\nssm.exe set QMT_Trading AppRestartDelay 30000

echo 服务注册完成
echo 启动服务: nssm start QMT_Trading
echo 停止服务: nssm stop QMT_Trading
echo 查看状态: nssm status QMT_Trading
echo 删除服务: nssm remove QMT_Trading confirm
```

> **注意**: 将 `<用户名>` 和 `PythonXX` 替换为实际值。

#### 步骤 7.3: 注册并启动服务

```bash
# 以管理员身份运行
C:\Trading\scripts\install_service.bat

# 启动服务
C:\Trading\tools\nssm.exe start QMT_Trading

# 验证服务状态
C:\Trading\tools\nssm.exe status QMT_Trading
# 输出: SERVICE_RUNNING
```

#### 步骤 7.4: 服务启动顺序保障

由于 Python 交易系统依赖 QMT 客户端，启动顺序必须是：

```
开机 → Windows 自动登录 → start_qmt.bat (启动文件夹) → QMT 登录 → 等待 60s → NSSM 启动 Python 服务
```

NSSM 的 `SERVICE_DELAYED_AUTO_START` 会在系统启动后延迟约 2 分钟启动，通常足够 QMT 完成加载。如果仍有时序问题，可以在 `src/main.py` 的 `connect_all()` 中依赖指数退避重连来自动等待 QMT 就绪。

---

### 阶段 8: 配置自动备份（约 15 分钟）

#### 步骤 8.1: 创建备份脚本

创建 `C:\Trading\scripts\backup_db.bat`：

```bat
@echo off
set BACKUP_DIR=C:\Trading\backup
set DB_FILE=C:\Trading\Stock\data\trade.db
set DATE=%date:~0,4%%date:~5,2%%date:~8,2%

copy "%DB_FILE%" "%BACKUP_DIR%\trade_%DATE%.db"

:: 清理 30 天前的备份
forfiles /p "%BACKUP_DIR%" /m "trade_*.db" /d -30 /c "cmd /c del @path" 2>nul

echo 备份完成: trade_%DATE%.db
```

#### 步骤 8.2: 配置 Windows 计划任务

```bash
# 以管理员身份运行
schtasks /create /tn "QMT_DB_Backup" /tr "C:\Trading\scripts\backup_db.bat" ^
    /sc daily /st 16:00 /ru SYSTEM
```

每日 16:00（盘后清算完成后）自动备份数据库。

---

## 6. 安全加固

### 6.1 文件权限

| 文件/目录 | 权限要求 |
|----------|---------|
| `config/accounts.yaml` | 仅当前用户读写，不入 Git |
| `.env` | 仅当前用户读写，不入 Git |
| `data/trade.db` | 仅当前用户和 SYSTEM 读写 |
| `logs/` | 仅当前用户和 SYSTEM 读写 |

### 6.2 网络安全

```
- [ ] 交易机仅安装必要软件，不安装无关程序
- [ ] 启用 Windows 防火墙，仅开放 Remote Desktop 端口
- [ ] 如使用券商 VPN，确保 VPN 稳定自动重连
- [ ] 不在交易机上浏览网页或收发邮件
```

### 6.3 敏感信息保护

`.gitignore` 已配置排除以下文件：
```
.env                    # 环境变量（数据库路径等）
config/accounts.yaml    # 券商账号信息
data/                   # 交易数据库
logs/                   # 日志文件
```

---

## 7. 运维手册

### 7.1 日常操作

| 操作 | 命令 |
|------|------|
| 查看服务状态 | `nssm status QMT_Trading` |
| 停止服务 | `nssm stop QMT_Trading` |
| 启动服务 | `nssm start QMT_Trading` |
| 重启服务 | `nssm restart QMT_Trading` |
| 手动执行交易 | `python -m src.main trade --stock XXX --price X --percentage X` |
| 撤销所有委托 | `python -m src.main cancel` |
| 手动清算 | `python -m src.main settle` |
| 查看实时日志 | `type logs\app.log` 或 PowerShell: `Get-Content logs\app.log -Tail 50 -Wait` |

### 7.2 定时任务清单

| 任务 | 触发时间 | 执行者 | 说明 |
|------|---------|--------|------|
| QMT 客户端启动 | 开机 | Windows 启动文件夹 | `start_qmt.bat` |
| 交易系统启动 | 开机后延迟 2 分钟 | NSSM 服务 | `python -m src.main serve` |
| 盘后清算 | 每交易日 15:30 | APScheduler | `settlement_service.run_daily_settlement()` |
| 风控日重置 | 每日 00:00 | APScheduler | `risk_controller.reset_daily()` |
| 数据清理 | 每日 03:00 | APScheduler | 清理 30 天前 fund_snapshot |
| 数据库备份 | 每日 16:00 | Windows 计划任务 | `backup_db.bat` |

### 7.3 监控与告警

| 监控项 | 检测方式 | 阈值 |
|--------|---------|------|
| 券商连接状态 | 健康检查线程（每 10s） | 心跳失败 → 自动重连 |
| 连续废单 | `risk_controller.post_check()` | ≥ 3 次 → 账户熔断 |
| 滑点异常 | `risk_controller.post_check()` | > 2% → 记录风控事件 |
| 追踪超时 | `order_tracker` | > 60s → 记录 CRITICAL 事件 |
| 资金异常波动 | `fund_monitor._validate_snapshot()` | > 10% → 告警日志 |
| 服务崩溃 | NSSM | 自动在 30s 后重启 |
| 磁盘空间 | 手动检查（每周） | < 10 GB 时清理旧日志/备份 |

### 7.4 故障恢复

| 故障场景 | 恢复步骤 |
|---------|---------|
| Python 服务崩溃 | NSSM 自动重启（30s 延迟）。如持续崩溃 → 检查 `logs/service_stderr.log` |
| QMT 客户端崩溃 | 手动重启对应 QMT 客户端，Python 健康检查会在 10s 内检测到并自动重连 |
| 交易机断电重启 | 开机 → 自动登录 → QMT 自启 → NSSM 服务自启。全自动恢复 |
| 网络断线 | QMT 客户端自带断线重连。Python 侧检测到断线后指数退避重连 |
| 数据库损坏 | 停止服务 → 从 `backup/` 恢复最近的 `trade_YYYYMMDD.db` → 重启 |
| 误下单 | 立即执行 `python -m src.main cancel` 撤销所有进行中委托 |
| 所有账户熔断 | 等待自动恢复（默认 30 分钟），或次日 00:00 自动重置。紧急情况手动重启服务 |

### 7.5 代码更新

```bash
# 停止服务
nssm stop QMT_Trading

# 拉取最新代码
cd C:\Trading\Stock
git pull

# 安装新增依赖（如有）
pip install -r requirements.txt

# 启动服务
nssm start QMT_Trading
```

---

## 8. 部署检查清单

### 完整打勾清单

```
阶段 1: 基础环境
  - [ ] Windows 专业版已安装
  - [ ] 自动休眠已关闭
  - [ ] 自动登录已配置
  - [ ] Remote Desktop 已开启
  - [ ] Python 3.9+ 已安装并在 PATH 中
  - [ ] Git 已安装

阶段 2: QMT 客户端
  - [ ] 中信建投 QMT 已安装、已登录、miniQMT 模式
  - [ ] 华泰证券 QMT 已安装、已登录、miniQMT 模式
  - [ ] 招商证券 QMT 已安装、已登录、miniQMT 模式
  - [ ] 3 个 userdata_mini 目录已确认存在
  - [ ] xtquant SDK 已复制到 Python site-packages
  - [ ] QMT 开机自启脚本已配置

阶段 3: 交易系统
  - [ ] 代码已克隆到 C:\Trading\Stock
  - [ ] pip install -r requirements.txt 成功
  - [ ] .env 已配置（ENV=production）
  - [ ] accounts.yaml 已填入真实券商信息
  - [ ] 3 个 session_id 互不重复
  - [ ] python init_db.py 成功
  - [ ] data/trade.db 已生成

阶段 4: 连接验证
  - [ ] python -m src.main 显示 3/3 连接成功
  - [ ] 资金查询结果与手机 APP 一致
  - [ ] logs/ 目录下日志文件已生成

阶段 5: 模拟盘验证（如有）
  - [ ] 买入委托成功提交并确认终态
  - [ ] 撤单流程测试通过
  - [ ] 清算报告数据正确

阶段 6: 实盘小额验证
  - [ ] 最小金额买入成功（3 家券商各 1 手）
  - [ ] 成交记录与手机 APP 一致
  - [ ] 盘后清算报告正确
  - [ ] 连续运行 1 个交易日无崩溃

阶段 7: 服务注册
  - [ ] NSSM 已安装
  - [ ] QMT_Trading 服务已注册
  - [ ] 服务启动后状态为 SERVICE_RUNNING
  - [ ] 服务停止/启动/重启命令正常

阶段 8: 自动备份
  - [ ] backup_db.bat 手动执行成功
  - [ ] Windows 计划任务已配置
  - [ ] backup/ 目录有备份文件

安全加固
  - [ ] .env 和 accounts.yaml 不在 Git 中
  - [ ] 交易机防火墙已开启
  - [ ] 无关软件已卸载
```

---

## 9. 回滚方案

| 场景 | 回滚方案 | 预计恢复时间 |
|------|---------|-------------|
| 代码缺陷 | `git revert HEAD` + `nssm restart QMT_Trading` | < 5 分钟 |
| 数据库异常 | `nssm stop` → 复制 `backup/trade_最新.db` 到 `data/trade.db` → `nssm start` | < 5 分钟 |
| 误下单 | `python -m src.main cancel` 撤销所有进行中委托 | < 1 分钟 |
| 单券商通道故障 | `accounts.yaml` 中设该券商 `is_active: false` → `nssm restart` | < 2 分钟 |
| 全部不可用 | `nssm stop` 停止系统，手动登录各券商 APP 操作 | 即时 |
| 交易机硬件故障 | 备用机部署（提前准备好相同环境） | < 2 小时 |
