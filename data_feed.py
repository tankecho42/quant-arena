"""Market data feed via Longbridge CLI — real-time, low-latency.

Replaces yfinance. Longbridge provides:
- quote: real-time price (last, bid/ask, pre/post market)
- kline: OHLCV candles at 1m/5m/15m/30m/1h/day/week/month
- Supports --format json for machine-readable output

v3: Session-aware pricing — correctly returns pre/post market prices
    AND open/high/low during extended hours.
    Night session (closed): no data fetching.
"""

import json
import logging
import subprocess
import time
from datetime import datetime, timezone, timedelta

import pandas as pd

logger = logging.getLogger(__name__)

# Rate limiting — longbridge allows 10 calls/sec, we stay safe
_last_request = 0.0
_MIN_INTERVAL = 0.15  # 150ms between calls (≈6-7/sec)

CST = timezone(timedelta(hours=8))
ET = timezone(timedelta(hours=-4))


def _throttle():
    global _last_request
    elapsed = time.time() - _last_request
    if elapsed < _MIN_INTERVAL:
        time.sleep(_MIN_INTERVAL - elapsed)
    _last_request = time.time()


def _lb_command(*args) -> str:
    """Run a longbridge CLI command, return stdout."""
    cmd = ["longbridge"] + list(args) + ["--format", "json"]
    _throttle()
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if result.returncode != 0:
        raise RuntimeError(f"longbridge error: {result.stderr.strip()}")
    return result.stdout


def get_market_session(now_et: datetime = None) -> str:
    """Determine current US market session.

    Returns: "pre_market" | "regular" | "post_market" | "closed"
    """
    if now_et is None:
        now_et = datetime.now(ET)
    if now_et.weekday() >= 5:
        return "closed"
    mins = now_et.hour * 60 + now_et.minute
    if mins < 4 * 60:          # 00:00–04:00 ET
        return "closed"
    elif mins < 9 * 60 + 30:   # 04:00–09:30 ET
        return "pre_market"
    elif mins < 16 * 60:       # 09:30–16:00 ET
        return "regular"
    elif mins < 20 * 60:       # 16:00–20:00 ET
        return "post_market"
    else:                      # 20:00+ ET
        return "closed"


def _extract_session_price(quote_data: dict) -> float:
    """Extract the correct current price based on active market session.

    The top-level 'last' field shows regular session close — it does NOT
    update during pre/post market. The real current price during extended
    hours is in pre_market_quote.last or post_market_quote.last.
    """
    session = get_market_session()
    base = float(quote_data.get("last", 0))

    if session == "pre_market":
        preq = quote_data.get("pre_market_quote") or {}
        if preq.get("last"):
            return float(preq["last"])

    elif session == "post_market":
        pmq = quote_data.get("post_market_quote") or {}
        if pmq.get("last"):
            return float(pmq["last"])

    elif session == "closed":
        # After hours — use post_market_quote if available
        pmq = quote_data.get("post_market_quote") or {}
        if pmq.get("last"):
            return float(pmq["last"])

    return base


def _extract_session_ohlc(quote_data: dict) -> dict:
    """Extract OHLCV data, session-aware.

    During regular hours: use top-level fields.
    During pre/post market: use sub-quote fields where available,
    falling back to top-level for missing fields.
    """
    session = get_market_session()

    # Base values from top-level (regular session)
    base = {
        "open": float(quote_data.get("open", 0)),
        "high": float(quote_data.get("high", 0)),
        "low": float(quote_data.get("low", 0)),
        "close": float(quote_data.get("last", 0)),
        "volume": int(float(quote_data.get("volume", 0))),
    }

    if session == "pre_market":
        preq = quote_data.get("pre_market_quote") or {}
        if preq.get("last"):
            base["close"] = float(preq["last"])
        if preq.get("high"):
            base["high"] = float(preq["high"])
        if preq.get("low"):
            base["low"] = float(preq["low"])
        if preq.get("volume"):
            base["volume"] = int(float(preq["volume"]))

    elif session == "post_market":
        pmq = quote_data.get("post_market_quote") or {}
        if pmq.get("last"):
            base["close"] = float(pmq["last"])
        if pmq.get("high"):
            base["high"] = float(pmq["high"])
        if pmq.get("low"):
            base["low"] = float(pmq["low"])
        if pmq.get("volume"):
            base["volume"] = int(float(pmq["volume"]))

    elif session == "closed":
        pmq = quote_data.get("post_market_quote") or {}
        if pmq.get("last"):
            base["close"] = float(pmq["last"])

    return base


