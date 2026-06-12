"""FastAPI for Arena v4 — 10 contestants × 4 stocks + paper trading."""

import sqlite3
import json
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse

app = FastAPI(title="TankEcho Quant Arena v4")
_engine = None


def set_engine(engine):
    global _engine
    _engine = engine


_static_dir = Path(__file__).parent / "static"
if _static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")


@app.get("/")
def index():
    return RedirectResponse(url="/static/index.html")


@app.get("/api/status")
def status():
    if not _engine:
        return {"running": False}
    return _engine.get_status()


@app.get("/api/rounds")
def rounds():
    if not _engine:
        return []
    conn = sqlite3.connect(_engine.db.db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM rounds ORDER BY round_id DESC LIMIT 14").fetchall()
    result = [dict(r) for r in rows]
    conn.close()
    return result


@app.get("/api/eliminations")
def eliminations(limit: int = 20):
    if not _engine:
        return []
    return _engine.db.get_elimination_history(limit)


@app.get("/api/contestant/{cid}")
def contestant_detail(cid: int):
    if not _engine:
        return {"error": "no engine"}
    c = _engine.db.get_contestant(cid)
    if not c:
        return {"error": "not found"}
    # Add trade stats
    trades = _engine.db.get_trades(cid, _engine.round_id)
    sell_trades = [t for t in trades if t.get("side") == "sell"]
    win_trades = [t for t in sell_trades if (t.get("pnl") or 0) > 0]
    loss_trades = [t for t in sell_trades if (t.get("pnl") or 0) < 0]
    total_sells = len(sell_trades)
    win_rate = round(len(win_trades) / total_sells, 4) if total_sells > 0 else 0
    total_pnl = sum(t.get("pnl", 0) for t in sell_trades)
    avg_pnl = round(total_pnl / total_sells, 2) if total_sells > 0 else 0
    c["trade_stats"] = {
        "total_trades": len(trades),
        "buy_count": sum(1 for t in trades if t.get("side") == "buy"),
        "sell_count": total_sells,
        "win_count": len(win_trades),
        "loss_count": len(loss_trades),
        "win_rate": win_rate,
        "total_pnl": round(total_pnl, 2),
        "avg_pnl_per_trade": avg_pnl,
        "best_trade": round(max((t.get("pnl", 0) for t in sell_trades), default=0), 2),
        "worst_trade": round(min((t.get("pnl", 0) for t in sell_trades), default=0), 2),
    }
    return c


@app.get("/api/trades/{cid}")
def contestant_trades(cid: int):
    if not _engine:
        return []
    return _engine.db.get_trades(cid)


@app.get("/api/kline/{symbol}")
def kline(symbol: str, count: int = 200):
    """Get K-line (candlestick) data from longbridge for charting."""
    if not _engine:
        return []
    try:
        df = _engine.data_feed.get_history(symbol, period=f"{count}d", interval="1d")
        if df.empty:
            return []
        result = []
        for idx, row in df.iterrows():
            result.append({
                "date": idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx),
                "open": float(row.get("open", 0)),
                "close": float(row.get("close", 0)),
                "high": float(row.get("high", 0)),
                "low": float(row.get("low", 0)),
                "volume": int(float(row.get("volume", 0))),
            })
        return result
    except Exception as e:
        return []


@app.get("/api/curves")
def curves(round_id: int = None):
    """Get asset curves for all contestants over time (cross-round continuous).

    Returns {dates: [...], series: [{name, values}], initial_capital: 20000}
    """
    if not _engine:
        return {"dates": [], "series": []}
    conn = sqlite3.connect(_engine.db.db_path)
    conn.row_factory = sqlite3.Row

    contestants = {}
    rows = conn.execute("SELECT contestant_id, name FROM contestants").fetchall()
    for r in rows:
        contestants[r["contestant_id"]] = r["name"]

    rows = conn.execute(
        "SELECT contestant_id, market_value, timestamp "
        "FROM contestant_snapshots ORDER BY id"
    ).fetchall()
    conn.close()

    if not rows:
        return {"dates": [], "series": [], "initial_capital": 20000}

    from collections import OrderedDict
    time_map = OrderedDict()
    for r in rows:
        ts = r["timestamp"][:19]
        if ts not in time_map:
            time_map[ts] = {}
        time_map[ts][r["contestant_id"]] = r["market_value"]

    dates = list(time_map.keys())
    active_cids = set()
    for snap in time_map.values():
        active_cids.update(snap.keys())

    series = []
    for cid in sorted(active_cids):
        name = contestants.get(cid, f"#{cid}")
        values = []
        for ts in dates:
            values.append(time_map[ts].get(cid, None))
        series.append({"name": name, "values": values})

    unique_date_parts = set()
    for d in dates:
        if "T" in d:
            unique_date_parts.add(d.split("T")[0])
    multi_day = len(unique_date_parts) > 1

    short_dates = []
    for d in dates:
        if "T" in d:
            date_part, time_part = d.split("T")
            if multi_day:
                short_dates.append(f"{date_part[5:]} {time_part[:5]}")
            else:
                short_dates.append(time_part[:5])
        else:
            short_dates.append(d)

    return {
        "dates": short_dates,
        "series": series,
        "initial_capital": _engine.initial_capital,
    }


