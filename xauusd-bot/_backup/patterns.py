"""
patterns.py — Zaawansowane rozpoznawanie wzorców świecowych i Price Action
Implementacja w Pythonie (fallback gdy C lib niedostępna)
+ Fibonacci, Harmonic Patterns, Order Blocks, FVG
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class Pattern:
    name: str
    direction: str  # BULL, BEAR, NEUTRAL
    strength: int  # 1-5
    candle_idx: int
    description: str


@dataclass
class FibLevel:
    ratio: float
    price: float
    label: str


# ═══════════════ CANDLESTICK PATTERNS ═══════════════

def detect_candlestick_patterns(df: pd.DataFrame) -> List[Pattern]:
    """Detect all candlestick patterns on the last few candles"""
    patterns = []
    o = df["Open"].astype(float).values
    h = df["High"].astype(float).values
    l = df["Low"].astype(float).values
    c = df["Close"].astype(float).values
    n = len(c)

    if n < 3:
        return patterns

    i = n - 1
    body = abs(c[i] - o[i])
    rng = h[i] - l[i]
    if rng == 0:
        return patterns

    body_ratio = body / rng
    upper_wick = h[i] - max(o[i], c[i])
    lower_wick = min(o[i], c[i]) - l[i]
    is_bull = c[i] > o[i]
    is_bear = c[i] < o[i]

    # === Single candle patterns ===

    # Doji
    if body_ratio < 0.1:
        if upper_wick > rng * 0.3 and lower_wick > rng * 0.3:
            patterns.append(Pattern("Long-Legged Doji", "NEUTRAL", 2, i, "Niezdecydowanie rynku"))
        elif upper_wick > rng * 0.6:
            patterns.append(Pattern("Gravestone Doji", "BEAR", 3, i, "Potencjalne odwrócenie w dół"))
        elif lower_wick > rng * 0.6:
            patterns.append(Pattern("Dragonfly Doji", "BULL", 3, i, "Potencjalne odwrócenie w górę"))
        else:
            patterns.append(Pattern("Doji", "NEUTRAL", 1, i, "Niezdecydowanie"))

    # Marubozu
    if body_ratio > 0.9:
        if is_bull:
            patterns.append(Pattern("Bullish Marubozu", "BULL", 4, i, "Silna dominacja byków"))
        else:
            patterns.append(Pattern("Bearish Marubozu", "BEAR", 4, i, "Silna dominacja niedźwiedzi"))

    # Hammer
    if lower_wick > 2 * body and upper_wick < body * 0.3 and body > 0:
        patterns.append(Pattern("Hammer", "BULL", 3, i, "Odrzucenie niskich cen — bycze"))

    # Shooting Star
    if upper_wick > 2 * body and lower_wick < body * 0.3 and body > 0:
        patterns.append(Pattern("Shooting Star", "BEAR", 3, i, "Odrzucenie wysokich cen — niedźwiedzie"))

    # Spinning Top
    if 0.1 < body_ratio < 0.4 and upper_wick > body and lower_wick > body:
        patterns.append(Pattern("Spinning Top", "NEUTRAL", 1, i, "Niezdecydowanie z wahaniem"))

    # === Two candle patterns ===
    if n >= 2:
        p = n - 2
        p_body = abs(c[p] - o[p])
        p_bull = c[p] > o[p]
        p_bear = c[p] < o[p]

        # Bullish Engulfing
        if p_bear and is_bull and o[i] <= c[p] and c[i] >= o[p]:
            patterns.append(Pattern("Bullish Engulfing", "BULL", 4, i, "Byki pochłaniają niedźwiedzie — silne odwrócenie"))

        # Bearish Engulfing
        if p_bull and is_bear and o[i] >= c[p] and c[i] <= o[p]:
            patterns.append(Pattern("Bearish Engulfing", "BEAR", 4, i, "Niedźwiedzie pochłaniają byki — silne odwrócenie"))

        # Bullish Harami
        if p_bear and is_bull and o[i] >= c[p] and c[i] <= o[p] and body < p_body * 0.5:
            patterns.append(Pattern("Bullish Harami", "BULL", 2, i, "Mały bycze wewnątrz niedźwiedzia"))

        # Bearish Harami
        if p_bull and is_bear and o[i] <= c[p] and c[i] >= o[p] and body < p_body * 0.5:
            patterns.append(Pattern("Bearish Harami", "BEAR", 2, i, "Mała niedźwiedzia wewnątrz byczy"))

        # Piercing Line
        p_mid = (o[p] + c[p]) / 2
        if p_bear and is_bull and o[i] < c[p] and c[i] > p_mid and c[i] < o[p]:
            patterns.append(Pattern("Piercing Line", "BULL", 3, i, "Penetracja powyżej 50% — bycze"))

        # Dark Cloud Cover
        if p_bull and is_bear and o[i] > c[p] and c[i] < p_mid and c[i] > o[p]:
            patterns.append(Pattern("Dark Cloud Cover", "BEAR", 3, i, "Ciemna chmura — niedźwiedzie"))

        # Tweezer Bottom
        if abs(l[i] - l[p]) < rng * 0.02 and p_bear and is_bull:
            patterns.append(Pattern("Tweezer Bottom", "BULL", 3, i, "Podwójne dno — odwrócenie"))

        # Tweezer Top
        if abs(h[i] - h[p]) < rng * 0.02 and p_bull and is_bear:
            patterns.append(Pattern("Tweezer Top", "BEAR", 3, i, "Podwójny szczyt — odwrócenie"))

    # === Three candle patterns ===
    if n >= 3:
        pp = n - 3
        pp_bull = c[pp] > o[pp]
        pp_bear = c[pp] < o[pp]
        m_body = abs(c[p] - o[p])

        # Morning Star
        if pp_bear and m_body < abs(c[pp] - o[pp]) * 0.3 and is_bull and c[i] > (o[pp] + c[pp]) / 2:
            patterns.append(Pattern("Morning Star", "BULL", 5, i, "Gwiazda poranna — silne odwrócenie bycze"))

        # Evening Star
        if pp_bull and m_body < abs(c[pp] - o[pp]) * 0.3 and is_bear and c[i] < (o[pp] + c[pp]) / 2:
            patterns.append(Pattern("Evening Star", "BEAR", 5, i, "Gwiazda wieczorna — silne odwrócenie niedźwiedzie"))

        # Three White Soldiers
        if (pp_bull and c[p] > o[p] and is_bull and
                c[p] > c[pp] and c[i] > c[p] and
                abs(c[pp]-o[pp]) > (h[pp]-l[pp]) * 0.5 and
                abs(c[p]-o[p]) > (h[p]-l[p]) * 0.5 and body > rng * 0.5):
            patterns.append(Pattern("Three White Soldiers", "BULL", 5, i, "Trzy białe żołnierze — silny trend wzrostowy"))

        # Three Black Crows
        if (pp_bear and c[p] < o[p] and is_bear and
                c[p] < c[pp] and c[i] < c[p] and
                abs(c[pp]-o[pp]) > (h[pp]-l[pp]) * 0.5 and
                abs(c[p]-o[p]) > (h[p]-l[p]) * 0.5 and body > rng * 0.5):
            patterns.append(Pattern("Three Black Crows", "BEAR", 5, i, "Trzy czarne wrony — silny trend spadkowy"))

        # Three Inside Up
        if (pp_bear and c[p] > o[p] and o[p] >= c[pp] and c[p] <= o[pp] and
                body < abs(c[pp]-o[pp]) * 0.5 and is_bull and c[i] > o[pp]):
            patterns.append(Pattern("Three Inside Up", "BULL", 4, i, "Trzy wewnątrz w górę"))

        # Three Inside Down
        if (pp_bull and c[p] < o[p] and o[p] <= c[pp] and c[p] >= o[pp] and
                body < abs(c[pp]-o[pp]) * 0.5 and is_bear and c[i] < o[pp]):
            patterns.append(Pattern("Three Inside Down", "BEAR", 4, i, "Trzy wewnątrz w dół"))

    return patterns


# ═══════════════ FIBONACCI RETRACEMENT ═══════════════

def calculate_fibonacci(df: pd.DataFrame, lookback: int = 50) -> Tuple[List[FibLevel], str]:
    """Calculate Fibonacci levels from recent swing high/low"""
    h = df["High"].astype(float).values[-lookback:]
    l = df["Low"].astype(float).values[-lookback:]
    c = df["Close"].astype(float).values[-lookback:]

    swing_high_idx = np.argmax(h)
    swing_low_idx = np.argmin(l)
    swing_high = h[swing_high_idx]
    swing_low = l[swing_low_idx]

    # Determine trend direction
    if swing_high_idx > swing_low_idx:
        trend = "UP"  # Low came first, then high = uptrend
    else:
        trend = "DOWN"

    ratios = [
        (0.0, "0.0%"),
        (0.236, "23.6%"),
        (0.382, "38.2%"),
        (0.5, "50.0%"),
        (0.618, "61.8%"),
        (0.786, "78.6%"),
        (1.0, "100%"),
        (1.272, "127.2%"),
        (1.618, "161.8%"),
    ]

    levels = []
    diff = swing_high - swing_low

    for ratio, label in ratios:
        if trend == "UP":
            price = swing_high - ratio * diff
        else:
            price = swing_low + ratio * diff
        levels.append(FibLevel(ratio=ratio, price=round(price, 2), label=label))

    return levels, trend


# ═══════════════ ORDER BLOCKS (Smart Money) ═══════════════

@dataclass
class OrderBlock:
    type: str  # BULLISH_OB, BEARISH_OB
    high: float
    low: float
    strength: int
    candle_idx: int


def detect_order_blocks(df: pd.DataFrame, lookback: int = 30) -> List[OrderBlock]:
    """Detect order blocks (Smart Money Concept)"""
    blocks = []
    o = df["Open"].astype(float).values
    h = df["High"].astype(float).values
    l = df["Low"].astype(float).values
    c = df["Close"].astype(float).values
    n = len(c)

    start = max(2, n - lookback)
    for i in range(start, n - 1):
        # Bullish Order Block: bearish candle followed by strong bullish move
        if c[i] < o[i]:  # bearish candle
            # Check if next candle(s) broke above
            if i + 1 < n and c[i + 1] > h[i]:
                strength = 1
                if i + 2 < n and c[i + 2] > c[i + 1]:
                    strength = 2
                blocks.append(OrderBlock("BULLISH_OB", h[i], l[i], strength, i))

        # Bearish Order Block: bullish candle followed by strong bearish move
        if c[i] > o[i]:  # bullish candle
            if i + 1 < n and c[i + 1] < l[i]:
                strength = 1
                if i + 2 < n and c[i + 2] < c[i + 1]:
                    strength = 2
                blocks.append(OrderBlock("BEARISH_OB", h[i], l[i], strength, i))

    return blocks


# ═══════════════ FAIR VALUE GAPS (FVG) ═══════════════

@dataclass
class FVG:
    type: str  # BULLISH_FVG, BEARISH_FVG
    high: float
    low: float
    size: float
    candle_idx: int


def detect_fvg(df: pd.DataFrame, lookback: int = 30) -> List[FVG]:
    """Detect Fair Value Gaps"""
    gaps = []
    h = df["High"].astype(float).values
    l = df["Low"].astype(float).values
    c = df["Close"].astype(float).values
    n = len(c)

    start = max(2, n - lookback)
    for i in range(start, n):
        if i < 2:
            continue
        # Bullish FVG: candle[i-2] high < candle[i] low
        if l[i] > h[i - 2]:
            gap_size = l[i] - h[i - 2]
            gaps.append(FVG("BULLISH_FVG", l[i], h[i - 2], round(gap_size, 2), i))
        # Bearish FVG: candle[i-2] low > candle[i] high
        if h[i] < l[i - 2]:
            gap_size = l[i - 2] - h[i]
            gaps.append(FVG("BEARISH_FVG", l[i - 2], h[i], round(gap_size, 2), i))

    return gaps


# ═══════════════ DIVERGENCES ═══════════════

@dataclass
class Divergence:
    type: str  # BULLISH, BEARISH, HIDDEN_BULL, HIDDEN_BEAR
    indicator: str
    description: str


def detect_divergences(df: pd.DataFrame) -> List[Divergence]:
    """Detect regular and hidden divergences with RSI and MACD"""
    from analysis import compute_rsi, compute_macd

    divergences = []
    c = df["Close"].astype(float)
    n = len(c)
    if n < 30:
        return divergences

    rsi = compute_rsi(c, 14).values
    _, _, macd_hist = compute_macd(c)
    macd_h = macd_hist.values

    # Find local lows and highs (last 30 candles)
    window = 3
    price_vals = c.values

    lows = []
    highs = []
    for i in range(n - 25, n - 2):
        if i < window:
            continue
        is_low = all(price_vals[i] <= price_vals[i - j] for j in range(1, window + 1)) and \
                 all(price_vals[i] <= price_vals[i + j] for j in range(1, min(window + 1, n - i)))
        is_high = all(price_vals[i] >= price_vals[i - j] for j in range(1, window + 1)) and \
                  all(price_vals[i] >= price_vals[i + j] for j in range(1, min(window + 1, n - i)))
        if is_low:
            lows.append(i)
        if is_high:
            highs.append(i)

    # Regular Bullish: price lower low, RSI higher low
    if len(lows) >= 2:
        l1, l2 = lows[-2], lows[-1]
        if price_vals[l2] < price_vals[l1] and rsi[l2] > rsi[l1] and not np.isnan(rsi[l1]):
            divergences.append(Divergence("BULLISH", "RSI", f"Cena niższe dno, RSI wyższe dno"))
        if not np.isnan(macd_h[l1]) and not np.isnan(macd_h[l2]):
            if price_vals[l2] < price_vals[l1] and macd_h[l2] > macd_h[l1]:
                divergences.append(Divergence("BULLISH", "MACD", f"Cena niższe dno, MACD wyższe dno"))

    # Regular Bearish: price higher high, RSI lower high
    if len(highs) >= 2:
        h1, h2 = highs[-2], highs[-1]
        if price_vals[h2] > price_vals[h1] and rsi[h2] < rsi[h1] and not np.isnan(rsi[h1]):
            divergences.append(Divergence("BEARISH", "RSI", f"Cena wyższy szczyt, RSI niższy szczyt"))
        if not np.isnan(macd_h[h1]) and not np.isnan(macd_h[h2]):
            if price_vals[h2] > price_vals[h1] and macd_h[h2] < macd_h[h1]:
                divergences.append(Divergence("BEARISH", "MACD", f"Cena wyższy szczyt, MACD niższy"))

    # Hidden Bullish: price higher low, RSI lower low (trend continuation)
    if len(lows) >= 2:
        l1, l2 = lows[-2], lows[-1]
        if price_vals[l2] > price_vals[l1] and rsi[l2] < rsi[l1] and not np.isnan(rsi[l1]):
            divergences.append(Divergence("HIDDEN_BULL", "RSI", "Ukryta bycza — kontynuacja trendu"))

    # Hidden Bearish: price lower high, RSI higher high
    if len(highs) >= 2:
        h1, h2 = highs[-2], highs[-1]
        if price_vals[h2] < price_vals[h1] and rsi[h2] > rsi[h1] and not np.isnan(rsi[h1]):
            divergences.append(Divergence("HIDDEN_BEAR", "RSI", "Ukryta niedźwiedzia — kontynuacja"))

    return divergences


# ═══════════════ MARKET STRUCTURE ═══════════════

def analyze_market_structure(df: pd.DataFrame) -> dict:
    """Analyze market structure: higher highs/lows, BOS, CHoCH"""
    h = df["High"].astype(float).values
    l = df["Low"].astype(float).values
    c = df["Close"].astype(float).values
    n = len(c)

    if n < 20:
        return {"structure": "UNKNOWN", "details": []}

    # Find swing points
    swing_highs = []
    swing_lows = []
    window = 3

    for i in range(window, n - window):
        if all(h[i] >= h[i - j] for j in range(1, window + 1)) and \
           all(h[i] >= h[i + j] for j in range(1, window + 1)):
            swing_highs.append((i, h[i]))
        if all(l[i] <= l[i - j] for j in range(1, window + 1)) and \
           all(l[i] <= l[i + j] for j in range(1, window + 1)):
            swing_lows.append((i, l[i]))

    details = []

    # Check for higher highs, higher lows (uptrend)
    hh_count = 0
    hl_count = 0
    ll_count = 0
    lh_count = 0

    if len(swing_highs) >= 2:
        for j in range(1, len(swing_highs)):
            if swing_highs[j][1] > swing_highs[j-1][1]:
                hh_count += 1
            else:
                lh_count += 1

    if len(swing_lows) >= 2:
        for j in range(1, len(swing_lows)):
            if swing_lows[j][1] > swing_lows[j-1][1]:
                hl_count += 1
            else:
                ll_count += 1

    # Break of Structure (BOS)
    bos = None
    if len(swing_highs) >= 2 and len(swing_lows) >= 1:
        last_sh = swing_highs[-1][1]
        prev_sh = swing_highs[-2][1]
        if c[-1] > last_sh and last_sh > prev_sh:
            bos = "BULLISH_BOS"
            details.append("🟢 Break of Structure w górę")
        elif c[-1] < swing_lows[-1][1] and len(swing_lows) >= 2:
            if swing_lows[-1][1] < swing_lows[-2][1]:
                bos = "BEARISH_BOS"
                details.append("🔴 Break of Structure w dół")

    # Determine structure
    if hh_count > lh_count and hl_count > ll_count:
        structure = "UPTREND"
        details.append(f"📈 HH: {hh_count}, HL: {hl_count}")
    elif lh_count > hh_count and ll_count > hl_count:
        structure = "DOWNTREND"
        details.append(f"📉 LH: {lh_count}, LL: {ll_count}")
    else:
        structure = "RANGING"
        details.append(f"➡️ Konsolidacja (HH:{hh_count} LH:{lh_count} HL:{hl_count} LL:{ll_count})")

    return {
        "structure": structure,
        "bos": bos,
        "swing_highs": [(i, round(v, 2)) for i, v in swing_highs[-5:]],
        "swing_lows": [(i, round(v, 2)) for i, v in swing_lows[-5:]],
        "details": details,
        "hh": hh_count, "hl": hl_count, "lh": lh_count, "ll": ll_count,
    }
