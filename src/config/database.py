"""
SQLite 数据库管理模块
职责：
1. 创建和管理 SQLite 连接（WAL 模式）
2. 提供线程安全的连接获取/释放
3. 建表初始化
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from loguru import logger


# ==================== 建表 SQL ====================

_CREATE_TABLES_SQL = """
-- 1. broker_account — 券商账户表
CREATE TABLE IF NOT EXISTS broker_account (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id               TEXT NOT NULL UNIQUE
        CHECK(broker_id IN ('cjt', 'ht', 'zs')),
    broker_name             TEXT NOT NULL
        CHECK(broker_name IN ('中信建投', '华泰证券', '招商证券')),
    account_id              TEXT NOT NULL
        CHECK(length(account_id) > 0),
    account_type            TEXT NOT NULL DEFAULT 'STOCK'
        CHECK(account_type IN ('STOCK', 'CREDIT')),

    qmt_path                TEXT NOT NULL
        CHECK(length(qmt_path) > 0),
    session_id              INTEGER NOT NULL
        CHECK(session_id > 0),

    status                  TEXT NOT NULL DEFAULT 'disconnected'
        CHECK(status IN ('connected', 'disconnected', 'connecting', 'error', 'fused')),
    last_connected_at       TEXT DEFAULT NULL,
    last_error              TEXT DEFAULT NULL,
    reconnect_count         INTEGER NOT NULL DEFAULT 0,

    max_single_amount       REAL NOT NULL DEFAULT 500000.0
        CHECK(max_single_amount > 0),
    max_daily_amount        REAL NOT NULL DEFAULT 5000000.0
        CHECK(max_daily_amount > 0),
    max_consecutive_rejects INTEGER NOT NULL DEFAULT 3
        CHECK(max_consecutive_rejects > 0),
    max_slippage_rate       REAL NOT NULL DEFAULT 0.02
        CHECK(max_slippage_rate > 0 AND max_slippage_rate < 1),
    circuit_break_duration  INTEGER NOT NULL DEFAULT 1800
        CHECK(circuit_break_duration > 0),

    is_active               INTEGER NOT NULL DEFAULT 1
        CHECK(is_active IN (0, 1)),
    note                    TEXT DEFAULT NULL,

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    UNIQUE(account_id, broker_id)
);

CREATE INDEX IF NOT EXISTS idx_broker_account_status ON broker_account(status);
CREATE INDEX IF NOT EXISTS idx_broker_account_active ON broker_account(is_active);

