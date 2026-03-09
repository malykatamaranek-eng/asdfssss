"""
XAUUSD PRO SIGNAL BOT v4.0 — Telegram
Clean UI Edition — Redesigned for readability
"""

import asyncio
import logging
import time
import traceback
from datetime import datetime

import pandas as pd
import numpy as np

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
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

# ML (opcjonalnie)
try:
    from ml.ml_engine import get_ml_engine, train_model as ml_train_model
    ML_AVAILABLE = True
except Exception:
    ML_AVAILABLE = False

# ─────────── CONFIG ───────────
BOT_TOKEN = "8608013094:AAG0CT9_JA77gzD8kjRSDVwao4B7G_YXCvY"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TF = {
    "1m": "⚡ 1 Min",
    "5m": "🔥 5 Min",
    "15m": "📊 15 Min",
    "1h": "🕐 1H",
}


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
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Analiza & Sygnały", callback_data="cat_analysis"),
            InlineKeyboardButton("📈 Wskaźniki & Trend", callback_data="cat_indicators"),
            InlineKeyboardButton("🧾 Poziomy & Struktura", callback_data="cat_levels"),
        ],
        [InlineKeyboardButton("🏆 Machine Learning", callback_data="cat_ml")],
        [
            InlineKeyboardButton("🛠 Narzędzia", callback_data="cat_tools"),
            InlineKeyboardButton("ℹ️ Info", callback_data="p_about"),
        ],
    ])


