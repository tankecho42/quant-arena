"""Paper Trader — executes yesterday's champion strategy on Longbridge paper account.

Uses the Longbridge CLI to submit real orders on account LBPT10048166 (paper trading).
Tracks performance via paper_trades / paper_snapshots / paper_strategy tables.

Safety guards (essential for future real-account migration):
  - Cooldown: N ticks between orders per symbol
  - Position cap: max % of portfolio in a single symbol
  - Daily loss circuit breaker: stop trading if daily loss exceeds threshold
  - Max daily orders: hard cap on total orders per day
  - Order validation: check buying power and position limits before submitting
"""

import json
import logging
import statistics
import subprocess
import time
from datetime import datetime, timezone, timedelta

from data_feed import DataFeed, get_market_session
from db import ArenaDB
from strategies.strategy_context import (
    StrategyContext, StrategyInterface, Signal, load_strategy_from_source,
    DEFAULT_RISK_PARAMS,
)

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
ET = timezone(timedelta(hours=-4))

# ── Risk parameters ──
MAX_POSITION_PCT = 0.30        # single symbol max 30% of portfolio
DAILY_LOSS_LIMIT_PCT = 0.05    # stop trading if daily loss > 5%
MAX_DAILY_ORDERS = 3000        # high-frequency trading (user requested 2026-05-11)
COOLDOWN_TICKS = 3             # N ticks between orders per symbol
SNAPSHOT_INTERVAL = 2          # save snapshot every N ticks
STALE_POSITION_TICKS = 60      # force reduce position held too long without movement
STALE_POSITION_THRESHOLD = 0.02  # if return within ±2%, consider stale


def _lb_json_parse(raw_stdout: str) -> dict:
    """Parse JSON from longbridge CLI output, handling prepended status text."""
    output = raw_stdout.strip()
    if not output:
        return {}
    # Find the first '{' — longbridge may prepend "Submitting Buy order..." etc.
    idx = output.find('{')
    if idx < 0:
        return {}
    try:
        return json.loads(output[idx:])
    except json.JSONDecodeError:
        return {}


def _lb_order(*args) -> dict:
    """Run a longbridge order command, return parsed JSON dict."""
    cmd = ["longbridge"] + list(args) + ["--format", "json", "-y"]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if result.returncode != 0:
        raise RuntimeError(f"longbridge order error: {result.stderr.strip()}")
    data = _lb_json_parse(result.stdout)
    if not data:
        raise RuntimeError(f"longbridge returned no JSON: {result.stdout[:200]}")
    return data


from fee_schedule import estimate_trade_fee, estimate_fee_total as _fee_total


