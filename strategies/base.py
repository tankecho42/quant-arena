"""Base strategy class for the Arena.

v3: evaluate() receives market_session for session-aware sensitivity.
    position_size() considers existing holdings and max_position_pct.
"""

from enum import Enum
from abc import ABC, abstractmethod


class Signal(Enum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


class BaseStrategy(ABC):
    def __init__(self, strategy_type: str, params: dict):
        self.strategy_type = strategy_type
        self.params = params

    @abstractmethod
    def evaluate(self, symbol: str, price_history: list, current_price: float,
                 market_session: str = "regular") -> Signal:
        """Evaluate signal using price history and current market session.

        Args:
            symbol: Stock symbol
            price_history: List of historical close prices (intraday bars)
            current_price: Latest real-time price
            market_session: "pre_market" | "regular" | "post_market" | "closed"
        """
        pass

    def get_sensitivity(self, market_session: str) -> float:
        """Get sensitivity multiplier for the given market session.

        sensitivity dict maps session → multiplier (default 1.0).
        Lower multiplier = more sensitive (thresholds are divided by this value).
        """
        sens = self.params.get("sensitivity", {})
        if isinstance(sens, dict):
            return sens.get(market_session, sens.get("default", 1.0))
        return 1.0  # flat number or missing → no adjustment

    def get_cooldown_ticks(self) -> int:
        """How many ticks to wait after a trade before next action.
        0 = no cooldown (default).
        """
        return self.params.get("cooldown_ticks", 0)

    def position_size(self, price: float, cash: float,
                      current_qty: float = 0, total_value: float = 0) -> int:
        """Shares to buy, considering existing holdings.

        Tiered logic:
        - max_position_pct caps total position value at % of total portfolio
        - position_pct controls how much of available cash to deploy per trade
        - Won't buy if already at max position

        Args:
            price: Current share price
            cash: Available cash
            current_qty: Shares currently held of this symbol
            total_value: Total portfolio value (cash + holdings)
        """
        if price <= 0:
            return 0

        max_pos_pct = self.params.get("max_position_pct", 0.50)
        buy_pct = self.params.get("position_pct", 0.20)

        # If no total_value provided, estimate from cash (conservative)
        if total_value <= 0:
            total_value = cash

        # Check max position cap
        current_position_value = current_qty * price
        max_allowed_value = total_value * max_pos_pct
        remaining_capacity = max_allowed_value - current_position_value

        if remaining_capacity <= 0:
            return 0  # Already at max position

        # Calculate buy amount from cash
        buy_amount = cash * buy_pct

        # Don't exceed remaining capacity
        buy_amount = min(buy_amount, remaining_capacity)

        qty = int(buy_amount / price)
        return max(qty, 0)

    def genome(self) -> dict:
        return {"type": self.strategy_type, "params": dict(self.params)}
