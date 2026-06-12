"""Arena Engine v4 — LLM-generated strategy competitive evolution.

10 contestants, each trading all 4 stocks simultaneously.
Daily cycle:
  - Trading hours: run ticks every N seconds
  - Market close: evaluate, eliminate losers, genetic backfill via LLM, cleanup, push report
  - Night: pause (no data fetch, no quant)
"""

import asyncio
import json
import logging
import random
import statistics
from datetime import datetime, timezone, timedelta

from fee_schedule import estimate_fee_total
from data_feed import DataFeed, get_market_session
from db import ArenaDB
from strategies.strategy_context import (
    StrategyContext, StrategyInterface, Signal,
    load_strategy_from_source,
)
from strategies.llm_generator import generate_random_strategy, mutate_strategy
from strategies.namer import generate_unique_name
from paper_trader import PaperTrader

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
ET = timezone(timedelta(hours=-4))


class Contestant:
    """A strategy running in the arena. Trades all symbols."""

    def __init__(self, cid: int, name: str, source_code: str,
                 description: str = "",
                 cash: float = 20000, holdings_json: str = "{}",
                 generation: int = 0):
        self.cid = cid
        self.name = name
        self.source_code = source_code
        self.description = description
        self.cash = cash
        self.holdings: dict[str, dict] = (
            json.loads(holdings_json) if isinstance(holdings_json, str)
            else holdings_json
        )
        self.generation = generation
        self.total_fees = 0.0  # cumulative trading fees paid

        self.strategy: StrategyInterface | None = None
        if source_code:
            try:
                self.strategy = load_strategy_from_source(source_code)
            except Exception as e:
                logger.warning(f"Strategy load failed for {name}: {e}")

        self.cooldown_remaining: int = 0

    def get_holding(self, symbol: str) -> float:
        return self.holdings.get(symbol, {}).get("qty", 0)

    def buy(self, symbol: str, price: float, qty: int) -> bool:
        cost = qty * price
        fee = estimate_fee_total("buy", qty, price)
        total_cost = cost + fee
        if total_cost > self.cash:
            # Try reducing qty to fit within cash (including fee)
            qty = int((self.cash - 1.00) / (price + price * 0.013))  # conservative fee estimate
            if qty <= 0:
                return False
            cost = qty * price
            fee = estimate_fee_total("buy", qty, price)
            total_cost = cost + fee
            if total_cost > self.cash or qty <= 0:
                return False
        self.cash -= total_cost  # deduct cost + fee
        if symbol in self.holdings:
            old = self.holdings[symbol]
            total_qty = old["qty"] + qty
            avg = (old["qty"] * old["avg_cost"] + cost) / total_qty
            self.holdings[symbol] = {"qty": total_qty, "avg_cost": avg}
        else:
            self.holdings[symbol] = {"qty": qty, "avg_cost": price}
        self.total_fees += fee
        return True

    def sell(self, symbol: str, price: float, qty: int) -> float:
        if symbol not in self.holdings:
            return 0
        h = self.holdings[symbol]
        qty = min(qty, h["qty"])
        if qty <= 0:
            return 0
        proceeds = qty * price
        cost_basis = qty * h["avg_cost"]
        fee = estimate_fee_total("sell", qty, price)
        pnl = proceeds - cost_basis - fee  # deduct fee from PnL
        self.cash += proceeds - fee  # deduct fee from cash received
        h["qty"] -= qty
        if h["qty"] < 0.001:
            del self.holdings[symbol]
        self.total_fees += fee
        return pnl

    def market_value(self, prices: dict) -> float:
        pos_val = sum(
            h["qty"] * prices.get(sym, h["avg_cost"])
            for sym, h in self.holdings.items()
        )
        return self.cash + pos_val


