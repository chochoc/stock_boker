"""
持仓 Repository
对应数据库表: position
"""
from __future__ import annotations

from loguru import logger

from src.config.database import db
from src.models.position import Position


class PositionRepository:
    """position 表 CRUD"""

    def upsert(self, pos: Position) -> None:
        """
        插入或更新持仓记录
        UNIQUE(broker_id, trade_date, stock_code)
        """
        sql = """
            INSERT INTO position (
                broker_id, trade_date, stock_code, stock_name,
                volume, can_use_volume, frozen_volume,
                open_price, market_price, market_value,
                profit_loss, profit_loss_rate
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(broker_id, trade_date, stock_code) DO UPDATE SET
                stock_name = excluded.stock_name,
                volume = excluded.volume,
                can_use_volume = excluded.can_use_volume,
                frozen_volume = excluded.frozen_volume,
                open_price = excluded.open_price,
                market_price = excluded.market_price,
                market_value = excluded.market_value,
                profit_loss = excluded.profit_loss,
                profit_loss_rate = excluded.profit_loss_rate
        """
        params = (
            pos.broker_id, pos.trade_date, pos.stock_code, pos.stock_name,
            pos.volume, pos.can_use_volume, pos.frozen_volume,
            pos.open_price, pos.market_price, pos.market_value,
            pos.profit_loss, pos.profit_loss_rate,
        )
        with db.get_connection() as conn:
            conn.execute(sql, params)

    def batch_upsert(self, positions: list[Position]) -> None:
        """批量 upsert"""
        for p in positions:
            self.upsert(p)
        if positions:
            logger.debug(f"position 批量 upsert: {len(positions)} 条, "
                         f"broker={positions[0].broker_id}")

    def find_by_date(self, trade_date: str, broker_id: str | None = None) -> list[dict]:
        """查询指定日期的持仓"""
        if broker_id:
            sql = """
                SELECT * FROM position
                WHERE trade_date = ? AND broker_id = ?
                ORDER BY stock_code
            """
            params: tuple = (trade_date, broker_id)
        else:
            sql = """
                SELECT * FROM position
                WHERE trade_date = ?
                ORDER BY broker_id, stock_code
            """
            params = (trade_date,)
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, params).fetchall()
        return rows

    def find_latest_date(self, broker_id: str) -> str | None:
        """查询指定券商最新持仓日期"""
        sql = """
            SELECT MAX(trade_date) AS latest_date
            FROM position WHERE broker_id = ?
        """
        with db.get_connection() as conn:
            row = conn.execute(sql, (broker_id,)).fetchone()
        return row[0] if row else None


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


# 全局单例
position_repository = PositionRepository()