def kb_cat_analysis():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 PRO (ML)", callback_data="p_pro")],
        [
            InlineKeyboardButton("📊 Pełna", callback_data="p_full"),
            InlineKeyboardButton("⚡ Szybki", callback_data="p_quick"),
            InlineKeyboardButton("🔀 Multi-TF", callback_data="p_multi"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_cat_indicators():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📈 Wskaźniki", callback_data="p_indicators"),
            InlineKeyboardButton("📉 Trend", callback_data="p_trend"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_cat_levels():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🎯 S/R", callback_data="p_levels"),
            InlineKeyboardButton("📐 Fib", callback_data="p_fib"),
            InlineKeyboardButton("🕯 SMC", callback_data="p_patterns"),
            InlineKeyboardButton("🏗 Struktura", callback_data="p_structure"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_cat_ml():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🤖 PRO", callback_data="p_pro"),
            InlineKeyboardButton("🧠 ML Panel", callback_data="p_ml"),
            InlineKeyboardButton("🎓 Trenuj", callback_data="p_train"),
        ],
        [InlineKeyboardButton("◀️ Menu", callback_data="home")],
    ])


def kb_cat_tools():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💰 Cena Live", callback_data="p_price"),
            InlineKeyboardButton("🧮 Risk Calc", callback_data="p_risk"),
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
    df = fetch_xauusd(tf)
    if df is None or df.empty:
        return None, None, "❌ Brak danych — rynek zamknięty lub błąd połączenia."
    sig = analyze(df)
    if sig is None:
        return df, None, "❌ Za mało danych do analizy. Spróbuj inny interwał."
    return df, sig, None


def fetch_and_analyze_pro(tf):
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
    ml_status = "✅ Aktywny" if ML_AVAILABLE else "❌ Niedostępny"
    ml_trained = ""
    if ML_AVAILABLE:
        try:
            engine = get_ml_engine()
            ml_trained = " · Wytrenowany ✅" if engine.is_trained else " · Wymaga treningu"
        except:
            ml_trained = ""

    return (
        "⚜️ <b>XAUUSD PRO SIGNAL BOT</b>\n"
        "    <i>v4.0 · ML Edition</i>\n"
        "\n"
        "Zaawansowana analiza techniczna\n"
        "rynku złota z Machine Learning\n"
        "\n"
        f"🧠 ML: {ml_status}{ml_trained}\n"
        "\n"
        "👇 <b>Wybierz kategorię</b>"
    )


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
    return (
        "ℹ️ <b>O XAUUSD PRO SIGNAL BOT</b>\n"
        f"  Wersja: 4.0 ML Edition\n"
        f"  ML Engine: {ml_info}\n"
        "\n"
        "📊 <b>Dostępne panele</b>\n"
        "  🤖 Analiza PRO — ML + SMC + Scoring\n"
        "  📊 Pełna Analiza — Sygnał + SL/TP\n"
        "  ⚡ Szybki Sygnał — Kierunek + Entry\n"
        "  📈 Wskaźniki — RSI, MACD, BB, Stoch +\n"
        "  📉 Trend — 10-pkt checklist + ADX\n"
        "  🎯 S/R Poziomy — Pivots + EMA + BB\n"
        "  📐 Fibonacci — Retracement + Dywergencje\n"
        "  🕯 Wzorce &amp; SMC — OB, FVG, BOS\n"
        "  🏗 Struktura — HH/HL/LH/LL + SMC\n"
        "  🔀 Multi-TF — 4 interwały + konsensus\n"
        "  🧮 Risk Calc — Lot size + P/L\n"
        "  🧠 ML Panel — Predykcja ensemble\n"
        "\n"
        "🛠 <b>Technologie</b>\n"
        "  🐍 Python — Bot + ML + Analiza\n"
        "  ⚡ C — Szybkie obliczenia\n"
        "  🔧 C++ — Feature engineering\n"
        "  🌐 Node.js — Real-time monitor\n"
        "  🤖 scikit-learn — ML Ensemble\n"
        "\n"
        "🎯 <b>Odczyt sygnałów</b>\n"
        "  🔥 &gt; 80%  Bardzo silny\n"
        "  💪 65-80% Silny\n"
        "  📊 50-65% Umiarkowany\n"
        "  ⚠️  35-50% Słaby\n"
        "  ❄️  &lt; 35%  Brak sygnału\n"
        "\n"
        "<i>⚠️ Bot edukacyjny — nie stanowi\n"
        "porady inwestycyjnej.</i>"
    )


# ════════════════════════════════════════
#  CALLBACK HANDLER
# ════════════════════════════════════════

async def send_or_edit(query, text, keyboard):
    try:
        msg = await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return msg
    except Exception:
        try:
            msg = await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
            return msg
        except Exception as e:
            logger.error(f"send_or_edit error: {e}")
    return None


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        fmt_home(),
        parse_mode=ParseMode.HTML,
        reply_markup=kb_main(),
    )


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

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
            for job in context.job_queue.get_jobs_by_name(job_name):
                job.schedule_removal()
            context.job_queue.run_repeating(
                _live_price_updater,
                interval=2,
                first=2,
                name=job_name,
                data={"chat_id": chat_id, "message_id": msg_id},
            )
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
        loading = await query.message.reply_text(
            "⏳ <b>Trenuję model ML...</b>\n"
            "To może potrwać 15-30 sekund...",
            parse_mode=ParseMode.HTML,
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
        await loading.edit_text(t, parse_mode=ParseMode.HTML, reply_markup=kb)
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
        loading = await query.message.reply_text(
            "⏳ Analizuję <b>4 interwały</b>...",
            parse_mode=ParseMode.HTML,
        )
        results = {}
        for tf in ["1m", "5m", "15m", "1h"]:
            _, sig, _ = fetch_and_analyze(tf)
            if sig:
                results[tf] = sig

        text = fmt_multi_tf(results)
        kb = kb_back([
            [InlineKeyboardButton("🔄 Odśwież", callback_data="p_multi")],
        ])
        await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    # ── ACTIONS WITH TIMEFRAME (prefix:tf) ──
    if ":" in data:
        prefix, tf = data.split(":", 1)

        if tf not in TF:
            await query.message.reply_text("❌ Nieznany interwał", reply_markup=kb_back())
            return

        loading = await query.message.reply_text(
            f"⏳ <b>{TF[tf]}</b> — analizuję...",
            parse_mode=ParseMode.HTML,
        )

        try:
            # ── PRO ANALYSIS (ML) ──
            if prefix == "pro":
                df, sig, err = fetch_and_analyze_pro(tf)
                if err:
                    await loading.edit_text(err, parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = format_pro_signal(sig, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_pro(tf))
                return

            # ── ML PANEL ──
            if prefix == "mlp":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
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
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

            # ── PATTERNS & SMC ──
            if prefix == "pat":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = format_patterns_panel(df)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_patterns(tf))
                return

            # ── FIBONACCI ──
            if prefix == "fib":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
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
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

            # ── MARKET STRUCTURE ──
            if prefix == "str":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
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
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

            # ── INDICATOR SUB-PANELS ──
            if prefix == "ind_o":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = fmt_indicators_osc(df, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_ind_sub(tf, "osc"))
                return

            if prefix == "ind_t":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = fmt_indicators_trend(df, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_ind_sub(tf, "trend"))
                return

            if prefix == "ind_v":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = fmt_indicators_vol(df, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_ind_sub(tf, "vol"))
                return

            # ── CLASSIC PANELS ──
            df, sig, err = fetch_and_analyze(tf)

            if err:
                await loading.edit_text(
                    f"{err}\n\nSpróbuj ponownie lub wybierz inny interwał.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb_back(),
                )
                return

            if prefix == "sig":
                text = fmt_full_signal(sig, tf, df)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_signal("sig", tf))

            elif prefix == "qck":
                text = fmt_quick_signal(sig, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_signal("qck", tf))

            elif prefix == "ind":
                text = fmt_indicators(df, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_ind(tf))

            elif prefix == "lvl":
                text = fmt_levels(df, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_levels(tf))

            elif prefix == "trnd":
                text = fmt_trend(df, sig, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_trend(tf))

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
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)

            else:
                await loading.edit_text("❓ Nieznana akcja", reply_markup=kb_back())

        except Exception as e:
            logger.error(f"Error {prefix}:{tf} — {e}", exc_info=True)
            await loading.edit_text(
                f"❌ <b>Błąd:</b> <code>{str(e)[:300]}</code>\nSpróbuj ponownie.",
                parse_mode=ParseMode.HTML,
                reply_markup=kb_back(),
            )
        return

    # Fallback
    await query.message.reply_text("❓ Nieznana akcja.", reply_markup=kb_back())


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
    except Exception:
        # Message deleted or can't edit — stop job
        context.job.schedule_removal()


# ════════════════════════════
#  MAIN
# ════════════════════════════

def main():
    print("⚜️  XAUUSD PRO SIGNAL BOT v4.0")
    print(f"🧠 ML: {'✅' if ML_AVAILABLE else '❌'}")

    # Start background price feed
    start_price_feed()
    print("💰 Live price feed uruchomiony!")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)

    print("🤖 Bot uruchomiony!")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
