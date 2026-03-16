"""
资金快照 Repository
对应数据库表: fund_snapshot
"""
from __future__ import annotations

from loguru import logger

from src.config.database import db
from src.models.account_fund import AccountFund


class FundRepository:
    """fund_snapshot 表 CRUD"""

    def insert(self, fund: AccountFund) -> int:
        """插入一条资金快照"""
        sql = """
            INSERT INTO fund_snapshot (
                broker_id, cash, frozen_cash, market_value, total_asset,
                snapshot_time, query_latency_ms, is_valid, invalid_reason,
                prev_cash, cash_change_rate
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        params = (
            fund.broker_id, fund.cash, fund.frozen_cash,
            fund.market_value, fund.total_asset,
            fund.snapshot_time.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            fund.query_latency_ms,
            1 if fund.is_valid else 0,
            fund.invalid_reason,
            fund.prev_cash, fund.cash_change_rate,
        )
        with db.get_connection() as conn:
            cursor = conn.execute(sql, params)
            row_id = cursor.lastrowid
        logger.debug(f"fund_snapshot 插入: id={row_id}, broker={fund.broker_id}, "
                     f"cash={fund.cash:.2f}")
        return row_id

    def batch_insert(self, funds: list[AccountFund]) -> list[int]:
        """批量插入资金快照"""
        return [self.insert(f) for f in funds]

    def find_latest_by_broker(self, broker_id: str) -> dict | None:
        """查询指定券商最新一条有效快照"""
        sql = """
            SELECT * FROM fund_snapshot
            WHERE broker_id = ? AND is_valid = 1
            ORDER BY snapshot_time DESC
            LIMIT 1
        """
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            row = conn.execute(sql, (broker_id,)).fetchone()
        return row

    def find_latest_all(self) -> list[dict]:
        """查询每个券商最新一条有效快照"""
        sql = """
            SELECT f.*
            FROM fund_snapshot f
            INNER JOIN (
                SELECT broker_id, MAX(snapshot_time) AS max_time
                FROM fund_snapshot
                WHERE is_valid = 1
                GROUP BY broker_id
            ) latest ON f.broker_id = latest.broker_id
                     AND f.snapshot_time = latest.max_time
            ORDER BY f.broker_id
        """
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql).fetchall()
        return rows

    def cleanup_old(self, days: int = 30) -> int:
        """清理 N 天前的快照记录"""
        sql = """
            DELETE FROM fund_snapshot
            WHERE created_at < datetime('now', 'localtime', ?)
        """
        with db.get_connection() as conn:
            cursor = conn.execute(sql, (f"-{days} days",))
            deleted = cursor.rowcount
        if deleted > 0:
            logger.info(f"fund_snapshot 清理: 删除 {deleted} 条 {days} 天前的记录")
        return deleted


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


# 全局单例
fund_repository = FundRepository()
