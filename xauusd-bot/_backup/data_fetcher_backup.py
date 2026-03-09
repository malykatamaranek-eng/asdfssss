"""
Moduł pobierania danych XAUUSD z wielu źródeł
Z cache'em i szybkim real-time price feedem
"""

import yfinance as yf
import pandas as pd
import threading
import time
from datetime import datetime, timedelta

# Mapowanie interwałów użytkownika na parametry yfinance
TIMEFRAME_MAP = {
    "1m": {"interval": "1m", "period": "1d"},
    "5m": {"interval": "5m", "period": "5d"},
    "15m": {"interval": "15m", "period": "5d"},
    "1h": {"interval": "1h", "period": "30d"},
}

TICKER = "GC=F"  # Gold Futures (XAUUSD proxy)
ALT_TICKER = "XAUUSD=X"

# ─── PRICE CACHE (real-time) ───
_price_cache = {
    "price": 0.0,
    "prev_price": 0.0,
    "high_24h": 0.0,
    "low_24h": 0.0,
    "open_24h": 0.0,
    "updated": 0.0,  # timestamp
    "change": 0.0,
    "change_pct": 0.0,
}
_price_lock = threading.Lock()
_price_thread = None
_price_running = False

# ─── DF CACHE (analysis data) ───
_df_cache = {}
_df_cache_lock = threading.Lock()
_DF_CACHE_TTL = {
    "1m": 5,     # 5 sec
    "5m": 15,    # 15 sec
    "15m": 30,   # 30 sec
    "1h": 60,    # 60 sec
}


def _fetch_price_once():
    """Fetch current price from yfinance fast endpoint"""
    for ticker_sym in [TICKER, ALT_TICKER]:
        try:
            t = yf.Ticker(ticker_sym)
            info = t.fast_info
            price = float(info.get("lastPrice", 0) or info.get("last_price", 0))
            if price > 0:
                return price, ticker_sym
        except Exception:
            pass
        try:
            t = yf.Ticker(ticker_sym)
            data = t.history(period="1d", interval="1m")
            if data is not None and not data.empty:
                return float(data["Close"].iloc[-1]), ticker_sym
        except Exception:
            pass
    return 0.0, None


def _price_worker():
    """Background thread — updates price every 1 second"""
    global _price_running
    _price_running = True
    fail_count = 0

    while _price_running:
        try:
            price, ticker_used = _fetch_price_once()
            if price > 0:
                with _price_lock:
                    old_price = _price_cache["price"]
                    _price_cache["prev_price"] = old_price if old_price > 0 else price
                    _price_cache["price"] = price
                    _price_cache["updated"] = time.time()

                    # 24h stats — update on first fetch or new extremes
                    if _price_cache["open_24h"] == 0:
                        _price_cache["open_24h"] = price
                        _price_cache["high_24h"] = price
                        _price_cache["low_24h"] = price
                    else:
                        if price > _price_cache["high_24h"]:
                            _price_cache["high_24h"] = price
                        if price < _price_cache["low_24h"]:
                            _price_cache["low_24h"] = price

                    op = _price_cache["open_24h"]
                    if op > 0:
                        _price_cache["change"] = price - op
                        _price_cache["change_pct"] = ((price - op) / op) * 100
                fail_count = 0
            else:
                fail_count += 1
        except Exception:
            fail_count += 1

        # Adaptive sleep: 1s normal, longer on errors
        sleep_time = min(1 + fail_count * 2, 30)
        time.sleep(sleep_time)


def start_price_feed():
    """Start background price feed thread"""
    global _price_thread, _price_running
    if _price_thread is not None and _price_thread.is_alive():
        return
    _price_running = True
    _price_thread = threading.Thread(target=_price_worker, daemon=True)
    _price_thread.start()


def stop_price_feed():
    """Stop background price feed"""
    global _price_running
    _price_running = False


def get_live_price():
    """Get cached live price data (dict with price, change, etc.)"""
    with _price_lock:
        return _price_cache.copy()


def get_current_price() -> float:
    """Get current price (compatible with old API)"""
    with _price_lock:
        p = _price_cache["price"]
    if p > 0:
        return p
    # Fallback if feed not started yet
    p, _ = _fetch_price_once()
    return p


def fetch_xauusd(timeframe: str = "15m") -> pd.DataFrame:
    """
    Pobiera dane XAUUSD z Yahoo Finance.
    Z cache — nie częściej niż co TTL sekund.
    """
    if timeframe not in TIMEFRAME_MAP:
        raise ValueError(f"Nieobsługiwany interwał: {timeframe}. Użyj: {list(TIMEFRAME_MAP.keys())}")

    ttl = _DF_CACHE_TTL.get(timeframe, 30)
    now = time.time()

    with _df_cache_lock:
        cached = _df_cache.get(timeframe)
        if cached and (now - cached["ts"]) < ttl:
            return cached["df"].copy()

    params = TIMEFRAME_MAP[timeframe]
    df = pd.DataFrame()

    for ticker_sym in [TICKER, ALT_TICKER]:
        try:
            ticker = yf.Ticker(ticker_sym)
            df = ticker.history(interval=params["interval"], period=params["period"])
            if df is not None and not df.empty:
                df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
                df.dropna(inplace=True)
                break
        except Exception as e:
            print(f"[Data] Błąd {ticker_sym}/{timeframe}: {e}")

    if df is not None and not df.empty:
        with _df_cache_lock:
            _df_cache[timeframe] = {"df": df.copy(), "ts": now}
        return df

    return pd.DataFrame()
