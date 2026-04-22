"""Backtest engine — run historical simulation for a single strategy genome.

Works with the 4-track architecture: typically backtests a single symbol.
Can still handle multiple symbols for compatibility.
Uses daily bars for backtesting (simpler and faster than intraday simulation).
"""

import logging
import statistics
from data_feed import DataFeed
from strategies.all_strategies import create_strategy

logger = logging.getLogger(__name__)


class BacktestPortfolio:
    """Lightweight portfolio for backtesting (in-memory, no DB)."""

    def __init__(self, initial_capital: float):
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.holdings = {}
        self.trades = []
        self._pnl_list = []

    def get_holding(self, symbol: str) -> float:
        return self.holdings.get(symbol, {}).get("qty", 0)

    def buy(self, symbol: str, price: float, qty: int):
        cost = qty * price
        if cost > self.cash:
            qty = int(self.cash / price)
            if qty <= 0:
                return 0
            cost = qty * price

        self.cash -= cost
        if symbol in self.holdings:
            old = self.holdings[symbol]
            total_qty = old["qty"] + qty
            avg = (old["qty"] * old["avg_cost"] + cost) / total_qty
            self.holdings[symbol] = {"qty": total_qty, "avg_cost": avg}
        else:
            self.holdings[symbol] = {"qty": qty, "avg_cost": price}

        self.trades.append({"side": "buy", "symbol": symbol, "qty": qty, "price": price})
        return qty  # return actual qty bought

    def sell(self, symbol: str, price: float, qty: int) -> float:
        if symbol not in self.holdings:
            return 0
        h = self.holdings[symbol]
        qty = min(qty, h["qty"])
        if qty <= 0:
            return 0

        proceeds = qty * price
        cost_basis = qty * h["avg_cost"]
        pnl = proceeds - cost_basis
        self._pnl_list.append(pnl)

        self.cash += proceeds
        h["qty"] -= qty
        if h["qty"] < 0.001:
            del self.holdings[symbol]

        self.trades.append({"side": "sell", "symbol": symbol, "qty": qty, "price": price, "pnl": pnl})
        return pnl

    def market_value(self, prices: dict) -> float:
        pos_val = sum(
            h["qty"] * prices.get(sym, h["avg_cost"])
            for sym, h in self.holdings.items()
        )
        return self.cash + pos_val

    @property
    def win_rate(self) -> float:
        sells = [t for t in self.trades if t["side"] == "sell"]
        if not sells:
            return 0
        wins = sum(1 for t in sells if t.get("pnl", 0) > 0)
        return wins / len(sells)


def run_backtest(
    genome: dict,
    symbols: list[str],
    days: int,
    initial_capital: float = 20000,
    data_feed: DataFeed = None,
    take_profit: float = 0.15,
    stop_loss: float = -0.08,
) -> dict:
    """Run a CHRONOLOGICAL backtest for a strategy genome.

    Works with 4-track architecture: typically called with a single symbol.
    Outer loop is DATE, inner loop is SYMBOL.
    """
    if data_feed is None:
        data_feed = DataFeed()

    strategy = create_strategy(genome)
    portfolio = BacktestPortfolio(initial_capital)

    tp = strategy.params.get("take_profit", take_profit)
    sl = strategy.params.get("stop_loss", stop_loss)

    # Fetch all symbol data first
    symbol_data = {}
    for symbol in symbols:
        df = data_feed.get_history(symbol, period=f"{days}d", interval="1d")
        if not df.empty:
            symbol_data[symbol] = df

    if not symbol_data:
        return {
            "return_pct": 0, "total_value": initial_capital,
            "total_pnl": 0, "trades": 0, "buys": 0, "sells": 0,
            "win_rate": 0, "sharpe": 0,
        }

    # Build unified date index
    all_dates = set()
    for df in symbol_data.values():
        all_dates.update(df.index.tolist())
    all_dates = sorted(all_dates)

    # Per-symbol holding tracking
    sym_holding = {sym: {"qty": 0, "avg_cost": 0} for sym in symbols}
    # Per-symbol close history for strategy evaluation
    sym_closes = {sym: [] for sym in symbols}

    for date in all_dates:
        for symbol in symbols:
            if symbol not in symbol_data:
                continue

            df = symbol_data[symbol]
            if date not in df.index:
                continue

            row = df.loc[date]
            price = float(row["close"])
            sym_closes[symbol].append(price)
            price_history = sym_closes[symbol][:-1]  # history up to previous bar

            h = sym_holding[symbol]

            # ── TP/SL check ──
            if h["qty"] > 0 and h["avg_cost"] > 0:
                ret = (price - h["avg_cost"]) / h["avg_cost"]
                if ret >= tp or ret <= sl:
                    actual_pnl = portfolio.sell(symbol, price, h["qty"])
                    h["qty"] = 0
                    h["avg_cost"] = 0
                    continue

            # ── Strategy signal ──
            signal = strategy.evaluate(symbol, price_history, price,
                                       market_session="regular")

            if signal.value == "buy":
                total_value = portfolio.market_value({symbol: price})
                qty = strategy.position_size(
                    price, portfolio.cash,
                    current_qty=h["qty"],
                    total_value=total_value,
                )
                if qty > 0:
                    actual_qty = portfolio.buy(symbol, price, qty)
                    if actual_qty > 0:
                        h["qty"] += actual_qty
                        # Recalc avg cost
                        if h["avg_cost"] > 0:
                            old_cost = (h["qty"] - actual_qty) * h["avg_cost"]
                            new_cost = actual_qty * price
                            h["avg_cost"] = (old_cost + new_cost) / h["qty"]
                        else:
                            h["avg_cost"] = price

            elif signal.value == "sell" and h["qty"] > 0:
                portfolio.sell(symbol, price, h["qty"])
                h["qty"] = 0
                h["avg_cost"] = 0

    # Calculate results
    latest_prices = {}
    for sym, df in symbol_data.items():
        latest_prices[sym] = float(df.iloc[-1]["close"])

    total_value = portfolio.market_value(latest_prices)
    total_pnl = total_value - initial_capital
    return_pct = total_pnl / initial_capital

    buys = sum(1 for t in portfolio.trades if t["side"] == "buy")
    sells = sum(1 for t in portfolio.trades if t["side"] == "sell")

    sharpe = 0
    if len(portfolio._pnl_list) > 1:
        avg_pnl = statistics.mean(portfolio._pnl_list)
        std_pnl = statistics.stdev(portfolio._pnl_list)
        sharpe = avg_pnl / std_pnl if std_pnl > 0 else 0

    return {
        "return_pct": return_pct,
        "total_value": total_value,
        "total_pnl": total_pnl,
        "trades": len(portfolio.trades),
        "buys": buys,
        "sells": sells,
        "win_rate": portfolio.win_rate,
        "sharpe": sharpe,
    }
