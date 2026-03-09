"""
XAUUSD PRO SIGNAL BOT v2.0 — Telegram
Zaawansowany panel analizy technicznej złota (XAUUSD)
Sterowanie wyłącznie przyciskami — rozbudowane interaktywne menu
"""

import asyncio
import logging
from datetime import datetime

import pandas as pd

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
            InlineKeyboardButton("💰 Cena Live", callback_data="p_price"),
            InlineKeyboardButton("🧮 Risk Calc", callback_data="p_risk"),
        ],
        [InlineKeyboardButton("ℹ️ O Bocie", callback_data="p_about")],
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
            InlineKeyboardButton("📈 Wskaźniki", callback_data=f"ind:{tf}"),
        ],
        [
            InlineKeyboardButton("🎯 S/R Poziomy", callback_data=f"lvl:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [
            InlineKeyboardButton("🧮 Risk Calc", callback_data=f"rsk:{tf}"),
            InlineKeyboardButton("🔀 Multi-TF", callback_data="p_multi"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_ind(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("📊 Pełna Analiza", callback_data=f"sig:{tf}"),
        ],
        [
            InlineKeyboardButton("🎯 S/R Poziomy", callback_data=f"lvl:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_levels(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"lvl:{tf}"),
            InlineKeyboardButton("📊 Pełna Analiza", callback_data=f"sig:{tf}"),
        ],
        [
            InlineKeyboardButton("📈 Wskaźniki", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("📉 Trend", callback_data=f"trnd:{tf}"),
        ],
        [InlineKeyboardButton("🔙 Menu Główne", callback_data="home")],
    ])


def kb_after_trend(tf):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Odśwież", callback_data=f"trnd:{tf}"),
            InlineKeyboardButton("📊 Pełna Analiza", callback_data=f"sig:{tf}"),
        ],
        [
            InlineKeyboardButton("📈 Wskaźniki", callback_data=f"ind:{tf}"),
            InlineKeyboardButton("🎯 S/R Poziomy", callback_data=f"lvl:{tf}"),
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


# ═══════════════ MESSAGE FORMATTERS ═══════════════

def fmt_home():
    return (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "⚜️  <b>XAUUSD PRO SIGNAL BOT</b>  ⚜️\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "🏆 Zaawansowana analiza techniczna\n"
        "rynku złota w czasie rzeczywistym\n\n"
        "┌─────────────────────────┐\n"
        "│  <b>9 wskaźników</b> technicznych   │\n"
        "│  <b>4 interwały</b> czasowe          │\n"
        "│  <b>Pivot Points</b> &amp; S/R         │\n"
        "│  <b>Multi-TF</b> porównanie        │\n"
        "│  <b>Risk Calculator</b>               │\n"
        "└─────────────────────────┘\n\n"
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
        #
        f"┌── 💰 <b>RYNEK</b> ──────────────┐\n"
        f"│  Cena:    <b>${price:.2f}</b>\n"
        f"│  High:    ${high_d:.2f}\n"
        f"│  Low:     ${low_d:.2f}\n"
        f"│  Spread:  ${spread:.2f}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── {dir_icon(sig.direction)} <b>SYGNAŁ</b> ─────────────┐\n"
        f"│  {dir_label(sig.direction)}\n"
        f"│  Siła: [{bar(sig.strength)}] {sig.strength}%\n"
        f"│  {strength_label(sig.strength)}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── 🎯 <b>POZIOMY WEJŚCIA</b> ─────┐\n"
        f"│  ▶️ Entry:     <b>${sig.entry:.2f}</b>\n"
        f"│  🛑 Stop Loss: <b>${sig.stop_loss:.2f}</b>\n"
        f"│  ✅ TP1:       <b>${sig.take_profit_1:.2f}</b>\n"
        f"│  ✅ TP2:       <b>${sig.take_profit_2:.2f}</b>\n"
        f"│  ✅ TP3:       <b>${sig.take_profit_3:.2f}</b>\n"
        f"│  R:R  1:1 / 1:2 / 1:3\n"
        f"└──────────────────────────┘\n\n"
        #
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
        #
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

    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📈  <b>PANEL WSKAŹNIKÓW — XAUUSD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕐 {TF.get(tf,tf)}  ·  💰 ${price:.2f}\n"
        f"📅 {now_str()}\n\n"
        #
        f"┌── <b>📊 RSI</b> ──────────────────┐\n"
        f"│  RSI(14): <b>{rsi_v:.2f}</b>  {rsi_emoji(rsi_v)}\n"
        f"│  RSI(6):  <b>{rsi6:.2f}</b>\n"
        f"│  [{bar(rsi_v)}]\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>📉 MACD (12,26,9)</b> ───────┐\n"
        f"│  Linia:     <b>{ml_v:.4f}</b>\n"
        f"│  Sygnał:    <b>{ms_v:.4f}</b>\n"
        f"│  Histogram: <b>{mh_v:.4f}</b> {macd_dir}\n"
        f"│  Momentum:  {macd_mom}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>🎵 Bollinger Bands (20,2)</b> ┐\n"
        f"│  Górne:   ${bu_v:.2f}\n"
        f"│  Środek:  ${bm_v:.2f}\n"
        f"│  Dolne:   ${bl_v:.2f}\n"
        f"│  Szerokość: ${bb_width:.2f}\n"
        f"│  Pozycja: {'Przy górnym 🔴' if price > bu_v else 'Przy dolnym 🟢' if price < bl_v else 'W środku ⚪'}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>🔄 Stochastic (14,3)</b> ────┐\n"
        f"│  %K: <b>{sk_v:.2f}</b>   %D: <b>{sd_v:.2f}</b>\n"
        f"│  {'🟢 Wyprzedanie' if sk_v < 20 else '🔴 Wykupienie' if sk_v > 80 else '⚪ Neutralny'}\n"
        f"│  Cross: {'%K > %D 📈' if sk_v > sd_v else '%K < %D 📉'}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>📏 Średnie Kroczące</b> ──────┐\n"
        f"│  EMA 9:   ${e9:.2f}  {'📈' if price > e9 else '📉'}\n"
        f"│  EMA 21:  ${e21:.2f}  {'📈' if price > e21 else '📉'}\n"
        f"│  EMA 50:  ${e50:.2f}  {'📈' if price > e50 else '📉'}\n"
        f"│  SMA 20:  ${s20:.2f}  {'📈' if price > s20 else '📉'}\n"
        f"│  Układ: {'Bycza piramida 🟢' if e9 > e21 > e50 else 'Niedźwiedzia 🔴' if e9 < e21 < e50 else 'Mieszany ⚪'}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>💹 ADX (14)</b> ─────────────┐\n"
        f"│  ADX: <b>{adx_v:.2f}</b>  {adx_label(adx_v)}\n"
        f"│  +DI: {pdi_v:.2f}   -DI: {mdi_v:.2f}\n"
        f"│  {'+DI 📈 Byki dominują' if pdi_v > mdi_v else '-DI 📉 Niedźwiedzie'}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>📐 ATR (14)</b> ─────────────┐\n"
        f"│  ATR: <b>${atr_v:.2f}</b>\n"
        f"│  {'🔥 Wysoka zmienność' if atr_v > 15 else '📊 Normalna' if atr_v > 8 else '❄️ Niska zmienność'}\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>☁️ Ichimoku</b> ─────────────┐\n"
        f"│  Tenkan:  ${tk_v:.2f}\n"
        f"│  Kijun:   ${kj_v:.2f}\n"
        f"│  {'Tenkan > Kijun 📈' if tk_v > kj_v else 'Tenkan < Kijun 📉'}\n"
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
        #
        f"┌── <b>🧭 OGÓLNY TREND</b> ─────────┐\n"
        f"│  {overall}\n"
        f"│\n"
        f"│  Byczo:  [{bar(bull_pct)}] {bull_pct}%\n"
        f"│  Niedź:  [{bar(bear_pct)}] {bear_pct}%\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>✅ CHECKLIST TRENDU</b> ──────┐\n"
        f"{lines}"
        f"│\n"
        f"│  Wynik: {bull_pts}/{len(checks)} byczo\n"
        f"└──────────────────────────┘\n\n"
        #
        f"┌── <b>💹 SIŁA TRENDU — ADX</b> ─────┐\n"
        f"│  ADX: <b>{adx_v:.2f}</b>  {adx_label(adx_v)}\n"
        f"│  [{bar(adx_v)}]\n"
        f"│  +DI: {pdi_v:.2f}   -DI: {mdi_v:.2f}\n"
        f"└──────────────────────────┘\n\n"
        #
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
        f"│  TP1: ${sig.take_profit_1:.2f} (R:R 1:1)\n"
        f"│  TP2: ${sig.take_profit_2:.2f} (R:R 1:2)\n"
        f"│  TP3: ${sig.take_profit_3:.2f} (R:R 1:3)\n"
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


def fmt_about():
    return (
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"ℹ️  <b>O XAUUSD PRO SIGNAL BOT</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🤖 <b>Wersja:</b> 2.0 PRO\n\n"
        f"┌── <b>📊 PANELE</b> ───────────────┐\n"
        f"│  📊 Pełna Analiza\n"
        f"│    → Kompletny sygnał + SL/TP\n"
        f"│    → Wszystkie wskaźniki\n"
        f"│\n"
        f"│  ⚡ Szybki Sygnał\n"
        f"│    → Kierunek + Entry/SL/TP\n"
        f"│\n"
        f"│  📈 Wskaźniki\n"
        f"│    → RSI, MACD, BB, Stoch\n"
        f"│    → EMA, ADX, ATR, Ichimoku\n"
        f"│\n"
        f"│  🎯 S/R Poziomy\n"
        f"│    → Pivot Points + dyn. S/R\n"
        f"│\n"
        f"│  🔀 Multi-Timeframe\n"
        f"│    → 4 interwały + konsensus\n"
        f"│\n"
        f"│  📉 Trend Panel\n"
        f"│    → 8-pkt checklist + ADX\n"
        f"│\n"
        f"│  🧮 Risk Calculator\n"
        f"│    → Lot size + P/L\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>⏱ INTERWAŁY</b> ────────────┐\n"
        f"│  ⚡ 1m  — Scalping\n"
        f"│  🔥 5m  — Short-term\n"
        f"│  📊 15m — Intraday\n"
        f"│  🕐 1h  — Swing\n"
        f"└──────────────────────────┘\n\n"
        f"┌── <b>🎯 ODCZYT SYGNAŁÓW</b> ──────┐\n"
        f"│  🔥 > 80%  Bardzo silny\n"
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
        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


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

    # ─── TF SELECTORS ───
    if data in ("p_full", "p_quick", "p_indicators", "p_levels", "p_trend", "p_risk"):
        prefix_map = {
            "p_full": "sig", "p_quick": "qck", "p_indicators": "ind",
            "p_levels": "lvl", "p_trend": "trnd", "p_risk": "rsk",
        }
        label_map = {
            "sig": "📊 Pełna Analiza", "qck": "⚡ Szybki Sygnał",
            "ind": "📈 Panel Wskaźników", "lvl": "🎯 Wsparcia / Opory",
            "trnd": "📉 Trend Panel", "rsk": "🧮 Risk Calculator",
        }
        pfx = prefix_map[data]
        text = (
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{label_map[pfx]}\n"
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
        kb = kb_back([[InlineKeyboardButton("🔄 Odśwież Multi-TF", callback_data="p_multi")]])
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
    print("⚜️  XAUUSD PRO SIGNAL BOT v2.0 — START")
    print("=" * 50)

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)

    print("🤖 Bot uruchomiony! Panel interaktywny gotowy.")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
