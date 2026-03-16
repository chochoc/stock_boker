"""
委托记录 Repository
对应数据库表: order_log
"""
from __future__ import annotations

from datetime import datetime

from loguru import logger

from src.config.database import db
from src.models.order import OrderResult


class OrderRepository:
    """order_log 表 CRUD"""

    def insert(self, result: OrderResult) -> int:
        """插入一条委托记录，返回自增 ID"""
        sql = """
            INSERT INTO order_log (
                broker_id, request_id, order_id, order_sysid,
                stock_code, direction, order_price, order_volume,
                traded_volume, traded_price, traded_amount,
                status, status_name, reject_reason,
                slippage, slippage_amount,
                buy_percentage, invest_amount, allocated_volume,
                submit_time, confirmed_by
            ) VALUES (
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?,
                ?, ?, ?,
                ?, ?
            )
        """
        params = (
            result.broker_id, result.request_id, result.order_id, result.order_sysid,
            result.stock_code, result.direction, result.order_price, result.order_volume,
            result.traded_volume, result.traded_price, result.traded_amount,
            result.status, result.status_name, result.reject_reason,
            result.slippage, result.slippage_amount,
            result.buy_percentage, result.invest_amount, result.allocated_volume,
            result.submit_time, result.confirmed_by,
        )
        with db.get_connection() as conn:
            cursor = conn.execute(sql, params)
            row_id = cursor.lastrowid
        logger.debug(f"order_log 插入: id={row_id}, broker={result.broker_id}, "
                     f"order_id={result.order_id}")
        return row_id

    def batch_insert(self, results: list[OrderResult]) -> list[int]:
        """批量插入委托记录"""
        ids: list[int] = []
        for r in results:
            ids.append(self.insert(r))
        return ids

    def update_status(
        self,
        broker_id: str,
        order_id: int,
        status: int,
        status_name: str,
        traded_volume: int = 0,
        traded_price: float = 0.0,
        traded_amount: float = 0.0,
        confirmed_by: str | None = None,
        reject_reason: str | None = None,
    ) -> None:
        """更新委托状态和成交数据"""
        sql = """
            UPDATE order_log
            SET status = ?, status_name = ?,
                traded_volume = ?, traded_price = ?, traded_amount = ?,
                confirmed_by = ?, reject_reason = ?,
                terminal_time = ?,
                updated_at = datetime('now', 'localtime')
            WHERE broker_id = ? AND order_id = ?
        """
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        with db.get_connection() as conn:
            conn.execute(sql, (
                status, status_name,
                traded_volume, traded_price, traded_amount,
                confirmed_by, reject_reason,
                now,
                broker_id, order_id,
            ))

    def update_tracking_duration(
        self, broker_id: str, order_id: int, duration_ms: float
    ) -> None:
        """更新追踪耗时"""
        sql = """
            UPDATE order_log
            SET tracking_duration_ms = ?,
                updated_at = datetime('now', 'localtime')
            WHERE broker_id = ? AND order_id = ?
        """
        with db.get_connection() as conn:
            conn.execute(sql, (duration_ms, broker_id, order_id))

    def find_by_request_id(self, request_id: str) -> list[dict]:
        """按 request_id 查询同一批次的所有委托"""
        sql = "SELECT * FROM order_log WHERE request_id = ? ORDER BY id"
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, (request_id,)).fetchall()
        return rows

    def find_by_broker_and_order(self, broker_id: str, order_id: int) -> dict | None:
        """按 broker_id + order_id 查询单条"""
        sql = "SELECT * FROM order_log WHERE broker_id = ? AND order_id = ? LIMIT 1"
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            row = conn.execute(sql, (broker_id, order_id)).fetchone()
        return row

    def find_active_orders(self) -> list[dict]:
        """查询所有未到终态的委托"""
        sql = """
            SELECT * FROM order_log
            WHERE status NOT IN (5, 6, 8, 9)
            ORDER BY created_at DESC
        """
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql).fetchall()
        return rows

    def find_today_orders(self, broker_id: str | None = None) -> list[dict]:
        """查询当日所有委托"""
        if broker_id:
            sql = """
                SELECT * FROM order_log
                WHERE date(created_at) = date('now', 'localtime')
                  AND broker_id = ?
                ORDER BY created_at DESC
            """
            params: tuple = (broker_id,)
        else:
            sql = """
                SELECT * FROM order_log
                WHERE date(created_at) = date('now', 'localtime')
                ORDER BY created_at DESC
            """
            params = ()
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, params).fetchall()
        return rows


def _dict_factory(cursor, row):
    """将 sqlite3.Row 转为 dict"""
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


# 全局单例
order_repository = OrderRepository()