class ArenaEngine:
    def __init__(self, config: dict):
        self.config = config
        self.db = ArenaDB(config.get("db_path", "arena.db"))
        self.data_feed = DataFeed(
            proxy=config.get("proxy"),
            history_days=config.get("history_days", 180),
        )

        self.symbols = config.get("symbols", [])
        self.initial_capital = config.get("initial_capital", 20000)
        self.max_contestants = config.get("arena", {}).get("max_contestants", 10)
        self.tick_interval = config.get("tick_interval", 10)

        self.contestants: list[Contestant] = []
        self.round_id = None
        self.running = False
        self.tick_count = 0
        self._latest_prices: dict[str, float] = {sym: 0 for sym in self.symbols}

        self._was_trading = False
        self._last_eval_date = None

        # Paper trader
        self.paper_trader: PaperTrader | None = None
        if config.get("paper_trading", {}).get("enabled", True):
            try:
                self.paper_trader = PaperTrader(
                    db=self.db, data_feed=self.data_feed,
                    symbols=self.symbols,
                )
                self.paper_trader.load_champion_strategy()
                logger.info("Paper trader initialized")
            except Exception as e:
                logger.warning(f"Paper trader init failed: {e}")
                self.paper_trader = None

    # ── Init ──

    def initialize(self):
        self._load_contestants()
        if not self.contestants:
            logger.info("No active contestants — generating 10 via LLM...")
            self._create_initial_contestants()

        rnd = self.db.get_active_round()
        if rnd:
            self.round_id = rnd["round_id"]
        else:
            self._start_new_round()

        logger.info(
            f"Arena initialized: {len(self.contestants)} contestants, "
            f"{len(self.symbols)} symbols, round {self.round_id}"
        )

    def _load_contestants(self):
        for r in self.db.get_active_contestants():
            c = Contestant(
                cid=r["contestant_id"],
                name=r["name"],
                source_code=r.get("source_code", ""),
                description=r.get("description", ""),
                cash=r["cash"],
                holdings_json=r["holdings"],
                generation=r["generation"],
            )
            self.contestants.append(c)

    def _create_initial_contestants(self):
        rnd = self.db.get_active_round()
        round_id = rnd["round_id"] if rnd else self._start_new_round()
        existing = {c.name for c in self.contestants}

        for _ in range(self.max_contestants):
            name = generate_unique_name(existing)
            source_code, description = self._gen_or_fallback()
            cid = self.db.add_contestant(
                name=name,
                genome={"type": "llm", "version": 4},
                round_entered=round_id,
                symbol="",  # all symbols
                generation=0,
                source_code=source_code,
                description=description,
            )
            self.contestants.append(Contestant(
                cid=cid, name=name, source_code=source_code,
                description=description, cash=self.initial_capital,
            ))
            existing.add(name)
            logger.info(f"  NEW: {name} — {description[:60]}")

    def _gen_or_fallback(self) -> tuple[str, str]:
        try:
            result = generate_random_strategy()
            if result:
                return result["source_code"], result["description"]
        except Exception as e:
            logger.warning(f"LLM gen failed: {e}")
        return self._fallback_strategy()

    def _fallback_strategy(self) -> tuple[str, str]:
        return (
            "class ContestantStrategy(StrategyInterface):\n"
            "    def evaluate(self, ctx):\n"
            "        prices = ctx.price_history\n"
            "        if len(prices) < 10:\n"
            "            return Signal.HOLD\n"
            "        ma5 = sum(prices[-5:]) / 5.0\n"
            "        ma10 = sum(prices[-10:]) / 10.0\n"
            "        # Buy on short-term uptrend crossing above longer MA\n"
            "        if ma5 > ma10 * 1.001 and ctx.holdings_qty == 0:\n"
            "            return Signal.BUY\n"
            "        # Sell when short MA crosses below longer MA\n"
            "        elif ma5 < ma10 * 0.999 and ctx.holdings_qty > 0:\n"
            "            return Signal.SELL\n"
            "        return Signal.HOLD\n"
            "\n"
            "    def position_size(self, ctx):\n"
            "        if ctx.current_price <= 0:\n"
            "            return 0\n"
            "        return int(ctx.cash * 0.25 / ctx.current_price)\n",
            "MA crossover fallback"
        )

    def _start_new_round(self) -> int:
        self.round_id = self.db.create_round()
        self.tick_count = 0
        logger.info(f"New round {self.round_id}")
        return self.round_id

    # ── Market hours ──

    def is_trading_hours(self) -> bool:
        return get_market_session() in ("pre_market", "regular", "post_market")

    # ── Tick ──

    def process_tick(self):
        market_session = get_market_session()

        # Fetch prices
        price_data: dict[str, tuple[list[float], float]] = {}
        for symbol in self.symbols:
            quote = self.data_feed.get_latest(symbol)
            if not quote or quote["close"] <= 0:
                continue
            current_price = quote["close"]
            bars = self.data_feed.get_intraday(symbol, "5m", 500)
            price_history = bars["close"].tolist() if not bars.empty else [current_price]
            if not bars.empty:
                price_history[-1] = current_price
            self._latest_prices[symbol] = current_price
            price_data[symbol] = (price_history, current_price)

        if any(p > 0 for p in self._latest_prices.values()):
            self.db.save_tick_prices(self.round_id, self._latest_prices)

        # Run each contestant on each symbol
        for c in self.contestants:
            if c.strategy is None:
                continue
            if c.cooldown_remaining > 0:
                c.cooldown_remaining -= 1
                continue

            for symbol, (price_history, current_price) in price_data.items():
                holding_qty = c.get_holding(symbol)
                avg_cost = c.holdings.get(symbol, {}).get("avg_cost", 0)
                total_value = c.market_value(self._latest_prices)

                # TP/SL safety net
                if holding_qty > 0 and avg_cost > 0:
                    ret = (current_price - avg_cost) / avg_cost
                    if ret >= 0.15 or ret <= -0.08:
                        pnl = c.sell(symbol, current_price, holding_qty)
                        self.db.save_trade(c.cid, self.round_id, symbol, "sell",
                                           holding_qty, current_price, pnl)
                        self._sync(c)
                        continue

                # Build context
                trades = self.db.get_trades(c.cid, self.round_id)
                pnls = [t["pnl"] for t in trades if t["side"] == "sell" and t.get("pnl")]
                recent = [{"side": t["side"], "qty": t["qty"],
                           "price": t["price"], "pnl": t.get("pnl", 0)}
                          for t in trades[-20:]]
                total_pnl = sum(pnls)
                wr = sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0
                avg_pnl = statistics.mean(pnls) if pnls else 0
                day_ret = (total_value - self.initial_capital) / self.initial_capital

                ctx = StrategyContext(
                    symbol=symbol, current_price=current_price,
                    price_history=price_history,
                    market_session=market_session,
                    cash=c.cash, holdings_qty=holding_qty,
                    holdings_avg_cost=avg_cost,
                    portfolio_value=total_value,
                    total_trades=len(trades), win_rate=wr,
                    avg_pnl_per_trade=avg_pnl, recent_trades=recent,
                    total_pnl=total_pnl, tick_index=self.tick_count,
                    day_return_pct=day_ret,
                    total_fees=c.total_fees,
                )

                try:
                    signal = c.strategy.evaluate(ctx)
                except Exception as e:
                    logger.warning(f"Strategy error {c.name}/{symbol}: {e}")
                    continue

                if signal == Signal.BUY or getattr(signal, 'value', '') == "buy":
                    try:
                        qty = c.strategy.position_size(ctx)
                    except Exception:
                        qty = int(c.cash * 0.20 / current_price) if current_price > 0 else 0
                    if qty > 0 and c.buy(symbol, current_price, qty):
                        self.db.save_trade(c.cid, self.round_id, symbol, "buy",
                                           qty, current_price)
                        c.cooldown_remaining = 1

                elif (signal == Signal.SELL or getattr(signal, 'value', '') == "sell") and holding_qty > 0:
                    pnl = c.sell(symbol, current_price, holding_qty)
                    self.db.save_trade(c.cid, self.round_id, symbol, "sell",
                                       holding_qty, current_price, pnl)
                    c.cooldown_remaining = 1

            self._sync(c)

        # Snapshots
        snaps = [(c.cid, c.market_value(self._latest_prices)) for c in self.contestants]
        if snaps:
            self.db.save_contestant_snapshots(self.round_id, snaps)
        self.tick_count += 1

        # Paper trading tick
        if self.paper_trader:
            try:
                self.paper_trader.process_tick(self.round_id, self._latest_prices)
            except Exception as e:
                logger.error(f"Paper trader tick error: {e}", exc_info=True)

    def _sync(self, c: Contestant):
        self.db.update_contestant_portfolio(c.cid, c.cash, c.holdings)

    # ── Daily post-market ──

    def _daily_post_market(self):
        now_et = datetime.now(ET)
        today = now_et.strftime("%Y-%m-%d")
        if self._last_eval_date == today:
            return

        logger.info(f"=== DAILY POST-MARKET: {today} ET ===")

        # Paper trader daily summary
        if self.paper_trader:
            try:
                summary = self.paper_trader.daily_summary(self.round_id)
                logger.info(f"Paper daily summary: {summary}")
            except Exception as e:
                logger.error(f"Paper daily summary error: {e}")

        elim_summary = self._daily_evaluate()
        self._daily_cleanup()

        # Activate new champion for paper trading
        if self.paper_trader:
            try:
                self.paper_trader.activate_champion_strategy()
                self.paper_trader.reset_daily_state()
            except Exception as e:
                logger.error(f"Paper champion activation error: {e}")

        self._daily_report(elim_summary)
        self.data_feed.clear_cache()
        self._last_eval_date = today

    @staticmethod
    def _consecutive_zero_trades(evals: list[dict]) -> int:
        """Count consecutive most-recent evaluations with trade_count == 0."""
        count = 0
        for e in reversed(evals):
            if e.get("trade_count", 0) == 0:
                count += 1
            else:
                break
        return count

    def _daily_evaluate(self) -> dict:
        if not self.contestants:
            self._create_initial_contestants()
            return {"eliminated": 0, "bred": len(self.contestants)}

        rankings = []
        for c in self.contestants:
            mv = c.market_value(self._latest_prices)
            ret = (mv - self.initial_capital) / self.initial_capital
            trades = self.db.get_trades(c.cid, self.round_id)
            pnls = [t["pnl"] for t in trades if t["side"] == "sell" and t.get("pnl")]
            sharpe = 0
            if len(pnls) > 1:
                s = statistics.stdev(pnls)
                sharpe = statistics.mean(pnls) / s if s > 0 else 0
            wr = sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0

            self.db.save_evaluation(
                self.round_id, c.cid, return_pct=ret,
                total_pnl=mv - self.initial_capital,
                sharpe=sharpe, win_rate=wr,
                trade_count=len(trades),
                buy_count=sum(1 for t in trades if t["side"] == "buy"),
                sell_count=sum(1 for t in trades if t["side"] == "sell"),
            )
            rankings.append({"c": c, "ret": ret, "mv": mv,
                             "trades": len(trades), "sharpe": sharpe, "wr": wr})

        rankings.sort(key=lambda x: x["ret"], reverse=True)
        for i, r in enumerate(rankings):
            c = r["c"]
            logger.info(f"  #{i+1} {c.name:25s} ret={r['ret']:+.2%} trades={r['trades']}")

        # Eliminate negatives
        to_elim = [r for r in rankings if r["ret"] < 0]

        # Eliminate contestants with 3+ consecutive no-trade evaluation periods
        for r in rankings:
            if r in to_elim:
                continue
            c = r["c"]
            evals = self.db.get_contestant_evaluations(c.cid)
            if self._consecutive_zero_trades(evals) >= 3:
                to_elim.append(r)

        for r in to_elim:
            c = r["c"]
            evals = self.db.get_contestant_evaluations(c.cid)
            no_trade_days = self._consecutive_zero_trades(evals)

            if r["ret"] < 0:
                reason = f"daily {r['ret']:+.2%}, {r['trades']} trades, WR {r['wr']:.0%}"
            else:
                reason = f"连续{no_trade_days}天无交易"

            analysis = {"summary": reason, "return_pct": r["ret"]}
            self.db.save_elimination(c.cid, c.name, c.source_code, r["ret"],
                                     analysis, self.round_id)
            self.db.eliminate_contestant(c.cid, analysis["summary"])
            self.contestants.remove(c)
            logger.info(f"  ELIMINATED: {c.name} ({r['ret']:+.2%})")

        # Breed replacements
        n_needed = self.max_contestants - len(self.contestants)
        if n_needed > 0:
            self._breed_replacements(n_needed, rankings)

        return {"eliminated": len(to_elim), "bred": n_needed}

    def _breed_replacements(self, n: int, rankings: list[dict]):
        logger.info(f"  Breeding {n} replacements (survivors: {len(self.contestants)})")
        existing = {c.name for c in self.contestants}
        base_gen = max((c.generation for c in self.contestants), default=0) + 1
        winners = [r for r in rankings if r["ret"] >= 0]

        for i in range(n):
            name = generate_unique_name(existing)
            source_code = ""
            description = "unknown"
            parent_ids = []

            if winners:
                parent = random.choice(winners)
                pc: Contestant = parent["c"]
                parent_ids = [pc.cid]
                note = (f"+{parent['ret']:.1%}, {parent['trades']} trades, "
                        f"WR {parent['wr']:.0%}")
                try:
                    result = mutate_strategy(pc.source_code, note)
                    if result:
                        source_code = result["source_code"]
                        description = result["description"]
                except Exception as e:
                    logger.warning(f"Mutation failed: {e}")

            if not source_code:
                source_code, description = self._gen_or_fallback()

            gen = base_gen + i
            cid = self.db.add_contestant(
                name=name, genome={"type": "llm", "version": 4},
                round_entered=self.round_id, symbol="",
                generation=gen, parent_ids=parent_ids,
                source_code=source_code, description=description,
            )
            self.contestants.append(Contestant(
                cid=cid, name=name, source_code=source_code,
                description=description, cash=self.initial_capital,
                generation=gen,
            ))
            existing.add(name)
            logger.info(f"  BRED: {name} (gen {gen}) — {description[:50]}")

    def _daily_cleanup(self):
        old = self.round_id
        self.db.complete_round(old)
        self._start_new_round()
        self.db.cleanup_old_tick_data(keep_round_id=self.round_id)

    def _daily_report(self, summary: dict):
        try:
            from report import send_arena_report
            send_arena_report()
            logger.info("Daily report sent")
        except Exception as e:
            logger.error(f"Report failed: {e}", exc_info=True)

    # ── Status ──

    def get_status(self) -> dict:
        rankings = []
        for c in self.contestants:
            mv = c.market_value(self._latest_prices)
            ret = (mv - self.initial_capital) / self.initial_capital
            # Trade stats for win rate
            trades = self.db.get_trades(c.cid, self.round_id)
            sell_trades = [t for t in trades if t.get("side") == "sell"]
            win_trades = [t for t in sell_trades if (t.get("pnl") or 0) > 0]
            total_trades = len(trades)
            total_sells = len(sell_trades)
            win_count = len(win_trades)
            win_rate = round(win_count / total_sells, 4) if total_sells > 0 else 0
            rankings.append({
                "contestant_id": c.cid,
                "name": c.name,
                "description": c.description,
                "generation": c.generation,
                "market_value": round(mv, 2),
                "return_pct": round(ret * 100, 2),
                "cash": round(c.cash, 2),
                "holdings": c.holdings,
                "strategy_loaded": c.strategy is not None,
                "total_trades": total_trades,
                "win_count": win_count,
                "loss_count": total_sells - win_count,
                "win_rate": win_rate,
                "total_fees": round(c.total_fees, 2),
            })
        rankings.sort(key=lambda x: x["return_pct"], reverse=True)

        return {
            "running": self.running,
            "round_id": self.round_id,
            "tick_count": self.tick_count,
            "tick_interval": self.tick_interval,
            "market_open": self.is_trading_hours(),
            "market_session": get_market_session(),
            "total_contestants": len(self.contestants),
            "symbols": self.symbols,
            "rankings": rankings,
            "latest_prices": {s: round(p, 2) for s, p in self._latest_prices.items()},
            "paper_trading": self.paper_trader is not None,
        }

    # ── Main Loop ──

    async def run(self):
        logger.info("=" * 50)
        logger.info(f"QUANT ARENA v4 — {len(self.contestants)} contestants × {len(self.symbols)} symbols")
        logger.info("=" * 50)
        self.running = True

        while self.running:
            try:
                if self.is_trading_hours():
                    if not self._was_trading:
                        logger.info("Market OPEN — starting ticks")
                        self.data_feed.clear_cache()
                        # Reset paper trader daily state
                        if self.paper_trader:
                            try:
                                self.paper_trader.reset_daily_state()
                            except Exception as e:
                                logger.error(f"Paper daily reset error: {e}")
                    self._was_trading = True
                    self.process_tick()
                    await asyncio.sleep(self.tick_interval)
                else:
                    if self._was_trading:
                        logger.info("Market CLOSED — daily post-market")
                        self._daily_post_market()
                        self._was_trading = False
                    await asyncio.sleep(60)
            except Exception as e:
                logger.error(f"Loop error: {e}", exc_info=True)
                await asyncio.sleep(60)

    def stop(self):
        self.running = False
