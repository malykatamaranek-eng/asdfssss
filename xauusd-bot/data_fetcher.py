"""
Modul pobierania danych XAUUSD + BTCUSD z WIELU zrodel real-time
-----------------------------------------------------------------
XAUUSD (Gold spot):
  1. gold-api.com (prawdziwy spot XAU/USD)
  2. Yahoo Finance v8 API (GC=F futures)
  3. Binance PAXG/USDT (gold-backed token proxy)
  4. Investing.com scraping (spot price)
  5. yfinance fast_info fallback

BTCUSD (Bitcoin):
  1. Binance BTCUSDT (spot)
  2. CoinGecko API
  3. Yahoo BTC-USD
  4. yfinance BTC-USD fallback

Zrodlo danych historycznych (OHLCV):
  - yfinance (GC=F / BTC-USD) z cache TTL
"""

import yfinance as yf
import pandas as pd
import threading
import time
import json
import re
import urllib.request
from datetime import datetime, timedelta

# ─── KONFIGURACJA ───
TICKER = "GC=F"
BTC_TICKER = "BTC-USD"

TIMEFRAME_MAP = {
    "1m":  {"interval": "1m",  "period": "1d"},
    "5m":  {"interval": "5m",  "period": "5d"},
    "15m": {"interval": "15m", "period": "5d"},
    "1h":  {"interval": "1h",  "period": "30d"},
}

# ─── PRICE CACHE (real-time multi-source) ───
_price_cache = {
    "price": 0.0,
    "prev_price": 0.0,
    "high_24h": 0.0,
    "low_24h": 0.0,
    "open_24h": 0.0,
    "updated": 0.0,
    "change": 0.0,
    "change_pct": 0.0,
    "source": "",
    "prev_close": 0.0,
}
_price_lock = threading.Lock()
_price_thread = None
_price_running = False

# ─── DF CACHE ───
_df_cache = {}
_df_cache_lock = threading.Lock()
_DF_CACHE_TTL = {
    "1m":  3,   # 3s dla real-time Binance
    "5m":  15,
    "15m": 30,
    "1h":  60,
}


# ═══════════════════════════════════════════════════
# MULTI-SOURCE PRICE FETCHERS
# ═══════════════════════════════════════════════════

def _fetch_gold_api():
    """gold-api.com — real spot XAU/USD price (best source)."""
    try:
        url = "https://api.gold-api.com/price/XAU"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read())
        price = float(data.get("price", 0))
        prev = float(data.get("prevPrice", 0) or 0)
        if price > 1000:
            return price, prev, "gold-api (spot)"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_yahoo_v8():
    """Yahoo Finance v8 chart API — GC=F futures (not spot!)."""
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{TICKER}?interval=1m&range=1d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read())
        meta = data["chart"]["result"][0]["meta"]
        price = float(meta.get("regularMarketPrice", 0))
        prev_close = float(meta.get("chartPreviousClose", 0) or meta.get("previousClose", 0))
        if price > 1000:
            return price, prev_close, "Yahoo v8 (futures)"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_investing_com():
    """Investing.com HTML scraping — real-time spot XAUUSD."""
    try:
        url = "https://www.investing.com/commodities/gold"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                         "AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        })
        resp = urllib.request.urlopen(req, timeout=8)
        html = resp.read().decode("utf-8", errors="ignore")
        m = re.search(r'data-test="instrument-price-last"[^>]*>([\d,.]+)<', html)
        if m:
            price = float(m.group(1).replace(",", ""))
            if price > 1000:
                return price, 0.0, "Investing.com"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_binance_paxg():
    """Binance PAXG/USDT — gold-backed token, spot gold proxy."""
    try:
        url = "https://api.binance.com/api/v3/ticker/24hr?symbol=PAXGUSDT"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read())
        price = float(data.get("lastPrice", 0))
        prev_close = float(data.get("prevClosePrice", 0))
        if price > 1000:
            return price, prev_close, "Binance PAXG"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_yfinance_fallback():
    """yfinance library fast_info — reliable fallback."""
    try:
        t = yf.Ticker(TICKER)
        fi = t.fast_info
        price = float(fi.get("lastPrice", 0) or fi.get("last_price", 0))
        prev_close = float(fi.get("previousClose", 0) or fi.get("previous_close", 0))
        if price > 1000:
            return price, prev_close, "yfinance"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_binance_paxg_klines(interval: str = "1m", limit: int = 100) -> pd.DataFrame:
    """
    Binance PAXG/USDT klines — real-time gold OHLCV data (~1s delay).
    PAXG = gold-backed token tracking XAU/USD price.
    """
    try:
        url = f"https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval={interval}&limit={limit}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=10)
        data = json.loads(resp.read())
        
        if not data:
            return pd.DataFrame()
        
        # Klines format: [open_time, open, high, low, close, volume, close_time, ...]
        rows = []
        for k in data:
            rows.append({
                "Open": float(k[1]),
                "High": float(k[2]),
                "Low": float(k[3]),
                "Close": float(k[4]),
                "Volume": float(k[5]),
            })
        
        df = pd.DataFrame(rows)
        df.index = pd.to_datetime([k[0] for k in data], unit='ms')
        df.index.name = "Datetime"
        
        return df
    except Exception as e:
        print(f"[Data] ❌ Binance PAXG klines error: {e}")
        return pd.DataFrame()


