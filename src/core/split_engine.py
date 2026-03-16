"""
按比例独立买入引擎
职责：
1. 各账户按用户指定的 buy_percentage 独立计算投入金额
2. 各账户独立计算可买股数（向下取整到 100 股）
3. 不足 1 手的账户自动跳过
4. 无跨账户资金汇总、无余数再分配
"""
from __future__ import annotations

import math

from loguru import logger

from src.models.account_fund import AccountFund
from src.models.enums import OrderDirection
from src.models.split_allocation import SplitAllocation


class SplitEngine:
    """
    按比例独立买入引擎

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

        异常:
            ValueError: price <= 0 或 funds 为空字典 或 buy_percentage 不在 (0.0, 1.0]
        """
        if price <= 0:
            raise ValueError(f"price 必须 > 0, got {price}")
        if not funds:
            raise ValueError("funds 不能为空字典")
        if not (0.0 < buy_percentage <= 1.0):
            raise ValueError(f"buy_percentage 必须在 (0.0, 1.0] 范围内, got {buy_percentage}")

        # 过滤有资格的账户
        eligible = self._filter_eligible_accounts(price, funds, buy_percentage)

        if not eligible:
            logger.warning(
                f"📊 {stock_code} @{price:.2f} buy_pct={buy_percentage:.0%}: "
                f"所有账户投入金额均不足 1 手，返回空列表"
            )
            return []

        # 各账户独立计算
        allocations = self._independent_calculate(price, eligible, buy_percentage)

        # 日志汇总
        alloc_str = " ".join(
            f"{a.broker_id}={a.allocated_volume}股" for a in allocations
        )
        logger.info(
            f"📊 独立计算完成: {stock_code} @{price:.2f} buy_pct={buy_percentage:.0%} "
            f"→ {alloc_str}"
        )
        return allocations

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
        3. is_valid == False
        """
        eligible: dict[str, AccountFund] = {}
        min_amount = price * self.LOT_SIZE

        for broker_id, fund in funds.items():
            if not fund.is_valid:
                logger.debug(f"  {broker_id}: 快照无效, 跳过")
                continue
            if fund.cash <= 0:
                logger.debug(f"  {broker_id}: cash={fund.cash:.2f} <= 0, 跳过")
                continue

            invest_amount = fund.cash * buy_percentage
            if invest_amount < min_amount:
                logger.debug(
                    f"  {broker_id}: 投入={invest_amount:,.2f} < 1手={min_amount:,.2f}, 跳过"
                )
                continue

            eligible[broker_id] = fund

        return eligible

    def _independent_calculate(
        self,
        price: float,
        eligible_funds: dict[str, AccountFund],
        buy_percentage: float,
    ) -> list[SplitAllocation]:
        """
        各账户独立计算买入量（核心算法）

        对每个账户 i:
        1. Iᵢ = Fᵢ × buy_percentage
        2. Qᵢ = floor(Iᵢ / price / LOT_SIZE) × LOT_SIZE
        3. 校验 _verify_single_allocation()
        """
        allocations: list[SplitAllocation] = []

        for broker_id, fund in eligible_funds.items():
            invest_amount = fund.cash * buy_percentage
            volume = math.floor(invest_amount / price / self.LOT_SIZE) * self.LOT_SIZE
            allocated_amount = volume * price

            alloc = SplitAllocation(
                broker_id=broker_id,
                account_id=fund.broker_id,
                available_cash=fund.cash,
                buy_percentage=buy_percentage,
                invest_amount=invest_amount,
                allocated_volume=volume,
                allocated_amount=allocated_amount,
            )

            if self._verify_single_allocation(alloc, price):
                allocations.append(alloc)
            else:
                logger.warning(f"  {broker_id}: 分配校验失败, 跳过")

        return allocations

    def _verify_single_allocation(
        self,
        allocation: SplitAllocation,
        price: float,
    ) -> bool:
        """
        单账户分配校验

        校验项：
        1. allocated_volume % LOT_SIZE == 0
        2. allocated_volume × price ≤ invest_amount
        3. allocated_volume × price ≤ available_cash
        4. allocated_volume > 0
        """
        a = allocation
        if a.allocated_volume <= 0:
            return False
        if a.allocated_volume % self.LOT_SIZE != 0:
            logger.error(f"{a.broker_id}: volume={a.allocated_volume} 非 {self.LOT_SIZE} 整数倍")
            return False
        cost = a.allocated_volume * price
        if cost > a.invest_amount + 0.01:  # 浮点容差
            logger.error(f"{a.broker_id}: cost={cost:.2f} > invest={a.invest_amount:.2f}")
            return False
        if cost > a.available_cash + 0.01:
            logger.error(f"{a.broker_id}: cost={cost:.2f} > cash={a.available_cash:.2f}")
            return False
        return True


# 全局单例
split_engine = SplitEngine()
