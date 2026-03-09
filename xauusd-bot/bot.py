"""
XAUUSD PRO SIGNAL BOT v7.0 — Telegram
Auto-Trading Ultimate Edition
"""

import asyncio
import logging
import time
import traceback
from datetime import datetime

import pandas as pd
import numpy as np

import telegram
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ConversationHandler,
    MessageHandler,
    filters,
    ContextTypes,
)
from telegram.constants import ParseMode

from analysis import (
    analyze, compute_pivot_points,
    compute_rsi, compute_macd, compute_bollinger_bands,
    compute_stochastic, compute_atr, compute_adx,
    compute_ema, compute_sma, compute_ichimoku,
)
from data_fetcher import fetch_xauusd, get_current_price, get_live_price, start_price_feed

# PRO modules
from analysis_pro import (
    analyze_pro, format_pro_signal, format_patterns_panel,
    format_ml_panel, train_ml_for_timeframe, ProSignal
)
from patterns import (
    detect_candlestick_patterns, calculate_fibonacci,
    detect_divergences, analyze_market_structure,
    detect_order_blocks, detect_fvg,
)

# MetaTrader Trading (Copier Bridge — zero MetaApi)
from mt_connector import get_connector, MTConnector
from auto_trader import get_trader, AutoTrader

# Backtester
from backtester import run_backtest, format_backtest

# Backend Monitor
from market_monitor import (
    start_monitor, stop_monitor, is_running as monitor_running,
    subscribe, unsubscribe, is_subscribed, get_subscriber_count,
    get_cached_analysis, get_cached_pro, get_all_cached_signals,
    get_monitor_stats, format_monitor_status, pop_alerts,
)

# ML (opcjonalnie)
try:
    from ml.ml_engine import get_ml_engine, train_model as ml_train_model
    ML_AVAILABLE = True
except Exception:
    ML_AVAILABLE = False

# ─────────── CONFIG ───────────
BOT_TOKEN = "8608013094:AAG0CT9_JA77gzD8kjRSDVwao4B7G_YXCvY"

# ConversationHandler states for trading config
CFG_LOTSIZE, CFG_TP, CFG_SL, CFG_MAXLOSS, CFG_MAXLOSS_TOTAL = range(5)

# (Copier mode — no credential steps needed in bot)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)  # Debug only for our bot

TF = {
    "1m": "⚡ 1 Min",
    "5m": "🔥 5 Min",
    "15m": "📊 15 Min",
    "1h": "🕐 1H",
}


# ═══════════════════════════════════════════════════════════════════════════════
#  OPTIMIZATION: THROTTLE & CACHE SYSTEM
# ═══════════════════════════════════════════════════════════════════════════════

class CallbackThrottler:
    """
    Zapobiega wielokrotnemu przetwarzaniu tego samego callbacka.
    Debounce: ignoruj powtórzenia w ciągu DEBOUNCE_MS.
    Auto-cleanup: processing entries wygasają po PROCESSING_TIMEOUT_MS.
    """
    DEBOUNCE_MS = 500  # 500ms debounce
    PROCESSING_TIMEOUT_MS = 5000  # 5s max processing time
    
    def __init__(self):
        self._last_callback: dict = {}  # (user_id, data) -> timestamp
        self._processing: dict = {}     # (user_id, data) -> start_timestamp
    
    def should_process(self, user_id: int, data: str) -> bool:
        """Sprawdź czy callback powinien być przetworzony."""
        key = (user_id, data)
        now = time.time() * 1000  # ms
        
        # Auto-cleanup starych processing entries
        self._cleanup_processing(now)
        
        # Jeśli już przetwarzamy ten sam callback - skip
        if key in self._processing:
            return False
        
        # Debounce - jeśli ostatnio przetwarzaliśmy ten sam
        last = self._last_callback.get(key, 0)
        if now - last < self.DEBOUNCE_MS:
            return False
        
        self._last_callback[key] = now
        self._processing[key] = now
        return True
    
    def done(self, user_id: int, data: str):
        """Oznacz callback jako zakończony."""
        key = (user_id, data)
        self._processing.pop(key, None)
    
    def _cleanup_processing(self, now_ms: float):
        """Auto-cleanup processing entries starszych niż timeout."""
        expired = [
            k for k, v in self._processing.items()
            if now_ms - v > self.PROCESSING_TIMEOUT_MS
        ]
        for k in expired:
            self._processing.pop(k, None)
    
    def cleanup(self):
        """Wyczyść stare wpisy."""
        now = time.time() * 1000
        cutoff = now - 60000  # 60s
        self._last_callback = {
            k: v for k, v in self._last_callback.items() if v > cutoff
        }
        self._cleanup_processing(now)


class ResponseCache:
    """
    Cache dla kosztownych operacji (bridge status, account info).
    TTL-based, thread-safe.
    """
    def __init__(self):
        self._cache: dict = {}
        self._lock = asyncio.Lock()
    
    async def get_or_fetch(self, key: str, fetcher, ttl_seconds: float = 2.0):
        """Pobierz z cache lub wykonaj fetcher."""
        now = time.time()
        
        if key in self._cache:
            value, expires = self._cache[key]
            if now < expires:
                return value
        
        # Fetch new value
        async with self._lock:
            # Double-check po uzyskaniu locka
            if key in self._cache:
                value, expires = self._cache[key]
                if now < expires:
                    return value
            
            try:
                value = await fetcher() if asyncio.iscoroutinefunction(fetcher) else fetcher()
                self._cache[key] = (value, now + ttl_seconds)
                return value
            except Exception as e:
                logger.warning(f"Cache fetch error for {key}: {e}")
                # Return stale value if exists
                if key in self._cache:
                    return self._cache[key][0]
                return None
    
    def invalidate(self, key: str = None):
        """Unieważnij cache."""
        if key:
            self._cache.pop(key, None)
        else:
            self._cache.clear()
    
    def cleanup(self):
        """Usuń wygasłe wpisy."""
        now = time.time()
        self._cache = {k: v for k, v in self._cache.items() if v[1] > now}


# Globalne instancje
_throttler = CallbackThrottler()
_response_cache = ResponseCache()


def get_throttler() -> CallbackThrottler:
    return _throttler


def get_cache() -> ResponseCache:
    return _response_cache


# ─────────── HELPERS ───────────

def dir_icon(d):
    return {"BUY": "🟢", "SELL": "🔴"}.get(d, "⚪")


def dir_label(d):
    return {"BUY": "🟢 LONG / BUY", "SELL": "🔴 SHORT / SELL"}.get(d, "⚪ NEUTRAL — CZEKAJ")


def bar(val, mx=100, length=10):
    filled = int((val / mx) * length) if mx else 0
    filled = max(0, min(length, filled))
    return "█" * filled + "░" * (length - filled)


def rsi_emoji(v):
    if v < 30: return "🟢 Wyprzedanie"
    if v < 45: return "🟡 Blisko wyprzedania"
    if v > 70: return "🔴 Wykupienie"
    if v > 55: return "🟡 Blisko wykupienia"
    return "⚪ Neutralny"


def strength_label(s):
    if s >= 80: return "🔥 BARDZO SILNY"
    if s >= 65: return "💪 SILNY"
    if s >= 50: return "📊 UMIARKOWANY"
    if s >= 35: return "⚠️ SŁABY"
    return "❄️ BRAK SYGNAŁU"


def adx_label(v):
    if v > 50: return "🔥 Ekstremalny"
    if v > 25: return "💪 Silny"
    if v > 20: return "📊 Rozwijający się"
    return "😴 Brak trendu"


def now_str():
    return datetime.utcnow().strftime("%H:%M:%S UTC")


def now_full():
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")


def header_block(emoji, title, tf=None, price=None):
    """Create a unified header block"""
    lines = f"{emoji} <b>{title}</b>\n"
    parts = []
    if tf:
        parts.append(TF.get(tf, tf))
    if price is not None:
        parts.append(f"${price:.2f}")
    parts.append(now_str())
    lines += "  " + "  ·  ".join(parts) + "\n"
    return lines


# ─────────── KEYBOARDS ───────────

def kb_main():
    """Menu główne — 4 przyciski."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 SYGNAŁ", callback_data="p_signal"),
            InlineKeyboardButton("💰 RYNEK", callback_data="p_market"),
        ],
        [
            InlineKeyboardButton("🔔 ALERTY", callback_data="p_alerts"),
            InlineKeyboardButton("🤖 TRADING", callback_data="cat_trading"),
        ],
    ])


def kb_signal_tf():
    """Wybór timeframe."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ 1m", callback_data="pro:1m"),
            InlineKeyboardButton("🔥 5m", callback_data="pro:5m"),
            InlineKeyboardButton("📊 15m", callback_data="pro:15m"),
            InlineKeyboardButton("🕐 1h", callback_data="pro:1h"),
        ],
        [InlineKeyboardButton("🔀 MULTI-TF", callback_data="p_multi")],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_market():
    """Panel rynkowy."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data="p_market"),
            InlineKeyboardButton("📊 Wskaźniki", callback_data="p_ind_quick"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_tf(prefix):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ 1m", callback_data=f"{prefix}:1m"),
            InlineKeyboardButton("🔥 5m", callback_data=f"{prefix}:5m"),
            InlineKeyboardButton("📊 15m", callback_data=f"{prefix}:15m"),
            InlineKeyboardButton("🕐 1h", callback_data=f"{prefix}:1h"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_back(extra_buttons=None):
    rows = []
    if extra_buttons:
        rows.extend(extra_buttons)
    rows.append([InlineKeyboardButton("◀️ Menu", callback_data="home")])
    return InlineKeyboardMarkup(rows)


# ─────────── TRADING KEYBOARDS ───────────

def kb_trading_main():
    """Main trading panel keyboard — dynamic based on state."""
    conn = get_connector()
    trader = get_trader()

    rows = []
    if not conn.is_connected:
        rows.append([InlineKeyboardButton("� Połącz", callback_data="mt_setup")])
        rows.append([InlineKeyboardButton("🔄 Odśwież", callback_data="mt_check_conn")])
    else:
        # Trading controls
        if not trader.is_running:
            if trader.is_killed:
                rows.append([InlineKeyboardButton("🔄 Reset Kill Switch", callback_data="mt_kill_reset")])
            rows.append([InlineKeyboardButton("🚀 START Trading", callback_data="mt_start")])
        else:
            if trader.is_paused:
                rows.append([
                    InlineKeyboardButton("▶️ Wznów", callback_data="mt_resume"),
                    InlineKeyboardButton("⏹ Stop", callback_data="mt_stop"),
                ])
            else:
                rows.append([
                    InlineKeyboardButton("⏸ Pauza", callback_data="mt_pause"),
                    InlineKeyboardButton("⏹ Stop", callback_data="mt_stop"),
                ])

        # Manual trade buttons
        rows.append([
            InlineKeyboardButton("🟢 Manual BUY", callback_data="mt_manual_buy"),
            InlineKeyboardButton("🔴 Manual SELL", callback_data="mt_manual_sell"),
        ])

        # Info panels
        rows.append([
            InlineKeyboardButton("📊 Pozycje", callback_data="mt_positions"),
            InlineKeyboardButton("📈 Status", callback_data="mt_stats"),
        ])
        rows.append([
            InlineKeyboardButton("📋 Log", callback_data="mt_log"),
            InlineKeyboardButton("📉 Equity", callback_data="mt_equity"),
        ])
        rows.append([
            InlineKeyboardButton("⚙️ Config", callback_data="mt_config"),
            InlineKeyboardButton("📋 Strategia", callback_data="mt_strategy"),
        ])
        rows.append([
            InlineKeyboardButton("🔒 Zamknij WSZYSTKO", callback_data="mt_close_all"),
            InlineKeyboardButton("🚪 Wyloguj", callback_data="mt_disconnect"),
        ])
        rows.append([
            InlineKeyboardButton("🔗 Info połączenia", callback_data="mt_conn_info"),
        ])
    # Backtest dostępny zawsze
    rows.append([InlineKeyboardButton("🔬 Backtest", callback_data="p_backtest")])
    rows.append([InlineKeyboardButton("◀️ Menu", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def kb_backtest_tf():
    """Timeframe selection for backtest."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ 5 Min", callback_data="bt_run_5m"),
            InlineKeyboardButton("📊 15 Min", callback_data="bt_run_15m"),
            InlineKeyboardButton("🕐 1 Hour", callback_data="bt_run_1h"),
        ],
        [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
    ])


def kb_trading_config():
    """Trading config keyboard — expanded."""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📦 Lot Size", callback_data="cfg_lot"),
            InlineKeyboardButton("🎯 TP pips", callback_data="cfg_tp"),
            InlineKeyboardButton("🛡 SL pips", callback_data="cfg_sl"),
        ],
        [
            InlineKeyboardButton("💸 MaxLoss/d", callback_data="cfg_maxloss"),
            InlineKeyboardButton("🛑 MaxLoss total", callback_data="cfg_maxloss_total"),
        ],
        [
            InlineKeyboardButton("📊 Max pozycji", callback_data="cfg_maxpos"),
            InlineKeyboardButton("📊 Max trades/d", callback_data="cfg_maxtrades"),
        ],
        [
            InlineKeyboardButton("🔄 Trailing", callback_data="cfg_trailing"),
            InlineKeyboardButton("🔒 Break-Even", callback_data="cfg_breakeven"),
        ],
        [
            InlineKeyboardButton("📐 Max spread", callback_data="cfg_spread"),
            InlineKeyboardButton("💪 Min siła", callback_data="cfg_min_str"),
        ],
        [
            InlineKeyboardButton("⏱ Interwał", callback_data="cfg_interval"),
            InlineKeyboardButton("📊 Auto-Lot", callback_data="cfg_autolot"),
        ],
        [InlineKeyboardButton("🧪 Test Mode (24h/Weekend)", callback_data="cfg_testmode")],
        [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
    ])