# Priority list — spot sources first, futures last
_PRICE_SOURCES = [
    _fetch_gold_api,
    _fetch_investing_com,
    _fetch_binance_paxg,
    _fetch_yahoo_v8,
    _fetch_yfinance_fallback,
]


# ═══════════════════════════════════════════════════
# BTC PRICE FETCHERS
# ═══════════════════════════════════════════════════

_btc_price_cache = {
    "price": 0.0,
    "prev_price": 0.0,
    "high_24h": 0.0,
    "low_24h": 0.0,
    "open_24h": 0.0,
    "updated": 0.0,
    "change": 0.0,
    "change_pct": 0.0,
    "source": "",
    "prev_close": 0.0,
}
_btc_price_lock = threading.Lock()
_btc_price_thread = None
_btc_price_running = False


def _fetch_binance_btc():
    """Binance BTCUSDT — best BTC spot source."""
    try:
        url = "https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read())
        price = float(data.get("lastPrice", 0))
        prev_close = float(data.get("prevClosePrice", 0))
        if price > 100:
            return price, prev_close, "Binance BTC"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_coingecko_btc():
    """CoinGecko API — free BTC price."""
    try:
        url = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd&include_24hr_change=true"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read())
        price = float(data.get("bitcoin", {}).get("usd", 0))
        if price > 100:
            return price, 0.0, "CoinGecko BTC"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_yahoo_btc():
    """Yahoo Finance v8 — BTC-USD."""
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{BTC_TICKER}?interval=1m&range=1d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        resp = urllib.request.urlopen(req, timeout=5)
        data = json.loads(resp.read())
        meta = data["chart"]["result"][0]["meta"]
        price = float(meta.get("regularMarketPrice", 0))
        prev_close = float(meta.get("chartPreviousClose", 0) or meta.get("previousClose", 0))
        if price > 100:
            return price, prev_close, "Yahoo BTC"
    except Exception:
        pass
    return 0.0, 0.0, ""


def _fetch_yfinance_btc():
    """yfinance BTC-USD fallback."""
    try:
        t = yf.Ticker(BTC_TICKER)
        fi = t.fast_info
        price = float(fi.get("lastPrice", 0) or fi.get("last_price", 0))
        prev_close = float(fi.get("previousClose", 0) or fi.get("previous_close", 0))
        if price > 100:
            return price, prev_close, "yfinance BTC"
    except Exception:
        pass
    return 0.0, 0.0, ""


_BTC_PRICE_SOURCES = [
    _fetch_binance_btc,
    _fetch_coingecko_btc,
    _fetch_yahoo_btc,
    _fetch_yfinance_btc,
]


def _fetch_price_multi():
    """Try all XAU sources in priority order. Returns (price, prevClose, source)."""
    for source_fn in _PRICE_SOURCES:
        try:
            price, prev_close, source = source_fn()
            if price > 0:
                return price, prev_close, source
        except Exception:
            continue
    return 0.0, 0.0, "none"


def _fetch_btc_price_multi():
    """Try all BTC sources in priority order. Returns (price, prevClose, source)."""
    for source_fn in _BTC_PRICE_SOURCES:
        try:
            price, prev_close, source = source_fn()
            if price > 0:
                return price, prev_close, source
        except Exception:
            continue
    return 0.0, 0.0, "none"


# ═══════════════════════════════════════════════════
# BACKGROUND PRICE WORKER
# ═══════════════════════════════════════════════════