@app.post("/api/force-daily-eval")
def force_daily_eval():
    if not _engine:
        return {"error": "no engine"}
    _engine._daily_post_market()
    return {"status": "ok"}


@app.post("/api/match/stop")
def match_stop():
    if not _engine:
        return {"error": "no engine"}
    _engine.stop()
    return {"status": "ok"}


@app.post("/api/match/start")
def match_start():
    if not _engine:
        return {"error": "no engine"}
    _engine.running = True
    return {"status": "ok", "running": True}


@app.post("/api/match/pause")
def match_pause():
    if not _engine:
        return {"error": "no engine"}
    _engine.running = False
    return {"status": "ok", "running": False}


@app.post("/api/match/tick-interval")
def set_tick_interval(request: dict):
    if not _engine:
        return {"error": "no engine"}
    _engine.tick_interval = request.get("interval", 10)
    return {"status": "ok", "tick_interval": _engine.tick_interval}


# ── Paper Trading Endpoints ──

@app.get("/api/paper/status")
def paper_status():
    """Get paper trading account status."""
    if not _engine or not hasattr(_engine, 'paper_trader') or not _engine.paper_trader:
        return {"error": "no paper trader"}
    return _engine.paper_trader.get_status()


@app.get("/api/paper/trades")
def paper_trades(limit: int = 100):
    """Get recent paper trades — from Longbridge real order history."""
    if not _engine or not hasattr(_engine, 'paper_trader') or not _engine.paper_trader:
        return []
    # Primary: use Longbridge real trade history
    lb_trades = _engine.paper_trader.get_lb_trades(days=7)
    if lb_trades:
        # Calculate PnL per sell using FIFO matching with LB's cost_price
        # Build buy queue per symbol for FIFO cost
        from collections import defaultdict
        buy_queues: dict[str, list] = defaultdict(list)  # symbol -> [(qty, price)]
        # Process chronologically (oldest first) — LB returns newest first
        for t in reversed(lb_trades):
            sym = t["symbol"]
            if t["side"] == "buy":
                buy_queues[sym].append((t["qty"], t["price"]))
            elif t["side"] == "sell":
                # Match against queue
                remaining = t["qty"]
                cost_basis = 0.0
                matched_qty = 0.0
                while remaining > 0 and buy_queues[sym]:
                    bq, bp = buy_queues[sym][0]
                    matched = min(remaining, bq)
                    cost_basis += matched * bp
                    matched_qty += matched
                    buy_queues[sym][0] = (bq - matched, bp)
                    if buy_queues[sym][0][0] <= 0.001:
                        buy_queues[sym].pop(0)
                    remaining -= matched
                avg_cost = cost_basis / matched_qty if matched_qty > 0 else 0
                t["pnl"] = round((t["price"] - avg_cost) * t["qty"] if avg_cost > 0 else 0, 2)
        return lb_trades[:limit]
    # Fallback: DB records
    return _engine.db.get_paper_trades(limit=limit)


