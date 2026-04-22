"""All 8 strategy implementations for the Arena.

v3 changes:
- evaluate() receives market_session for session-aware sensitivity
- Trend strategies (ma_cross, macd, trend_follow) require ENTRY CONFIRMATION:
  not just "trend is up" but "trend is confirmed by additional criteria"
- Mean reversion strategies (mean_reversion, bollinger, rsi) use sensitivity
  to widen thresholds during low-volatility sessions (pre/post market)
- All strategies respect sensitivity multiplier per market session
"""

import statistics
from strategies.base import BaseStrategy, Signal


def _atr(prices: list, period: int) -> float:
    """Average True Range approximation from close prices."""
    if len(prices) < period + 1:
        return 0
    ranges = [abs(prices[i] - prices[i - 1]) for i in range(-period, 0)]
    return sum(ranges) / period if ranges else 0


# ── 1. Momentum ──────────────────────────────────────────

class MomentumStrategy(BaseStrategy):
    def __init__(self, params: dict):
        super().__init__("momentum", params)

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        lookback = self.params.get("lookback", 20)
        buy_th = self.params.get("buy_threshold", 0.02)
        sens = self.get_sensitivity(market_session)

        if len(price_history) < lookback + 1:
            return Signal.HOLD

        ref = price_history[-lookback - 1]
        if ref <= 0:
            return Signal.HOLD

        mom = (current_price - ref) / ref

        # Sensitivity scales thresholds: lower sens → easier to trigger
        adj_buy = buy_th / sens
        adj_sell = -buy_th / sens

        if mom > adj_buy:
            return Signal.BUY
        if mom < adj_sell:
            return Signal.SELL
        return Signal.HOLD


# ── 2. MA Cross (with entry confirmation) ────────────────

class MACrossStrategy(BaseStrategy):
    """MA crossover with confirmation: short_ma must be above long_ma
    for N consecutive bars before triggering BUY (and vice versa for SELL)."""

    def __init__(self, params: dict):
        super().__init__("ma_cross", params)

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        sp = self.params.get("short_period", 12)
        lp = self.params.get("long_period", 48)
        confirm = self.params.get("confirmation_bars", 2)
        sens = self.get_sensitivity(market_session)

        # Adjust effective confirmation by sensitivity (lower sens → fewer confirm bars needed)
        adj_confirm = max(1, int(confirm / sens))

        if len(price_history) < lp + adj_confirm:
            return Signal.HOLD

        # Check last N bars for sustained crossover
        buy_streak = 0
        sell_streak = 0
        for i in range(-adj_confirm, 0):
            chunk = price_history[:i or len(price_history)]
            if len(chunk) < lp:
                break
            short_ma = sum(chunk[-sp:]) / sp
            long_ma = sum(chunk[-lp:]) / lp
            if short_ma > long_ma:
                buy_streak += 1
            elif short_ma < long_ma:
                sell_streak += 1

        if buy_streak >= adj_confirm:
            return Signal.BUY
        if sell_streak >= adj_confirm:
            return Signal.SELL
        return Signal.HOLD


# ── 3. Mean Reversion (session-aware sensitivity) ────────

class MeanReversionStrategy(BaseStrategy):
    """Mean reversion: buy when price drops below mean - std*threshold.
    Sensitivity multiplier adjusts threshold per session."""

    def __init__(self, params: dict):
        super().__init__("mean_reversion", params)

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        lookback = self.params.get("lookback", 30)
        std_th = self.params.get("std_threshold", 1.5)
        sens = self.get_sensitivity(market_session)

        if len(price_history) < lookback:
            return Signal.HOLD

        window = price_history[-lookback:]
        mean = statistics.mean(window)
        std = statistics.stdev(window) if len(window) > 1 else 0
        if std == 0:
            return Signal.HOLD

        z = (current_price - mean) / std

        # Sensitivity scales threshold: lower sens → more reactive
        adj_th = std_th / sens

        if z < -adj_th:
            return Signal.BUY
        if z > adj_th:
            return Signal.SELL
        return Signal.HOLD


# ── 4. RSI (session-aware sensitivity) ───────────────────

class RSIStrategy(BaseStrategy):
    """RSI with sensitivity-adjusted thresholds."""

    def __init__(self, params: dict):
        super().__init__("rsi", params)

    def _rsi(self, closes: list, period: int) -> float:
        if len(closes) < period + 1:
            return 50.0
        deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
        gains = [d if d > 0 else 0 for d in deltas[-period:]]
        losses = [-d if d < 0 else 0 for d in deltas[-period:]]
        avg_gain = sum(gains) / period
        avg_loss = sum(losses) / period
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100 - (100 / (1 + rs))

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        period = self.params.get("period", 14)
        oversold = self.params.get("oversold", 35)
        overbought = self.params.get("overbought", 65)
        sens = self.get_sensitivity(market_session)

        rsi = self._rsi(price_history + [current_price], period)

        # Sensitivity widens the trigger zone
        # Lower sens → oversold moves up (easier to BUY), overbought moves down (easier to SELL)
        adj_oversold = oversold + (50 - oversold) * (1 - 1 / max(sens, 0.1))
        adj_overbought = overbought - (overbought - 50) * (1 - 1 / max(sens, 0.1))

        if rsi < adj_oversold:
            return Signal.BUY
        if rsi > adj_overbought:
            return Signal.SELL
        return Signal.HOLD