def _price_worker():
    """Background thread — updates price every 2s from multiple sources."""
    global _price_running
    _price_running = True
    fail_count = 0
    _daily_reset_hour = -1

    while _price_running:
        try:
            price, prev_close, source = _fetch_price_multi()

            if price > 0:
                with _price_lock:
                    old_price = _price_cache["price"]
                    _price_cache["prev_price"] = old_price if old_price > 0 else price
                    _price_cache["price"] = price
                    _price_cache["updated"] = time.time()
                    _price_cache["source"] = source

                    if prev_close > 0:
                        _price_cache["prev_close"] = prev_close

                    # 24h stats
                    if _price_cache["open_24h"] == 0:
                        _price_cache["open_24h"] = prev_close if prev_close > 0 else price
                        _price_cache["high_24h"] = price
                        _price_cache["low_24h"] = price
                    else:
                        if price > _price_cache["high_24h"]:
                            _price_cache["high_24h"] = price
                        if price < _price_cache["low_24h"]:
                            _price_cache["low_24h"] = price

                    # Daily change based on prevClose
                    base = _price_cache["prev_close"]
                    if base <= 0:
                        base = _price_cache["open_24h"]
                    if base > 0:
                        _price_cache["change"] = price - base
                        _price_cache["change_pct"] = ((price - base) / base) * 100

                    # Reset at new trading day (6 PM EST = 23 UTC)
                    utc_hour = datetime.utcnow().hour
                    if utc_hour == 23 and _daily_reset_hour != 23:
                        _daily_reset_hour = 23
                        _price_cache["open_24h"] = price
                        _price_cache["high_24h"] = price
                        _price_cache["low_24h"] = price
                    elif utc_hour != 23:
                        _daily_reset_hour = utc_hour

                fail_count = 0
            else:
                fail_count += 1
        except Exception:
            fail_count += 1

        sleep_time = min(2 + fail_count * 3, 30)
        time.sleep(sleep_time)


def start_price_feed():
    """Start background multi-source price feed threads (XAU + BTC)."""
    global _price_thread, _price_running, _btc_price_thread, _btc_price_running
    if _price_thread is None or not _price_thread.is_alive():
        _price_running = True
        _price_thread = threading.Thread(target=_price_worker, daemon=True)
        _price_thread.start()
        print("[Data] ✅ XAU price feed started")
    if _btc_price_thread is None or not _btc_price_thread.is_alive():
        _btc_price_running = True
        _btc_price_thread = threading.Thread(target=_btc_price_worker, daemon=True)
        _btc_price_thread.start()
        print("[Data] ✅ BTC price feed started")


def stop_price_feed():
    """Stop background price feeds."""
    global _price_running, _btc_price_running
    _price_running = False
    _btc_price_running = False


def get_live_price():
    """Get cached live price data (dict)."""
    with _price_lock:
        return _price_cache.copy()


def get_current_price() -> float:
    """Get current XAU price (backward-compatible float)."""
    with _price_lock:
        p = _price_cache["price"]
    if p > 0:
        return p
    p, _, _ = _fetch_price_multi()
    return p


# ═══════════════════════════════════════════════════
# BTC PRICE WORKER + GETTERS
# ═══════════════════════════════════════════════════

def _btc_price_worker():
    """Background thread — updates BTC price every 2s."""
    global _btc_price_running
    _btc_price_running = True
    fail_count = 0

    while _btc_price_running:
        try:
            price, prev_close, source = _fetch_btc_price_multi()
            if price > 0:
                with _btc_price_lock:
                    old_price = _btc_price_cache["price"]
                    _btc_price_cache["prev_price"] = old_price if old_price > 0 else price
                    _btc_price_cache["price"] = price
                    _btc_price_cache["updated"] = time.time()
                    _btc_price_cache["source"] = source
                    if prev_close > 0:
                        _btc_price_cache["prev_close"] = prev_close
                    if _btc_price_cache["open_24h"] == 0:
                        _btc_price_cache["open_24h"] = prev_close if prev_close > 0 else price
                        _btc_price_cache["high_24h"] = price
                        _btc_price_cache["low_24h"] = price
                    else:
                        if price > _btc_price_cache["high_24h"]:
                            _btc_price_cache["high_24h"] = price
                        if price < _btc_price_cache["low_24h"]:
                            _btc_price_cache["low_24h"] = price
                    base = _btc_price_cache["prev_close"]
                    if base <= 0:
                        base = _btc_price_cache["open_24h"]
                    if base > 0:
                        _btc_price_cache["change"] = price - base
                        _btc_price_cache["change_pct"] = ((price - base) / base) * 100
                fail_count = 0
            else:
                fail_count += 1
        except Exception:
            fail_count += 1
        sleep_time = min(2 + fail_count * 3, 30)
        time.sleep(sleep_time)


