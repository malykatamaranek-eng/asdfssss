"""
XAUUSD PRO SIGNAL BOT v3.0 — Telegram
══════════════════════════════════════════
Zaawansowany panel analizy technicznej złota (XAUUSD)
z Machine Learning, Smart Money Concepts, wzorce świecowe,
dywergencje, Fibonacci, Order Blocks, FVG, BOS

Sterowanie wyłącznie przyciskami — rozbudowane interaktywne menu
Silnik ML: Random Forest + Gradient Boosting + Extra Trees + Ridge
Natywne C/C++ biblioteki dla szybkich obliczeń
Node.js real-time monitoring server
"""

import asyncio
import logging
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
from data_fetcher import fetch_xauusd, get_current_price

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

# ═══════════════ CONFIG ═══════════════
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


# ═══════════════ HELPERS ═══════════════

def dir_icon(d):
    return {"BUY": "🟢", "SELL": "🔴"}.get(d, "⚪")


def dir_label(d):
    return {"BUY": "🟢 LONG / BUY", "SELL": "🔴 SHORT / SELL"}.get(d, "⚪ NEUTRAL — CZEKAJ")


def bar(val, mx=100, length=12):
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
    if v > 50: return "🔥 Ekstremalny trend"
    if v > 25: return "💪 Silny trend"
    if v > 20: return "📊 Rozwijający się"
    return "😴 Brak trendu"


def now_str():
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")


# ═══════════════ KEYBOARDS ═══════════════

def kb_main():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 Analiza PRO (ML)", callback_data="p_pro")],
        [InlineKeyboardButton("📊 Pełna Analiza", callback_data="p_full")],
        [InlineKeyboardButton("⚡ Szybki Sygnał", callback_data="p_quick")],
        [
            InlineKeyboardButton("📈 Wskaźniki", callback_data="p_indicators"),
            InlineKeyboardButton("🎯 S/R Poziomy", callback_data="p_levels"),
        ],
        [
            InlineKeyboardButton("🔀 Multi-TF", callback_data="p_multi"),
            InlineKeyboardButton("📉 Trend Panel", callback_data="p_trend"),
        ],
        [
            InlineKeyboardButton("🕯 Wzorce & SMC", callback_data="p_patterns"),
            InlineKeyboardButton("🧠 Panel ML", callback_data="p_ml"),
        ],
        [
            InlineKeyboardButton("📐 Fibonacci", callback_data="p_fib"),
            InlineKeyboardButton("🏗 Struktura", callback_data="p_structure"),
        ],
        [
            InlineKeyboardButton("💰 Cena Live", callback_data="p_price"),
            InlineKeyboardButton("🧮 Risk Calc", callback_data="p_risk"),
        ],
        [
            InlineKeyboardButton("🎓 Trenuj ML", callback_data="p_train"),
            InlineKeyboardButton("ℹ️ O Bocie", callback_data="p_about"),
        ],
    ])