# ── 5. MACD (with histogram confirmation) ────────────────

class MACDStrategy(BaseStrategy):
    """MACD with histogram threshold confirmation.
    Not just "MACD > signal" but "histogram exceeds threshold"."""

    def __init__(self, params: dict):
        super().__init__("macd", params)

    def _ema(self, data: list, period: int) -> list:
        result = []
        mult = 2 / (period + 1)
        for i, v in enumerate(data):
            if i == 0:
                result.append(v)
            else:
                result.append(v * mult + result[-1] * (1 - mult))
        return result

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        fast = self.params.get("fast_period", 12)
        slow = self.params.get("slow_period", 26)
        sig_p = self.params.get("signal_period", 9)
        hist_th = self.params.get("histogram_threshold", 0.1)
        sens = self.get_sensitivity(market_session)

        if len(price_history) < slow + sig_p:
            return Signal.HOLD

        ema_fast = self._ema(price_history, fast)
        ema_slow = self._ema(price_history, slow)
        macd_line = [f - s for f, s in zip(ema_fast, ema_slow)]
        signal_line = self._ema(macd_line, sig_p)

        if not macd_line or not signal_line:
            return Signal.HOLD

        histogram = macd_line[-1] - signal_line[-1]

        # Sensitivity scales threshold: lower sens → easier to trigger
        adj_th = hist_th / sens

        if histogram > adj_th:
            return Signal.BUY
        if histogram < -adj_th:
            return Signal.SELL
        return Signal.HOLD


# ── 6. Bollinger Bands (session-aware) ───────────────────

class BollingerStrategy(BaseStrategy):
    """Bollinger Bands with sensitivity-adjusted std multiplier."""

    def __init__(self, params: dict):
        super().__init__("bollinger", params)

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        period = self.params.get("period", 30)
        num_std = self.params.get("num_std", 2.0)
        sens = self.get_sensitivity(market_session)

        if len(price_history) < period:
            return Signal.HOLD

        window = price_history[-period:]
        mean = statistics.mean(window)
        std = statistics.stdev(window) if len(window) > 1 else 0

        # Sensitivity shrinks bands: lower sens → tighter bands → more triggers
        adj_std = num_std / max(sens, 0.1)

        upper = mean + adj_std * std
        lower = mean - adj_std * std

        if current_price < lower:
            return Signal.BUY
        if current_price > upper:
            return Signal.SELL
        return Signal.HOLD


# ── 7. Breakout (with margin confirmation) ───────────────

class BreakoutStrategy(BaseStrategy):
    """Breakout with margin: price must exceed high/low by breakout_margin %."""

    def __init__(self, params: dict):
        super().__init__("breakout", params)

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        bp = self.params.get("breakout_period", 30)
        margin = self.params.get("breakout_margin", 0.005)
        sens = self.get_sensitivity(market_session)

        if len(price_history) < bp:
            return Signal.HOLD

        recent = price_history[-bp:]
        high = max(recent)
        low = min(recent)

        if high <= 0:
            return Signal.HOLD

        # Sensitivity reduces required margin
        adj_margin = margin / max(sens, 0.1)

        if current_price > high * (1 + adj_margin):
            return Signal.BUY
        if current_price < low * (1 - adj_margin):
            return Signal.SELL
        return Signal.HOLD


# ── 8. Trend Follow (with ATR confirmation) ──────────────

class TrendFollowStrategy(BaseStrategy):
    """Trend following with ATR-based confirmation.
    Not just "price > MA" but "price > MA + ATR*multiplier" for BUY."""

    def __init__(self, params: dict):
        super().__init__("trend_follow", params)

    def evaluate(self, symbol, price_history, current_price, market_session="regular"):
        ma_period = self.params.get("ma_period", 30)
        atr_period = self.params.get("atr_period", 14)
        atr_mult = self.params.get("atr_multiplier", 1.0)
        sens = self.get_sensitivity(market_session)

        if len(price_history) < max(ma_period, atr_period + 1):
            return Signal.HOLD

        ma = sum(price_history[-ma_period:]) / ma_period
        atr_val = _atr(price_history, atr_period)

        # Sensitivity reduces ATR requirement: lower sens → less confirmation needed
        adj_mult = atr_mult / max(sens, 0.1)
        threshold = atr_val * adj_mult

        if threshold == 0:
            # Fallback to simple comparison if no ATR
            if current_price > ma:
                return Signal.BUY
            if current_price < ma:
                return Signal.SELL
            return Signal.HOLD

        if current_price > ma + threshold:
            return Signal.BUY
        if current_price < ma - threshold:
            return Signal.SELL
        return Signal.HOLD


# ── Factory ───────────────────────────────────────────────

STRATEGY_CLASSES = {
    "momentum": MomentumStrategy,
    "ma_cross": MACrossStrategy,
    "mean_reversion": MeanReversionStrategy,
    "rsi": RSIStrategy,
    "macd": MACDStrategy,
    "bollinger": BollingerStrategy,
    "breakout": BreakoutStrategy,
    "trend_follow": TrendFollowStrategy,
}


def create_strategy(genome: dict) -> BaseStrategy:
    """Create a strategy instance from a genome dict."""
    stype = genome["type"]
    params = genome.get("params", {})
    cls = STRATEGY_CLASSES.get(stype)
    if not cls:
        raise ValueError(f"Unknown strategy type: {stype}")
    return cls(params)