def get_btc_live_price():
    """Get cached BTC live price data (dict)."""
    with _btc_price_lock:
        return _btc_price_cache.copy()


def get_btc_current_price() -> float:
    """Get current BTC price as float."""
    with _btc_price_lock:
        p = _btc_price_cache["price"]
    if p > 0:
        return p
    p, _, _ = _fetch_btc_price_multi()
    return p


def fetch_btcusd(timeframe: str = "15m") -> pd.DataFrame:
    """
    Pobiera dane BTCUSD z Yahoo Finance (BTC-USD).
    Z cache — nie częściej niż co TTL sekund.
    """
    if timeframe not in TIMEFRAME_MAP:
        raise ValueError(f"Nieobsługiwany interwał: {timeframe}. Użyj: {list(TIMEFRAME_MAP.keys())}")

    cache_key = f"btc_{timeframe}"
    ttl = _DF_CACHE_TTL.get(timeframe, 30)
    now = time.time()

    with _df_cache_lock:
        cached = _df_cache.get(cache_key)
        if cached and (now - cached["ts"]) < ttl:
            return cached["df"].copy()

    params = TIMEFRAME_MAP[timeframe]
    df = pd.DataFrame()

    try:
        ticker = yf.Ticker(BTC_TICKER)
        df = ticker.history(interval=params["interval"], period=params["period"])
        if df is not None and not df.empty:
            df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
            df.dropna(inplace=True)
            df.sort_index(inplace=True)
    except Exception as e:
        print(f"[Data] ❌ Błąd {BTC_TICKER}/{timeframe}: {e}")

    if df is not None and not df.empty:
        with _df_cache_lock:
            _df_cache[cache_key] = {"df": df.copy(), "ts": now}
        return df

    with _df_cache_lock:
        cached = _df_cache.get(cache_key)
        if cached:
            return cached["df"].copy()

    return pd.DataFrame()


def fetch_xauusd(timeframe: str = "15m") -> pd.DataFrame:
    """
    Pobiera dane XAUUSD.
    Dla 1m: Binance PAXG/USDT (real-time, ~1s opóźnienia)
    Dla innych: Yahoo Finance GC=F (15 min opóźnienia)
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

    df = pd.DataFrame()

    # Dla 1m używamy Binance PAXG (real-time gold proxy)
    if timeframe == "1m":
        df = _fetch_binance_paxg_klines("1m", 100)
        if df is not None and not df.empty:
            with _df_cache_lock:
                _df_cache[timeframe] = {"df": df.copy(), "ts": now}
            return df

    # Dla innych fallback do Yahoo
    params = TIMEFRAME_MAP[timeframe]

    try:
        ticker = yf.Ticker(TICKER)
        df = ticker.history(interval=params["interval"], period=params["period"])
        if df is not None and not df.empty:
            df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
            df.dropna(inplace=True)
            df.sort_index(inplace=True)
    except Exception as e:
        print(f"[Data] ❌ Błąd {TICKER}/{timeframe}: {e}")

    if df is not None and not df.empty:
        with _df_cache_lock:
            _df_cache[timeframe] = {"df": df.copy(), "ts": now}
        return df

    # Return stale cache if available
    with _df_cache_lock:
        cached = _df_cache.get(timeframe)
        if cached:
            return cached["df"].copy()

    return pd.DataFrame()


def test_all_sources():
    """Test all price sources and print results."""
    print("=" * 50)
    print("XAUUSD DATA SOURCE DIAGNOSTIC")
    print("=" * 50)
    for fn in _PRICE_SOURCES:
        name = fn.__name__
        try:
            p, pc, src = fn()
            if p > 0:
                print(f"  ✅ {name}: ${p:.2f} (prevClose: ${pc:.2f}) [{src}]")
            else:
                print(f"  ❌ {name}: no data")
        except Exception as e:
            print(f"  ❌ {name}: {e}")
    print(f"  ⏱ UTC: {datetime.utcnow().strftime('%H:%M:%S')}")
    print("=" * 50)


if __name__ == "__main__":
    test_all_sources()