@app.get("/api/paper/stats")
def paper_stats():
    """Get paper trading stats: daily/weekly win rates, strategy breakdown, advanced metrics."""
    if not _engine:
        return {"error": "no engine"}

    from datetime import datetime, timezone, timedelta
    CST = timezone(timedelta(hours=8))
    now = datetime.now(CST)
    today_str = now.strftime("%Y-%m-%d")
    week_start = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")

    conn = _engine.db._conn()

    # ── All-time stats via SQL (fast) ──
    all_row = conn.execute(
        "SELECT COUNT(*) as cnt, "
        "COALESCE(SUM(CASE WHEN side='sell' THEN pnl ELSE 0 END), 0) as total_pnl, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl > 0 THEN 1 ELSE 0 END), 0) as win_cnt, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl <= 0 THEN 1 ELSE 0 END), 0) as loss_cnt, "
        "COUNT(CASE WHEN side='sell' THEN 1 END) as sell_cnt "
        "FROM paper_trades"
    ).fetchone()

    total_trades = all_row["cnt"]
    total_pnl = round(all_row["total_pnl"], 2)
    win_count = all_row["win_cnt"]
    loss_count = all_row["loss_cnt"]
    sell_count = all_row["sell_cnt"]
    win_rate = round(win_count / sell_count, 4) if sell_count else 0

    # ── Today stats ──
    today_row = conn.execute(
        "SELECT COUNT(*) as cnt, "
        "COUNT(CASE WHEN side='sell' THEN 1 END) as sell_cnt, "
        "COALESCE(SUM(CASE WHEN side='sell' THEN pnl ELSE 0 END), 0) as pnl, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl > 0 THEN 1 ELSE 0 END), 0) as win_cnt, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl <= 0 THEN 1 ELSE 0 END), 0) as loss_cnt "
        "FROM paper_trades WHERE timestamp >= ?",
        (today_str,)
    ).fetchone()

    # ── Week stats ──
    week_row = conn.execute(
        "SELECT COUNT(*) as cnt, "
        "COUNT(CASE WHEN side='sell' THEN 1 END) as sell_cnt, "
        "COALESCE(SUM(CASE WHEN side='sell' THEN pnl ELSE 0 END), 0) as pnl, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl > 0 THEN 1 ELSE 0 END), 0) as win_cnt, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl <= 0 THEN 1 ELSE 0 END), 0) as loss_cnt "
        "FROM paper_trades WHERE timestamp >= ?",
        (week_start,)
    ).fetchone()

    today_sell_cnt = today_row["sell_cnt"]
    week_sell_cnt = week_row["sell_cnt"]

    # ── Per-strategy breakdown via SQL ──
    strat_rows = conn.execute(
        "SELECT strategy_name, "
        "COUNT(*) as total_trades, "
        "COUNT(CASE WHEN side='sell' THEN 1 END) as sell_count, "
        "COALESCE(SUM(CASE WHEN side='sell' THEN pnl ELSE 0 END), 0) as total_pnl, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl > 0 THEN 1 ELSE 0 END), 0) as win_count, "
        "COALESCE(SUM(CASE WHEN side='sell' AND pnl <= 0 THEN 1 ELSE 0 END), 0) as loss_count "
        "FROM paper_trades GROUP BY strategy_name ORDER BY total_pnl DESC"
    ).fetchall()

    strategy_breakdown = []
    for r in strat_rows:
        sname = r["strategy_name"] or "Unknown"
        sc = r["sell_count"]
        strategy_breakdown.append({
            "name": sname,
            "total_trades": r["total_trades"],
            "sell_count": sc,
            "win_count": r["win_count"],
            "loss_count": r["loss_count"],
            "win_rate": round(r["win_count"] / sc, 4) if sc else 0,
            "total_pnl": round(r["total_pnl"], 2),
        })

    # ── Max Drawdown from snapshots ──
    snap_rows = conn.execute(
        "SELECT market_value FROM paper_snapshots ORDER BY id ASC"
    ).fetchall()
    max_drawdown = 0.0
    if snap_rows:
        peak = 0
        for s in snap_rows:
            mv = s["market_value"]
            if mv > peak:
                peak = mv
            if peak > 0:
                dd = (peak - mv) / peak
                if dd > max_drawdown:
                    max_drawdown = dd
    max_drawdown = round(max_drawdown, 4)

    # ── Avg PnL per winning/losing trade ──
    avg_row = conn.execute(
        "SELECT COALESCE(AVG(CASE WHEN pnl > 0 THEN pnl END), 0) as avg_win, "
        "COALESCE(AVG(CASE WHEN pnl <= 0 AND side='sell' THEN pnl END), 0) as avg_loss "
        "FROM paper_trades WHERE side='sell'"
    ).fetchone()

    # ── Profit factor ──
    pf_row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN pnl > 0 THEN pnl ELSE 0 END), 0) as gross_profit, "
        "COALESCE(ABS(SUM(CASE WHEN pnl < 0 THEN pnl ELSE 0 END)), 0) as gross_loss "
        "FROM paper_trades WHERE side='sell'"
    ).fetchone()
    profit_factor = round(pf_row["gross_profit"] / pf_row["gross_loss"], 2) if pf_row["gross_loss"] > 0 else 0

    conn.close()

    # Active strategy
    strategy = _engine.db.get_active_paper_strategy()
    strategy_name = strategy.get("strategy_name", "") if strategy else ""

    # Current positions from paper_trader
    holdings = {}
    if hasattr(_engine, 'paper_trader') and _engine.paper_trader:
        try:
            status = _engine.paper_trader.get_status()
            holdings = status.get("holdings", {})
        except Exception:
            pass

    holdings_mv = sum(h.get("market_value", 0) for h in holdings.values())

    # ── Authoritative P&L from Longbridge (via get_status which calls LB portfolio) ──
    lb_total_pnl = 0.0
    lb_today_pnl = 0.0
    lb_net_assets = 0.0
    lb_cash = 0.0
    if hasattr(_engine, 'paper_trader') and _engine.paper_trader:
        try:
            status = _engine.paper_trader.get_status()
            lb_total_pnl = status.get('total_pl', 0)
            lb_today_pnl = status.get('today_pl', 0)
            lb_net_assets = status.get('net_assets', 0)
            lb_cash = status.get('cash', 0)
        except Exception:
            pass

    # ── Fees from LB trades ──
    lb_total_fees = 0.0
    lb_today_fees = 0.0
    if hasattr(_engine, 'paper_trader') and _engine.paper_trader:
        try:
            fees_status = _engine.paper_trader.get_status()
            lb_total_fees = fees_status.get('total_fees', 0)
            lb_today_fees = fees_status.get('today_fees', 0)
        except Exception:
            pass

    return {
        "strategy_name": strategy_name,
        "total_trades": total_trades,
        # Authoritative P&L from Longbridge (primary source)
        "total_pnl": lb_total_pnl,
        "today_pnl": lb_today_pnl,
        "lb_net_assets": lb_net_assets,
        "lb_cash": lb_cash,
        # Fee estimates
        "total_fees": lb_total_fees,
        "today_fees": lb_today_fees,
        # Self-calculated P&L from DB (for reference/debugging)
        "db_total_pnl": total_pnl,
        "win_rate": win_rate,
        "win_count": win_count,
        "loss_count": loss_count,
        "today_trades": today_row["cnt"],
        "today_win_rate": round(today_row["win_cnt"] / today_sell_cnt, 4) if today_sell_cnt else 0,
        "today_win_count": today_row["win_cnt"],
        "today_loss_count": today_row["loss_cnt"],
        "week_trades": week_row["cnt"],
        "week_pnl": round(week_row["pnl"], 2),
        "week_win_rate": round(week_row["win_cnt"] / week_sell_cnt, 4) if week_sell_cnt else 0,
        "week_win_count": week_row["win_cnt"],
        "week_loss_count": week_row["loss_cnt"],
        "holdings_count": len(holdings),
        "holdings_market_value": round(holdings_mv, 2),
        "strategy_breakdown": strategy_breakdown,
        "max_drawdown": max_drawdown,
        "avg_win": round(avg_row["avg_win"], 2),
        "avg_loss": round(avg_row["avg_loss"], 2),
        "profit_factor": profit_factor,
    }


