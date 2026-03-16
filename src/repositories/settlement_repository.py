"""
清算 Repository
对应数据库表: daily_settlement
"""
from __future__ import annotations

from loguru import logger

from src.config.database import db
from src.models.settlement import DailySettlement


class SettlementRepository:
    """daily_settlement 表 CRUD"""

    def upsert(self, s: DailySettlement) -> None:
        """
        插入或更新清算记录
        UNIQUE(broker_id, trade_date)
        """
        settlement_time_str = (
            s.settlement_time.strftime("%Y-%m-%d %H:%M:%S") if s.settlement_time else None
        )
        sql = """
            INSERT INTO daily_settlement (
                broker_id, broker_name, trade_date,
                total_asset, cash, frozen_cash, market_value,
                daily_profit_loss, daily_profit_loss_rate,
                total_buy_amount, total_sell_amount,
                total_orders, filled_orders, rejected_orders,
                settlement_time, data_source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(broker_id, trade_date) DO UPDATE SET
                broker_name = excluded.broker_name,
                total_asset = excluded.total_asset,
                cash = excluded.cash,
                frozen_cash = excluded.frozen_cash,
                market_value = excluded.market_value,
                daily_profit_loss = excluded.daily_profit_loss,
                daily_profit_loss_rate = excluded.daily_profit_loss_rate,
                total_buy_amount = excluded.total_buy_amount,
                total_sell_amount = excluded.total_sell_amount,
                total_orders = excluded.total_orders,
                filled_orders = excluded.filled_orders,
                rejected_orders = excluded.rejected_orders,
                settlement_time = excluded.settlement_time,
                data_source = excluded.data_source,
                updated_at = datetime('now', 'localtime')
        """
        params = (
            s.broker_id, s.broker_name, s.trade_date,
            s.total_asset, s.cash, s.frozen_cash, s.market_value,
            s.daily_profit_loss, s.daily_profit_loss_rate,
            s.total_buy_amount, s.total_sell_amount,
            s.total_orders, s.filled_orders, s.rejected_orders,
            settlement_time_str, s.data_source,
        )
        with db.get_connection() as conn:
            conn.execute(sql, params)
        logger.debug(f"daily_settlement upsert: broker={s.broker_id}, "
                     f"date={s.trade_date}, asset={s.total_asset:.2f}")

    def find_by_date(self, trade_date: str, broker_id: str | None = None) -> list[dict]:
        """查询指定日期的清算记录"""
        if broker_id:
            sql = """
                SELECT * FROM daily_settlement
                WHERE trade_date = ? AND broker_id = ?
            """
            params: tuple = (trade_date, broker_id)
        else:
            sql = """
                SELECT * FROM daily_settlement
                WHERE trade_date = ?
                ORDER BY broker_id
            """
            params = (trade_date,)
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, params).fetchall()
        return rows

    def find_previous_date(self, broker_id: str, trade_date: str) -> dict | None:
        """查询指定日期之前最近一条清算记录（用于计算日盈亏）"""
        sql = """
            SELECT * FROM daily_settlement
            WHERE broker_id = ? AND trade_date < ?
            ORDER BY trade_date DESC
            LIMIT 1
        """
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            row = conn.execute(sql, (broker_id, trade_date)).fetchone()
        return row

    def find_date_range(
        self, broker_id: str, start_date: str, end_date: str
    ) -> list[dict]:
        """查询日期范围内的清算记录"""
        sql = """
            SELECT * FROM daily_settlement
            WHERE broker_id = ? AND trade_date BETWEEN ? AND ?
            ORDER BY trade_date
        """
        with db.get_connection() as conn:
            conn.row_factory = _dict_factory
            rows = conn.execute(sql, (broker_id, start_date, end_date)).fetchall()
        return rows


def _dict_factory(cursor, row):
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


# 全局单例
settlement_repository = SettlementRepository()