-- 2. fund_snapshot — 资金快照表
CREATE TABLE IF NOT EXISTS fund_snapshot (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id               TEXT NOT NULL,

    cash                    REAL NOT NULL,
    frozen_cash             REAL NOT NULL DEFAULT 0.0,
    market_value            REAL NOT NULL DEFAULT 0.0,
    total_asset             REAL NOT NULL DEFAULT 0.0,

    snapshot_time           TEXT NOT NULL,
    query_latency_ms        REAL DEFAULT NULL,
    is_valid                INTEGER NOT NULL DEFAULT 1
        CHECK(is_valid IN (0, 1)),
    invalid_reason          TEXT DEFAULT NULL,

    prev_cash               REAL DEFAULT NULL,
    cash_change_rate        REAL DEFAULT NULL,

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

CREATE INDEX IF NOT EXISTS idx_fund_snapshot_broker_time ON fund_snapshot(broker_id, snapshot_time);
CREATE INDEX IF NOT EXISTS idx_fund_snapshot_valid ON fund_snapshot(is_valid);
CREATE INDEX IF NOT EXISTS idx_fund_snapshot_created ON fund_snapshot(created_at);

-- 3. order_log — 委托记录表
CREATE TABLE IF NOT EXISTS order_log (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    broker_id               TEXT NOT NULL,
    request_id              TEXT DEFAULT NULL,

    order_id                INTEGER NOT NULL,
    order_sysid             TEXT DEFAULT NULL,

    stock_code              TEXT NOT NULL
        CHECK(length(stock_code) > 0),
    direction               TEXT NOT NULL
        CHECK(direction IN ('BUY', 'SELL')),

    order_price             REAL NOT NULL
        CHECK(order_price > 0),
    order_volume            INTEGER NOT NULL
        CHECK(order_volume > 0 AND order_volume % 100 = 0),

    traded_volume           INTEGER NOT NULL DEFAULT 0
        CHECK(traded_volume >= 0),
    traded_price            REAL NOT NULL DEFAULT 0.0
        CHECK(traded_price >= 0),
    traded_amount           REAL NOT NULL DEFAULT 0.0
        CHECK(traded_amount >= 0),

    status                  INTEGER NOT NULL
        CHECK(status BETWEEN 0 AND 9),
    status_name             TEXT NOT NULL DEFAULT '',
    reject_reason           TEXT DEFAULT NULL,

    slippage                REAL DEFAULT NULL,
    slippage_amount         REAL DEFAULT NULL,

    buy_percentage          REAL DEFAULT NULL,
    invest_amount           REAL DEFAULT NULL,
    allocated_volume        INTEGER DEFAULT NULL,

    submit_time             TEXT DEFAULT NULL,
    first_deal_time         TEXT DEFAULT NULL,
    terminal_time           TEXT DEFAULT NULL,
    tracking_duration_ms    REAL DEFAULT NULL,

    confirmed_by            TEXT DEFAULT NULL
        CHECK(confirmed_by IS NULL OR confirmed_by IN ('callback', 'polling', 'both')),

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

CREATE INDEX IF NOT EXISTS idx_order_log_broker ON order_log(broker_id);
CREATE INDEX IF NOT EXISTS idx_order_log_request ON order_log(request_id);
CREATE INDEX IF NOT EXISTS idx_order_log_stock ON order_log(stock_code);
CREATE INDEX IF NOT EXISTS idx_order_log_status ON order_log(status);
CREATE INDEX IF NOT EXISTS idx_order_log_submit_time ON order_log(submit_time);
CREATE UNIQUE INDEX IF NOT EXISTS idx_order_log_broker_order ON order_log(broker_id, order_id);

-- 4. position — 持仓表
CREATE TABLE IF NOT EXISTS position (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    broker_id               TEXT NOT NULL,
    trade_date              TEXT NOT NULL
        CHECK(length(trade_date) = 10),

    stock_code              TEXT NOT NULL,
    stock_name              TEXT DEFAULT NULL,

    volume                  INTEGER NOT NULL
        CHECK(volume >= 0),
    can_use_volume          INTEGER NOT NULL DEFAULT 0
        CHECK(can_use_volume >= 0),
    frozen_volume           INTEGER NOT NULL DEFAULT 0
        CHECK(frozen_volume >= 0),

    open_price              REAL NOT NULL
        CHECK(open_price > 0),
    market_price            REAL NOT NULL
        CHECK(market_price > 0),
    market_value            REAL NOT NULL,

    profit_loss             REAL NOT NULL DEFAULT 0.0,
    profit_loss_rate        REAL NOT NULL DEFAULT 0.0,

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    UNIQUE(broker_id, trade_date, stock_code),
    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

CREATE INDEX IF NOT EXISTS idx_position_broker_date ON position(broker_id, trade_date);
CREATE INDEX IF NOT EXISTS idx_position_stock ON position(stock_code);
CREATE INDEX IF NOT EXISTS idx_position_date ON position(trade_date);

-- 5. daily_settlement — 盘后清算表
CREATE TABLE IF NOT EXISTS daily_settlement (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    broker_id               TEXT NOT NULL,
    broker_name             TEXT NOT NULL,
    trade_date              TEXT NOT NULL,

    total_asset             REAL NOT NULL,
    cash                    REAL NOT NULL,
    frozen_cash             REAL NOT NULL DEFAULT 0.0,
    market_value            REAL NOT NULL DEFAULT 0.0,

    daily_profit_loss       REAL NOT NULL DEFAULT 0.0,
    daily_profit_loss_rate  REAL NOT NULL DEFAULT 0.0,

    total_buy_amount        REAL NOT NULL DEFAULT 0.0,
    total_sell_amount       REAL NOT NULL DEFAULT 0.0,
    total_orders            INTEGER NOT NULL DEFAULT 0,
    filled_orders           INTEGER NOT NULL DEFAULT 0,
    rejected_orders         INTEGER NOT NULL DEFAULT 0,

    positions_json          TEXT DEFAULT '[]',

    settlement_time         TEXT DEFAULT NULL,
    data_source             TEXT NOT NULL DEFAULT 'xtquant',

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    UNIQUE(broker_id, trade_date),
    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

CREATE INDEX IF NOT EXISTS idx_settlement_date ON daily_settlement(trade_date);
CREATE INDEX IF NOT EXISTS idx_settlement_broker ON daily_settlement(broker_id);

-- 6. risk_event — 风控事件表
CREATE TABLE IF NOT EXISTS risk_event (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,

    broker_id               TEXT NOT NULL,
    trade_date              TEXT NOT NULL,

    event_type              TEXT NOT NULL
        CHECK(event_type IN (
            'amount_exceed', 'daily_exceed', 'consecutive_reject',
            'slippage_exceed', 'fund_anomaly', 'connection_lost',
            'circuit_break', 'circuit_recover'
        )),
    event_detail            TEXT NOT NULL DEFAULT '{}',
    severity                TEXT NOT NULL DEFAULT 'warning'
        CHECK(severity IN ('info', 'warning', 'critical')),

    trigger_order_id        INTEGER DEFAULT NULL,
    trigger_stock_code      TEXT DEFAULT NULL,
    trigger_amount          REAL DEFAULT NULL,

    action_taken            TEXT DEFAULT NULL,
    action_result           TEXT DEFAULT NULL,

    created_at              TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),

    FOREIGN KEY (broker_id) REFERENCES broker_account(broker_id)
);

CREATE INDEX IF NOT EXISTS idx_risk_event_broker_date ON risk_event(broker_id, trade_date);
CREATE INDEX IF NOT EXISTS idx_risk_event_type ON risk_event(event_type);
CREATE INDEX IF NOT EXISTS idx_risk_event_severity ON risk_event(severity);
CREATE INDEX IF NOT EXISTS idx_risk_event_created ON risk_event(created_at);
"""

_SEED_DATA_SQL = """
INSERT OR IGNORE INTO broker_account
    (broker_id, broker_name, account_id, qmt_path, session_id) VALUES
    ('cjt', '中信建投', '88888001', 'D:\\中信建投QMT\\userdata_mini', 101),
    ('ht',  '华泰证券', '88888002', 'E:\\华泰QMT\\userdata_mini',     102),
    ('zs',  '招商证券', '88888003', 'F:\\招商QMT\\userdata_mini',     103);
"""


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
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def initialize(self, db_path: str, wal_mode: bool = True, busy_timeout: int = 5000) -> None:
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
        if self._initialized:
            return

        db_file = Path(db_path)
        db_file.parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(
            str(db_file),
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row

        if wal_mode:
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(f"PRAGMA busy_timeout={busy_timeout}")
        self._conn.execute("PRAGMA foreign_keys=ON")

        self._create_tables()
        self._initialized = True
        logger.info(f"数据库初始化完成: {db_path} (WAL={wal_mode})")

    @contextmanager
    def get_connection(self):
        """
        获取数据库连接的上下文管理器

        使用方式：
            with db.get_connection() as conn:
                cursor = conn.execute("SELECT ...")

        自动处理：成功则 commit，异常则 rollback
        """
        if not self._initialized:
            raise RuntimeError("数据库未初始化，请先调用 initialize()")
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """执行单条 SQL（自动提交）"""
        with self.get_connection() as conn:
            return conn.execute(sql, params)

    def executemany(self, sql: str, params_list: list[tuple]) -> None:
        """批量执行 SQL"""
        with self.get_connection() as conn:
            conn.executemany(sql, params_list)

    def _create_tables(self) -> None:
        """执行全部 CREATE TABLE SQL"""
        self._conn.executescript(_CREATE_TABLES_SQL)
        logger.info("数据库表创建/验证完成 (6 张表)")

    def insert_seed_data(self) -> None:
        """插入种子数据（3 家券商账户）"""
        with self.get_connection() as conn:
            conn.executescript(_SEED_DATA_SQL)
        logger.info("种子数据插入完成 (3 家券商)")

    def close(self) -> None:
        """关闭数据库连接"""
        if self._initialized and hasattr(self, "_conn"):
            self._conn.close()
            self._initialized = False
            logger.info("数据库连接已关闭")


# 全局单例
db = DatabaseManager()