class DataFeed:
    def __init__(self, proxy=None, history_days=180):
        # proxy is ignored — longbridge has its own auth/endpoint
        self.history_days = history_days
        # Caches: {(method_key): (timestamp, data)}
        self._cache = {}
        self._cache_ttl = {
            "quote": 5,       # 5 seconds for real-time quotes
            "intraday": 30,   # 30 seconds for 5m bars
            "daily": 300,     # 5 minutes for daily bars
        }

    def _cached(self, key: str, ttl_key: str, fetch_fn):
        """Simple TTL cache."""
        now = time.time()
        if key in self._cache:
            ts, data = self._cache[key]
            if now - ts < self._cache_ttl.get(ttl_key, 30):
                return data
        data = fetch_fn()
        self._cache[key] = (now, data)
        return data

    def clear_cache(self):
        """Clear all cached data."""
        self._cache.clear()
        logger.info("DataFeed cache cleared")

    # ── Real-time quote (session-aware) ──

    def get_latest(self, symbol: str) -> dict | None:
        """Get latest real-time quote, with pre/post market awareness.

        Returns dict with: symbol, open, high, low, close, volume, timestamp
        Where close = current price (session-aware).
        """
        def fetch():
            raw = _lb_command("quote", f"{symbol}.US")
            items = json.loads(raw)
            if not items:
                return None
            q = items[0]

            ohlc = _extract_session_ohlc(q)
            if ohlc["close"] <= 0:
                return None

            # Get timestamp from the active session
            pmq = q.get("post_market_quote") or {}
            preq = q.get("pre_market_quote") or {}
            session = get_market_session()
            if session == "pre_market" and preq.get("timestamp"):
                ts = preq["timestamp"]
            elif session in ("post_market", "closed") and pmq.get("timestamp"):
                ts = pmq["timestamp"]
            else:
                ts = ""

            return {
                "symbol": symbol,
                "open": ohlc["open"],
                "high": ohlc["high"],
                "low": ohlc["low"],
                "close": ohlc["close"],
                "volume": ohlc["volume"],
                "timestamp": ts,
            }

        try:
            return self._cached(f"quote:{symbol}", "quote", fetch)
        except Exception as e:
            logger.warning(f"Quote error for {symbol}: {e}")
            return None

    def get_batch_latest(self, symbols: list) -> dict:
        """Get latest quotes for multiple symbols in one call."""
        def fetch():
            syms = " ".join(f"{s}.US" for s in symbols)
            raw = _lb_command("quote", *syms.split())
            items = json.loads(raw)
            result = {}
            for q in items:
                sym = q["symbol"].replace(".US", "")
                ohlc = _extract_session_ohlc(q)
                if ohlc["close"] > 0:
                    result[sym] = {
                        "symbol": sym,
                        "open": ohlc["open"],
                        "high": ohlc["high"],
                        "low": ohlc["low"],
                        "close": ohlc["close"],
                        "volume": ohlc["volume"],
                        "timestamp": "",
                    }
            return result

        try:
            return self._cached("quote:batch", "quote", fetch)
        except Exception as e:
            logger.warning(f"Batch quote error: {e}")
            return {}

    # ── Intraday K-line (5m bars) ──

    def get_intraday(self, symbol: str, period: str = "5m",
                     count: int = 500) -> pd.DataFrame:
        """Get intraday candles (5m default) via longbridge kline."""
        def fetch():
            raw = _lb_command("kline", f"{symbol}.US",
                              "--period", period, "--count", str(count))
            bars = json.loads(raw)
            if not bars:
                return pd.DataFrame()
            df = pd.DataFrame(bars)
            df.rename(columns={"time": "timestamp"}, inplace=True)
            for col in ["open", "high", "low", "close", "volume"]:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            df.set_index("timestamp", inplace=True)
            df.sort_index(inplace=True)
            return df

        try:
            return self._cached(f"intraday:{symbol}:{period}:{count}", "intraday", fetch)
        except Exception as e:
            logger.warning(f"Intraday error for {symbol}: {e}")
            return pd.DataFrame()

    # ── Daily K-line ──

    def get_history(self, symbol: str, period: str = None, interval: str = "1d",
                    retries: int = 2) -> pd.DataFrame:
        """Get daily (or other) candles via longbridge kline.

        Args:
            period: e.g. "90d" → --count 90 for daily bars
            interval: "1d" for daily, "1m"/"5m"/"15m"/"30m"/"1h" for intraday
        """
        # Map interval to longbridge period flag
        lb_period_map = {
            "1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m",
            "1h": "1h", "1d": "day", "day": "day",
            "week": "week", "month": "month",
        }
        lb_period = lb_period_map.get(interval, "day")

        # Determine count from period string (e.g. "90d" → 90)
        count = 100
        if period:
            try:
                count = int(period.rstrip("d"))
            except ValueError:
                pass

        def fetch():
            raw = _lb_command("kline", f"{symbol}.US",
                              "--period", lb_period, "--count", str(count))
            bars = json.loads(raw)
            if not bars:
                return pd.DataFrame()
            df = pd.DataFrame(bars)
            df.rename(columns={"time": "timestamp"}, inplace=True)
            for col in ["open", "high", "low", "close", "volume"]:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            df.set_index("timestamp", inplace=True)
            df.sort_index(inplace=True)
            return df

        try:
            return self._cached(f"history:{symbol}:{lb_period}:{count}", "daily", fetch)
        except Exception as e:
            logger.warning(f"History error for {symbol}: {e}")
            return pd.DataFrame()

    # ── Compatibility: warmup ──

    def warmup(self, symbols: list, days: int = 180):
        """Pre-fetch daily data for all symbols."""
        for sym in symbols:
            df = self.get_history(sym, period=f"{days}d", interval="1d")
            if not df.empty:
                logger.info(f"  {sym}: {len(df)} daily bars (longbridge)")
            else:
                logger.warning(f"  {sym}: no daily bars from longbridge")
