"""FastAPI for Arena v4 — 10 contestants × 4 stocks."""

import sqlite3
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
        # Use daily bars from longbridge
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

    # Get contestant names
    contestants = {}
    rows = conn.execute("SELECT contestant_id, name FROM contestants").fetchall()
    for r in rows:
        contestants[r["contestant_id"]] = r["name"]

    # Get all snapshots across all rounds, ordered by time for continuous curve
    rows = conn.execute(
        "SELECT contestant_id, market_value, timestamp "
        "FROM contestant_snapshots ORDER BY id"
    ).fetchall()
    conn.close()

    if not rows:
        return {"dates": [], "series": [], "initial_capital": 20000}

    # Group by timestamp → each timestamp is a "date" point
    from collections import OrderedDict
    time_map = OrderedDict()  # timestamp → {cid: market_value}
    for r in rows:
        ts = r["timestamp"][:19]  # trim to seconds
        if ts not in time_map:
            time_map[ts] = {}
        time_map[ts][r["contestant_id"]] = r["market_value"]

    dates = list(time_map.keys())

    # Build series per contestant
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

    # Shorten date labels for display
    # Cross-round: show date+time when dates differ, otherwise just time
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
                # "04-22 01:09" — show month-day + time
                short_dates.append(f"{date_part[5:]} {time_part[:5]}")
            else:
                short_dates.append(time_part[:5])  # "01:09"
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
    """Resume the engine by setting running flag to True."""
    if not _engine:
        return {"error": "no engine"}
    _engine.running = True
    return {"status": "ok", "running": True}


@app.post("/api/match/pause")
def match_pause():
    """Pause the engine by setting running flag to False."""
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