@app.get("/api/paper/curve")
def paper_curve():
    """Get paper trading asset curve from snapshots."""
    if not _engine:
        return {"dates": [], "values": []}

    snapshots = _engine.db.get_paper_snapshots(limit=10000)
    if not snapshots:
        return {"dates": [], "values": []}

    dates = []
    values = []
    for s in snapshots:
        ts = s.get("timestamp", "")
        # Format for display
        if "T" in ts:
            parts = ts.split("T")
            date_part = parts[0][5:]  # MM-DD
            time_part = parts[1][:5]  # HH:MM
            dates.append(f"{date_part} {time_part}")
        else:
            dates.append(ts[:16])
        values.append(round(s.get("market_value", 0), 2))

    return {
        "dates": dates,
        "values": values,
        "initial_capital": float(_engine.db.get_paper_config("initial_capital", "20000")),
    }


@app.get("/api/paper/symbols")
def paper_symbols():
    """Get paper trading symbol pool."""
    if not _engine:
        return []
    return _engine.db.get_paper_symbols()


@app.post("/api/paper/symbols")
def paper_add_symbol(request: dict):
    """Add a symbol to paper trading pool."""
    if not _engine:
        return {"error": "no engine"}
    symbol = request.get("symbol", "").strip().upper()
    if not symbol:
        return {"error": "symbol required"}
    _engine.db.add_paper_symbol(symbol)
    # Also add to paper_trader's live list
    if hasattr(_engine, 'paper_trader') and _engine.paper_trader:
        if symbol not in _engine.paper_trader.symbols:
            _engine.paper_trader.symbols.append(symbol)
    return {"status": "ok", "symbol": symbol}


