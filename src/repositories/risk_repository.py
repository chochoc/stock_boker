"""
风控事件 Repository
对应数据库表: risk_event
"""
from __future__ import annotations

from datetime import datetime

from loguru import logger

from src.config.database import db
from src.models.risk_config import RiskEvent


class RiskRepository:
    """risk_event 表 CRUD"""

    def insert(self, event: RiskEvent) -> int:
        """插入一条风控事件"""
        sql = """
            INSERT INTO risk_event (
                broker_id, trade_date, event_type, event_detail, severity,
                trigger_order_id, trigger_stock_code, trigger_amount,
                action_taken, action_result
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        params = (
            event.broker_id, event.trade_date,
            event.event_type, event.event_detail, event.severity,
            event.trigger_order_id, event.trigger_stock_code, event.trigger_amount,
            event.action_taken, event.action_result,
        )
        with db.get_connection() as conn:
            cursor = conn.execute(sql, params)
            row_id = cursor.lastrowid
        logger.warning(f"risk_event 记录: [{event.severity}] {event.event_type} "
                       f"broker={event.broker_id} — {event.event_detail}")
        return row_id

    def find_today(self, broker_id: str | None = None) -> list[dict]:
        """查询当日风控事件"""
        today = datetime.now().strftime("%Y-%m-%d")
        if broker_id:
            sql = """
                SELECT * FROM risk_event
                WHERE trade_date = ? AND broker_id = ?
                ORDER BY created_at DESC
            """
            params: tuple = (today, broker_id)
        else:
            sql = """
                SELECT * FROM risk_event
                WHERE trade_date = ?
                ORDER BY created_at DESC
            """
            params = (today,)
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, params).fetchall()
        return rows

    def count_today_by_type(self, broker_id: str, event_type: str) -> int:
        """统计当日指定类型的事件数量"""
        today = datetime.now().strftime("%Y-%m-%d")
        sql = """
            SELECT COUNT(*) FROM risk_event
            WHERE broker_id = ? AND trade_date = ? AND event_type = ?
        """
        with db.get_connection() as conn:
            row = conn.execute(sql, (broker_id, today, event_type)).fetchone()
        return row[0] if row else 0

    def find_by_date_range(
        self, start_date: str, end_date: str, broker_id: str | None = None
    ) -> list[dict]:
        """查询日期范围内的风控事件"""
        if broker_id:
            sql = """
                SELECT * FROM risk_event
                WHERE trade_date BETWEEN ? AND ? AND broker_id = ?
                ORDER BY created_at DESC
            """
            params: tuple = (start_date, end_date, broker_id)
        else:
            sql = """
                SELECT * FROM risk_event
                WHERE trade_date BETWEEN ? AND ?
                ORDER BY created_at DESC
            """
            params = (start_date, end_date)
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, params).fetchall()
        return rows


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


# 全局单例
risk_repository = RiskRepository()