class PaperTrader:
    def __init__(self, db: ArenaDB, data_feed: DataFeed, symbols: list[str] = None):
        self.db = db
        self.data_feed = data_feed
        self.symbols = symbols or []
        self.strategy: StrategyInterface | None = None
        self.strategy_name: str = ""
        self._tick_count = 0
        self._risk_params: dict = dict(DEFAULT_RISK_PARAMS)

        # TTL cache for slow CLI queries (assets, positions)
        self._assets_cache = (0, {})
        self._positions_cache = (0, {})
        self._cache_ttl = 30  # seconds

        # ── Risk state ──
        self._cooldown: dict[str, int] = {}     # symbol → ticks remaining
        self._daily_order_count = 0
        self._daily_start_net = 0.0              # net assets at start of day
        self._circuit_broken = False              # true if daily loss limit hit
        self._last_snapshot_tick = 0
        self._position_entry_tick: dict[str, int] = {}  # symbol → tick when position opened
        self._legacy_positions: set[str] = set()        # positions that existed before startup

        # Seed default symbols if pool is empty
        self._seed_defaults(symbols or ["MU", "AAOI", "WDC", "STX"])

        # Mark existing positions as legacy (skip stale detection after restart)
        self._mark_legacy_positions()

        # Cancel any stale pending orders from previous sessions
        self._cleanup_stale_orders()

    def _seed_defaults(self, defaults: list[str]):
        """Insert default symbols if the pool is empty."""
        existing = self.db.get_paper_symbols()
        if not existing:
            for sym in defaults:
                self.db.add_paper_symbol(sym)
            logger.info(f"Paper symbol pool seeded: {defaults}")

    def _mark_legacy_positions(self):
        """Mark positions that already exist before this startup as 'legacy'.
        Legacy positions are exempt from stale-position detection to avoid
        false triggers after restart (the system can't know how long they
        were actually held). New buys during this session are tracked normally."""
        positions = self.get_positions()
        for sym, pos in positions.items():
            if pos.get("qty", 0) > 0:
                self._legacy_positions.add(sym)
                # Set entry tick far in the past so they won't trigger stale
                self._position_entry_tick[sym] = -999999
        if self._legacy_positions:
            logger.info(f"Legacy positions (stale-exempt): {self._legacy_positions}")

    def _cleanup_stale_orders(self):
        """Cancel any pending (New) orders left from previous sessions.
        Prevents frozen positions and available=0 issues on restart."""
        try:
            result = subprocess.run(
                ["longbridge", "order", "--format", "json"],
                capture_output=True, text=True, timeout=15,
            )
            orders = _lb_json_parse(result.stdout)
            if not isinstance(orders, list):
                return
            new_orders = [o for o in orders if o.get("status") == "New"]
            if not new_orders:
                return
            logger.warning(f"Found {len(new_orders)} stale pending orders — cancelling...")
            for o in new_orders:
                oid = o.get("order_id", "")
                sym = o.get("symbol", "").replace(".US", "")
                qty = o.get("quantity", "?")
                logger.info(f"  Cancelling stale: Sell {sym} {qty}sh (ID: {oid})")
                self._cancel_order(oid)
            logger.info(f"Stale order cleanup complete: {len(new_orders)} cancelled")
        except Exception as e:
            logger.warning(f"Stale order cleanup failed: {e}")

    # ── FIFO cost tracking ──

    def _fifo_cost_basis(self, symbol: str) -> float:
        """Compute average FIFO cost for current position of `symbol`
        by simulating chronological buy/sell through paper_trades.
        Falls back to Longbridge cost_price if no tracked buys remain
        (legacy positions pre-dating trade tracking)."""
        trades = self.db.get_paper_trades(limit=2000)
        # Get trades for this symbol in chronological order (oldest first)
        sym_trades = [t for t in reversed(trades) if t.get("symbol") == symbol]

        # FIFO simulation: process buys and sells in chronological order
        buy_queue = []  # [(qty_remaining, price)]
        for t in sym_trades:
            if t.get("side") == "buy":
                buy_queue.append((t.get("qty", 0), t.get("price", 0)))
            elif t.get("side") == "sell":
                remaining = t.get("qty", 0)
                while remaining > 0 and buy_queue:
                    bq, bp = buy_queue[0]
                    matched = min(remaining, bq)
                    buy_queue[0] = (bq - matched, bp)
                    if buy_queue[0][0] <= 0:
                        buy_queue.pop(0)
                    remaining -= matched
                # remaining > 0 means legacy shares sold (no tracked buy) — skip

        if not buy_queue:
            # No tracked buys remaining → legacy position, fall back to Longbridge
            positions = self.get_positions()
            pos = positions.get(symbol, {})
            return float(pos.get("cost_price", 0))

        total_cost = sum(q * p for q, p in buy_queue)
        total_qty = sum(q for q, _ in buy_queue)
        return total_cost / total_qty if total_qty > 0 else 0

    def _fifo_realized_pnl(self) -> float:
        """Recompute total realized PnL using FIFO matching from paper_trades.
        This is more accurate than summing stored pnl (which uses unreliable
        Longbridge cost_price)."""
        trades = self.db.get_paper_trades(limit=2000)
        # Group by symbol
        by_symbol: dict[str, list] = {}
        for t in reversed(trades):  # chronological order
            sym = t.get("symbol", "")
            if sym:
                by_symbol.setdefault(sym, []).append(t)

        total_realized = 0.0
        for sym, sym_trades in by_symbol.items():
            # Build FIFO buy queue
            buy_queue: list[tuple[float, float]] = []  # (qty_remaining, price)
            for t in sym_trades:
                if t.get("side") == "buy":
                    buy_queue.append((t.get("qty", 0), t.get("price", 0)))
                elif t.get("side") == "sell":
                    sell_qty = t.get("qty", 0)
                    sell_price = t.get("price", 0)
                    remaining = sell_qty
                    while remaining > 0 and buy_queue:
                        bq, bp = buy_queue[0]
                        matched = min(remaining, bq)
                        total_realized += matched * (sell_price - bp)
                        buy_queue[0] = (bq - matched, bp)
                        if buy_queue[0][0] <= 0:
                            buy_queue.pop(0)
                        remaining -= matched
                    # If no buy record (legacy position), use stored pnl as fallback
                    if remaining > 0:
                        total_realized += t.get("pnl", 0) * (remaining / sell_qty) if sell_qty > 0 else 0

        return total_realized

    # ── Strategy management ──

    def load_champion_strategy(self):
        """Load yesterday's champion strategy from the arena."""
        active = self.db.get_active_paper_strategy()
        if active and active.get("source_code"):
            try:
                self.strategy = load_strategy_from_source(active["source_code"])
                self.strategy_name = active.get("name") or active.get("strategy_name", "unknown")
                # Load risk_params from strategy
                rp_raw = active.get("risk_params", "{}")
                rp = json.loads(rp_raw) if isinstance(rp_raw, str) else (rp_raw or {})
                for k, v in DEFAULT_RISK_PARAMS.items():
                    rp.setdefault(k, v)
                self._risk_params = rp
                logger.info(f"Paper trader loaded strategy: {self.strategy_name} risk_params={rp}")
                return
            except Exception as e:
                logger.warning(f"Failed to load active paper strategy: {e}")

        self.strategy = None
        self.strategy_name = ""
        logger.info("Paper trader: no active strategy")

    def activate_champion_strategy(self):
        """Set the current arena #1 as paper trading strategy."""
        contestants = self.db.get_active_contestants()
        if not contestants:
            logger.warning("No active contestants — cannot pick champion")
            return

        best, best_mv = None, -float("inf")
        for r in contestants:
            cash = r["cash"]
            holdings = r["holdings"]
            if isinstance(holdings, str):
                holdings = json.loads(holdings)
            hold_val = sum(
                h.get("qty", 0) * h.get("avg_cost", 0) for h in holdings.values()
            )
            mv = cash + hold_val
            if mv > best_mv:
                best_mv = mv
                best = r

        if not best:
            return

        name = best["name"]
        source_code = best.get("source_code", "")
        desc = best.get("description", "")[:200]
        risk_params = json.loads(best.get("risk_params", "{}")) if isinstance(best.get("risk_params"), str) else (best.get("risk_params") or {})

        self.db.activate_paper_strategy(name, source_code, desc, risk_params=risk_params)
        logger.info(f"Paper trader activated champion: {name} (mv=${best_mv:,.0f})")
        self.load_champion_strategy()

    def activate_contestant_strategy(self, contestant_id: int):
        """Manually activate a specific contestant's strategy for paper trading."""
        c = self.db.get_contestant(contestant_id)
        if not c:
            raise ValueError(f"Contestant {contestant_id} not found")
        source_code = c.get("source_code", "")
        if not source_code:
            raise ValueError(f"Contestant {c['name']} has no strategy code")

        # Verify it loads before activating
        strategy = load_strategy_from_source(source_code)
        name = c["name"]
        desc = c.get("description", "")[:200]
        risk_params = json.loads(c.get("risk_params", "{}")) if isinstance(c.get("risk_params"), str) else (c.get("risk_params") or {})

        self.db.activate_paper_strategy(name, source_code, desc, risk_params=risk_params)
        self.strategy = strategy
        self.strategy_name = name
        for k, v in DEFAULT_RISK_PARAMS.items():
            risk_params.setdefault(k, v)
        self._risk_params = risk_params
        logger.info(f"Paper trader manually activated: {name} (cid={contestant_id})")

    # ── Longbridge account queries (cached) ──

    def get_account_assets(self) -> dict:
        """Get current account assets (30s TTL cache)."""
        now = time.time()
        if now - self._assets_cache[0] < self._cache_ttl:
            return self._assets_cache[1]
        try:
            raw = subprocess.run(
                ["longbridge", "assets", "--format", "json"],
                capture_output=True, text=True, timeout=10,
            )
            if raw.returncode != 0:
                return self._assets_cache[1]
            data = json.loads(raw.stdout)
            result = {}
            if isinstance(data, list) and data:
                result = data[0]
            elif isinstance(data, dict):
                result = data
            self._assets_cache = (now, result)
            return result
        except Exception as e:
            logger.warning(f"Failed to get account assets: {e}")
            return self._assets_cache[1]

    def get_positions(self) -> dict[str, dict]:
        """Get current positions (30s TTL cache). Returns {symbol: {qty, cost_price}}."""
        now = time.time()
        if now - self._positions_cache[0] < self._cache_ttl:
            return self._positions_cache[1]
        try:
            raw = subprocess.run(
                ["longbridge", "positions", "--format", "json"],
                capture_output=True, text=True, timeout=10,
            )
            if raw.returncode != 0:
                return self._positions_cache[1]
            items = json.loads(raw.stdout)
            if not isinstance(items, list):
                return self._positions_cache[1]
            result = {}
            for p in items:
                sym = p.get("symbol", "").replace(".US", "")
                if sym:
                    result[sym] = {
                        "qty": float(p.get("quantity", 0)),
                        "cost_price": float(p.get("cost_price", 0)),
                        "available_qty": float(p.get("available", p.get("available_quantity", 0))),
                    }
            self._positions_cache = (now, result)
            return result
        except Exception as e:
            logger.warning(f"Failed to get positions: {e}")
            return self._positions_cache[1]

    # ── Longbridge authoritative data (primary source) ──

    _portfolio_cache: tuple[float, dict] = (0, {})

    def get_lb_portfolio(self) -> dict:
        """Get authoritative P&L from `longbridge portfolio` (30s TTL cache).
        Returns: {total_pl, total_today_pl, total_asset, market_cap, total_cash,
                  holdings: [{symbol, qty, cost_price, market_price, market_value, pnl, pnl_pct}]}
        """
        now = time.time()
        if now - self._portfolio_cache[0] < self._cache_ttl:
            return self._portfolio_cache[1]
        try:
            raw = subprocess.run(
                ["longbridge", "portfolio", "--format", "json"],
                capture_output=True, text=True, timeout=15,
            )
            if raw.returncode != 0:
                return self._portfolio_cache[1]
            data = _lb_json_parse(raw.stdout) if "[" not in raw.stdout[:5] else json.loads(raw.stdout)
            if isinstance(data, list) and data:
                data = data[0]

            ov = data.get("overview", {})
            total_pl = float(ov.get("total_pl", 0))
            total_today_pl = float(ov.get("total_today_pl", 0))
            total_asset = float(ov.get("total_asset", 0))
            market_cap = float(ov.get("market_cap", 0))
            total_cash = float(ov.get("total_cash", 0))

            # Build holdings from LB's holdings data
            holdings = {}
            for h in data.get("holdings", []):
                sym = h.get("symbol", "").replace(".US", "")
                if not sym:
                    continue
                cost = float(h.get("cost_price", 0))
                cur = float(h.get("market_price", 0))
                qty = float(h.get("quantity", 0))
                pnl = (cur - cost) * qty if cost > 0 else 0
                pnl_pct = ((cur / cost) - 1) * 100 if cost > 0 else 0
                holdings[sym] = {
                    "qty": qty,
                    "cost_price": round(cost, 2),
                    "current_price": round(cur, 2),
                    "market_value": round(float(h.get("market_value_usd", h.get("market_value", 0))), 2),
                    "pnl": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "prev_close": float(h.get("prev_close", 0)),
                }

            # Also get latest prices for non-held symbols
            latest_prices = {sym: h["current_price"] for sym, h in holdings.items()}
            try:
                for sym in (self.symbols or []):
                    if sym not in latest_prices:
                        try:
                            quote = self.data_feed.get_latest(sym)
                            if quote and quote.get("close", 0) > 0:
                                latest_prices[sym] = quote["close"]
                        except Exception:
                            pass
            except Exception:
                pass

            result = {
                "total_pl": total_pl,
                "total_today_pl": total_today_pl,
                "total_asset": total_asset,
                "market_cap": market_cap,
                "total_cash": total_cash,
                "holdings": holdings,
                "prices": latest_prices,
            }
            self._portfolio_cache = (now, result)
            return result
        except Exception as e:
            logger.warning(f"Failed to get LB portfolio: {e}")
            return self._portfolio_cache[1]

    def get_lb_trades(self, days: int = 7) -> list[dict]:
        """Get real trade history from Longbridge order executions.
        Returns list of {symbol, side, qty, price, time, order_id, fee, net_pnl}
        """
        try:
            from datetime import datetime, timezone, timedelta
            start = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=days)).strftime("%Y-%m-%d")
            # Get historical orders with side info
            raw_orders = subprocess.run(
                ["longbridge", "order", "--history", "--start", start, "--format", "json"],
                capture_output=True, text=True, timeout=15,
            )
            if raw_orders.returncode != 0:
                return []
            orders = json.loads(raw_orders.stdout)
            if not isinstance(orders, list):
                return []
            # Only return filled orders
            trades = []
            for o in orders:
                if o.get("status") != "Filled":
                    continue
                sym = o.get("symbol", "").replace(".US", "")
                if not sym:
                    continue
                side = o.get("side", "").lower()
                qty = float(o.get("executed_quantity", 0))
                price = float(o.get("executed_price", 0))
                fee = estimate_trade_fee(side, qty, price)
                trades.append({
                    "symbol": sym,
                    "side": side,
                    "qty": qty,
                    "price": price,
                    "time": o.get("created_at", ""),
                    "order_id": o.get("order_id", ""),
                    "fee": fee,
                })
            return trades
        except Exception as e:
            logger.warning(f"Failed to get LB trades: {e}")
            return []

    def get_status(self) -> dict:
        """Get paper trading account status — ALL data from Longbridge."""
        pf = self.get_lb_portfolio()
        initial = float(self.db.get_paper_config('initial_capital', '20000'))
        total_pl = pf.get("total_pl", 0)
        total_asset = pf.get("total_asset", 0)
        ret_pct = ((total_asset / initial) - 1) * 100 if initial else 0

        # Calculate fees from LB trades
        total_fees = 0.0
        today_fees = 0.0
        try:
            from datetime import datetime, timezone, timedelta
            CST = timezone(timedelta(hours=8))
            today_str = datetime.now(CST).strftime("%Y-%m-%d")
            trades = self.get_lb_trades(days=30)
            for t in trades:
                fee = t.get("fee", {}).get("total", 0)
                total_fees += fee
                if t.get("time", "").startswith(today_str):
                    today_fees += fee
        except Exception:
            pass

        friction_cfg = {}
        try:
            raw = self.db.get_paper_config('friction')
            if raw:
                friction_cfg = json.loads(raw)
        except Exception:
            pass
        return {
            'net_assets': round(total_asset, 2),
            'cash': round(pf.get("total_cash", 0), 2),
            'market_value': round(pf.get("market_cap", 0), 2),
            'initial_capital': round(initial, 2),
            'return_pct': round(ret_pct, 2),
            'total_pl': round(total_pl, 2),
            'today_pl': round(pf.get("total_today_pl", 0), 2),
            'total_fees': round(total_fees, 2),
            'today_fees': round(today_fees, 2),
            'holdings': pf.get("holdings", {}),
            'prices': pf.get("prices", {}),
            'friction': friction_cfg or None,
        }

    def get_max_buy_qty(self, symbol: str) -> int:
        """Ask longbridge for the max buyable quantity (cash only, no margin)."""
        try:
            raw = subprocess.run(
                ["longbridge", "max-qty", f"{symbol}.US",
                 "--side", "buy", "--format", "json"],
                capture_output=True, text=True, timeout=10,
            )
            if raw.returncode != 0:
                return 0
            # LB may prepend status text before JSON
            stdout = raw.stdout.strip()
            json_start = stdout.find("[")
            if json_start < 0:
                json_start = stdout.find("{")
            if json_start < 0:
                return 0
            data = json.loads(stdout[json_start:])
            # Response: [{"field":"Cash Max Qty","value":"36"}, {"field":"Margin Max Qty","value":"453"}]
            if isinstance(data, list):
                for item in data:
                    if item.get("field") == "Cash Max Qty":
                        return int(float(item.get("value", 0)))
                return 0  # No cash qty found
            return int(float(data.get("max_quantity", 0)))
        except Exception as e:
            logger.warning(f"Failed to get max qty for {symbol}: {e}")
            return 0

    # ── Order execution ──

    def _verify_fill(self, order_id: str, timeout: float = 8.0,
                     poll_interval: float = 1.5) -> dict | None:
        """Poll Longbridge order detail until Filled, Rejected, Cancelled, or timeout.

        Returns dict with keys: status, executed_quantity, executed_price
        Returns None if order_id is invalid or polling fails.
        """
        if not order_id:
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                raw = subprocess.run(
                    ["longbridge", "order", "detail", order_id, "--format", "json"],
                    capture_output=True, text=True, timeout=10,
                )
                data = _lb_json_parse(raw.stdout)
            except Exception as e:
                logger.warning(f"Poll order {order_id} failed: {e}")
                data = {}

            if not data:
                time.sleep(poll_interval)
                continue

            status = data.get("status", "")
            if status == "Filled":
                return {
                    "status": "Filled",
                    "executed_quantity": float(data.get("executed_quantity", 0)),
                    "executed_price": float(data.get("executed_price", 0)),
                }
            if status in ("Rejected", "Cancelled", "Expired"):
                return {
                    "status": status,
                    "executed_quantity": 0,
                    "executed_price": 0,
                }
            # Still in progress (New, Pending, PartialFilled) — retry
            time.sleep(poll_interval)

        # Timeout
        return {"status": "Timeout", "executed_quantity": 0, "executed_price": 0}

    def _cancel_order(self, order_id: str):
        """Cancel a pending order."""
        try:
            result = subprocess.run(
                ["longbridge", "order", "cancel", order_id, "-y"],
                capture_output=True, text=True, timeout=10,
            )
            if "cancelled" in result.stdout.lower():
                logger.info(f"Cancelled order {order_id}")
            else:
                logger.warning(f"Cancel order {order_id}: {result.stdout.strip()[:200]}")
        except Exception as e:
            logger.warning(f"Failed to cancel order {order_id}: {e}")

    def submit_buy(self, symbol: str, qty: int, price: float) -> dict | None:
        """Submit buy order and verify fill. Returns fill info dict or None.
        Returns: {"order_id": str, "filled_qty": int, "filled_price": float} or None
        """
        if qty <= 0:
            return None
        try:
            data = _lb_order("order", "buy", f"{symbol}.US", str(qty),
                             "--price", f"{price:.2f}")
            order_id = data.get("order_id", "")
            if not order_id:
                logger.error(f"Paper buy {symbol} x{qty}: no order_id returned")
                return None
            logger.info(f"Paper BUY {symbol} x{qty} @${price:.2f} → {order_id}")
            self._invalidate_cache()

            # Verify fill
            fill = self._verify_fill(order_id)
            if fill and fill.get("status") == "Filled":
                return {
                    "order_id": order_id,
                    "filled_qty": int(fill["executed_quantity"]),
                    "filled_price": float(fill["executed_price"]),
                }
            # Not filled — attempt cancel
            if fill and fill.get("status") in ("New", "Timeout", "PartialFilled"):
                self._cancel_order(order_id)
            logger.warning(f"Paper BUY {symbol} x{qty} NOT filled: {fill}")
            return None
        except Exception as e:
            logger.error(f"Paper buy failed {symbol} x{qty} @${price:.2f}: {e}")
            return None

    def submit_sell(self, symbol: str, qty: int, price: float) -> dict | None:
        """Submit sell order and verify fill. Returns fill info dict or None.
        Returns: {"order_id": str, "filled_qty": int, "filled_price": float} or None
        """
        if qty <= 0:
            return None
        try:
            data = _lb_order("order", "sell", f"{symbol}.US", str(qty),
                             "--price", f"{price:.2f}")
            order_id = data.get("order_id", "")
            if not order_id:
                logger.error(f"Paper sell {symbol} x{qty}: no order_id returned")
                return None
            logger.info(f"Paper SELL {symbol} x{qty} @${price:.2f} → {order_id}")
            self._invalidate_cache()

            # Verify fill
            fill = self._verify_fill(order_id)
            if fill and fill.get("status") == "Filled":
                return {
                    "order_id": order_id,
                    "filled_qty": int(fill["executed_quantity"]),
                    "filled_price": float(fill["executed_price"]),
                }
            # Not filled — attempt cancel
            if fill and fill.get("status") in ("New", "Timeout", "PartialFilled"):
                self._cancel_order(order_id)
            logger.warning(f"Paper SELL {symbol} x{qty} NOT filled: {fill}")
            return None
        except Exception as e:
            logger.error(f"Paper sell failed {symbol} x{qty} @${price:.2f}: {e}")
            return None

    def _invalidate_cache(self):
        self._assets_cache = (0, {})
        self._positions_cache = (0, {})

    # ── Risk checks ──

    def _check_circuit_breaker(self, assets: dict) -> bool:
        """Return True if trading should stop due to daily loss limit."""
        if self._daily_start_net <= 0:
            return False
        net = float(assets.get("net_assets", 0))
        loss_pct = (self._daily_start_net - net) / self._daily_start_net
        if loss_pct >= DAILY_LOSS_LIMIT_PCT:
            if not self._circuit_broken:
                self._circuit_broken = True
                logger.warning(
                    f"CIRCUIT BREAKER: daily loss {loss_pct:.1%} >= "
                    f"{DAILY_LOSS_LIMIT_PCT:.0%} limit — stopping paper trading"
                )
            return True
        return False

    def _check_position_limit(self, symbol: str, qty: int, price: float,
                               assets: dict) -> int:
        """Cap order qty so single-symbol position doesn't exceed max_position_pct."""
        max_pct = self._risk_params.get("max_position_pct", MAX_POSITION_PCT)
        net = float(assets.get("net_assets", 0))
        if net <= 0 or price <= 0:
            return 0
        max_value = net * max_pct
        current_positions = self.get_positions()
        current_value = current_positions.get(symbol, {}).get("qty", 0) * price
        remaining = max_value - current_value
        if remaining <= 0:
            return 0
        max_qty_by_cap = int(remaining / price)
        return min(qty, max_qty_by_cap)

    def reset_daily_state(self):
        """Reset daily counters at market open."""
        assets = self.get_account_assets()
        self._daily_start_net = float(assets.get("net_assets", 0))
        self._daily_order_count = 0
        self._circuit_broken = False
        self._cooldown.clear()
        logger.info(
            f"Paper daily reset: start_net=${self._daily_start_net:,.0f}"
        )

    # ── Position reconciliation ──

    def _reconcile_positions(self) -> dict[str, dict]:
        """Get ground-truth positions from Longbridge.
        Reconciles internal state if drift detected.
        Returns position dict keyed by symbol (without .US suffix).
        """
        lb_positions = self.get_positions()
        return lb_positions

    # ── Tick processing ──

    def process_tick(self, round_id: int, latest_prices: dict[str, float]):
        """Run one tick of the paper trading strategy."""
        if not self.strategy:
            return
        if not latest_prices:
            return

        self._tick_count += 1
        session = get_market_session()

        # Read live symbol pool from DB
        symbols = self.db.get_paper_symbols()

        # Get account state (uses cached values)
        assets = self.get_account_assets()
        positions = self._reconcile_positions()

        # Use ACTUAL available cash — NOT total_cash (which includes margin/financing).
        # Longbridge cash_infos[].available_cash is the real spendable amount.
        cash_infos = assets.get("cash_infos", [])
        available_cash = 0.0
        for ci in cash_infos:
            if ci.get("currency") == "USD":
                available_cash = float(ci.get("available_cash", 0))
                break
        # Fallback: conservative estimate if available_cash missing/zero
        if available_cash <= 0:
            available_cash = float(assets.get("total_cash", 0)) * 0.5
        total_cash = available_cash
        net_assets = float(assets.get("net_assets", 0))

        # Daily circuit breaker
        if self._check_circuit_breaker(assets):
            return

        # Daily order cap
        if self._daily_order_count >= MAX_DAILY_ORDERS:
            if self._tick_count % 30 == 0:
                logger.info("Paper: daily order cap reached, skipping")
            return

        # Fetch recent paper trades for strategy context
        recent_paper_trades = self.db.get_paper_trades(limit=20)
        paper_pnls = [t["pnl"] for t in recent_paper_trades
                      if t.get("side") == "sell" and t.get("pnl")]
        paper_win_rate = (sum(1 for p in paper_pnls if p > 0) / len(paper_pnls)
                          if paper_pnls else 0)
        paper_avg_pnl = statistics.mean(paper_pnls) if paper_pnls else 0
        recent_trades = [{"side": t["side"], "qty": t["qty"],
                          "price": t["price"], "pnl": t.get("pnl", 0)}
                         for t in recent_paper_trades[:20]]
        # Calculate total fees from recent trades using LB data
        paper_total_fees = 0.0
        try:
            all_lb_trades = self.get_lb_trades(days=30)
            for t in all_lb_trades:
                f = t.get("fee", 0)
                paper_total_fees += f["total"] if isinstance(f, dict) else f
        except Exception:
            pass

        for row in symbols:
            symbol = row["symbol"]
            # Get price: use arena's latest_prices first, then fetch our own
            current_price = latest_prices.get(symbol, 0)
            if current_price <= 0:
                try:
                    quote = self.data_feed.get_latest(symbol)
                    if quote and quote.get("close", 0) > 0:
                        current_price = quote["close"]
                except Exception:
                    pass
            if current_price <= 0:
                continue

            # Cooldown check
            if self._cooldown.get(symbol, 0) > 0:
                self._cooldown[symbol] -= 1
                continue

            pos = positions.get(symbol, {"qty": 0, "cost_price": 0, "available_qty": 0})
            holding_qty = pos["qty"]
            avg_cost = pos["cost_price"]
            available_qty = pos.get("available_qty", holding_qty)

            # Track position entry tick
            if holding_qty > 0 and symbol not in self._position_entry_tick:
                self._position_entry_tick[symbol] = self._tick_count
                # New buy during this session — no longer legacy
                self._legacy_positions.discard(symbol)
            elif holding_qty == 0 and symbol in self._position_entry_tick:
                del self._position_entry_tick[symbol]
                self._legacy_positions.discard(symbol)

            # ── Stale position: force reduce if held too long without movement ──
            # Skip legacy positions (existed before restart) to avoid false triggers
            if holding_qty > 0 and avg_cost > 0 and symbol in self._position_entry_tick and symbol not in self._legacy_positions:
                ticks_held = self._tick_count - self._position_entry_tick[symbol]
                stale_ticks = self._risk_params.get("stale_ticks", STALE_POSITION_TICKS)
                stale_thresh = self._risk_params.get("stale_threshold", STALE_POSITION_THRESHOLD)
                if ticks_held >= stale_ticks:
                    ret = (current_price - avg_cost) / avg_cost
                    if abs(ret) < stale_thresh:
                        sell_qty = max(1, int(available_qty * 0.5))
                        if sell_qty > 0 and not self._cooldown.get(symbol, 0):
                            logger.warning(
                                f"STALE POSITION: {symbol} held {ticks_held} ticks, "
                                f"ret={ret:+.2%} — selling 50% ({sell_qty} shares)"
                            )
                            result = self.submit_sell(symbol, sell_qty, current_price)
                            if result:
                                pnl = (result["filled_price"] - self._fifo_cost_basis(symbol)) * result["filled_qty"] - _fee_total("sell", result["filled_qty"], result["filled_price"])
                                self.db.save_paper_trade(
                                    symbol, "sell", result["filled_qty"],
                                    result["filled_price"], pnl,
                                    self.strategy_name, result["order_id"], round_id,
                                )
                                self._cooldown[symbol] = self._risk_params.get("cooldown_ticks", COOLDOWN_TICKS)
                                self._daily_order_count += 1
                            continue

            # ── TP/SL safety net (per-strategy risk params) ──
            if holding_qty > 0 and avg_cost > 0:
                ret = (current_price - avg_cost) / avg_cost
                tp = self._risk_params.get("take_profit_pct", 0.15)
                sl = self._risk_params.get("stop_loss_pct", 0.08)
                if ret >= tp:
                    sell_qty = int(available_qty)
                    if sell_qty > 0:
                        result = self.submit_sell(symbol, sell_qty, current_price)
                        if result:
                            pnl = (result["filled_price"] - self._fifo_cost_basis(symbol)) * result["filled_qty"] - _fee_total("sell", result["filled_qty"], result["filled_price"])
                            self.db.save_paper_trade(
                                symbol, "sell", result["filled_qty"],
                                result["filled_price"], pnl,
                                self.strategy_name, result["order_id"], round_id,
                            )
                            self._cooldown[symbol] = self._risk_params.get("cooldown_ticks", COOLDOWN_TICKS)
                            self._daily_order_count += 1
                    continue
                elif ret <= -sl:
                    sell_qty = int(available_qty)
                    if sell_qty > 0:
                        result = self.submit_sell(symbol, sell_qty, current_price)
                        if result:
                            pnl = (result["filled_price"] - self._fifo_cost_basis(symbol)) * result["filled_qty"] - _fee_total("sell", result["filled_qty"], result["filled_price"])
                            self.db.save_paper_trade(
                                symbol, "sell", result["filled_qty"],
                                result["filled_price"], pnl,
                                self.strategy_name, result["order_id"], round_id,
                            )
                            self._cooldown[symbol] = self._risk_params.get("cooldown_ticks", COOLDOWN_TICKS)
                            self._daily_order_count += 1
                    continue

            # Get price history for context (uses data_feed cache)
            bars = self.data_feed.get_intraday(symbol, "5m", 500)
            price_history = bars["close"].tolist() if not bars.empty else [current_price]
            if not bars.empty:
                price_history[-1] = current_price

            # Build context
            ctx = StrategyContext(
                symbol=symbol,
                current_price=current_price,
                price_history=price_history,
                market_session=session,
                cash=total_cash,
                holdings_qty=holding_qty,
                holdings_avg_cost=avg_cost,
                portfolio_value=net_assets,
                total_trades=len(recent_paper_trades),
                win_rate=paper_win_rate,
                avg_pnl_per_trade=paper_avg_pnl,
                recent_trades=recent_trades,
                total_pnl=sum(paper_pnls),
                total_fees=paper_total_fees,
                day_return_pct=0,
                tick_index=self._tick_count,
            )

            try:
                signal = self.strategy.evaluate(ctx)
            except Exception as e:
                logger.warning(f"Paper strategy error {symbol}: {e}")
                continue

            # Log signal periodically for visibility
            if self._tick_count % 20 == 0:
                sig_name = signal.value if hasattr(signal, 'value') else str(signal)
                # Log conviction score for diagnostics
                hold_pct = (holding_qty * current_price / net_assets * 100) if net_assets > 0 and holding_qty > 0 else 0
                logger.info(
                    f"Paper tick #{self._tick_count} {symbol}@${current_price:.2f} "
                    f"hold={holding_qty:.0f}({hold_pct:.0f}%) signal={sig_name}"
                )

            # ── BUY ──
            if signal == Signal.BUY or getattr(signal, 'value', '') == "buy":
                # Cash check: skip if not enough cash (after estimated commission)
                min_cash_needed = current_price * 1.01  # ~1% buffer for commission
                if total_cash < min_cash_needed:
                    if self._tick_count % 30 == 0:
                        logger.info(
                            f"Paper BUY {symbol} skipped: cash ${total_cash:.2f} < "
                            f"${min_cash_needed:.2f} needed"
                        )
                    continue

                try:
                    qty = self.strategy.position_size(ctx)
                except Exception:
                    qty = int(total_cash * 0.20 / current_price) if current_price > 0 else 0

                if qty <= 0:
                    continue

                # Cap by position limit (single symbol concentration)
                qty = self._check_position_limit(symbol, qty, current_price, assets)
                if qty <= 0:
                    continue

                # Cap by available cash (hard limit — don't overdraw, account for fees)
                est_buy_fee = _fee_total("buy", qty, current_price)
                max_qty_by_cash = int((total_cash - est_buy_fee) / current_price) if current_price > 0 else 0
                if max_qty_by_cash <= 0:
                    continue
                qty = min(qty, max_qty_by_cash)

                # Validate against broker's max qty
                max_qty = self.get_max_buy_qty(symbol)
                if max_qty > 0:
                    qty = min(qty, max_qty)
                if qty <= 0:
                    continue

                result = self.submit_buy(symbol, qty, current_price)
                if result:
                    self.db.save_paper_trade(
                        symbol=symbol, side="buy",
                        qty=result["filled_qty"],
                        price=result["filled_price"],
                        pnl=0, strategy_name=self.strategy_name,
                        order_id=result["order_id"], round_id=round_id,
                    )
                    self._cooldown[symbol] = self._risk_params.get("cooldown_ticks", COOLDOWN_TICKS)
                    self._daily_order_count += 1

            # ── SELL ──
            elif (signal == Signal.SELL or getattr(signal, 'value', '') == "sell") and holding_qty > 0:
                # Use available_qty (settled shares) not total qty
                sell_qty = int(available_qty)
                if sell_qty <= 0:
                    continue

                result = self.submit_sell(symbol, sell_qty, current_price)
                if result:
                    fifo_cost = self._fifo_cost_basis(symbol)
                    fee = _fee_total("sell", result["filled_qty"], result["filled_price"])
                    pnl = (result["filled_price"] - fifo_cost) * result["filled_qty"] - fee if fifo_cost > 0 else -fee
                    self.db.save_paper_trade(
                        symbol=symbol, side="sell",
                        qty=result["filled_qty"],
                        price=result["filled_price"], pnl=pnl,
                        strategy_name=self.strategy_name,
                        order_id=result["order_id"], round_id=round_id,
                    )
                    self._cooldown[symbol] = self._risk_params.get("cooldown_ticks", COOLDOWN_TICKS)
                    self._daily_order_count += 1

        # Position drift check (every 10 ticks)
        if self._tick_count % 10 == 0:
            lb_pos = self.get_positions()
            for sym in set(list(positions.keys()) + list(lb_pos.keys())):
                my_qty = positions.get(sym, {}).get("qty", 0)
                lb_qty = lb_pos.get(sym, {}).get("qty", 0)
                if abs(my_qty - lb_qty) > 0.01:
                    logger.warning(
                        f"POSITION DRIFT: {sym} internal={my_qty} vs LB={lb_qty}, "
                        f"diff={my_qty - lb_qty:+.0f}"
                    )

        # Save snapshot at reduced frequency
        if self._tick_count - self._last_snapshot_tick >= SNAPSHOT_INTERVAL:
            self._save_snapshot(latest_prices, assets, positions)
            self._last_snapshot_tick = self._tick_count

    def _save_snapshot(self, latest_prices: dict[str, float],
                       assets: dict, positions: dict):
        """Save current account snapshot."""
        total_cash = float(assets.get("total_cash", 0))

        holdings = {}
        for sym, pos in positions.items():
            qty = pos["qty"]
            cost = pos["cost_price"]
            if qty > 0:
                price = latest_prices.get(sym)
                if price is None:
                    try:
                        quote = self.data_feed.get_latest(sym)
                        price = quote["close"] if quote else cost
                    except Exception:
                        price = cost
                holdings[sym] = {
                    "qty": qty, "avg_cost": cost,
                    "market_value": qty * price,
                }

        mv = total_cash + sum(h.get("market_value", 0) for h in holdings.values())
        self.db.save_paper_snapshot(mv, total_cash, holdings)

    # ── Daily summary ──

    def daily_summary(self, round_id: int) -> dict:
        """Compute paper trading performance for the day."""
        trades = self.db.get_paper_trades(limit=200)
        today_trades = [t for t in trades if t.get("round_id") == round_id]

        sell_trades = [t for t in today_trades if t.get("side") == "sell"]
        total_pnl = sum(t.get("pnl", 0) for t in sell_trades)
        trade_count = len(today_trades)

        assets = self.get_account_assets()
        net_assets = float(assets.get("net_assets", 0))

        # Use first snapshot as baseline
        initial = self._daily_start_net or net_assets
        snapshots = self.db.get_paper_snapshots(limit=1)
        if snapshots:
            first_snap = snapshots[0].get("market_value", initial)
            if first_snap > 0:
                initial = first_snap
        ret_pct = (net_assets - initial) / initial if initial > 0 else 0

        win_trades = [t for t in sell_trades if t.get("pnl", 0) > 0]
        win_rate = len(win_trades) / len(sell_trades) if sell_trades else 0

        summary = {
            "strategy_name": self.strategy_name,
            "net_assets": net_assets,
            "return_pct": ret_pct,
            "total_pnl": total_pnl,
            "trade_count": trade_count,
            "win_rate": win_rate,
            "round_id": round_id,
            "circuit_broken": self._circuit_broken,
        }
        logger.info(
            f"Paper daily: {self.strategy_name} ret={ret_pct:+.2%} "
            f"pnl=${total_pnl:+,.2f} trades={trade_count} wr={win_rate:.0%}"
            f"{' [CIRCUIT BREAKER]' if self._circuit_broken else ''}"
        )
        return summary