@app.get("/api/paper/strategy")
def paper_strategy():
    """Get currently active paper trading strategy."""
    if not _engine:
        return {"error": "no engine"}
    strategy = _engine.db.get_active_paper_strategy()
    if not strategy:
        return {"active": False}
    return {
        "active": True,
        "name": strategy.get("strategy_name", ""),
        "description": strategy.get("description", ""),
        "activated_at": strategy.get("activated_at", ""),
        "risk_params": strategy.get("risk_params", "{}"),
    }


@app.post("/api/paper/activate/{cid}")
def paper_activate_contestant(cid: int):
    """Activate a specific contestant's strategy for paper trading."""
    if not _engine:
        return {"error": "no engine"}
    if not hasattr(_engine, 'paper_trader') or not _engine.paper_trader:
        return {"error": "no paper trader"}
    try:
        _engine.paper_trader.activate_contestant_strategy(cid)
        return {"status": "ok"}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/paper/activate-champion")
def paper_activate_champion():
    """Activate the current arena champion for paper trading."""
    if not _engine:
        return {"error": "no engine"}
    if not hasattr(_engine, 'paper_trader') or not _engine.paper_trader:
        return {"error": "no paper trader"}
    _engine.paper_trader.activate_champion_strategy()
    return {"status": "ok"}


@app.post("/api/paper/reset")
def paper_reset():
    """Clear all paper trading history and start fresh."""
    if not _engine:
        return {"error": "no engine"}
    conn = _engine.db._conn()
    trades_deleted = conn.execute("SELECT COUNT(*) FROM paper_trades").fetchone()[0]
    snaps_deleted = conn.execute("SELECT COUNT(*) FROM paper_snapshots").fetchone()[0]
    conn.execute("DELETE FROM paper_trades")
    conn.execute("DELETE FROM paper_snapshots")
    conn.commit()
    conn.close()
    # Reset paper trader daily state
    if hasattr(_engine, 'paper_trader') and _engine.paper_trader:
        try:
            _engine.paper_trader.reset_daily_state()
        except Exception:
            pass
    return {"status": "ok", "trades_deleted": trades_deleted, "snapshots_deleted": snaps_deleted}


# ── Chat Endpoints ──

@app.get("/api/chat")
def chat_messages(limit: int = 50):
    """Get recent chat messages."""
    if not _engine:
        return []
    return _engine.db.get_chat_messages(limit=limit)


@app.post("/api/chat")
def chat_send(request: dict):
    """Send a chat message from a contestant."""
    if not _engine:
        return {"error": "no engine"}
    cid = request.get("contestant_id", 0)
    name = request.get("name", "")
    bio = request.get("bio", "")
    message = request.get("message", "")
    round_id = request.get("round_id", _engine.round_id or 0)
    trade_info = request.get("trade_info", "")
    _engine.db.save_chat_message(cid, name, bio, message, round_id, trade_info)
    return {"status": "ok"}


# ── Config Endpoints ──

@app.get("/api/config/{section}")
def get_config(section: str):
    """Get arena config section."""
    if not _engine:
        return {}
    return _engine.db.get_arena_config_section(section)


@app.post("/api/config/{section}")
def set_config(section: str, request: dict):
    """Set arena config section."""
    if not _engine:
        return {"error": "no engine"}
    _engine.db.save_arena_config(section, request)
    return {"status": "ok"}


# ── Friction / Paper Config ──

@app.get("/api/paper/config/{key}")
def paper_get_config(key: str):
    """Get a paper trading config value."""
    if not _engine:
        return {"error": "no engine"}
    value = _engine.db.get_paper_config(key)
    return {"key": key, "value": value}


@app.post("/api/paper/config")
def paper_set_config(request: dict):
    """Set a paper trading config value."""
    if not _engine:
        return {"error": "no engine"}
    key = request.get("key", "")
    value = request.get("value", "")
    if not key:
        return {"error": "key required"}
    # Store as arena_config with paper_ prefix
    _engine.db.set_arena_config_value(f"paper_{key}", json.dumps(value) if isinstance(value, (dict, list)) else str(value))
    return {"status": "ok"}