def kb_strategy():
    """Strategy selection keyboard — v3.0 z nowymi strategiami."""
    trader = get_trader()
    current = trader.config.strategy
    
    def mark(s):
        return '✅' if current == s else '◻️'
    
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"{mark('pro')} 🧠 PRO (ML+SMC+Multi-TF)",
            callback_data="strat_pro",
        )],
        [InlineKeyboardButton(
            f"{mark('confluence')} 📊 Multi-TF Confluence",
            callback_data="strat_confluence",
        )],
        [InlineKeyboardButton(
            f"{mark('momentum')} 📈 Momentum Scalp",
            callback_data="strat_momentum",
        )],
        [InlineKeyboardButton(
            f"{mark('scalp_fast')} ⚡ Ultra-Fast Scalp",
            callback_data="strat_scalp_fast",
        )],
        [InlineKeyboardButton(
            f"{mark('ict')} 🎯 ICT Concepts (OB+FVG)",
            callback_data="strat_ict",
        )],
        [InlineKeyboardButton(
            f"{mark('smc')} 💰 Smart Money (BOS+CHoCH)",
            callback_data="strat_smc",
        )],
        [InlineKeyboardButton(
            f"{mark('grid')} 📐 Grid Trading",
            callback_data="strat_grid",
        )],
        [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
    ])


