"""Arena database — SQLite storage for contestants, trades, evaluations.

Updated for 4-track architecture: contestants table has a `symbol` column
indicating which stock track the contestant belongs to.
"""

import json
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)
CST = timezone(timedelta(hours=8))


class ArenaDB:
    def __init__(self, db_path: str = "arena.db"):
        self.db_path = db_path
        self._init_tables()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _now(self) -> str:
        return datetime.now(CST).isoformat()

    def _init_tables(self):
        conn = self._conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS rounds (
                round_id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_date TEXT,
                end_date TEXT,
                status TEXT DEFAULT 'active',
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS contestants (
                contestant_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                genome TEXT,
                source_code TEXT DEFAULT '',
                symbol TEXT DEFAULT '',
                round_entered INTEGER,
                status TEXT DEFAULT 'active',
                initial_capital REAL DEFAULT 20000,
                cash REAL DEFAULT 20000,
                holdings TEXT DEFAULT '{}',
                generation INTEGER DEFAULT 0,
                parent_ids TEXT DEFAULT '[]',
                description TEXT DEFAULT '',
                created_at TEXT,
                eliminated_at TEXT,
                elimination_reason TEXT
            );
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contestant_id INTEGER,
                round_id INTEGER,
                symbol TEXT,
                side TEXT,
                qty REAL,
                price REAL,
                pnl REAL DEFAULT 0,
                timestamp TEXT
            );
            CREATE TABLE IF NOT EXISTS evaluations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER,
                contestant_id INTEGER,
                return_pct REAL,
                total_pnl REAL,
                sharpe REAL,
                win_rate REAL,
                trade_count INTEGER,
                buy_count INTEGER,
                sell_count INTEGER,
                evaluated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS elimination_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contestant_id INTEGER,
                name TEXT,
                genome TEXT,
                return_pct REAL,
                failure_analysis TEXT,
                round_id INTEGER,
                eliminated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS tick_prices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER,
                symbol TEXT,
                price REAL,
                timestamp TEXT
            );
            CREATE TABLE IF NOT EXISTS contestant_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                round_id INTEGER,
                contestant_id INTEGER,
                market_value REAL,
                timestamp TEXT
            );
        """)

        # Migration: add symbol column if it doesn't exist
        try:
            conn.execute("SELECT symbol FROM contestants LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE contestants ADD COLUMN symbol TEXT DEFAULT ''")
            logger.info("Migrated contestants table: added symbol column")

        conn.commit()
        conn.close()

    # ── Rounds ──

    def create_round(self) -> int:
        conn = self._conn()
        cur = conn.execute(
            "INSERT INTO rounds (start_date, status, created_at) VALUES (?, 'active', ?)",
            (self._now()[:10], self._now()),
        )
        conn.commit()
        rid = cur.lastrowid
        conn.close()
        return rid

    def get_active_round(self) -> dict | None:
        conn = self._conn()
        row = conn.execute(
            "SELECT * FROM rounds WHERE status='active' ORDER BY round_id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    def complete_round(self, round_id: int):
        conn = self._conn()
        conn.execute(
            "UPDATE rounds SET status='completed', end_date=? WHERE round_id=?",
            (self._now()[:10], round_id),
        )
        conn.commit()
        conn.close()

    # ── Contestants ──

    def add_contestant(self, name: str, genome: dict, round_entered: int,
                       symbol: str = "", generation: int = 0,
                       parent_ids: list = None,
                       source_code: str = "",
                       description: str = "") -> int:
        conn = self._conn()
        cur = conn.execute(
            """INSERT INTO contestants
               (name, genome, source_code, symbol, round_entered, status, cash, holdings,
                generation, parent_ids, description, created_at)
               VALUES (?, ?, ?, ?, ?, 'active', 20000, '{}', ?, ?, ?, ?)""",
            (name, json.dumps(genome), source_code, symbol, round_entered, generation,
             json.dumps(parent_ids or []), description, self._now()),
        )
        conn.commit()
        cid = cur.lastrowid
        conn.close()
        return cid

    def get_active_contestants(self) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM contestants WHERE status='active' ORDER BY contestant_id"
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_active_contestants_by_symbol(self, symbol: str) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM contestants WHERE status='active' AND symbol=? ORDER BY contestant_id",
            (symbol,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_contestant(self, cid: int) -> dict | None:
        conn = self._conn()
        row = conn.execute(
            "SELECT * FROM contestants WHERE contestant_id=?", (cid,)
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    def update_contestant_portfolio(self, cid: int, cash: float, holdings: dict):
        conn = self._conn()
        conn.execute(
            "UPDATE contestants SET cash=?, holdings=? WHERE contestant_id=?",
            (cash, json.dumps(holdings), cid),
        )
        conn.commit()
        conn.close()

    def eliminate_contestant(self, cid: int, reason: str):
        conn = self._conn()
        conn.execute(
            "UPDATE contestants SET status='eliminated', eliminated_at=?, elimination_reason=? WHERE contestant_id=?",
            (self._now(), reason, cid),
        )
        conn.commit()
        conn.close()

    # ── Trades ──

    def save_trade(self, contestant_id: int, round_id: int, symbol: str,
                   side: str, qty: float, price: float, pnl: float = 0):
        conn = self._conn()
        conn.execute(
            """INSERT INTO trades (contestant_id, round_id, symbol, side, qty, price, pnl, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (contestant_id, round_id, symbol, side, qty, price, pnl, self._now()),
        )
        conn.commit()
        conn.close()

    def get_trades(self, contestant_id: int, round_id: int = None) -> list[dict]:
        conn = self._conn()
        if round_id:
            rows = conn.execute(
                "SELECT * FROM trades WHERE contestant_id=? AND round_id=? ORDER BY id",
                (contestant_id, round_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM trades WHERE contestant_id=? ORDER BY id",
                (contestant_id,),
            ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    # ── Evaluations ──

    def save_evaluation(self, round_id: int, contestant_id: int, **kwargs):
        conn = self._conn()
        conn.execute(
            """INSERT INTO evaluations
               (round_id, contestant_id, return_pct, total_pnl, sharpe, win_rate,
                trade_count, buy_count, sell_count, evaluated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (round_id, contestant_id,
             kwargs.get("return_pct", 0), kwargs.get("total_pnl", 0),
             kwargs.get("sharpe", 0), kwargs.get("win_rate", 0),
             kwargs.get("trade_count", 0), kwargs.get("buy_count", 0),
             kwargs.get("sell_count", 0), self._now()),
        )
        conn.commit()
        conn.close()

    def get_evaluations(self, round_id: int) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM evaluations WHERE round_id=? ORDER BY return_pct DESC",
            (round_id,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_contestant_evaluations(self, contestant_id: int) -> list[dict]:
        """Get all evaluations for a contestant, ordered by time."""
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM evaluations WHERE contestant_id=? ORDER BY evaluated_at ASC",
            (contestant_id,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    # ── Elimination Log ──

    def save_elimination(self, contestant_id: int, name: str, genome: str,
                         return_pct: float, failure_analysis: dict, round_id: int):
        conn = self._conn()
        conn.execute(
            """INSERT INTO elimination_log
               (contestant_id, name, genome, return_pct, failure_analysis, round_id, eliminated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (contestant_id, name, genome, return_pct,
             json.dumps(failure_analysis, ensure_ascii=False), round_id, self._now()),
        )
        conn.commit()
        conn.close()

    def get_elimination_history(self, limit: int = 20) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM elimination_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    # ── Tick Prices ──

    def save_tick_prices(self, round_id: int, prices: dict[str, float]):
        """Save one tick's price snapshot for all symbols."""
        conn = self._conn()
        ts = self._now()
        for symbol, price in prices.items():
            conn.execute(
                "INSERT INTO tick_prices (round_id, symbol, price, timestamp) VALUES (?, ?, ?, ?)",
                (round_id, symbol, price, ts),
            )
        conn.commit()
        conn.close()

    def save_contestant_snapshot(self, round_id: int, contestant_id: int, market_value: float):
        conn = self._conn()
        conn.execute(
            "INSERT INTO contestant_snapshots (round_id, contestant_id, market_value, timestamp) VALUES (?, ?, ?, ?)",
            (round_id, contestant_id, market_value, self._now()),
        )
        conn.commit()
        conn.close()

    def save_contestant_snapshots(self, round_id: int, snapshots: list[tuple[int, float]]):
        """Batch save contestant snapshots. snapshots = [(cid, market_value), ...]"""
        conn = self._conn()
        ts = self._now()
        conn.executemany(
            "INSERT INTO contestant_snapshots (round_id, contestant_id, market_value, timestamp) VALUES (?, ?, ?, ?)",
            [(round_id, cid, mv, ts) for cid, mv in snapshots],
        )
        conn.commit()
        conn.close()

    def get_tick_prices(self, symbol: str, round_id: int = None) -> list[dict]:
        conn = self._conn()
        if round_id:
            rows = conn.execute(
                "SELECT * FROM tick_prices WHERE symbol=? AND round_id=? ORDER BY id",
                (symbol, round_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tick_prices WHERE symbol=? ORDER BY id",
                (symbol,),
            ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_contestant_snapshots(self, contestant_id: int, round_id: int = None) -> list[dict]:
        conn = self._conn()
        if round_id:
            rows = conn.execute(
                "SELECT * FROM contestant_snapshots WHERE contestant_id=? AND round_id=? ORDER BY id",
                (contestant_id, round_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM contestant_snapshots WHERE contestant_id=? ORDER BY id",
                (contestant_id,),
            ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_round_start_time(self, round_id: int) -> str | None:
        conn = self._conn()
        row = conn.execute(
            "SELECT created_at FROM rounds WHERE round_id=?", (round_id,)
        ).fetchone()
        conn.close()
        return row["created_at"] if row else None

    # ── Cleanup ──

    def cleanup_old_tick_data(self, keep_round_id: int):
        """Delete tick_prices and contestant_snapshots older than keep_round_id.

        Keeps evaluations, eliminations, trades, and contestant data permanently.
        Only removes high-frequency tick-level data from old rounds.
        """
        conn = self._conn()
        deleted_ticks = conn.execute(
            "DELETE FROM tick_prices WHERE round_id < ?",
            (keep_round_id,),
        ).rowcount
        deleted_snaps = conn.execute(
            "DELETE FROM contestant_snapshots WHERE round_id < ?",
            (keep_round_id,),
        ).rowcount
        conn.commit()
        conn.close()
        logger.info(
            f"Cleaned old tick data: {deleted_ticks} tick_prices, "
            f"{deleted_snaps} contestant_snapshots (kept round >= {keep_round_id})"
        )

    def get_daily_results(self, round_id: int) -> list[dict]:
        """Get evaluation results for a specific round (one trading day)."""
        conn = self._conn()
        rows = conn.execute(
            """SELECT e.*, c.name, c.symbol, c.genome, c.generation
               FROM evaluations e
               JOIN contestants c ON e.contestant_id = c.contestant_id
               WHERE e.round_id = ?
               ORDER BY c.symbol, e.return_pct DESC""",
            (round_id,),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    # ── Paper Trading ──

    def get_paper_symbols(self) -> list[dict]:
        conn = self._conn()
        rows = conn.execute("SELECT * FROM paper_symbols ORDER BY id").fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def add_paper_symbol(self, symbol: str, name: str = '', exchange: str = ''):
        conn = self._conn()
        conn.execute(
            "INSERT OR IGNORE INTO paper_symbols (symbol, name, exchange, added_at) VALUES (?, ?, ?, ?)",
            (symbol, name, exchange, self._now()),
        )
        conn.commit()
        conn.close()

    def get_paper_trades(self, limit: int = 200) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM paper_trades ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def save_paper_trade(self, symbol: str, side: str, qty: float, price: float,
                         pnl: float = 0, strategy_name: str = '', order_id: str = '',
                         round_id: int = 0):
        conn = self._conn()
        conn.execute(
            """INSERT INTO paper_trades
               (symbol, side, qty, price, pnl, strategy_name, longbridge_order_id, round_id, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (symbol, side, qty, price, pnl, strategy_name, order_id, round_id, self._now()),
        )
        conn.commit()
        conn.close()

    def get_paper_snapshots(self, limit: int = 5000) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM paper_snapshots ORDER BY id ASC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def save_paper_snapshot(self, market_value: float, cash: float, holdings: dict = None):
        conn = self._conn()
        conn.execute(
            "INSERT INTO paper_snapshots (market_value, cash, holdings, timestamp) VALUES (?, ?, ?, ?)",
            (market_value, cash, json.dumps(holdings or {}), self._now()),
        )
        conn.commit()
        conn.close()

    def get_active_paper_strategy(self) -> dict | None:
        conn = self._conn()
        row = conn.execute(
            "SELECT * FROM paper_strategy WHERE status='active' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    def activate_paper_strategy(self, name: str, source_code: str, description: str = '',
                                 risk_params: dict = None):
        conn = self._conn()
        # Deactivate previous
        conn.execute("UPDATE paper_strategy SET status='inactive', deactivated_at=? WHERE status='active'",
                     (self._now(),))
        conn.execute(
            """INSERT INTO paper_strategy (strategy_name, source_code, description, activated_at, status, risk_params)
               VALUES (?, ?, ?, ?, 'active', ?)""",
            (name, source_code, description[:200], self._now(),
             json.dumps(risk_params or {})),
        )
        conn.commit()
        conn.close()

    def get_paper_config(self, key: str, default: str = None) -> str | None:
        conn = self._conn()
        row = conn.execute("SELECT value FROM paper_config WHERE key=?", (key,)).fetchone()
        conn.close()
        return row["value"] if row else default

    def save_arena_config(self, section: str, data: dict):
        conn = self._conn()
        conn.execute(
            "INSERT OR REPLACE INTO arena_config (key, value, updated_at) VALUES (?, ?, ?)",
            (section, json.dumps(data, ensure_ascii=False), self._now()),
        )
        conn.commit()
        conn.close()

    def set_arena_config_value(self, key: str, value: str):
        conn = self._conn()
        conn.execute(
            "INSERT OR REPLACE INTO arena_config (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, self._now()),
        )
        conn.commit()
        conn.close()

    def get_arena_config_section(self, section: str) -> dict:
        conn = self._conn()
        row = conn.execute("SELECT value FROM arena_config WHERE key=?", (section,)).fetchone()
        conn.close()
        if row:
            try:
                return json.loads(row["value"])
            except (json.JSONDecodeError, TypeError):
                return {}
        return {}

    # ── Chat ──

    def get_chat_messages(self, limit: int = 50) -> list[dict]:
        conn = self._conn()
        rows = conn.execute(
            "SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def save_chat_message(self, contestant_id: int, name: str, bio: str,
                          message: str, round_id: int, trade_info: str = ''):
        conn = self._conn()
        conn.execute(
            """INSERT INTO chat_messages
               (contestant_id, contestant_name, bio, message, round_id, created_at, trade_info)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (contestant_id, name, bio, message, round_id, self._now(), trade_info),
        )
        conn.commit()
        conn.close()

    # ── Risk Params ──

    def get_contestant_risk_params(self, cid: int) -> dict:
        conn = self._conn()
        row = conn.execute(
            "SELECT risk_params FROM contestants WHERE contestant_id=?", (cid,)
        ).fetchone()
        conn.close()
        if row and row["risk_params"]:
            try:
                return json.loads(row["risk_params"])
            except (json.JSONDecodeError, TypeError):
                pass
        return {}

    def save_contestant_risk_params(self, cid: int, params: dict):
        conn = self._conn()
        conn.execute(
            "UPDATE contestants SET risk_params=? WHERE contestant_id=?",
            (json.dumps(params), cid),
        )
        conn.commit()
        conn.close()