def kb_tf(prefix):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ 1m", callback_data=f"{prefix}:1m"),
            InlineKeyboardButton("🔥 5m", callback_data=f"{prefix}:5m"),
            InlineKeyboardButton("📊 15m", callback_data=f"{prefix}:15m"),
            InlineKeyboardButton("🕐 1h", callback_data=f"{prefix}:1h"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_back(extra_buttons=None):
    rows = []
    if extra_buttons:
        rows.extend(extra_buttons)
    rows.append([InlineKeyboardButton("🔙 Menu Główne", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def kb_after_signal(prefix, tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"{prefix}:{tf}"),
            InlineKeyboardButton("🤖 PRO (ML)", callback_data=f"pro:{tf}"),
        ],
        [
            InlineKeyboardButton("📈 Wskaźniki", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🎯 S/R Poziomy", callback_data=f"lvl:{tf}"),
        ],
        [
            InlineKeyboardButton("🕯 Wzorce", callback_data=f"pat:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [
            InlineKeyboardButton("🧠 ML Predict", callback_data=f"mlp:{tf}"),
            InlineKeyboardButton("🧮 Risk", callback_data=f"rsk:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_pro(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież PRO", callback_data=f"pro:{tf}"),
            InlineKeyboardButton("📊 Klasyczna", callback_data=f"sig:{tf}"),
        ],
        [
            InlineKeyboardButton("🕯 Wzorce", callback_data=f"pat:{tf}"),
            InlineKeyboardButton("🧠 ML Panel", callback_data=f"mlp:{tf}"),
        ],
        [
            InlineKeyboardButton("📐 Fibonacci", callback_data=f"fib:{tf}"),
            InlineKeyboardButton("🏗 Struktura", callback_data=f"str:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_ind(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🤖 PRO (ML)", callback_data=f"pro:{tf}"),
        ],
        [
            InlineKeyboardButton("📊 Pełna Analiza", callback_data=f"sig:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_levels(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"lvl:{tf}"),
            InlineKeyboardButton("📐 Fibonacci", callback_data=f"fib:{tf}"),
        ],
        [
            InlineKeyboardButton("📊 Pełna Analiza", callback_data=f"sig:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_trend(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"trnd:{tf}"),
            InlineKeyboardButton("🤖 PRO (ML)", callback_data=f"pro:{tf}"),
        ],
        [
            InlineKeyboardButton("📈 Wskaźniki", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🎯 S/R Poziomy", callback_data=f"lvl:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_patterns(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"pat:{tf}"),
            InlineKeyboardButton("🤖 PRO (ML)", callback_data=f"pro:{tf}"),
        ],
        [
            InlineKeyboardButton("📐 Fibonacci", callback_data=f"fib:{tf}"),
            InlineKeyboardButton("🏗 Struktura", callback_data=f"str:{tf}"),
        ],
        [
            InlineKeyboardButton("📊 Analiza", callback_data=f"sig:{tf}"),
            InlineKeyboardButton("🧠 ML", callback_data=f"mlp:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


# ═══════════════ FETCH WRAPPER ═══════════════

def fetch_and_analyze(tf):
    """Returns (df, signal, error_msg)"""
    df = fetch_xauusd(tf)
    if df is None or df.empty:
        return None, None, "❌ Brak danych — rynek zamknięty lub błąd połączenia."
    sig = analyze(df)
    if sig is None:
        return df, None, "❌ Za mało danych do analizy. Spróbuj inny interwał."
    return df, sig, None


def fetch_and_analyze_pro(tf):
    """Returns (df, pro_signal, error_msg)"""
    df = fetch_xauusd(tf)
    if df is None or df.empty:
        return None, None, "❌ Brak danych — rynek zamknięty lub błąd połączenia."
    sig = analyze_pro(df, tf)
    if sig is None:
        return df, None, "❌ Za mało danych do analizy PRO."
    return df, sig, None


# ═══════════════ MESSAGE FORMATTERS ═══════════════

def fmt_home():
    ml_status = "✅ Aktywny" if ML_AVAILABLE else "❌ Nieaktywny"
    ml_trained = ""
    if ML_AVAILABLE:
        try:
            engine = get_ml_engine()
            ml_trained = " (Wytrenowany ✅)" if engine.is_trained else " (Wymaga treningu)"
        except:
            ml_trained = ""

    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "⚜️  <b>XAUUSD PRO SIGNAL BOT</b>  ⚜️\n"
        "      <b>v3.0 — ML EDITION</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "🏆 Zaawansowana analiza techniczna\n"
        "rynku złota z Machine Learning\n\n"
        "┌─────────────────────────┐\n"
        "│  🤖 <b>ML Ensemble</b> (4 modele)   │\n"
        "│  📊 <b>15+ wskaźników</b> tech.     │\n"
        "│  🕯 <b>Wzorce świecowe</b> (11+)    │\n"
        "│  🏦 <b>Smart Money</b> (OB/FVG/BOS) │\n"
        "│  📐 <b>Fibonacci + Dywergencje</b>  │\n"
        "│  🏗 <b>Struktura rynku</b>           │\n"
        "│  🔀 <b>Multi-TF</b> porównanie      │\n"
        "│  🧮 <b>Risk Calculator</b>           │\n"
        "│  ⚡ <b>Real-time alerts</b> (Node.js)│\n"
        "└─────────────────────────┘\n\n"
        f"🧠 ML Engine: {ml_status}{ml_trained}\n\n"
        "👇 Wybierz panel poniżej"
    )


def fmt_full_signal(sig, tf, df):
    price = sig.entry
    high_d = float(df["High"].max())
    low_d = float(df["Low"].min())
    spread = high_d - low_d

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚜️  <b>XAUUSD — PEŁNA ANALIZA</b>  ⚜️\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 Interwał: <b>{TF.get(tf, tf)}</b>\n"
        f"📅 {now_str()}\n\n"
        f"┌── 💰 <b>RYNEK</b> ──────────────┐\n"
        f"│  Cena:    <b>${price:.2f}</b>\n"
        f"│  High:    ${high_d:.2f}\n"
        f"│  Low:     ${low_d:.2f}\n"
        f"│  Spread:  ${spread:.2f}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── {dir_icon(sig.direction)} <b>SYGNAŁ</b> ─────────────┐\n"
        f"│  {dir_label(sig.direction)}\n"
        f"│  Siła: [{bar(sig.strength)}] {sig.strength}%\n"
        f"│  {strength_label(sig.strength)}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── 🎯 <b>POZIOMY WEJŚCIA</b> ─────┐\n"
        f"│  ▶️ Entry:     <b>${sig.entry:.2f}</b>\n"
        f"│  🛑 Stop Loss: <b>${sig.stop_loss:.2f}</b>\n"
        f"│  ✅ TP1:       <b>${sig.take_profit_1:.2f}</b>\n"
        f"│  ✅ TP2:       <b>${sig.take_profit_2:.2f}</b>\n"
        f"│  ✅ TP3:       <b>${sig.take_profit_3:.2f}</b>\n"
        f"│  R:R  1:1 / 1:2 / 1:3\n"
        f"└──────────────────────────┘\n\n"
        f"┌── 📊 <b>KLUCZOWE WSKAŹNIKI</b> ──┐\n"
        f"│  RSI(14):  {sig.indicators.get('RSI(14)','-')}  {rsi_emoji(sig.indicators.get('RSI(14)',50))}\n"
        f"│  MACD:     {sig.indicators.get('MACD','-')}\n"
        f"│  MACD Sig: {sig.indicators.get('MACD Signal','-')}\n"
        f"│  Stoch:    %K {sig.indicators.get('Stoch %K','-')}  %D {sig.indicators.get('Stoch %D','-')}\n"
        f"│  ADX:      {sig.indicators.get('ADX','-')}  {adx_label(sig.indicators.get('ADX',0))}\n"
        f"│  ATR:      {sig.indicators.get('ATR(14)','-')}\n"
        f"│  EMA 9:    {sig.indicators.get('EMA 9','-')}\n"
        f"│  EMA 21:   {sig.indicators.get('EMA 21','-')}\n"
        f"│  EMA 50:   {sig.indicators.get('EMA 50','-')}\n"
        f"│  Ichimoku: T {sig.indicators.get('Ichimoku Tenkan','-')} K {sig.indicators.get('Ichimoku Kijun','-')}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── 📝 <b>ANALIZA</b> ──────────────┐\n"
        f"│  {sig.summary}\n"
        f"└──────────────────────────┘\n\n"
        f"<i>⚠️ Nie jest to porada inwestycyjna</i>"
    )


def fmt_quick_signal(sig, tf):
    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡  <b>XAUUSD SZYBKI SYGNAŁ</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 {TF.get(tf,tf)}  ·  {now_str()}\n\n"
        f"{dir_icon(sig.direction)}  <b>{sig.direction}</b>  ·  Siła {sig.strength}%\n"
        f"{strength_label(sig.strength)}\n\n"
        f"💰 Entry: <b>${sig.entry:.2f}</b>\n"
        f"🛑 SL: <b>${sig.stop_loss:.2f}</b>\n"
        f"✅ TP1: ${sig.take_profit_1:.2f}  ·  TP2: ${sig.take_profit_2:.2f}  ·  TP3: ${sig.take_profit_3:.2f}\n\n"
        f"RSI: {sig.indicators.get('RSI(14)','-')} · MACD: {sig.indicators.get('MACD Hist','-')} · ADX: {sig.indicators.get('ADX','-')}\n\n"
        f"<i>⚠️ Zarządzaj ryzykiem</i>"
    )


def fmt_indicators(df, tf):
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

    macd_dir = "📈 Byczo" if mh_v > 0 else "📉 Niedźwiedzio"
    macd_mom = "⬆️ Rosnący" if mh_v > mh_prev else "⬇️ Malejący"

    # Additional indicators for v3.0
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

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📈  <b>PANEL WSKAŹNIKÓW — XAUUSD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 {TF.get(tf,tf)}  ·  💰 ${price:.2f}\n"
        f"📅 {now_str()}\n\n"
        f"┌── <b>📊 RSI</b> ──────────────────┐\n"
        f"│  RSI(14): <b>{rsi_v:.2f}</b>  {rsi_emoji(rsi_v)}\n"
        f"│  RSI(6):  <b>{rsi6:.2f}</b>\n"
        f"│  [{bar(rsi_v)}]\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📉 MACD (12,26,9)</b> ───────┐\n"
        f"│  Linia:     <b>{ml_v:.4f}</b>\n"
        f"│  Sygnał:    <b>{ms_v:.4f}</b>\n"
        f"│  Histogram: <b>{mh_v:.4f}</b> {macd_dir}\n"
        f"│  Momentum:  {macd_mom}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>🎵 Bollinger Bands (20,2)</b> ┐\n"
        f"│  Górne:   ${bu_v:.2f}\n"
        f"│  Środek:  ${bm_v:.2f}\n"
        f"│  Dolne:   ${bl_v:.2f}\n"
        f"│  Szerokość: ${bb_width:.2f}\n"
        f"│  Pozycja: {'Przy górnym 🔴' if price > bu_v else 'Przy dolnym 🟢' if price < bl_v else 'W środku ⚪'}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>🔄 Stochastic (14,3)</b> ────┐\n"
        f"│  %K: <b>{sk_v:.2f}</b>   %D: <b>{sd_v:.2f}</b>\n"
        f"│  {'🟢 Wyprzedanie' if sk_v < 20 else '🔴 Wykupienie' if sk_v > 80 else '⚪ Neutralny'}\n"
        f"│  Cross: {'%K > %D 📈' if sk_v > sd_v else '%K < %D 📉'}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📏 Średnie Kroczące</b> ──────┐\n"
        f"│  EMA 9:   ${e9:.2f}  {'📈' if price > e9 else '📉'}\n"
        f"│  EMA 21:  ${e21:.2f}  {'📈' if price > e21 else '📉'}\n"
        f"│  EMA 50:  ${e50:.2f}  {'📈' if price > e50 else '📉'}\n"
        f"│  SMA 20:  ${s20:.2f}  {'📈' if price > s20 else '📉'}\n"
        f"│  Układ: {'Bycza piramida 🟢' if e9 > e21 > e50 else 'Niedźwiedzia 🔴' if e9 < e21 < e50 else 'Mieszany ⚪'}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>💹 ADX (14)</b> ─────────────┐\n"
        f"│  ADX: <b>{adx_v:.2f}</b>  {adx_label(adx_v)}\n"
        f"│  +DI: {pdi_v:.2f}   -DI: {mdi_v:.2f}\n"
        f"│  {'+DI 📈 Byki dominują' if pdi_v > mdi_v else '-DI 📉 Niedźwiedzie'}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📐 ATR (14)</b> ─────────────┐\n"
        f"│  ATR: <b>${atr_v:.2f}</b>\n"
        f"│  {'🔥 Wysoka zmienność' if atr_v > 15 else '📊 Normalna' if atr_v > 8 else '❄️ Niska zmienność'}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>☁️ Ichimoku</b> ─────────────┐\n"
        f"│  Tenkan:  ${tk_v:.2f}\n"
        f"│  Kijun:   ${kj_v:.2f}\n"
        f"│  {'Tenkan > Kijun 📈' if tk_v > kj_v else 'Tenkan < Kijun 📉'}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📊 DODATKOWE (v3.0)</b> ─────┐\n"
        f"│  Williams %R: <b>{wr_v:.2f}</b>  {'🟢 Wyprzedanie' if wr_v < -80 else '🔴 Wykupienie' if wr_v > -20 else '⚪'}\n"
        f"│  CCI(20): <b>{cci_v:.2f}</b>  {'🟢 Wyprzedanie' if cci_v < -100 else '🔴 Wykupienie' if cci_v > 100 else '⚪'}\n"
        f"└──────────────────────────┘"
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

    level_lines = ""
    for name, val in levels:
        marker = " 👈 CENA" if abs(val - price) < 2 else ""
        level_lines += f"│  {name:<12} ${val:.2f}{marker}\n"

    supports = [(n, v) for n, v in levels if v < price]
    resistances = [(n, v) for n, v in levels if v > price]
    nearest_sup = supports[0] if supports else ("—", 0)
    nearest_res = resistances[-1] if resistances else ("—", 0)

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯  <b>WSPARCIA / OPORY — XAUUSD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 {TF.get(tf,tf)}  ·  💰 <b>${price:.2f}</b>\n"
        f"📅 {now_str()}\n\n"
        f"┌── <b>🗺️ MAPA POZIOMÓW</b> ────────┐\n"
        f"│  {'─'*28}\n"
        f"{level_lines}"
        f"│  {'─'*28}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📍 PIVOT POINTS</b> ──────────┐\n"
        f"│  R3:    <b>${pivot['R3']:.2f}</b>\n"
        f"│  R2:    <b>${pivot['R2']:.2f}</b>\n"
        f"│  R1:    <b>${pivot['R1']:.2f}</b>\n"
        f"│  Pivot: <b>${pivot['pivot']:.2f}</b>\n"
        f"│  S1:    <b>${pivot['S1']:.2f}</b>\n"
        f"│  S2:    <b>${pivot['S2']:.2f}</b>\n"
        f"│  S3:    <b>${pivot['S3']:.2f}</b>\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📌 NAJBLIŻSZE POZIOMY</b> ────┐\n"
        f"│  🔼 Opór:     {nearest_res[0]} — ${nearest_res[1]:.2f}\n"
        f"│  🔽 Wsparcie: {nearest_sup[0]} — ${nearest_sup[1]:.2f}\n"
        f"└──────────────────────────┘\n\n"
        f"<i>⚠️ Poziomy dynamiczne — odśwież</i>"
    )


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

    # Add Smart Money structure check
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

    lines = ""
    for label, cond in checks:
        lines += f"│  {'✅' if cond else '❌'} {label}\n"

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

    pa_lines = ""
    for n in [5, 10, 20]:
        if len(c) > n:
            ch = ((price - float(c.iloc[-n - 1])) / float(c.iloc[-n - 1])) * 100
            em = "📈" if ch > 0 else "📉" if ch < 0 else "➡️"
            pa_lines += f"│  {n} świec: {em} {ch:+.3f}%\n"

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📉  <b>TREND PANEL — XAUUSD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 {TF.get(tf,tf)}  ·  💰 ${price:.2f}\n"
        f"📅 {now_str()}\n\n"
        f"┌── <b>🧭 OGÓLNY TREND</b> ─────────┐\n"
        f"│  {overall}\n"
        f"│\n"
        f"│  Byczo:  [{bar(bull_pct)}] {bull_pct}%\n"
        f"│  Niedź:  [{bar(bear_pct)}] {bear_pct}%\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>✅ CHECKLIST TRENDU</b> ──────┐\n"
        f"{lines}"
        f"│\n"
        f"│  Wynik: {bull_pts}/{len(checks)} byczo\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>💹 SIŁA TRENDU — ADX</b> ─────┐\n"
        f"│  ADX: <b>{adx_v:.2f}</b>  {adx_label(adx_v)}\n"
        f"│  [{bar(adx_v)}]\n"
        f"│  +DI: {pdi_v:.2f}   -DI: {mdi_v:.2f}\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📊 PRICE ACTION</b> ──────────┐\n"
        f"{pa_lines}"
        f"└──────────────────────────┘\n\n"
        f"<i>⚠️ Trend może się zmienić — odśwież</i>"
    )


def fmt_multi_tf(results):
    header = (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔀  <b>MULTI-TIMEFRAME — XAUUSD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📅 {now_str()}\n\n"
    )

    body = ""
    for tf in ["1m", "5m", "15m", "1h"]:
        sig = results.get(tf)
        if sig:
            body += (
                f"┌── {TF[tf]} ────────────────┐\n"
                f"│  {dir_icon(sig.direction)}  <b>{sig.direction}</b> — Siła: {sig.strength}%\n"
                f"│  {strength_label(sig.strength)}\n"
                f"│  Entry: ${sig.entry:.2f}  SL: ${sig.stop_loss:.2f}\n"
                f"│  TP1: ${sig.take_profit_1:.2f}  TP2: ${sig.take_profit_2:.2f}\n"
                f"│  RSI: {sig.indicators.get('RSI(14)','-')}  ADX: {sig.indicators.get('ADX','-')}\n"
                f"└──────────────────────────┘\n\n"
            )
        else:
            body += (
                f"┌── {TF[tf]} ────────────────┐\n"
                f"│  ❌ Brak danych\n"
                f"└──────────────────────────┘\n\n"
            )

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

    footer = (
        f"┌── <b>🏆 KONSENSUS</b> ────────────┐\n"
        f"│  {consensus}\n"
        f"└──────────────────────────┘\n\n"
        f"<i>⚠️ Najlepiej handlować gdy\nwszystkie TF się zgadzają</i>"
    )

    return header + body + footer


def fmt_risk(sig):
    if not sig:
        return "❌ Brak danych"

    price = sig.entry
    sl = sig.stop_loss
    risk_pips = abs(price - sl)

    lots_table = ""
    for usd_risk in [50, 100, 200, 500, 1000]:
        lot = usd_risk / (risk_pips * 100) if risk_pips > 0 else 0
        lots_table += f"│  ${usd_risk:>5}  →  <b>{lot:.3f}</b> lot\n"

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧮  <b>RISK CALCULATOR — XAUUSD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📅 {now_str()}\n\n"
        f"┌── <b>📌 PARAMETRY</b> ────────────┐\n"
        f"│  Entry: <b>${price:.2f}</b>\n"
        f"│  SL:    <b>${sl:.2f}</b>\n"
        f"│  Dystans SL: <b>${risk_pips:.2f}</b>\n"
        f"│  TP1: ${sig.take_profit_1:.2f} (R:R 1:1.5)\n"
        f"│  TP2: ${sig.take_profit_2:.2f} (R:R 1:2.5)\n"
        f"│  TP3: ${sig.take_profit_3:.2f} (R:R 1:4)\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>📐 LOT SIZE (XAUUSD)</b> ────┐\n"
        f"│  <i>Ryzyko $ → Lot</i>\n"
        f"{lots_table}"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>💰 PROFIT (0.1 lot)</b> ──────┐\n"
        f"│  TP1: <b>${abs(sig.take_profit_1 - price) * 10:.2f}</b>\n"
        f"│  TP2: <b>${abs(sig.take_profit_2 - price) * 10:.2f}</b>\n"
        f"│  TP3: <b>${abs(sig.take_profit_3 - price) * 10:.2f}</b>\n"
        f"│  Max Loss: <b>-${risk_pips * 10:.2f}</b>\n"
        f"└──────────────────────────┘\n\n"
        f"┌── 📏 <b>ZASADY RYZYKA</b> ────────┐\n"
        f"│  • Max 1-2% konta na trade\n"
        f"│  • Zawsze ustawiaj SL\n"
        f"│  • SL → BE po TP1\n"
        f"│  • Nie powiększaj strat\n"
        f"└──────────────────────────┘"
    )


def fmt_price(price):
    if price <= 0:
        return "❌ Nie udało się pobrać ceny.\nRynek może być zamknięty."
    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💰  <b>XAUUSD — CENA LIVE</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"     💰  <b>${price:.2f}</b>\n\n"
        f"     📅 {now_str()}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )


def fmt_fibonacci(df, tf):
    """Format Fibonacci panel"""
    c = df["Close"].astype(float)
    price = float(c.iloc[-1])

    fibs, trend = calculate_fibonacci(df)

    lines = [
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"📐  <b>FIBONACCI — XAUUSD</b>",
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"🕐 {TF.get(tf,tf)}  ·  💰 <b>${price:.2f}</b>",
        f"📅 {now_str()}",
        f"",
        f"┌── <b>📐 FIBONACCI ({trend})</b> ────┐",
    ]

    for fl in fibs:
        dist = abs(price - fl.price)
        pct = (dist / price) * 100
        if pct < 0.1:
            marker = " ◀◀◀ CENA"
        elif pct < 0.3:
            marker = " ◀◀ BLISKO"
        elif pct < 0.5:
            marker = " ◀"
        else:
            marker = ""

        pos = "🔼" if fl.price > price else "🔽"
        lines.append(f"│  {pos} {fl.label:<7} <b>${fl.price:.2f}</b>{marker}")

    lines.append(f"└──────────────────────────┘")

    # Add divergences
    divs = detect_divergences(df)
    if divs:
        lines.append(f"")
        lines.append(f"┌── <b>📐 DYWERGENCJE</b> ────────┐")
        for d in divs:
            emoji = "🟢" if "BULL" in d.type else "🔴"
            lines.append(f"│  {emoji} {d.type} ({d.indicator})")
            lines.append(f"│     {d.description}")
        lines.append(f"└──────────────────────────┘")

    lines.append(f"")
    lines.append(f"<i>⚠️ Fibonacci to narzędzie pomocnicze</i>")

    return "\n".join(lines)


def fmt_structure(df, tf):
    """Format market structure panel"""
    c = df["Close"].astype(float)
    price = float(c.iloc[-1])

    structure = analyze_market_structure(df)
    obs = detect_order_blocks(df)
    fvgs = detect_fvg(df)

    struct_emoji = {
        "UPTREND": "📈", "DOWNTREND": "📉", "RANGING": "➡️", "UNKNOWN": "❓"
    }

    lines = [
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"🏗  <b>STRUKTURA RYNKU — XAUUSD</b>",
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"🕐 {TF.get(tf,tf)}  ·  💰 <b>${price:.2f}</b>",
        f"📅 {now_str()}",
        f"",
        f"┌── <b>🏗 MARKET STRUCTURE</b> ────┐",
        f"│  {struct_emoji.get(structure['structure'], '❓')} <b>{structure['structure']}</b>",
    ]

    for d in structure["details"]:
        lines.append(f"│  {d}")

    if structure.get("bos"):
        bos_emoji = "🟢" if "BULLISH" in structure["bos"] else "🔴"
        lines.append(f"│  {bos_emoji} <b>{structure['bos']}</b>")

    lines.append(f"│")
    lines.append(f"│  HH: {structure.get('hh', 0)} | HL: {structure.get('hl', 0)}")
    lines.append(f"│  LH: {structure.get('lh', 0)} | LL: {structure.get('ll', 0)}")
    lines.append(f"└──────────────────────────┘")

    # Swing points
    if structure.get("swing_highs"):
        lines.append(f"")
        lines.append(f"┌── <b>🔝 SWING HIGHS</b> ────────┐")
        for idx, val in structure["swing_highs"][-3:]:
            lines.append(f"│  ${val:.2f}")
        lines.append(f"└──────────────────────────┘")

    if structure.get("swing_lows"):
        lines.append(f"")
        lines.append(f"┌── <b>🔻 SWING LOWS</b> ─────────┐")
        for idx, val in structure["swing_lows"][-3:]:
            lines.append(f"│  ${val:.2f}")
        lines.append(f"└──────────────────────────┘")

    # Order Blocks
    lines.append(f"")
    lines.append(f"┌── <b>🏦 ORDER BLOCKS (SMC)</b> ──┐")
    if obs:
        for ob in obs[-4:]:
            emoji = "🟢" if ob.type == "BULLISH_OB" else "🔴"
            lines.append(f"│  {emoji} {ob.type}")
            lines.append(f"│     ${ob.low:.2f} - ${ob.high:.2f}")
    else:
        lines.append(f"│  Brak aktywnych OB")
    lines.append(f"└──────────────────────────┘")

    # FVG
    lines.append(f"")
    lines.append(f"┌── <b>📏 FAIR VALUE GAPS</b> ──────┐")
    if fvgs:
        for gap in fvgs[-4:]:
            emoji = "🟢" if gap.type == "BULLISH_FVG" else "🔴"
            in_gap = gap.low <= price <= gap.high
            active = " ◀ AKTYWNE" if in_gap else ""
            lines.append(f"│  {emoji} {gap.type}")
            lines.append(f"│     ${gap.low:.2f} - ${gap.high:.2f} (${gap.size}){active}")
    else:
        lines.append(f"│  Brak FVG")
    lines.append(f"└──────────────────────────┘")

    lines.append(f"")
    lines.append(f"<i>⚠️ Smart Money Concepts — zaawansowana analiza</i>")

    return "\n".join(lines)


def fmt_about():
    ml_info = "✅ Aktywny" if ML_AVAILABLE else "❌ Niedostępny"
    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"ℹ️  <b>O XAUUSD PRO SIGNAL BOT</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🤖 <b>Wersja:</b> 3.0 ML EDITION\n"
        f"🧠 ML Engine: {ml_info}\n\n"
        f"┌── <b>📊 PANELE</b> ───────────────┐\n"
        f"│  🤖 Analiza PRO (ML)\n"
        f"│    → Pełna analiza z ML + SMC\n"
        f"│    → 4 modele ensemble\n"
        f"│    → Scoring kompozytowy\n"
        f"│\n"
        f"│  📊 Pełna Analiza\n"
        f"│    → Kompletny sygnał + SL/TP\n"
        f"│    → 15+ wskaźników\n"
        f"│\n"
        f"│  ⚡ Szybki Sygnał\n"
        f"│    → Kierunek + Entry/SL/TP\n"
        f"│\n"
        f"│  📈 Wskaźniki\n"
        f"│    → RSI, MACD, BB, Stoch, CCI\n"
        f"│    → EMA, ADX, ATR, Ichimoku\n"
        f"│    → Williams %R\n"
        f"│\n"
        f"│  🕯 Wzorce &amp; SMC\n"
        f"│    → 11+ wzorców świecowych\n"
        f"│    → Order Blocks, FVG\n"
        f"│    → Dywergencje RSI/MACD\n"
        f"│\n"
        f"│  📐 Fibonacci\n"
        f"│    → Retracement levels\n"
        f"│    → Dywergencje\n"
        f"│\n"
        f"│  🏗 Struktura Rynku\n"
        f"│    → HH/HL/LH/LL analysis\n"
        f"│    → Break of Structure (BOS)\n"
        f"│    → Order Blocks, FVG\n"
        f"│\n"
        f"│  🔀 Multi-Timeframe\n"
        f"│    → 4 interwały + konsensus\n"
        f"│\n"
        f"│  📉 Trend Panel\n"
        f"│    → 10-pkt checklist + ADX\n"
        f"│\n"
        f"│  🧮 Risk Calculator\n"
        f"│    → Lot size + P/L\n"
        f"│\n"
        f"│  🧠 Panel ML\n"
        f"│    → Predykcja ML Ensemble\n"
        f"│    → Random Forest, GBM, Ridge\n"
        f"│\n"
        f"│  🎓 Trenuj ML\n"
        f"│    → Walk-forward training\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>🛠 TECHNOLOGIE</b> ──────────┐\n"
        f"│  🐍 Python — Bot + ML + Analiza\n"
        f"│  ⚡ C — Szybkie obliczenia\n"
        f"│  🔧 C++ — Feature engineering\n"
        f"│  🌐 Node.js — Real-time monitor\n"
        f"│  🤖 scikit-learn — ML Ensemble\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>🎯 ODCZYT SYGNAŁÓW</b> ──────┐\n"
        f"│  🔥 &gt; 80%  Bardzo silny\n"
        f"│  💪 65-80% Silny\n"
        f"│  📊 50-65% Umiarkowany\n"
        f"│  ⚠️  35-50% Słaby\n"
        f"│  ❄️  &lt; 35%  Brak sygnału\n"
        f"└──────────────────────────┘\n\n"
        f"<i>⚠️ Bot edukacyjny — nie stanowi\nporady inwestycyjnej.</i>"
    )


# ════════════════════════════════════════
#  CALLBACK HANDLER — GŁÓWNE CENTRUM
# ════════════════════════════════════════

async def send_or_edit(query, text, keyboard):
    try:
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    except Exception:
        try:
            await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        except Exception as e:
            logger.error(f"send_or_edit error: {e}")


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

    # ─── HOME ───
    if data == "home":
        await send_or_edit(query, fmt_home(), kb_main())
        return

    # ─── ABOUT ───
    if data == "p_about":
        await send_or_edit(query, fmt_about(), kb_back())
        return

    # ─── PRICE ───
    if data == "p_price":
        price = get_current_price()
        text = fmt_price(price)
        kb = kb_back([[InlineKeyboardButton("🔄 Odśwież cenę", callback_data="p_price")]])
        await send_or_edit(query, text, kb)
        return

    # ─── ML TRAIN ───
    if data == "p_train":
        loading = await query.message.reply_text(
            "⏳ <b>Trenuję model ML...</b>\n"
            "Pobieram dane historyczne i uczę ensemble.\n"
            "To może potrwać 15-30 sekund...",
            parse_mode=ParseMode.HTML,
        )

        results = {}
        for tf in ["15m", "1h"]:
            df = fetch_xauusd(tf)
            if df is not None and len(df) > 60:
                res = train_ml_for_timeframe(df)
                results[tf] = res

        lines = [
            "━━━━━━━━━━━━━━━━━━━━━━━━━━",
            "🎓  <b>TRENING ML ZAKOŃCZONY</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━\n",
        ]

        for tf, res in results.items():
            emoji = "✅" if res.get("success") else "❌"
            lines.append(f"┌── {TF.get(tf, tf)} ────────────────┐")
            if res.get("success"):
                lines.append(f"│  {emoji} Sukces!")
                if res.get("accuracy"):
                    lines.append(f"│  🎯 Accuracy: {res['accuracy']:.1%}")
                if res.get("samples"):
                    lines.append(f"│  📊 Samples: {res['samples']}")
            else:
                lines.append(f"│  {emoji} Błąd: {res.get('error', 'unknown')[:60]}")
            lines.append(f"└──────────────────────────┘\n")

        if not results:
            lines.append("❌ Nie udało się pobrać danych do treningu")

        kb = kb_back([[InlineKeyboardButton("🔄 Trenuj ponownie", callback_data="p_train")]])
        await loading.edit_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    # ─── TF SELECTORS ───
    tf_panels = {
        "p_full": ("sig", "📊 Pełna Analiza"),
        "p_quick": ("qck", "⚡ Szybki Sygnał"),
        "p_indicators": ("ind", "📈 Panel Wskaźników"),
        "p_levels": ("lvl", "🎯 Wsparcia / Opory"),
        "p_trend": ("trnd", "📉 Trend Panel"),
        "p_risk": ("rsk", "🧮 Risk Calculator"),
        "p_pro": ("pro", "🤖 Analiza PRO (ML)"),
        "p_patterns": ("pat", "🕯 Wzorce & SMC"),
        "p_ml": ("mlp", "🧠 Panel ML"),
        "p_fib": ("fib", "📐 Fibonacci"),
        "p_structure": ("str", "🏗 Struktura Rynku"),
    }

    if data in tf_panels:
        pfx, label = tf_panels[data]
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{label}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"⏱  Wybierz interwał czasowy:\n\n"
            f"⚡ <b>1m</b> — Scalping\n"
            f"🔥 <b>5m</b> — Short-term\n"
            f"📊 <b>15m</b> — Intraday\n"
            f"🕐 <b>1h</b> — Swing"
        )
        await send_or_edit(query, text, kb_tf(pfx))
        return

    # ─── MULTI-TF ───
    if data == "p_multi":
        loading = await query.message.reply_text(
            "⏳ Analizuję <b>4 interwały</b> jednocześnie...\n"
            "Pobieram dane z rynku...",
            parse_mode=ParseMode.HTML,
        )
        results = {}
        for tf in ["1m", "5m", "15m", "1h"]:
            _, sig, _ = fetch_and_analyze(tf)
            if sig:
                results[tf] = sig

        text = fmt_multi_tf(results)
        kb = kb_back([
            [InlineKeyboardButton("🔄 Odśwież Multi-TF", callback_data="p_multi")],
        ])
        await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
        return

    # ─── ACTIONS WITH TIMEFRAME (prefix:tf) ───
    if ":" in data:
        prefix, tf = data.split(":", 1)

        if tf not in TF:
            await query.message.reply_text("❌ Nieznany interwał", reply_markup=kb_back())
            return

        loading = await query.message.reply_text(
            f"⏳ <b>{TF[tf]}</b> — Pobieram dane i analizuję...",
            parse_mode=ParseMode.HTML,
        )

        try:
            # ─── PRO ANALYSIS (ML) ───
            if prefix == "pro":
                df, sig, err = fetch_and_analyze_pro(tf)
                if err:
                    await loading.edit_text(err, parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = format_pro_signal(sig, tf)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_pro(tf))
                return

            # ─── ML PANEL ───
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
                        InlineKeyboardButton("🤖 PRO Analiza", callback_data=f"pro:{tf}"),
                        InlineKeyboardButton("📊 Klasyczna", callback_data=f"sig:{tf}"),
                    ],
                    [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
                ])
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

            # ─── PATTERNS & SMC ───
            if prefix == "pat":
                df = fetch_xauusd(tf)
                if df is None or df.empty:
                    await loading.edit_text("❌ Brak danych", parse_mode=ParseMode.HTML, reply_markup=kb_back())
                    return
                text = format_patterns_panel(df)
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb_after_patterns(tf))
                return

            # ─── FIBONACCI ───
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
                    [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
                ])
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

            # ─── MARKET STRUCTURE ───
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
                    [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
                ])
                await loading.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=kb)
                return

            # ─── CLASSIC PANELS ───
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
                    [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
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


# ════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════

def main():
    print("=" * 50)
    print("⚜️  XAUUSD PRO SIGNAL BOT v3.0 — ML EDITION")
    print("=" * 50)
    print(f"🧠 ML Engine: {'✅ Available' if ML_AVAILABLE else '❌ Not available'}")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)

    print("🤖 Bot uruchomiony! Panel interaktywny v3.0 gotowy.")
    print("📊 Panele: PRO ML, Analiza, Wskaźniki, Wzorce, SMC, Fibonacci, Struktura")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