def kb_positions_with_close(positions):
    """Dynamic keyboard with close buttons for each position."""
    xau = [p for p in positions if p.symbol == 'XAUUSD']
    rows = []
    for i, p in enumerate(xau, 1):
        icon = "🟢" if p.type == 'buy' else "🔴"
        rows.append([InlineKeyboardButton(
            f"❌ Zamknij #{i} {icon}{p.type.upper()} ${p.profit:+.2f}",
            callback_data=f"mt_close_{i}",
        )])
    rows.append([
        InlineKeyboardButton("🔄 Odśwież", callback_data="mt_positions"),
        InlineKeyboardButton("🔒 Zamknij WSZYSTKO", callback_data="mt_close_all"),
    ])
    rows.append([InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")])
    return InlineKeyboardMarkup(rows)


def kb_after_signal(prefix, tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"{prefix}:{tf}"),
            InlineKeyboardButton("🤖 PRO", callback_data=f"pro:{tf}"),
            InlineKeyboardButton("🧠 ML", callback_data=f"mlp:{tf}"),
        ],
        [
            InlineKeyboardButton("📈 Wskźn", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🎯 S/R", callback_data=f"lvl:{tf}"),
            InlineKeyboardButton("🕯 SMC", callback_data=f"pat:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [
            InlineKeyboardButton("🧮 Risk", callback_data=f"rsk:{tf}"),
            InlineKeyboardButton("◀️ Menu", callback_data="home"),
        ],
    ])


def kb_after_pro(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"pro:{tf}"),
            InlineKeyboardButton("📊 Klasyczna", callback_data=f"sig:{tf}"),
            InlineKeyboardButton("🧠 ML", callback_data=f"mlp:{tf}"),
        ],
        [
            InlineKeyboardButton("🕯 SMC", callback_data=f"pat:{tf}"),
            InlineKeyboardButton("📐 Fib", callback_data=f"fib:{tf}"),
            InlineKeyboardButton("🏗 Strukt", callback_data=f"str:{tf}"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_after_ind(tf):
    """Keyboard after indicator summary — offers sub-panels"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Oscylatory", callback_data=f"ind_o:{tf}"),
            InlineKeyboardButton("📈 Trend", callback_data=f"ind_t:{tf}"),
            InlineKeyboardButton("📉 Zmienność", callback_data=f"ind_v:{tf}"),
        ],
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🤖 PRO", callback_data=f"pro:{tf}"),
            InlineKeyboardButton("◀️ Menu", callback_data="home"),
        ],
    ])


def kb_after_ind_sub(tf, current):
    """Keyboard after indicator sub-panel"""
    buttons = []
    if current != "osc":
        buttons.append(InlineKeyboardButton("📊 Oscylatory", callback_data=f"ind_o:{tf}"))
    if current != "trend":
        buttons.append(InlineKeyboardButton("📈 Trend", callback_data=f"ind_t:{tf}"))
    if current != "vol":
        buttons.append(InlineKeyboardButton("📉 Zmienność", callback_data=f"ind_v:{tf}"))

    rows = [buttons[:2]]
    if len(buttons) > 2:
        rows.append(buttons[2:])

    rows.append([
        InlineKeyboardButton("📋 Wszystkie", callback_data=f"ind:{tf}"),
        InlineKeyboardButton("🔄 Odśwież", callback_data=f"ind_{current[0]}:{tf}"),
        InlineKeyboardButton("◀️ Menu", callback_data="home"),
    ])
    return InlineKeyboardMarkup(rows)


def kb_after_levels(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"lvl:{tf}"),
            InlineKeyboardButton("📐 Fib", callback_data=f"fib:{tf}"),
            InlineKeyboardButton("📊 Analiza", callback_data=f"sig:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_after_trend(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"trnd:{tf}"),
            InlineKeyboardButton("🤖 PRO", callback_data=f"pro:{tf}"),
            InlineKeyboardButton("📈 Wskźn", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🎯 S/R", callback_data=f"lvl:{tf}"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_after_patterns(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"pat:{tf}"),
            InlineKeyboardButton("🤖 PRO", callback_data=f"pro:{tf}"),
            InlineKeyboardButton("🧠 ML", callback_data=f"mlp:{tf}"),
        ],
        [
            InlineKeyboardButton("📐 Fib", callback_data=f"fib:{tf}"),
            InlineKeyboardButton("🏗 Strukt", callback_data=f"str:{tf}"),
            InlineKeyboardButton("📊 Analiza", callback_data=f"sig:{tf}"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


# ─────────── FETCH WRAPPER ───────────

def fetch_and_analyze(tf):
    # Try cached result first (from backend monitor)
    sig, df, age = get_cached_analysis(tf)
    if sig and df is not None and age < 60:
        return df, sig, None

    # Fallback: fresh fetch
    df = fetch_xauusd(tf)
    if df is None or df.empty:
        return None, None, "❌ Brak danych — rynek zamknięty lub błąd połączenia."
    sig = analyze(df)
    if sig is None:
        return df, None, "❌ Za mało danych do analizy. Spróbuj inny interwał."
    return df, sig, None


def fetch_and_analyze_pro(tf):
    # Try cached result first (from backend monitor)
    sig, df, age = get_cached_pro(tf)
    if sig and df is not None and age < 90:
        return df, sig, None

    # Fallback: fresh fetch
    df = fetch_xauusd(tf)
    if df is None or df.empty:
        return None, None, "❌ Brak danych — rynek zamknięty lub błąd połączenia."
    sig = analyze_pro(df, tf)
    if sig is None:
        return df, None, "❌ Za mało danych do analizy PRO."
    return df, sig, None


# ─────────── INDICATOR COMPUTATION ───────────

def _compute_indicators(df):
    """Compute all indicators and return as a dict"""
    c = df["Close"].astype(float)
    h = df["High"].astype(float)
    lo = df["Low"].astype(float)
    price = float(c.iloc[-1])

    rsi_v = float(compute_rsi(c, 14).iloc[-1])
    rsi6 = float(compute_rsi(c, 6).iloc[-1])

    ml, ms, mh = compute_macd(c)
    ml_v, ms_v, mh_v = float(ml.iloc[-1]), float(ms.iloc[-1]), float(mh.iloc[-1])
    mh_prev = float(mh.iloc[-2])

    bu, bm, bl = compute_bollinger_bands(c)
    bu_v, bm_v, bl_v = float(bu.iloc[-1]), float(bm.iloc[-1]), float(bl.iloc[-1])
    bb_width = bu_v - bl_v

    sk, sd = compute_stochastic(h, lo, c)
    sk_v, sd_v = float(sk.iloc[-1]), float(sd.iloc[-1])

    atr_v = float(compute_atr(h, lo, c, 14).iloc[-1])
    adx_val, pdi, mdi = compute_adx(h, lo, c, 14)
    adx_v = float(adx_val.iloc[-1]) if not pd.isna(adx_val.iloc[-1]) else 0
    pdi_v = float(pdi.iloc[-1]) if not pd.isna(pdi.iloc[-1]) else 0
    mdi_v = float(mdi.iloc[-1]) if not pd.isna(mdi.iloc[-1]) else 0

    e9 = float(compute_ema(c, 9).iloc[-1])
    e21 = float(compute_ema(c, 21).iloc[-1])
    e50 = float(compute_ema(c, 50).iloc[-1])
    s20 = float(compute_sma(c, 20).iloc[-1])

    tk, kj, _, _, _ = compute_ichimoku(h, lo)
    tk_v = float(tk.iloc[-1]) if not pd.isna(tk.iloc[-1]) else price
    kj_v = float(kj.iloc[-1]) if not pd.isna(kj.iloc[-1]) else price

    # Williams %R
    period = 14
    highest = h.rolling(period).max()
    lowest = lo.rolling(period).min()
    wr = -100 * (highest.iloc[-1] - c.iloc[-1]) / (highest.iloc[-1] - lowest.iloc[-1]) if (highest.iloc[-1] - lowest.iloc[-1]) > 0 else -50
    wr_v = float(wr)

    # CCI
    tp = (h + lo + c) / 3
    cci_mean = tp.rolling(20).mean()
    cci_dev = tp.rolling(20).apply(lambda x: np.mean(np.abs(x - np.mean(x))))
    cci_v = float((tp.iloc[-1] - cci_mean.iloc[-1]) / (0.015 * cci_dev.iloc[-1])) if float(cci_dev.iloc[-1]) > 0 else 0

    return {
        "price": price,
        "rsi": rsi_v, "rsi6": rsi6,
        "macd_line": ml_v, "macd_signal": ms_v, "macd_hist": mh_v, "macd_hist_prev": mh_prev,
        "bb_upper": bu_v, "bb_middle": bm_v, "bb_lower": bl_v, "bb_width": bb_width,
        "stoch_k": sk_v, "stoch_d": sd_v,
        "atr": atr_v,
        "adx": adx_v, "plus_di": pdi_v, "minus_di": mdi_v,
        "ema9": e9, "ema21": e21, "ema50": e50, "sma20": s20,
        "ichimoku_tenkan": tk_v, "ichimoku_kijun": kj_v,
        "williams_r": wr_v, "cci": cci_v,
    }


# ─────────── MESSAGE FORMATTERS ───────────

def fmt_home():
    """Prosty ekran główny."""
    price_data = get_live_price()
    price = price_data.get("price", 0) if price_data else 0
    change_pct = price_data.get("change_pct", 0) if price_data else 0
    ch_icon = "🟢" if change_pct >= 0 else "🔴"

    cached = get_all_cached_signals()
    sig_15m = cached.get("15m", {}).get("signal") if cached else None
    
    t = "⚜️ <b>XAUUSD BOT</b>\n\n"
    
    if price > 0:
        t += f"💰 <b>${price:.2f}</b>  {ch_icon} {change_pct:+.2f}%\n\n"
    
    if sig_15m:
        icon = "🟢" if sig_15m.direction == "BUY" else "🔴" if sig_15m.direction == "SELL" else "⚪"
        t += f"{icon} <b>{sig_15m.direction}</b>  ·  Siła: {sig_15m.strength}%\n\n"
    
    t += "👇 <b>Co robimy?</b>"
    return t


def fmt_full_signal(sig, tf, df):
    price = sig.entry
    high_d = float(df["High"].max())
    low_d = float(df["Low"].min())
    spread = high_d - low_d

    rsi_v = sig.indicators.get('RSI(14)', 50)
    adx_v = sig.indicators.get('ADX', 0)

    return (
        f"{header_block('📊', 'PEŁNA ANALIZA — XAUUSD', tf, price)}"
        f"\n"
        f"{dir_icon(sig.direction)}  <b>{sig.direction}</b>  ·  Siła: <b>{sig.strength}%</b>\n"
        f"  {strength_label(sig.strength)}\n"
        f"  [{bar(sig.strength)}]\n"
        f"\n"
        f"💰 <b>Rynek</b>\n"
        f"  High:     <code>${high_d:.2f}</code>\n"
        f"  Low:      <code>${low_d:.2f}</code>\n"
        f"  Spread:   <code>${spread:.2f}</code>\n"
        f"\n"
        f"🎯 <b>Poziomy wejścia</b>\n"
        f"  ▶️ Entry:   <b>${sig.entry:.2f}</b>\n"
        f"  🛑 SL:      <b>${sig.stop_loss:.2f}</b>\n"
        f"  ✅ TP1:     <b>${sig.take_profit_1:.2f}</b>\n"
        f"  ✅ TP2:     <b>${sig.take_profit_2:.2f}</b>\n"
        f"  ✅ TP3:     <b>${sig.take_profit_3:.2f}</b>\n"
        f"\n"
        f"📊 <b>Kluczowe wskaźniki</b>\n"
        f"  RSI:    <code>{rsi_v}</code>  {rsi_emoji(rsi_v)}\n"
        f"  MACD:   <code>{sig.indicators.get('MACD', '-')}</code>\n"
        f"  Stoch:  %K <code>{sig.indicators.get('Stoch %K', '-')}</code>  %D <code>{sig.indicators.get('Stoch %D', '-')}</code>\n"
        f"  ADX:    <code>{adx_v}</code>  {adx_label(adx_v)}\n"
        f"  ATR:    <code>{sig.indicators.get('ATR(14)', '-')}</code>\n"
        f"\n"
        f"📝 <b>Analiza</b>\n"
        f"  {sig.summary}\n"
        f"\n"
        f"<i>⚠️ Nie jest to porada inwestycyjna</i>"
    )


def fmt_quick_signal(sig, tf):
    return (
        f"{header_block('⚡', 'SZYBKI SYGNAŁ — XAUUSD', tf, sig.entry)}"
        f"\n"
        f"{dir_icon(sig.direction)}  <b>{sig.direction}</b>  ·  Siła: <b>{sig.strength}%</b>\n"
        f"  {strength_label(sig.strength)}\n"
        f"\n"
        f"  ▶️ Entry:  <b>${sig.entry:.2f}</b>\n"
        f"  🛑 SL:     <b>${sig.stop_loss:.2f}</b>\n"
        f"  ✅ TP1: ${sig.take_profit_1:.2f}\n"
        f"  ✅ TP2: ${sig.take_profit_2:.2f}\n"
        f"  ✅ TP3: ${sig.take_profit_3:.2f}\n"
        f"\n"
        f"  RSI: <code>{sig.indicators.get('RSI(14)', '-')}</code> · "
        f"MACD: <code>{sig.indicators.get('MACD Hist', '-')}</code> · "
        f"ADX: <code>{sig.indicators.get('ADX', '-')}</code>\n"
        f"\n"
        f"<i>⚠️ Zarządzaj ryzykiem</i>"
    )


def fmt_indicators(df, tf):
    """Summary view of all indicators — clean and scannable"""
    ind = _compute_indicators(df)
    p = ind["price"]

    # Count bullish/bearish signals
    bull = 0
    total = 0

    total += 1
    if ind["rsi"] > 50: bull += 1

    total += 1
    if ind["macd_hist"] > 0: bull += 1

    total += 1
    if ind["stoch_k"] > ind["stoch_d"]: bull += 1

    total += 1
    if ind["plus_di"] > ind["minus_di"]: bull += 1

    total += 1
    if p > ind["ema50"]: bull += 1

    total += 1
    if ind["ichimoku_tenkan"] > ind["ichimoku_kijun"]: bull += 1

    bear = total - bull

    if ind["ema9"] > ind["ema21"] > ind["ema50"]:
        ema_arr = "Bycza piramida 🟢"
    elif ind["ema9"] < ind["ema21"] < ind["ema50"]:
        ema_arr = "Niedźwiedzia 🔴"
    else:
        ema_arr = "Mieszany ⚪"

    if p > ind["bb_upper"]:
        bb_pos = "Powyżej górnego 🔴"
    elif p < ind["bb_lower"]:
        bb_pos = "Poniżej dolnego 🟢"
    else:
        bb_pos = "Wewnątrz ⚪"

    macd_dir = "📈 Byczo" if ind["macd_hist"] > 0 else "📉 Niedźwiedzio"

    return (
        f"{header_block('📈', 'WSKAŹNIKI — XAUUSD', tf, p)}"
        f"\n"
        f"📊 <b>Oscylatory</b>\n"
        f"  RSI(14):     <code>{ind['rsi']:.1f}</code>  {rsi_emoji(ind['rsi'])}\n"
        f"  Stoch %K:    <code>{ind['stoch_k']:.1f}</code>  {'🟢' if ind['stoch_k'] < 20 else '🔴' if ind['stoch_k'] > 80 else '⚪'}\n"
        f"  Williams %R: <code>{ind['williams_r']:.1f}</code>  {'🟢' if ind['williams_r'] < -80 else '🔴' if ind['williams_r'] > -20 else '⚪'}\n"
        f"  CCI(20):     <code>{ind['cci']:.1f}</code>  {'🟢' if ind['cci'] < -100 else '🔴' if ind['cci'] > 100 else '⚪'}\n"
        f"\n"
        f"📈 <b>Trend</b>\n"
        f"  MACD Hist:   <code>{ind['macd_hist']:.4f}</code>  {macd_dir}\n"
        f"  ADX(14):     <code>{ind['adx']:.1f}</code>  {adx_label(ind['adx'])}\n"
        f"  EMA:         {ema_arr}\n"
        f"  Ichimoku:    {'T > K 📈' if ind['ichimoku_tenkan'] > ind['ichimoku_kijun'] else 'T < K 📉'}\n"
        f"\n"
        f"📉 <b>Zmienność</b>\n"
        f"  BB:          {bb_pos}\n"
        f"  ATR(14):     <code>${ind['atr']:.2f}</code>  {'🔥 Wysoka' if ind['atr'] > 15 else '📊 Normalna' if ind['atr'] > 8 else '❄️ Niska'}\n"
        f"\n"
        f"🏆 <b>Podsumowanie</b>\n"
        f"  🟢 Bycze: {bull}  ·  🔴 Niedźwiedzie: {bear}\n"
        f"\n"
        f"<i>Kliknij poniżej aby zobaczyć szczegóły</i>"
    )


def fmt_indicators_osc(df, tf):
    """Detailed oscillators panel"""
    ind = _compute_indicators(df)

    return (
        f"{header_block('📊', 'OSCYLATORY — XAUUSD', tf, ind['price'])}"
        f"\n"
        f"<b>RSI — Relative Strength Index</b>\n"
        f"  RSI(14):  <code>{ind['rsi']:.2f}</code>\n"
        f"  RSI(6):   <code>{ind['rsi6']:.2f}</code>\n"
        f"  [{bar(ind['rsi'])}]  {rsi_emoji(ind['rsi'])}\n"
        f"\n"
        f"<b>Stochastic (14,3)</b>\n"
        f"  %K:  <code>{ind['stoch_k']:.2f}</code>\n"
        f"  %D:  <code>{ind['stoch_d']:.2f}</code>\n"
        f"  {'🟢 Wyprzedanie' if ind['stoch_k'] < 20 else '🔴 Wykupienie' if ind['stoch_k'] > 80 else '⚪ Neutralny'}\n"
        f"  Cross: {'%K > %D 📈' if ind['stoch_k'] > ind['stoch_d'] else '%K < %D 📉'}\n"
        f"\n"
        f"<b>Williams %R (14)</b>\n"
        f"  W%R:  <code>{ind['williams_r']:.2f}</code>\n"
        f"  {'🟢 Wyprzedanie' if ind['williams_r'] < -80 else '🔴 Wykupienie' if ind['williams_r'] > -20 else '⚪ Neutralny'}\n"
        f"\n"
        f"<b>CCI (20)</b>\n"
        f"  CCI:  <code>{ind['cci']:.2f}</code>\n"
        f"  {'🟢 Wyprzedanie' if ind['cci'] < -100 else '🔴 Wykupienie' if ind['cci'] > 100 else '⚪ Neutralny'}\n"
    )


def fmt_indicators_trend(df, tf):
    """Detailed trend indicators panel"""
    ind = _compute_indicators(df)
    p = ind["price"]

    macd_dir = "📈 Byczo" if ind["macd_hist"] > 0 else "📉 Niedźwiedzio"
    macd_mom = "⬆️ Rosnący" if ind["macd_hist"] > ind["macd_hist_prev"] else "⬇️ Malejący"

    if ind["ema9"] > ind["ema21"] > ind["ema50"]:
        ema_arr = "🟢 Bycza piramida"
    elif ind["ema9"] < ind["ema21"] < ind["ema50"]:
        ema_arr = "🔴 Niedźwiedzia"
    else:
        ema_arr = "⚪ Mieszany układ"

    return (
        f"{header_block('📈', 'WSKAŹNIKI TRENDU — XAUUSD', tf, p)}"
        f"\n"
        f"<b>MACD (12, 26, 9)</b>\n"
        f"  Linia:      <code>{ind['macd_line']:.4f}</code>\n"
        f"  Sygnał:     <code>{ind['macd_signal']:.4f}</code>\n"
        f"  Histogram:  <code>{ind['macd_hist']:.4f}</code>  {macd_dir}\n"
        f"  Momentum:   {macd_mom}\n"
        f"\n"
        f"<b>Średnie Kroczące</b>\n"
        f"  EMA 9:   <code>${ind['ema9']:.2f}</code>  {'📈' if p > ind['ema9'] else '📉'}\n"
        f"  EMA 21:  <code>${ind['ema21']:.2f}</code>  {'📈' if p > ind['ema21'] else '📉'}\n"
        f"  EMA 50:  <code>${ind['ema50']:.2f}</code>  {'📈' if p > ind['ema50'] else '📉'}\n"
        f"  SMA 20:  <code>${ind['sma20']:.2f}</code>  {'📈' if p > ind['sma20'] else '📉'}\n"
        f"  Układ:   {ema_arr}\n"
        f"\n"
        f"<b>ADX (14)</b>\n"
        f"  ADX:  <code>{ind['adx']:.2f}</code>  {adx_label(ind['adx'])}\n"
        f"  +DI:  <code>{ind['plus_di']:.2f}</code>   -DI:  <code>{ind['minus_di']:.2f}</code>\n"
        f"  {'+DI 📈 Byki dominują' if ind['plus_di'] > ind['minus_di'] else '-DI 📉 Niedźwiedzie'}\n"
        f"\n"
        f"<b>Ichimoku</b>\n"
        f"  Tenkan:  <code>${ind['ichimoku_tenkan']:.2f}</code>\n"
        f"  Kijun:   <code>${ind['ichimoku_kijun']:.2f}</code>\n"
        f"  {'Tenkan > Kijun 📈 Byczo' if ind['ichimoku_tenkan'] > ind['ichimoku_kijun'] else 'Tenkan < Kijun 📉 Niedźwiedzio'}\n"
    )


def fmt_indicators_vol(df, tf):
    """Detailed volatility indicators panel"""
    ind = _compute_indicators(df)
    p = ind["price"]

    if p > ind["bb_upper"]:
        bb_pos = "🔴 Powyżej górnego — potencjalny zwrot"
    elif p < ind["bb_lower"]:
        bb_pos = "🟢 Poniżej dolnego — potencjalne odbicie"
    elif p > ind["bb_middle"]:
        bb_pos = "📈 Powyżej środka — trend wzrostowy"
    else:
        bb_pos = "📉 Poniżej środka — trend spadkowy"

    if ind["atr"] > 15:
        atr_desc = "🔥 Wysoka zmienność — szersze SL"
    elif ind["atr"] > 8:
        atr_desc = "📊 Normalna zmienność"
    else:
        atr_desc = "❄️ Niska zmienność — wąskie SL"

    return (
        f"{header_block('📉', 'ZMIENNOŚĆ — XAUUSD', tf, p)}"
        f"\n"
        f"<b>Bollinger Bands (20, 2)</b>\n"
        f"  Górne:      <code>${ind['bb_upper']:.2f}</code>\n"
        f"  Środek:     <code>${ind['bb_middle']:.2f}</code>\n"
        f"  Dolne:      <code>${ind['bb_lower']:.2f}</code>\n"
        f"  Szerokość:  <code>${ind['bb_width']:.2f}</code>\n"
        f"  Pozycja:    {bb_pos}\n"
        f"\n"
        f"<b>ATR (14) — Average True Range</b>\n"
        f"  ATR:  <code>${ind['atr']:.2f}</code>\n"
        f"  {atr_desc}\n"
        f"\n"
        f"<b>Sugerowane zastosowanie</b>\n"
        f"  SL oparty na ATR:  <code>${ind['atr'] * 1.5:.2f}</code>  (1.5x)\n"
        f"  SL oparty na BB:   <code>${ind['bb_width'] / 2:.2f}</code>  (pół szerokości)\n"
    )


def fmt_levels(df, tf):
    c = df["Close"].astype(float)
    h = df["High"].astype(float)
    lo = df["Low"].astype(float)
    price = float(c.iloc[-1])

    pivot = compute_pivot_points(float(h.iloc[-1]), float(lo.iloc[-1]), price)

    bu, bm, bl = compute_bollinger_bands(c)
    e50 = float(compute_ema(c, 50).iloc[-1])
    e21 = float(compute_ema(c, 21).iloc[-1])

    tk, kj, _, _, _ = compute_ichimoku(h, lo)
    kj_v = float(kj.iloc[-1]) if not pd.isna(kj.iloc[-1]) else price

    levels = [
        ("R3", pivot["R3"]), ("R2", pivot["R2"]), ("R1", pivot["R1"]),
        ("BB Upper", float(bu.iloc[-1])),
        ("Pivot", pivot["pivot"]),
        ("EMA 50", e50), ("EMA 21", e21),
        ("Kijun", kj_v),
        ("BB Lower", float(bl.iloc[-1])),
        ("S1", pivot["S1"]), ("S2", pivot["S2"]), ("S3", pivot["S3"]),
    ]
    levels.sort(key=lambda x: x[1], reverse=True)

    supports = [(n, v) for n, v in levels if v < price]
    resistances = [(n, v) for n, v in levels if v > price]
    nearest_sup = supports[0] if supports else ("—", 0)
    nearest_res = resistances[-1] if resistances else ("—", 0)

    t = header_block('🎯', 'WSPARCIA / OPORY — XAUUSD', tf, price)

    t += "\n📌 <b>Najbliższe poziomy</b>\n"
    t += f"  🔼 Opór:     {nearest_res[0]} — <b>${nearest_res[1]:.2f}</b>\n"
    t += f"  🔽 Wsparcie: {nearest_sup[0]} — <b>${nearest_sup[1]:.2f}</b>\n"

    t += "\n🗺️ <b>Mapa wszystkich poziomów</b>\n"
    for name, val in levels:
        dist = abs(val - price)
        if dist < 1:
            marker = "  👈 <b>CENA</b>"
        elif dist < 5:
            marker = "  ◂"
        else:
            marker = ""
        arrow = "🔼" if val > price else ("🔽" if val < price else "▶️")
        t += f"  {arrow} {name:<10} <code>${val:.2f}</code>{marker}\n"

    t += "\n📍 <b>Pivot Points</b>\n"
    t += f"  R3:    <code>${pivot['R3']:.2f}</code>\n"
    t += f"  R2:    <code>${pivot['R2']:.2f}</code>\n"
    t += f"  R1:    <code>${pivot['R1']:.2f}</code>\n"
    t += f"  Pivot: <code>${pivot['pivot']:.2f}</code>\n"
    t += f"  S1:    <code>${pivot['S1']:.2f}</code>\n"
    t += f"  S2:    <code>${pivot['S2']:.2f}</code>\n"
    t += f"  S3:    <code>${pivot['S3']:.2f}</code>\n"

    t += "\n<i>⚠️ Poziomy dynamiczne — odśwież</i>"
    return t


def fmt_trend(df, sig, tf):
    c = df["Close"].astype(float)
    h = df["High"].astype(float)
    lo = df["Low"].astype(float)
    price = float(c.iloc[-1])

    e9 = float(compute_ema(c, 9).iloc[-1])
    e21 = float(compute_ema(c, 21).iloc[-1])
    e50 = float(compute_ema(c, 50).iloc[-1])

    adx_s, pdi, mdi = compute_adx(h, lo, c, 14)
    adx_v = float(adx_s.iloc[-1]) if not pd.isna(adx_s.iloc[-1]) else 0
    pdi_v = float(pdi.iloc[-1]) if not pd.isna(pdi.iloc[-1]) else 0
    mdi_v = float(mdi.iloc[-1]) if not pd.isna(mdi.iloc[-1]) else 0

    ml, ms, mh = compute_macd(c)
    mh_v = float(mh.iloc[-1])
    mh_p = float(mh.iloc[-2])

    rsi_v = float(compute_rsi(c, 14).iloc[-1])

    tk, kj, _, _, _ = compute_ichimoku(h, lo)
    tk_v = float(tk.iloc[-1]) if not pd.isna(tk.iloc[-1]) else price
    kj_v = float(kj.iloc[-1]) if not pd.isna(kj.iloc[-1]) else price

    checks = [
        ("EMA 9 > 21", e9 > e21),
        ("EMA 21 > 50", e21 > e50),
        ("Cena > EMA 50", price > e50),
        ("+DI > -DI", pdi_v > mdi_v),
        ("MACD Hist > 0", mh_v > 0),
        ("MACD rosnący", mh_v > mh_p),
        ("Tenkan > Kijun", tk_v > kj_v),
        ("RSI > 50", rsi_v > 50),
    ]

    try:
        structure = analyze_market_structure(df)
        checks.append(("Struktura: Uptrend", structure["structure"] == "UPTREND"))
        checks.append(("BOS Bullish", structure.get("bos") == "BULLISH_BOS"))
    except:
        pass

    bull_pts = sum(1 for _, cond in checks if cond)
    bear_pts = len(checks) - bull_pts
    bull_pct = int((bull_pts / len(checks)) * 100)
    bear_pct = 100 - bull_pct

    if bull_pct >= 75:
        overall = "🟢 SILNY TREND WZROSTOWY"
    elif bull_pct >= 55:
        overall = "🟡 UMIARKOWANY WZROST"
    elif bear_pct >= 75:
        overall = "🔴 SILNY TREND SPADKOWY"
    elif bear_pct >= 55:
        overall = "🟠 UMIARKOWANY SPADEK"
    else:
        overall = "⚪ BRAK WYRAŹNEGO TRENDU"

    t = header_block('📉', 'TREND PANEL — XAUUSD', tf, price)

    t += f"\n🧭 <b>Ocena trendu</b>\n"
    t += f"  {overall}\n"
    t += f"\n"
    t += f"  🟢 Byczo [{bar(bull_pct)}] {bull_pct}%\n"
    t += f"  🔴 Niedź [{bar(bear_pct)}] {bear_pct}%\n"

    t += f"\n✅ <b>Checklist trendu</b>\n"
    for label, cond in checks:
        t += f"  {'✅' if cond else '❌'} {label}\n"
    t += f"  Wynik: <b>{bull_pts}/{len(checks)}</b> byczo\n"

    t += f"\n💹 <b>Siła trendu — ADX</b>\n"
    t += f"  ADX: <code>{adx_v:.2f}</code>  {adx_label(adx_v)}\n"
    t += f"  [{bar(adx_v)}]\n"
    t += f"  +DI: <code>{pdi_v:.2f}</code>   -DI: <code>{mdi_v:.2f}</code>\n"

    t += f"\n📊 <b>Price Action</b>\n"
    for n in [5, 10, 20]:
        if len(c) > n:
            ch = ((price - float(c.iloc[-n - 1])) / float(c.iloc[-n - 1])) * 100
            em = "📈" if ch > 0 else "📉" if ch < 0 else "➡️"
            t += f"  {n} świec: {em} <code>{ch:+.3f}%</code>\n"

    t += f"\n<i>⚠️ Trend może się zmienić — odśwież</i>"
    return t


def fmt_multi_tf(results):
    t = header_block('🔀', 'MULTI-TIMEFRAME — XAUUSD')
    t += "\n"

    for tf_key in ["1m", "5m", "15m", "1h"]:
        sig = results.get(tf_key)
        t += f"<b>{TF[tf_key]}</b>\n"
        if sig:
            t += f"  {dir_icon(sig.direction)}  <b>{sig.direction}</b>  ·  Siła: {sig.strength}%\n"
            t += f"  {strength_label(sig.strength)}\n"
            t += f"  Entry: <code>${sig.entry:.2f}</code>  SL: <code>${sig.stop_loss:.2f}</code>\n"
            t += f"  TP1: <code>${sig.take_profit_1:.2f}</code>  TP2: <code>${sig.take_profit_2:.2f}</code>\n"
            t += f"  RSI: <code>{sig.indicators.get('RSI(14)', '-')}</code>  ADX: <code>{sig.indicators.get('ADX', '-')}</code>\n"
        else:
            t += f"  ❌ Brak danych\n"
        t += "\n"

    directions = [s.direction for s in results.values() if s]
    buy_c = directions.count("BUY")
    sell_c = directions.count("SELL")
    total = len(directions)

    if buy_c > sell_c and buy_c >= 2:
        consensus = f"🟢 DOMINACJA BUY ({buy_c}/{total})"
    elif sell_c > buy_c and sell_c >= 2:
        consensus = f"🔴 DOMINACJA SELL ({sell_c}/{total})"
    else:
        consensus = f"⚪ BRAK KONSENSUSU ({buy_c}B / {sell_c}S)"

    t += f"🏆 <b>Konsensus</b>\n"
    t += f"  {consensus}\n"
    t += f"\n<i>⚠️ Najlepiej gdy wszystkie TF się zgadzają</i>"
    return t


def fmt_risk(sig):
    if not sig:
        return "❌ Brak danych"

    price = sig.entry
    sl = sig.stop_loss
    risk_pips = abs(price - sl)

    t = header_block('🧮', 'RISK CALCULATOR — XAUUSD')

    t += f"\n📌 <b>Parametry pozycji</b>\n"
    t += f"  Entry:   <b>${price:.2f}</b>\n"
    t += f"  SL:      <b>${sl:.2f}</b>\n"
    t += f"  Dystans: <b>${risk_pips:.2f}</b>\n"
    t += f"  TP1: ${sig.take_profit_1:.2f}  ·  TP2: ${sig.take_profit_2:.2f}  ·  TP3: ${sig.take_profit_3:.2f}\n"

    t += f"\n📐 <b>Lot Size (XAUUSD)</b>\n"
    t += f"  <i>Ryzyko $ → Lot</i>\n"
    for usd_risk in [50, 100, 200, 500, 1000]:
        lot = usd_risk / (risk_pips * 100) if risk_pips > 0 else 0
        t += f"  ${usd_risk:>5}  →  <b>{lot:.3f}</b> lot\n"

    t += f"\n💰 <b>Profit przy 0.1 lot</b>\n"
    t += f"  TP1: <b>${abs(sig.take_profit_1 - price) * 10:.2f}</b>\n"
    t += f"  TP2: <b>${abs(sig.take_profit_2 - price) * 10:.2f}</b>\n"
    t += f"  TP3: <b>${abs(sig.take_profit_3 - price) * 10:.2f}</b>\n"
    t += f"  Max Loss: <b>-${risk_pips * 10:.2f}</b>\n"

    t += f"\n📏 <b>Zasady ryzyka</b>\n"
    t += f"  • Max 1-2% konta na trade\n"
    t += f"  • Zawsze ustawiaj SL\n"
    t += f"  • SL → BE po TP1\n"
    t += f"  • Nie powiększaj strat\n"

    return t


def fmt_price(price_data=None):
    if price_data is None:
        price_data = get_live_price()

    price = price_data.get("price", 0)
    if price <= 0:
        return "❌ Nie udało się pobrać ceny.\nRynek może być zamknięty."

    prev = price_data.get("prev_price", price)
    change = price_data.get("change", 0)
    change_pct = price_data.get("change_pct", 0)
    high_24 = price_data.get("high_24h", 0)
    low_24 = price_data.get("low_24h", 0)
    source = price_data.get("source", "?")
    updated = price_data.get("updated", 0)

    # Tick direction
    if price > prev:
        tick = "🟢 ▲"
    elif price < prev:
        tick = "🔴 ▼"
    else:
        tick = "⚪ ▸"

    # Daily change
    ch_icon = "🟢" if change >= 0 else "🔴"
    ch_sign = "+" if change >= 0 else ""

    # Data freshness
    age = int(time.time() - updated) if updated > 0 else 999
    if age < 10:
        fresh = "🟢 LIVE"
    elif age < 60:
        fresh = f"🟡 {age}s temu"
    else:
        fresh = f"🔴 {age // 60}min temu"

    t = f"💰 <b>XAUUSD — REAL-TIME</b>\n\n"
    t += f"     {tick}  <b>${price:.2f}</b>\n\n"
    t += f"  {ch_icon} Zmiana: <b>{ch_sign}{change:.2f}</b> ({ch_sign}{change_pct:.2f}%)\n"
    if high_24 > 0 and low_24 > 0:
        t += f"  📈 High 24h: <code>${high_24:.2f}</code>\n"
        t += f"  📉 Low 24h:  <code>${low_24:.2f}</code>\n"
        spread = high_24 - low_24
        t += f"  📏 Range:    <code>${spread:.2f}</code>\n"
    t += f"\n  📡 {fresh} · {source}"
    t += f"\n  ⏱ {now_str()} · auto-refresh"
    return t


def fmt_fibonacci(df, tf):
    c = df["Close"].astype(float)
    price = float(c.iloc[-1])

    fibs, trend = calculate_fibonacci(df)

    t = header_block('📐', 'FIBONACCI — XAUUSD', tf, price)

    t += f"\n📐 <b>Fibonacci Retracement ({trend})</b>\n"
    for fl in fibs:
        dist = abs(price - fl.price)
        pct = (dist / price) * 100
        if pct < 0.1:
            marker = "  ◀◀ <b>CENA</b>"
        elif pct < 0.3:
            marker = "  ◀ blisko"
        elif pct < 0.5:
            marker = "  ·"
        else:
            marker = ""

        pos = "🔼" if fl.price > price else "🔽"
        t += f"  {pos} {fl.label:<7} <code>${fl.price:.2f}</code>{marker}\n"

    divs = detect_divergences(df)
    if divs:
        t += f"\n📐 <b>Dywergencje</b>\n"
        for d in divs:
            emoji = "🟢" if "BULL" in d.type else "🔴"
            t += f"  {emoji} {d.type} ({d.indicator})\n"
            t += f"     <i>{d.description}</i>\n"

    t += f"\n<i>⚠️ Fibonacci to narzędzie pomocnicze</i>"
    return t


def fmt_structure(df, tf):
    c = df["Close"].astype(float)
    price = float(c.iloc[-1])

    structure = analyze_market_structure(df)
    obs = detect_order_blocks(df)
    fvgs = detect_fvg(df)

    struct_emoji = {
        "UPTREND": "📈", "DOWNTREND": "📉", "RANGING": "➡️", "UNKNOWN": "❓"
    }

    t = header_block('🏗', 'STRUKTURA RYNKU — XAUUSD', tf, price)

    t += f"\n🏗 <b>Market Structure</b>\n"
    t += f"  {struct_emoji.get(structure['structure'], '❓')} <b>{structure['structure']}</b>\n"
    for d in structure["details"]:
        t += f"  {d}\n"
    if structure.get("bos"):
        bos_emoji = "🟢" if "BULLISH" in structure["bos"] else "🔴"
        t += f"  {bos_emoji} <b>{structure['bos']}</b>\n"
    t += f"\n"
    t += f"  HH: {structure.get('hh', 0)}  HL: {structure.get('hl', 0)}\n"
    t += f"  LH: {structure.get('lh', 0)}  LL: {structure.get('ll', 0)}\n"

    if structure.get("swing_highs"):
        t += f"\n🔝 <b>Swing Highs</b>\n"
        for idx, val in structure["swing_highs"][-3:]:
            t += f"  <code>${val:.2f}</code>\n"

    if structure.get("swing_lows"):
        t += f"\n🔻 <b>Swing Lows</b>\n"
        for idx, val in structure["swing_lows"][-3:]:
            t += f"  <code>${val:.2f}</code>\n"

    t += f"\n🏦 <b>Order Blocks (SMC)</b>\n"
    if obs:
        for ob in obs[-4:]:
            emoji = "🟢" if ob.type == "BULLISH_OB" else "🔴"
            t += f"  {emoji} {ob.type}\n"
            t += f"     <code>${ob.low:.2f}</code> — <code>${ob.high:.2f}</code>\n"
    else:
        t += f"  Brak aktywnych OB\n"

    t += f"\n📏 <b>Fair Value Gaps</b>\n"
    if fvgs:
        for gap in fvgs[-4:]:
            emoji = "🟢" if gap.type == "BULLISH_FVG" else "🔴"
            in_gap = gap.low <= price <= gap.high
            active = "  ◀ <b>AKTYWNE</b>" if in_gap else ""
            t += f"  {emoji} {gap.type}\n"
            t += f"     <code>${gap.low:.2f}</code> — <code>${gap.high:.2f}</code> (${gap.size}){active}\n"
    else:
        t += f"  Brak FVG\n"

    t += f"\n<i>⚠️ Smart Money Concepts — zaawansowana analiza</i>"
    return t


def fmt_about():
    ml_info = "✅ Aktywny" if ML_AVAILABLE else "❌ Niedostępny"
    mon_info = "🟢 LIVE" if monitor_running() else "🔴 OFF"
    return (
        "ℹ️ <b>O XAUUSD PRO SIGNAL BOT</b>\n"
        f"  Wersja: 5.0 Live Backend\n"
        f"  ML Engine: {ml_info}\n"
        f"  Monitor: {mon_info}\n"
        "\n"
        "🖥 <b>Backend (automatycznie)</b>\n"
        "  📡 Cena real-time co 2s (4 źródła)\n"
        "  📊 Analiza wszystkich TF co 30s\n"
        "  🔔 Auto-alerty przy zmianach\n"
        "  🧠 ML predykcja w tle\n"
        "\n"
        "📊 <b>Panele</b>\n"
        "  🤖 PRO — ML + SMC + Scoring\n"
        "  📊 Pełna Analiza — Sygnał + SL/TP\n"
        "  ⚡ Szybki Sygnał — Kierunek + Entry\n"
        "  📈 Wskaźniki — RSI, MACD, BB, Stoch +\n"
        "  📉 Trend — 10-pkt checklist + ADX\n"
        "  🎯 S/R + 📐 Fib + 🕯 SMC + 🏗 Strukt\n"
        "  🔀 Multi-TF — konsensus 4 interwałów\n"
        "\n"
        "📡 <b>Źródła danych</b>\n"
        "  1. Yahoo Finance v8 API\n"
        "  2. Investing.com (real-time)\n"
        "  3. Binance PAXG/USDT\n"
        "  4. yfinance fallback\n"
        "\n"
        "<i>⚠️ Bot edukacyjny — nie stanowi\n"
        "porady inwestycyjnej.</i>"
    )


# ════════════════════════════════════════
#  CALLBACK HANDLER
# ════════════════════════════════════════

async def send_or_edit(query, text, keyboard):
    """Edit existing message. Only send new if message was deleted/inaccessible."""
    try:
        msg = await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return msg
    except telegram.error.BadRequest as e:
        err = str(e).lower()
        # "Message is not modified" — content identical, just ignore
        if "not modified" in err:
            return query.message
        # "Message to edit not found" / "Message can't be edited" — send new
        if "not found" in err or "can't be edited" in err or "message is too long" in err:
            try:
                msg = await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
                return msg
            except Exception as e2:
                logger.error(f"send_or_edit reply fallback error: {e2}")
            return None
        # Other BadRequest (e.g. HTML parse error) — try without HTML
        try:
            msg = await query.edit_message_text(text, reply_markup=keyboard)
            return msg
        except Exception:
            pass
        logger.error(f"send_or_edit BadRequest: {e}")
        return query.message
    except Exception as e:
        logger.error(f"send_or_edit error: {e}")
        return query.message


async def safe_edit_message(message, text, reply_markup=None, parse_mode=ParseMode.HTML):
    """Edit message safely and ignore harmless 'not modified' Telegram errors."""
    try:
        return await message.edit_text(text, parse_mode=parse_mode, reply_markup=reply_markup)
    except telegram.error.BadRequest as e:
        err = str(e).lower()
        if "not modified" in err or "exactly the same" in err:
            return message
        logger.warning(f"safe_edit_message BadRequest: {e}")
        return message
    except Exception as e:
        logger.warning(f"safe_edit_message error: {e}")
        return message


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        fmt_home(),
        parse_mode=ParseMode.HTML,
        reply_markup=kb_main(),
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    user_id = query.from_user.id
    
    # Throttling WYŁĄCZONY - użytkownik może klikać bez blokad
    
    try:
        await query.answer()
    except Exception:
        pass  # Ignore answer errors
        
    # ── HOME ──
    if data == "home":
        # Stop any live price jobs for this chat
        if context.job_queue:
            chat_id = query.message.chat_id
            for job in context.job_queue.jobs():
                if job.name and job.name.startswith(f"live_price_{chat_id}_"):
                    job.schedule_removal()
        await send_or_edit(query, fmt_home(), kb_main())
        return

    # ═══════════════════════════════════════════════════════════
    #                    UPROSZCZONE MENU
    # ═══════════════════════════════════════════════════════════

    if data == "p_signal":
        text = (
            "📊 <b>SYGNAŁ XAU/USD</b>\n\n"
            "Wybierz interwał:\n\n"
            "  ⚡ <b>1m</b> — Scalping\n"
            "  🔥 <b>5m</b> — Day trading\n"
            "  📊 <b>15m</b> — Intraday\n"
            "  🕐 <b>1h</b> — Swing"
        )
        await send_or_edit(query, text, kb_signal_tf())
        return

    if data == "p_market":
        price = get_live_price()
        p = price.get("price", 0) if price else 0
        if p > 0:
            df = fetch_xauusd("15m")
            rsi_val = 50
            trend = "⚪ BOCZNY"
            if df is not None and len(df) > 50:
                rsi = compute_rsi(df["Close"])
                rsi_val = rsi.iloc[-1] if not rsi.empty else 50
                ema20 = compute_ema(df["Close"], 20).iloc[-1]
                ema50 = compute_ema(df["Close"], 50).iloc[-1]
                if p > ema20 > ema50:
                    trend = "🟢 UP"
                elif p < ema20 < ema50:
                    trend = "🔴 DOWN"
            text = (
                f"💰 <b>XAU/USD</b>\n\n"
                f"  💵 Cena: <b>${p:.2f}</b>\n"
                f"  📊 RSI(14): <b>{rsi_val:.1f}</b>\n"
                f"  📈 Trend: <b>{trend}</b>\n\n"
                f"  ⏰ {now_str()}"
            )
        else:
            text = "❌ Nie można pobrać ceny"
        await send_or_edit(query, text, kb_market())
        return

    if data == "p_ind_quick":
        df = fetch_xauusd("15m")
        if df is None or df.empty:
            await send_or_edit(query, "❌ Brak danych", kb_market())
            return
        c = df["Close"]
        rsi = compute_rsi(c).iloc[-1]
        macd, signal, hist = compute_macd(c)
        atr = compute_atr(df).iloc[-1]
        adx = compute_adx(df).iloc[-1]
        
        rsi_icon = "🟢" if rsi < 30 else "🔴" if rsi > 70 else "⚪"
        macd_icon = "🟢" if hist.iloc[-1] > 0 else "🔴"
        
        text = (
            f"📊 <b>WSKAŹNIKI 15M</b>\n\n"
            f"  {rsi_icon} RSI: <b>{rsi:.1f}</b>\n"
            f"  {macd_icon} MACD: <b>{hist.iloc[-1]:.2f}</b>\n"
            f"  📏 ATR: <b>{atr:.2f}</b>\n"
            f"  💪 ADX: <b>{adx:.1f}</b>\n\n"
            f"  ⏰ {now_str()}"
        )
        await send_or_edit(query, text, kb_market())
        return

    # ── STARE HANDLERY → MENU ──
    if data in ("cat_analysis", "cat_indicators", "cat_levels", "cat_ml", "cat_tools", "p_about", "p_monitor", "p_price"):
        await send_or_edit(query, fmt_home(), kb_main())
        return

    # ── CATEGORIES ──
    if data == "cat_analysis":
        text = (
            "📊 <b>Analiza & Sygnały</b>\n"
            "\n"
            "  🤖 <b>Analiza PRO</b> — ML + SMC + Scoring\n"
            "  📊 <b>Pełna Analiza</b> — Sygnał + SL/TP\n"
            "  ⚡ <b>Szybki Sygnał</b> — Kierunek + Entry\n"
            "  🔀 <b>Multi-TF</b> — 4 interwały + konsensus\n"
            "\n"
            "Wybierz panel:"
        )
        await send_or_edit(query, text, kb_cat_analysis())
        return

    if data == "cat_indicators":
        text = (
            "📈 <b>Wskaźniki & Trend</b>\n"
            "\n"
            "  📈 <b>Wskaźniki</b> — RSI, MACD, BB, Stoch,\n"
            "     ADX, ATR, Ichimoku, Williams %R, CCI\n"
            "  📉 <b>Trend Panel</b> — 10-pkt checklist + ADX\n"
            "\n"
            "Wybierz panel:"
        )
        await send_or_edit(query, text, kb_cat_indicators())
        return

    if data == "cat_levels":
        text = (
            "🎯 <b>Poziomy & Struktura</b>\n"
            "\n"
            "  🎯 <b>S/R Poziomy</b> — Pivots + EMA + BB\n"
            "  📐 <b>Fibonacci</b> — Retracement + Dywergencje\n"
            "  🕯 <b>Wzorce & SMC</b> — OB, FVG, BOS\n"
            "  🏗 <b>Struktura</b> — HH/HL/LH/LL + SMC\n"
            "\n"
            "Wybierz panel:"
        )
        await send_or_edit(query, text, kb_cat_levels())
        return

    if data == "cat_ml":
        ml_s = "✅ Aktywny" if ML_AVAILABLE else "❌ Niedostępny"
        text = (
            "🧠 <b>Machine Learning</b>\n"
            f"  Status: {ml_s}\n"
            "\n"
            "  🤖 <b>Analiza PRO</b> — 4 modele ensemble\n"
            "  🧠 <b>ML Panel</b> — Predykcja kierunku\n"
            "  🎓 <b>Trenuj Model</b> — Walk-forward training\n"
            "\n"
            "Wybierz panel:"
        )
        await send_or_edit(query, text, kb_cat_ml())
        return

    if data == "cat_tools":
        text = (
            "🛠 <b>Narzędzia</b>\n"
            "\n"
            "  💰 <b>Cena Live</b> — Aktualna cena XAUUSD\n"
            "  🧮 <b>Risk Calculator</b> — Lot size + P/L\n"
            "\n"
            "Wybierz narzędzie:"
        )
        await send_or_edit(query, text, kb_cat_tools())
        return

    # ── ABOUT ──
    if data == "p_about":
        await send_or_edit(query, fmt_about(), kb_back())
        return

    # ── MONITOR STATUS ──
    if data == "p_monitor":
        text = format_monitor_status()
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🔄 Odśwież", callback_data="p_monitor"),
                InlineKeyboardButton("🔔 Subskrybuj", callback_data="alert_sub"),
            ],
            [InlineKeyboardButton("◀️ Menu", callback_data="home")],
        ])
        await send_or_edit(query, text, kb)
        return

    # ── ALERTS PANEL ──
    if data == "p_alerts":
        chat_id = query.message.chat_id
        is_sub = is_subscribed(chat_id)
        status = "🟢 Aktywne" if is_sub else "🔴 Wyłączone"

        text = (
            "🔔 <b>ALERTY AUTOMATYCZNE</b>\n\n"
            f"  Status: {status}\n\n"
            "  Bot automatycznie analizuje rynek\n"
            "  co 30 sekund i wysyła alert gdy:\n\n"
            "  📊 Zmiana sygnału (BUY↔SELL)\n"
            "  ⚡ Silny sygnał (≥60%)\n"
            "  🔀 Konsensus multi-TF\n\n"
            "  Monitorowane interwały:\n"
            "  🔥 5m · 📊 15m · 🕐 1h\n\n"
            f"  👥 Subskrybentów: {get_subscriber_count()}"
        )
        if is_sub:
            btn = InlineKeyboardButton("🔕 Wyłącz alerty", callback_data="alert_unsub")
        else:
            btn = InlineKeyboardButton("🔔 Włącz alerty", callback_data="alert_sub")
        kb = InlineKeyboardMarkup([
            [btn],
            [
                InlineKeyboardButton("🖥 Monitor", callback_data="p_monitor"),
                InlineKeyboardButton("◀️ Menu", callback_data="home"),
            ],
        ])
        await send_or_edit(query, text, kb)
        return

    # ── SUBSCRIBE / UNSUBSCRIBE ──
    if data == "alert_sub":
        chat_id = query.message.chat_id
        is_new = subscribe(chat_id)
        if is_new:
            text = "🔔 <b>Alerty włączone!</b>\n\nOtrzymasz powiadomienia o:\n  📊 Zmianach sygnałów\n  ⚡ Silnych sygnałach\n\n  Auto-analiza co 30s."
        else:
            text = "🔔 Alerty już były włączone."
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔕 Wyłącz", callback_data="alert_unsub")],
            [InlineKeyboardButton("◀️ Menu", callback_data="home")],
        ])
        await send_or_edit(query, text, kb)
        return

    if data == "alert_unsub":
        chat_id = query.message.chat_id
        was_sub = unsubscribe(chat_id)
        text = "🔕 <b>Alerty wyłączone.</b>" if was_sub else "🔕 Alerty już były wyłączone."
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔔 Włącz ponownie", callback_data="alert_sub")],
            [InlineKeyboardButton("◀️ Menu", callback_data="home")],
        ])
        await send_or_edit(query, text, kb)
        return

    # ═══════════════════════════════════
    #  AUTO-TRADING MT4/MT5
    # ═══════════════════════════════════

    if data == "cat_trading":
        conn = get_connector()
        trader = get_trader()
        if conn.is_connected:
            ai = await conn.get_account_info()
            pnl_icon = "🟢" if ai.profit >= 0 else "🔴"
            text = (
                f"🤖 <b>AUTO-TRADING PANEL v5.0</b>\n"
                f"<i>🛡️ Copier Bridge — oficjalne MetaQuotes API</i>\n\n"
                f"  🟢 <b>{ai.name}</b>\n"
                f"  🏦 <code>{ai.server}</code>\n"
                f"  💰 Balans: <b>${ai.balance:,.2f}</b>\n"
                f"  📊 Equity: <b>${ai.equity:,.2f}</b>\n"
                f"  {pnl_icon} P&L: <b>${ai.profit:+.2f}</b>\n"
                f"  ⚙️ Lev: 1:{ai.leverage}\n"
            )
            # Trader status
            if trader.is_running:
                strat_names = {"confluence": "Confluence", "momentum": "Momentum", "scalp_fast": "Ultra-Fast"}
                strat = strat_names.get(trader.config.strategy, trader.config.strategy)
                if trader.is_paused:
                    text += f"\n  ⏸ Trading: <b>WSTRZYMANY</b>"
                else:
                    text += f"\n  🚀 Trading: <b>AKTYWNY</b>"
                text += f"\n  📋 Strategia: <b>{strat}</b>"
                text += f"\n  📊 Trades: {trader.stats.daily_trades}/{trader.config.max_daily_trades}"
                dp = trader.stats.daily_profit
                dp_icon = "🟢" if dp >= 0 else "🔴"
                text += f"\n  {dp_icon} P&L dziś: <b>${dp:+.2f}</b>"
                text += f"\n  📈 Win rate: <b>{trader.stats.daily_win_rate:.0f}%</b>"
                if trader._last_spread > 0:
                    sp_icon = "🟢" if trader._last_spread <= trader.config.max_spread_pips else "🔴"
                    text += f"\n  {sp_icon} Spread: {trader._last_spread:.1f} pips"
            elif trader.is_killed:
                text += f"\n\n  🛑 <b>KILL SWITCH AKTYWNY</b>"
                text += f"\n  <i>Zresetuj aby kontynuować</i>"
            else:
                text += f"\n  ⏹ Trading: <b>WYŁĄCZONY</b>"
        else:
            text = (
                "🤖 <b>TRADING</b>\n\n"
                "⚪ Nie połączono z MT5\n\n"
                "Wpisz URL bridge'a lub kliknij Połącz:"
            )
        await send_or_edit(query, text, kb_trading_main())
        return

    if data == "mt_setup":
        conn = get_connector()
        result = await conn.connect()
        bridge_url = conn.bridge_url or "brak"

        text = (
            f"🔗 <b>BRIDGE URL</b>\n\n"
            f"<code>{bridge_url}</code>\n\n"
            "📥 Kliknij <b>Pobierz Copier</b> aby dostać plik do uruchomienia na PC z MT5."
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📥 Pobierz Copier", callback_data="download_copier")],
            [InlineKeyboardButton("🔄 Odśwież", callback_data="mt_check_conn")],
            [InlineKeyboardButton("◀️ Wstecz", callback_data="cat_trading")],
        ])
        await send_or_edit(query, text, kb)
        return

    if data == "download_copier":
        # Wyślij plik copiera przez Telegram
        import os
        copier_path = os.path.join(os.path.dirname(__file__), "xauusd_copier.py")
        conn = get_connector()
        bridge_url = conn.bridge_url or "WPISZ_URL_TUTAJ"
        
        # Wyślij plik
        try:
            with open(copier_path, 'rb') as f:
                await query.message.reply_document(
                    document=f,
                    filename="xauusd_copier.py",
                    caption=(
                        f"📥 <b>XAUUSD Copier</b>\n\n"
                        f"🌐 Aktualny URL: <code>{bridge_url}</code>\n\n"
                        f"<b>Instrukcja:</b>\n"
                        f"1\ufe0f\u20e3 Zainstaluj Python: <code>winget install Python.Python.3.12</code>\n"
                        f"2\ufe0f\u20e3 Zainstaluj biblioteki: <code>pip install MetaTrader5 requests</code>\n"
                        f"3\ufe0f\u20e3 Otwórz plik i wpisz swój login/hasło MT5\n"
                        f"4\ufe0f\u20e3 Uruchom MT5 i zaloguj się\n"
                        f"5\ufe0f\u20e3 Uruchom: <code>python xauusd_copier.py</code>\n\n"
                        f"💡 URL bridge'a zmienia się po restarcie serwera - zawsze sprawdź aktualny w bocie!"
                    ),
                    parse_mode="HTML"
                )
            await query.answer("✅ Plik wysłany!")
        except Exception as e:
            await query.answer(f"❌ Błąd: {str(e)[:50]}", show_alert=True)
        return

    # Removed MetaApi platform selection — not needed for copier
    if data in ("mt_platform_mt5", "mt_platform_mt4"):
        # Redirect to copier setup
        conn = get_connector()
        if not conn.bridge_url:
            await conn.connect()
        text = conn.get_connection_info()
        await send_or_edit(query, text, kb_trading_main())
        return

    if data == "mt_check_conn":
        conn = get_connector()
        if conn.is_connected:
            ai = await conn.get_account_info()
            text = (
                "✅ <b>COPIER POŁĄCZONY!</b>\n\n"
                f"  👤 {ai.name}\n"
                f"  🏦 {ai.server}\n"
                f"  💰 Balans: <b>${ai.balance:,.2f}</b>\n"
                f"  📊 Equity: <b>${ai.equity:,.2f}</b>\n"
                f"  ⚙️ Leverage: 1:{ai.leverage}\n\n"
                "  Możesz uruchomić auto-trading!"
            )
            kb = kb_trading_main()
        elif conn.bridge_url:
            text = (
                "🟡 <b>Bridge aktywny — czekam na Copier</b>\n\n"
                f"  📡 URL: <code>{conn.bridge_url}</code>\n\n"
                "  📥 Pobierz copier poniżej i uruchom na PC z MT5!\n\n"
                "  Copier automatycznie się połączy!"
            )
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("📥 Pobierz Copier", callback_data="download_copier")],
                [InlineKeyboardButton("🔄 Sprawdź ponownie", callback_data="mt_check_conn")],
                [InlineKeyboardButton("🔗 Połącz", callback_data="mt_setup")],
                [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
            ])
        else:
            text = "❌ Kliknij <b>🔗 Połącz</b> aby zacząć"
            kb = kb_trading_main()
        await send_or_edit(query, text, kb)
        return

    if data == "mt_disconnect":
        conn = get_connector()
        await conn.disconnect()
        text = "🔌 <b>Rozłączono</b>\n\nCopier na PC nadal działa — zamknij go tam."
        await send_or_edit(query, text, kb_trading_main())
        return

    if data == "mt_conn_info":
        conn = get_connector()
        text = conn.get_connection_info()
        await send_or_edit(query, text, kb_trading_main())
        return

    # ═══════════════════════════════════
    #              BACKTEST
    # ═══════════════════════════════════

    if data == "p_backtest":
        text = (
            "🔬 <b>BACKTEST STRATEGII</b>\n\n"
            "Symulacja analyze() na danych historycznych.\n\n"
            "📊 <b>Wybierz timeframe:</b>"
        )
        await send_or_edit(query, text, kb_backtest_tf())
        return

    if data.startswith("bt_run_"):
        tf = data.replace("bt_run_", "")
        tf_label = {"5m": "5 MIN", "15m": "15 MIN", "1h": "1 HOUR"}.get(tf, tf)
        await send_or_edit(query, f"⏳ <b>Backtest {tf_label}...</b>\n\nPobieram dane i uruchamiam symulację...", None)
        try:
            df = fetch_xauusd(tf)
            if df is None or len(df) < 80:
                text = f"❌ <b>Brak danych dla {tf_label}</b>\n\nSpróbuj później."
                await send_or_edit(query, text, kb_backtest_tf())
                return
            result = run_backtest(df, timeframe=tf, min_strength=35, max_hold_bars=50)
            if result is None:
                text = f"❌ <b>Backtest {tf_label} nie zwrócił wyników</b>"
            else:
                text = format_backtest(result)
            await send_or_edit(query, text, kb_backtest_tf())
        except Exception as e:
            logger.error(f"Backtest error: {e}", exc_info=True)
            text = f"❌ <b>Błąd backtestu:</b>\n<code>{e}</code>"
            await send_or_edit(query, text, kb_backtest_tf())
        return

    if data == "mt_start":
        trader = get_trader()
        # Set alert callback
        chat_id = query.message.chat_id
        async def _trade_alert(msg):
            try:
                await context.bot.send_message(chat_id, msg, parse_mode=ParseMode.HTML)
            except Exception as e:
                logger.error(f"Trade alert error: {e}")
        trader.set_alert_callback(_trade_alert)
        result = await trader.start()
        await send_or_edit(query, result, kb_trading_main())
        return

    if data == "mt_pause":
        result = await get_trader().pause()
        await send_or_edit(query, result, kb_trading_main())
        return

    if data == "mt_resume":
        result = await get_trader().resume()
        await send_or_edit(query, result, kb_trading_main())
        return

    if data == "mt_stop":
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("⏹ Stop (zostaw)", callback_data="mt_stop_keep"),
                InlineKeyboardButton("🔒 Stop + zamknij", callback_data="mt_stop_close"),
            ],
            [InlineKeyboardButton("◀️ Anuluj", callback_data="cat_trading")],
        ])
        await send_or_edit(query, "⏹ <b>Jak zatrzymać trading?</b>", kb)
        return

    if data == "mt_stop_keep":
        result = await get_trader().stop(close_positions=False)
        await send_or_edit(query, result, kb_trading_main())
        return

    if data == "mt_stop_close":
        result = await get_trader().stop(close_positions=True)
        await send_or_edit(query, result, kb_trading_main())
        return

    # ── Manual BUY / SELL ──
    if data in ("mt_manual_buy", "mt_manual_sell"):
        conn = get_connector()
        if not conn.is_connected:
            await send_or_edit(query, "❌ Nie połączono z MT.", kb_trading_main())
            return
        trader = get_trader()
        direction = "buy" if data == "mt_manual_buy" else "sell"
        lot = trader.config.lot_size
        try:
            result = await conn.open_trade(
                direction=direction,
                volume=lot,
                sl_pips=trader.config.sl_pips,
                tp_pips=trader.config.tp_pips,
                comment=f"Manual {direction.upper()} via TG",
            )
            if result.success:
                icon = "🟢" if direction == "buy" else "🔴"
                text = (
                    f"{icon} <b>Manual {direction.upper()} otworzony!</b>\n\n"
                    f"  📦 Lot: {lot}\n"
                    f"  💰 Cena: ${result.price:.2f}\n"
                    f"  🛡 SL: {trader.config.sl_pips} pips\n"
                    f"  🎯 TP: {trader.config.tp_pips} pips\n"
                    f"  🆔 #{result.order_id}"
                )
            else:
                text = f"❌ <b>Błąd:</b> {result.error[:200]}"
        except Exception as e:
            text = f"❌ <b>Błąd:</b> <code>{str(e)[:200]}</code>"
        await send_or_edit(query, text, kb_trading_main())
        return

    # ── Positions with per-position close ──
    if data == "mt_positions":
        conn = get_connector()
        if not conn.is_connected:
            await send_or_edit(query, "❌ Nie połączono z MT.", kb_trading_main())
            return
        positions = await conn.get_positions()
        text = get_trader().get_positions_text(positions)
        xau = [p for p in positions if p.symbol == 'XAUUSD']
        if xau:
            kb = kb_positions_with_close(positions)
        else:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Odśwież", callback_data="mt_positions")],
                [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
            ])
        await send_or_edit(query, text, kb)
        return

    # ── Close specific position by index ──
    if data.startswith("mt_close_") and data[9:].isdigit():
        idx = int(data[9:])
        trader = get_trader()
        result = await trader.close_position_by_index(idx)
        # Refresh positions after close
        positions = await get_connector().get_positions()
        text = result + "\n\n" + trader.get_positions_text(positions)
        xau = [p for p in positions if p.symbol == 'XAUUSD']
        if xau:
            kb = kb_positions_with_close(positions)
        else:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Odśwież", callback_data="mt_positions")],
                [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
            ])
        await send_or_edit(query, text, kb)
        return

    if data == "mt_stats":
        trader = get_trader()
        if get_connector().is_connected:
            await trader.update_closed_stats()
        text = trader.get_status_text()
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🔄 Odśwież", callback_data="mt_stats"),
                InlineKeyboardButton("📉 Equity", callback_data="mt_equity"),
            ],
            [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
        ])
        await send_or_edit(query, text, kb)
        return

    if data == "mt_log":
        text = get_trader().get_trade_log_text()
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Odśwież", callback_data="mt_log")],
            [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
        ])
        await send_or_edit(query, text, kb)
        return

    # ── Equity curve ──
    if data == "mt_equity":
        trader = get_trader()
        text = trader.get_equity_text()
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🔄 Odśwież", callback_data="mt_equity"),
                InlineKeyboardButton("📈 Status", callback_data="mt_stats"),
            ],
            [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
        ])
        await send_or_edit(query, text, kb)
        return

    # ── Strategy selection ──
    if data == "mt_strategy":
        trader = get_trader()
        cfg = trader.config
        strat_desc = {
            "pro": "🧠 PRO — analyze_pro() z ML + SMC + Multi-TF. Najlepsza jakość sygnałów.",
            "confluence": "📊 Multi-TF Confluence — analiza 3 interwałów, wymaga zgody 2/3. Bezpieczna.",
            "momentum": "📈 Momentum Scalp — RSI + MACD + EMA cross. Szybkie wejścia.",
            "scalp_fast": "⚡ Ultra-Fast — ekstrema RSI 1m + formacje świecowe. Agresywna.",
            "ict": "🎯 ICT Concepts — Order Blocks, Fair Value Gaps, liquidity sweeps.",
            "smc": "💰 Smart Money — BOS, CHoCH, struktura rynku. Institutional trading.",
            "grid": "📐 Grid Trading — siatka zleceń z dynamicznym spacing. Ranging markets.",
        }
        text = (
            "📋 <b>WYBÓR STRATEGII v3.0</b>\n\n"
            f"  Aktywna: <b>{cfg.strategy.upper()}</b>\n\n"
        )
        for k, desc in strat_desc.items():
            mark = "✅" if k == cfg.strategy else "◻️"
            text += f"  {mark} <b>{k}</b>\n    <i>{desc}</i>\n\n"
        await send_or_edit(query, text, kb_strategy())
        return

    if data.startswith("strat_"):
        strat_name = data[6:]
        valid_strategies = ("pro", "confluence", "momentum", "scalp_fast", "ict", "smc", "grid")
        if strat_name in valid_strategies:
            trader = get_trader()
            trader.update_config(strategy=strat_name)
            strat_labels = {
                "pro": "🧠 PRO (ML+SMC+Multi-TF)",
                "confluence": "📊 Multi-TF Confluence",
                "momentum": "📈 Momentum Scalp",
                "scalp_fast": "⚡ Ultra-Fast Scalp",
                "ict": "🎯 ICT Concepts",
                "smc": "💰 Smart Money",
                "grid": "📐 Grid Trading",
            }
            text = f"✅ Strategia zmieniona na: <b>{strat_labels.get(strat_name, strat_name)}</b>"
            await send_or_edit(query, text, kb_strategy())
        else:
            await send_or_edit(query, "❓ Nieznana strategia.", kb_strategy())
        return

    # ── Connection info ──
    if data == "mt_conn_info":
        conn = get_connector()
        if not conn.is_connected:
            await send_or_edit(query, "❌ Nie połączono z MT.", kb_trading_main())
            return
        text = conn.get_connection_info()
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Odśwież", callback_data="mt_conn_info")],
            [InlineKeyboardButton("◀️ Trading", callback_data="cat_trading")],
        ])
        await send_or_edit(query, text, kb)
        return

    if data == "mt_close_all":
        conn = get_connector()
        if not conn.is_connected:
            await send_or_edit(query, "❌ Nie połączono.", kb_trading_main())
            return
        closed = await conn.close_all_positions()
        text = f"🔒 <b>Zamknięto {closed} pozycji.</b>"
        await send_or_edit(query, text, kb_trading_main())
        return

    if data == "mt_disconnect":
        trader = get_trader()
        if trader.is_running:
            await trader.stop(close_positions=False)
        await get_connector().disconnect()
        await send_or_edit(query, "🚪 <b>Rozłączono — klucz EA unieważniony.</b>", kb_trading_main())
        return

    if data == "mt_config":
        trader = get_trader()
        cfg = trader.config
        strat_names = {
            "pro": "🧠 PRO",
            "confluence": "📊 Confluence",
            "momentum": "📈 Momentum",
            "scalp_fast": "⚡ Fast Scalp",
            "ict": "🎯 ICT",
            "smc": "💰 SMC",
            "grid": "📐 Grid"
        }
        text = (
            "⚙️ <b>USTAWIENIA TRADINGU v3.0</b>\n\n"
            f"<b>📦 Position Sizing</b>\n"
            f"  • Lot: <b>{cfg.lot_size}</b> ({cfg.lot_mode})\n"
            f"  • Risk/trade: <b>{cfg.risk_per_trade}%</b>\n\n"
            f"<b>🎯 Take Profit</b>\n"
            f"  • TP1: <b>{cfg.tp_pips}p</b> ({cfg.partial_tp1_percent}%)\n"
            f"  • TP2: <b>{cfg.tp_pips * cfg.tp2_multiplier:.0f}p</b> ({cfg.partial_tp2_percent}%)\n"
            f"  • TP3: <b>{cfg.tp_pips * cfg.tp3_multiplier:.0f}p</b> ({cfg.partial_tp3_percent}%)\n"
            f"  • Partial: {'✅' if cfg.partial_close_enabled else '❌'}\n\n"
            f"<b>🛡 Stop Loss</b>\n"
            f"  • SL: <b>{cfg.sl_pips}p</b> (ATR: {'✅' if cfg.use_atr_sl else '❌'})\n\n"
            f"<b>🔒 Break-Even</b>\n"
            f"  • {'✅ ON' if cfg.breakeven_enabled else '❌ OFF'}"
            f" @ {cfg.breakeven_trigger_pips}p (+{cfg.breakeven_offset_pips}p)\n\n"
            f"<b>🔄 Trailing Stop</b>\n"
            f"  • Mode: <b>{cfg.trailing_mode}</b>\n"
            f"  • Start: {cfg.trailing_start_pips}p | Step: {cfg.trailing_step_pips}p\n\n"
            f"<b>⚠️ Risk Management</b>\n"
            f"  • Max loss/d: <b>${cfg.max_daily_loss}</b>\n"
            f"  • Kill switch: <b>${cfg.max_total_loss}</b>\n"
            f"  • Max DD: <b>{cfg.max_drawdown_percent}%</b>\n"
            f"  • Max trades: <b>{cfg.max_concurrent_trades}</b> / <b>{cfg.max_daily_trades}/d</b>\n\n"
            f"<b>📊 Filters</b>\n"
            f"  • Spread: <b>{cfg.max_spread_pips}p</b>\n"
            f"  • Min strength: <b>{cfg.min_signal_strength}%</b>\n\n"
            f"<b>📋 Strategy</b>: {strat_names.get(cfg.strategy, cfg.strategy)}\n"
            "\n<i>Kliknij aby zmienić:</i>"
        )
        await send_or_edit(query, text, kb_trading_config())
        return

    # ── Config adjustments ──
    if data.startswith("cfg_"):
        cfg_key = data[4:]
        trader = get_trader()
        cfg = trader.config

        if cfg_key == "lot":
            context.user_data['cfg_param'] = 'lot_size'
            text = f"📦 <b>Lot Size</b>\nObecnie: <b>{cfg.lot_size}</b>\n\nWyślij nową wartość (np. 0.01, 0.05, 0.1):"
        elif cfg_key == "tp":
            context.user_data['cfg_param'] = 'tp_pips'
            text = f"🎯 <b>Take Profit TP1</b>\nObecnie: <b>{cfg.tp_pips} pips</b>\n\nWyślij nową wartość (np. 30, 50, 100):"
        elif cfg_key == "sl":
            context.user_data['cfg_param'] = 'sl_pips'
            text = f"🛡 <b>Stop Loss</b>\nObecnie: <b>{cfg.sl_pips} pips</b>\n\nWyślij nową wartość (np. 20, 30, 50):"
        elif cfg_key == "maxloss":
            context.user_data['cfg_param'] = 'max_daily_loss'
            text = f"💸 <b>Max Daily Loss</b>\nObecnie: <b>${cfg.max_daily_loss}</b>\n\nWyślij nową wartość w USD (np. 50, 100):"
        elif cfg_key == "maxloss_total":
            context.user_data['cfg_param'] = 'max_total_loss'
            text = f"🛑 <b>Max Total Loss (Kill Switch)</b>\nObecnie: <b>${cfg.max_total_loss}</b>\n\nWyślij nową wartość w USD (np. 200, 500):"
        elif cfg_key == "maxpos":
            context.user_data['cfg_param'] = 'max_concurrent_trades'
            text = f"📊 <b>Max Pozycji</b>\nObecnie: <b>{cfg.max_concurrent_trades}</b>\n\nWyślij nową wartość (np. 1, 3, 5):"
        elif cfg_key == "maxtrades":
            context.user_data['cfg_param'] = 'max_daily_trades'
            text = f"📊 <b>Max Trades/Dzień</b>\nObecnie: <b>{cfg.max_daily_trades}</b>\n\nWyślij nową wartość (np. 10, 30, 50):"
        elif cfg_key == "trailing":
            modes = ["none", "fixed", "atr", "psar", "chandelier"]
            current_idx = modes.index(cfg.trailing_mode) if cfg.trailing_mode in modes else 0
            new_mode = modes[(current_idx + 1) % len(modes)]
            trader.update_config(trailing_mode=new_mode)
            text = f"🔄 Trailing Mode: <b>{new_mode.upper()}</b>"
            await send_or_edit(query, text, kb_trading_config())
            return
        elif cfg_key == "breakeven":
            new_val = not cfg.breakeven_enabled
            trader.update_config(breakeven_enabled=new_val)
            text = f"🔒 Break-Even: <b>{'✅ Włączony' if new_val else '❌ Wyłączony'}</b>"
            await send_or_edit(query, text, kb_trading_config())
            return
        elif cfg_key == "spread":
            context.user_data['cfg_param'] = 'max_spread_pips'
            text = f"📐 <b>Max Spread</b>\nObecnie: <b>{cfg.max_spread_pips} pips</b>\n\nWyślij nową wartość (np. 20, 30, 50):"
        elif cfg_key == "min_str":
            context.user_data['cfg_param'] = 'min_signal_strength'
            text = f"💪 <b>Min Siła Sygnału</b>\nObecnie: <b>{cfg.min_signal_strength}%</b>\n\nWyślij nową wartość (np. 40, 50, 60):"
        elif cfg_key == "interval":
            context.user_data['cfg_param'] = 'scalp_interval'
            text = f"⏱ <b>Interwał Analizy</b>\nObecnie: <b>{cfg.scalp_interval}s</b>\n\nWyślij nową wartość w sekundach (np. 5, 8, 15):"
        elif cfg_key == "autolot":
            new_val = not cfg.auto_lot
            trader.update_config(auto_lot=new_val)
            text = f"📊 Auto-Lot: <b>{'✅ Włączony' if new_val else '❌ Wyłączony'}</b>\n<i>(Ryzyko: {cfg.risk_per_trade}% equity na trade)</i>"
            await send_or_edit(query, text, kb_trading_config())
            return
        else:
            await send_or_edit(query, "❓ Nieznany parametr.", kb_trading_config())
            return

        context.user_data['awaiting_cfg_input'] = True
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Anuluj", callback_data="mt_config")],
        ])
        await send_or_edit(query, text, kb)
        return

    # ── TEST MODE (weekend + 24h sessions) ──
    if data == "cfg_testmode":
        trader = get_trader()
        cfg = trader.config
        # Toggle test mode
        test_mode_on = cfg.allow_weekend_trading and 'all' in cfg.allowed_sessions
        if test_mode_on:
            # Turn OFF test mode
            trader.update_config(allow_weekend_trading=False)
            trader.config.allowed_sessions = ['london', 'new_york', 'overlap']
            text = (
                "🧪 <b>Test Mode: WYŁĄCZONY</b>\n\n"
                "  ⏰ Sesje: London, NY, Overlap\n"
                "  📅 Weekend: Blokowany\n\n"
                "<i>Normalny tryb tradingowy.</i>"
            )
        else:
            # Turn ON test mode
            trader.update_config(allow_weekend_trading=True)
            trader.config.allowed_sessions = ['all']
            text = (
                "🧪 <b>Test Mode: WŁĄCZONY</b>\n\n"
                "  ⏰ Sesje: <b>24/7</b>\n"
                "  📅 Weekend: <b>Dozwolony</b>\n\n"
                "⚠️ <i>Tylko do testów! Rynek FOREX jest zamknięty w weekendy.</i>"
            )
        await send_or_edit(query, text, kb_trading_config())
        return

    if data == "mt_kill_reset":
        get_trader().reset_kill_switch()
        await send_or_edit(query, "🔄 <b>Kill switch zresetowany.</b>\nMożesz wznowić trading.", kb_trading_main())
        return

    # ── PRICE (Live Auto-Refresh) ──
    if data == "p_price":
        pd_ = get_live_price()
        text = fmt_price(pd_)
        if context.job_queue:
            kb = kb_back([[InlineKeyboardButton("⏹ Zatrzymaj", callback_data="price_stop")]])
            msg = await send_or_edit(query, text, kb)
            # Start auto-refresh job
            chat_id = query.message.chat_id
            msg_id = msg.message_id if msg else query.message.message_id
            job_name = f"live_price_{chat_id}_{msg_id}"
            # Remove old price jobs for this chat
            for job in context.job_queue.jobs():
                if job.name and job.name.startswith(f"live_price_{chat_id}_"):
                    job.schedule_removal()
            context.job_queue.run_repeating(
                _live_price_updater,
                interval=3,
                first=3,
                name=job_name,
                data={"chat_id": chat_id, "message_id": msg_id},
            )
            logger.info(f"LIVE price job started: {job_name}")
        else:
            kb = kb_back([[InlineKeyboardButton("🔄 Odśwież", callback_data="p_price")]])
            await send_or_edit(query, text, kb)
        return

    if data == "price_stop":
        if context.job_queue:
            chat_id = query.message.chat_id
            msg_id = query.message.message_id
            job_name = f"live_price_{chat_id}_{msg_id}"
            for job in context.job_queue.get_jobs_by_name(job_name):
                job.schedule_removal()
        pd_ = get_live_price()
        text = fmt_price(pd_)
        text += "\n\n⏹ <i>Zatrzymano auto-refresh</i>"
        kb = kb_back([[InlineKeyboardButton("🔄 Włącz Live", callback_data="p_price")]])
        await send_or_edit(query, text, kb)
        return

    # ── ML TRAIN ──
    if data == "p_train":
        await send_or_edit(
            query,
            "⏳ <b>Trenuję model ML...</b>\n"
            "To może potrwać 15-30 sekund...",
            None,
        )

        results = {}
        for tf in ["15m", "1h"]:
            df = fetch_xauusd(tf)
            if df is not None and len(df) > 60:
                res = train_ml_for_timeframe(df)
                results[tf] = res

        t = "🎓 <b>TRENING ML ZAKOŃCZONY</b>\n\n"

        for tf, res in results.items():
            emoji = "✅" if res.get("success") else "❌"
            t += f"<b>{TF.get(tf, tf)}</b>\n"
            if res.get("success"):
                t += f"  {emoji} Sukces!\n"
                if res.get("accuracy"):
                    t += f"  🎯 Accuracy: <code>{res['accuracy']:.1%}</code>\n"
                if res.get("samples"):
                    t += f"  📊 Samples: <code>{res['samples']}</code>\n"
            else:
                t += f"  {emoji} Błąd: {res.get('error', 'unknown')[:60]}\n"
            t += "\n"

        if not results:
            t += "❌ Nie udało się pobrać danych do treningu\n"

        kb = kb_back([[InlineKeyboardButton("🔄 Trenuj ponownie", callback_data="p_train")]])
        await safe_edit_message(query.message, t, reply_markup=kb)
        return

    # ── TF SELECTORS ──
    tf_panels = {
        "p_full": ("sig", "📊 Pełna Analiza"),
        "p_quick": ("qck", "⚡ Szybki Sygnał"),
        "p_indicators": ("ind", "📈 Panel Wskaźników"),
        "p_levels": ("lvl", "🎯 Wsparcia / Opory"),
        "p_trend": ("trnd", "📉 Trend Panel"),
        "p_risk": ("rsk", "🧮 Risk Calculator"),
        "p_pro": ("pro", "🤖 Analiza PRO (ML)"),
        "p_patterns": ("pat", "🕯 Wzorce &amp; SMC"),
        "p_ml": ("mlp", "🧠 Panel ML"),
        "p_fib": ("fib", "📐 Fibonacci"),
        "p_structure": ("str", "🏗 Struktura Rynku"),
    }

    if data in tf_panels:
        pfx, label = tf_panels[data]
        text = (
            f"{label}\n"
            f"\n"
            f"Wybierz interwał:\n"
            f"\n"
            f"  ⚡ <b>1m</b> — Scalping\n"
            f"  🔥 <b>5m</b> — Short-term\n"
            f"  📊 <b>15m</b> — Intraday\n"
            f"  🕐 <b>1h</b> — Swing"
        )
        await send_or_edit(query, text, kb_tf(pfx))
        return

    # ── MULTI-TF ──
    if data == "p_multi":
        await send_or_edit(
            query,
            "⏳ Analizuję <b>4 interwały</b>...",
            None,
        )
        results = {}
        # Use cached signals from monitor first
        cached = get_all_cached_signals()
        for tf in ["1m", "5m", "15m", "1h"]:
            c = cached.get(tf)
            if c and c["age"] < 90:
                results[tf] = c["signal"]
            else:
                _, sig, _ = fetch_and_analyze(tf)
                if sig:
                    results[tf] = sig

        text = fmt_multi_tf(results)
        kb = kb_back([
            [InlineKeyboardButton("🔄 Odśwież", callback_data="p_multi")],
        ])
        await safe_edit_message(query.message, text, reply_markup=kb)
        return

    # ── ACTIONS WITH TIMEFRAME (prefix:tf) ──
    if ":" in data:
        prefix, tf = data.split(":", 1)

        if tf not in TF:
            await send_or_edit(query, "❌ Nieznany interwał", kb_back())
            return

        await send_or_edit(query, f"⏳ <b>{TF[tf]}</b> — analizuję...", None)
        msg = query.message

        try:
            # ── PRO ANALYSIS (ML) ──
            if prefix == "pro":
                df, sig, err = fetch_and_analyze_pro(tf)
                if err:
                    await safe_edit_message(msg, err, reply_markup=kb_back())
                    return
                text = format_pro_signal(sig, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_pro(tf))
                return

            # ── ML PANEL ──
            if prefix == "mlp":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = format_ml_panel(df, tf)
                kb = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🔄 Odśwież", callback_data=f"mlp:{tf}"),
                        InlineKeyboardButton("🎓 Trenuj ML", callback_data="p_train"),
                    ],
                    [
                        InlineKeyboardButton("🤖 PRO", callback_data=f"pro:{tf}"),
                        InlineKeyboardButton("📊 Klasyczna", callback_data=f"sig:{tf}"),
                    ],
                    [InlineKeyboardButton("◀️ Menu", callback_data="home")],
                ])
                await safe_edit_message(msg, text, reply_markup=kb)
                return

            # ── PATTERNS & SMC ──
            if prefix == "pat":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = format_patterns_panel(df)
                await safe_edit_message(msg, text, reply_markup=kb_after_patterns(tf))
                return

            # ── FIBONACCI ──
            if prefix == "fib":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = fmt_fibonacci(df, tf)
                kb = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🔄 Odśwież", callback_data=f"fib:{tf}"),
                        InlineKeyboardButton("🏗 Struktura", callback_data=f"str:{tf}"),
                    ],
                    [
                        InlineKeyboardButton("🕯 Wzorce", callback_data=f"pat:{tf}"),
                        InlineKeyboardButton("🎯 S/R", callback_data=f"lvl:{tf}"),
                    ],
                    [InlineKeyboardButton("◀️ Menu", callback_data="home")],
                ])
                await safe_edit_message(msg, text, reply_markup=kb)
                return

            # ── MARKET STRUCTURE ──
            if prefix == "str":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = fmt_structure(df, tf)
                kb = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🔄 Odśwież", callback_data=f"str:{tf}"),
                        InlineKeyboardButton("📐 Fibonacci", callback_data=f"fib:{tf}"),
                    ],
                    [
                        InlineKeyboardButton("🕯 Wzorce", callback_data=f"pat:{tf}"),
                        InlineKeyboardButton("🤖 PRO", callback_data=f"pro:{tf}"),
                    ],
                    [InlineKeyboardButton("◀️ Menu", callback_data="home")],
                ])
                await safe_edit_message(msg, text, reply_markup=kb)
                return

            # ── INDICATOR SUB-PANELS ──
            if prefix == "ind_o":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = fmt_indicators_osc(df, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_ind_sub(tf, "osc"))
                return

            if prefix == "ind_t":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = fmt_indicators_trend(df, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_ind_sub(tf, "trend"))
                return

            if prefix == "ind_v":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await safe_edit_message(msg, "❌ Brak danych", reply_markup=kb_back())
                    return
                text = fmt_indicators_vol(df, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_ind_sub(tf, "vol"))
                return

            # ── CLASSIC PANELS ──
            df, sig, err = fetch_and_analyze(tf)

            if err:
                await safe_edit_message(
                    msg,
                    f"{err}\n\nSpróbuj ponownie lub wybierz inny interwał.",
                    reply_markup=kb_back(),
                )
                return

            if prefix == "sig":
                text = fmt_full_signal(sig, tf, df)
                await safe_edit_message(msg, text, reply_markup=kb_after_signal("sig", tf))

            elif prefix == "qck":
                text = fmt_quick_signal(sig, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_signal("qck", tf))

            elif prefix == "ind":
                text = fmt_indicators(df, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_ind(tf))

            elif prefix == "lvl":
                text = fmt_levels(df, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_levels(tf))

            elif prefix == "trnd":
                text = fmt_trend(df, sig, tf)
                await safe_edit_message(msg, text, reply_markup=kb_after_trend(tf))

            elif prefix == "rsk":
                text = fmt_risk(sig)
                kb = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("🔄 Odśwież", callback_data=f"rsk:{tf}"),
                        InlineKeyboardButton("📊 Analiza", callback_data=f"sig:{tf}"),
                    ],
                    [
                        InlineKeyboardButton("📈 Wskaźniki", callback_data=f"ind:{tf}"),
                        InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
                    ],
                    [InlineKeyboardButton("◀️ Menu", callback_data="home")],
                ])
                await safe_edit_message(msg, text, reply_markup=kb)

            else:
                await safe_edit_message(msg, "❓ Nieznana akcja", reply_markup=kb_back(), parse_mode=None)

        except Exception as e:
            logger.error(f"Error {prefix}:{tf} — {e}", exc_info=True)
            await safe_edit_message(
                msg,
                f"❌ <b>Błąd:</b> <code>{str(e)[:300]}</code>\nSpróbuj ponownie.",
                reply_markup=kb_back(),
            )
        return

    # Fallback
    await send_or_edit(query, "❓ Nieznana akcja.", kb_back())


async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"Update {update} caused error: {context.error}")


async def _live_price_updater(context: ContextTypes.DEFAULT_TYPE):
    """Job callback — updates live price message every 2 seconds"""
    job_data = context.job.data
    chat_id = job_data["chat_id"]
    message_id = job_data["message_id"]

    try:
        pd_ = get_live_price()
        text = fmt_price(pd_)
        kb = kb_back([[InlineKeyboardButton("⏹ Zatrzymaj", callback_data="price_stop")]])
        await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
        )
        logger.debug(f"LIVE price updated OK for chat={chat_id} msg={message_id}")
    except telegram.error.BadRequest as e:
        err_msg = str(e).lower()
        if "not modified" in err_msg or "exactly the same" in err_msg:
            return  # Same content — skip, will update next cycle
        logger.warning(f"LIVE price BadRequest (removing job): {e}")
        context.job.schedule_removal()
    except telegram.error.Forbidden as e:
        logger.warning(f"LIVE price Forbidden (removing job): {e}")
        context.job.schedule_removal()
    except telegram.error.RetryAfter as e:
        logger.info(f"LIVE price rate limited, retry after {e.retry_after}s")
    except Exception as e:
        logger.warning(f"LIVE price update error (keeping job): {e}")


async def _alert_dispatcher(context: ContextTypes.DEFAULT_TYPE):
    """Job callback — sends queued alerts to all subscribers every 5 seconds."""
    alerts = pop_alerts()
    if not alerts:
        return

    from market_monitor import _subscribers, _subs_lock
    with _subs_lock:
        chat_ids = list(_subscribers)

    for alert_text in alerts:
        for chat_id in chat_ids:
            try:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=alert_text,
                    parse_mode=ParseMode.HTML,
                )
            except Exception as e:
                logger.warning(f"Alert send failed to {chat_id}: {e}")


async def _home_auto_refresh(context: ContextTypes.DEFAULT_TYPE):
    """Job callback — refreshes home screen every 30s if open."""
    # This is optional — only active home screens get refreshed
    pass


# ════════════════════════════
#  TEXT MESSAGE HANDLER (for MT login & config input)
# ════════════════════════════

async def text_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle text messages for MT login flow and config input."""
    text = update.message.text.strip()
    chat_id = update.message.chat_id

    # ── MT credential input flow (removed — copier mode) ──
    # Copier handles credentials locally, no MetaApi token needed

    # ── Config input ──
    if context.user_data.get('awaiting_cfg_input'):
        param = context.user_data.get('cfg_param', '')
        context.user_data['awaiting_cfg_input'] = False
        trader = get_trader()

        try:
            if param in ('lot_size',):
                val = float(text)
                if val < 0.01 or val > 10:
                    raise ValueError("Lot size: 0.01-10")
            elif param in ('tp_pips', 'sl_pips', 'trailing_pips'):
                val = float(text)
                if val < 1 or val > 500:
                    raise ValueError("Pips: 1-500")
            elif param in ('max_daily_loss', 'max_total_loss'):
                val = float(text)
                if val < 1 or val > 100000:
                    raise ValueError("Loss: 1-100000")
            elif param in ('max_concurrent',):
                val = int(text)
                if val < 1 or val > 20:
                    raise ValueError("Pozycje: 1-20")
            elif param in ('max_daily_trades',):
                val = int(text)
                if val < 1 or val > 200:
                    raise ValueError("Trades/dzień: 1-200")
            elif param in ('min_signal_strength',):
                val = int(text)
                if val < 20 or val > 95:
                    raise ValueError("Siła: 20-95")
            elif param in ('max_spread_pips',):
                val = float(text)
                if val < 1 or val > 100:
                    raise ValueError("Spread: 1-100 pips")
            elif param in ('scalp_interval',):
                val = int(text)
                if val < 2 or val > 120:
                    raise ValueError("Interwał: 2-120 sekund")
            else:
                raise ValueError("Unknown param")

            trader.update_config(**{param: val})
            reply = f"✅ <b>{param}</b> zmieniony na <b>{val}</b>"
        except (ValueError, TypeError) as e:
            reply = f"❌ Nieprawidłowa wartość: {e}"

        await update.message.reply_text(
            reply + "\n\nWróć do ustawień: /start → Trading → ⚙️",
            parse_mode=ParseMode.HTML,
        )
        return


# ════════════════════════════
#  MAIN
# ════════════════════════════

def main():
    print("⚜️  XAUUSD PRO SIGNAL BOT v10.0 — Copier Bridge Edition")
    print("🛡️  Zero MetaApi • Oficjalne MetaQuotes API")
    print(f"🧠 ML: {'✅' if ML_AVAILABLE else '❌'}")

    # Start bridge server for copier communication
    conn = get_connector()
    try:
        import asyncio
        loop = asyncio.new_event_loop()
        loop.run_until_complete(conn.auto_reconnect())
        loop.close()
        if conn.bridge_url:
            print(f"🌐 Bridge: {conn.bridge_url}")
        else:
            print("📡 Bridge: starting on first Połącz click")
    except Exception as e:
        print(f"⚠️ Bridge start: {e}")

    if conn.is_connected:
        print("✅ Copier already connected!")
    else:
        print("📡 Copier: ⏳ (waiting for copier connection)")

    # Start background price feed (multi-source, co 2s)
    start_price_feed()
    print("💰 Multi-source price feed uruchomiony!")

    # Start backend market monitor (analiza co 30s)
    start_monitor()
    print("🖥 Backend monitor uruchomiony!")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_message_handler))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)

    # Alert dispatcher — checks for pending alerts every 5 seconds
    if app.job_queue:
        app.job_queue.run_repeating(
            _alert_dispatcher,
            interval=5,
            first=10,
            name="alert_dispatcher",
        )
        print("🔔 Alert dispatcher uruchomiony (co 5s)")
    else:
        print("⚠️ job_queue niedostępny — alerty nie będą wysyłane automatycznie")

    print("🤖 Bot uruchomiony! Backend pracuje w tle.")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
