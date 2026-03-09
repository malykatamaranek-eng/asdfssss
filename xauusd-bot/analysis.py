"""
Modul analizy technicznej XAUUSD v4.0
--------------------------------------
Wskazniki: RSI, MACD, BB, EMA, SMA, Stochastic, ATR, ADX, Ichimoku
Zaawansowane: RSI Divergence, Volume Profile, S/R Levels, Trend Filter
Generuje sygnaly BUY / SELL / NEUTRAL z ocena sily sygnalu
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Signal:
    direction: str  # BUY, SELL, NEUTRAL
    strength: int  # 0-100
    entry: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    take_profit_3: float
    indicators: dict = field(default_factory=dict)
    summary: str = ""


def compute_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period).mean()
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def compute_macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = series.ewm(span=fast, adjust=False).mean()
    ema_slow = series.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def compute_bollinger_bands(series: pd.Series, period: int = 20, std_dev: float = 2.0):
    sma = series.rolling(window=period).mean()
    std = series.rolling(window=period).std()
    upper = sma + std_dev * std
    lower = sma - std_dev * std
    return upper, sma, lower


def compute_stochastic(high: pd.Series, low: pd.Series, close: pd.Series,
                        k_period: int = 14, d_period: int = 3):
    lowest_low = low.rolling(window=k_period).min()
    highest_high = high.rolling(window=k_period).max()
    k = 100 * (close - lowest_low) / (highest_high - lowest_low)
    d = k.rolling(window=d_period).mean()
    return k, d


def compute_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    tr1 = high - low
    tr2 = abs(high - close.shift(1))
    tr3 = abs(low - close.shift(1))
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(window=period).mean()


def compute_adx(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    plus_dm = high.diff()
    minus_dm = -low.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0.0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0.0)

    atr = compute_atr(high, low, close, period)
    plus_di = 100 * (plus_dm.rolling(window=period).mean() / atr)
    minus_di = 100 * (minus_dm.rolling(window=period).mean() / atr)

    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
    adx = dx.rolling(window=period).mean()
    return adx, plus_di, minus_di


def compute_ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def compute_sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(window=period).mean()


def compute_ichimoku(high: pd.Series, low: pd.Series, tenkan: int = 9, kijun: int = 26, senkou_b: int = 52):
    tenkan_sen = (high.rolling(window=tenkan).max() + low.rolling(window=tenkan).min()) / 2
    kijun_sen = (high.rolling(window=kijun).max() + low.rolling(window=kijun).min()) / 2
    senkou_a = ((tenkan_sen + kijun_sen) / 2).shift(kijun)
    senkou_b_line = ((high.rolling(window=senkou_b).max() + low.rolling(window=senkou_b).min()) / 2).shift(kijun)
    chikou = high.shift(-kijun)
    return tenkan_sen, kijun_sen, senkou_a, senkou_b_line, chikou


# ═══════════════════════════════════════════════════
# ADVANCED: RSI Divergence, S/R, Volume Profile
# ═══════════════════════════════════════════════════

def detect_rsi_divergence(close: pd.Series, rsi: pd.Series, lookback: int = 20) -> str:
    """
    Detect bullish/bearish RSI divergence.
    Bullish: price makes lower low, RSI makes higher low
    Bearish: price makes higher high, RSI makes lower high
    Returns: 'bullish', 'bearish', or 'none'
    """
    if len(close) < lookback + 5 or len(rsi) < lookback + 5:
        return "none"

    c = close.values
    r = rsi.values

    # Find two recent swing lows in price
    half = lookback // 2
    c_recent = c[-half:]
    c_earlier = c[-(lookback):-half]
    r_recent = r[-half:]
    r_earlier = r[-(lookback):-half]

    price_low_recent = float(np.min(c_recent))
    price_low_earlier = float(np.min(c_earlier))
    rsi_at_low_recent = float(r_recent[np.argmin(c_recent)])
    rsi_at_low_earlier = float(r_earlier[np.argmin(c_earlier)])

    price_high_recent = float(np.max(c_recent))
    price_high_earlier = float(np.max(c_earlier))
    rsi_at_high_recent = float(r_recent[np.argmax(c_recent)])
    rsi_at_high_earlier = float(r_earlier[np.argmax(c_earlier)])

    # Bullish divergence: lower low in price + higher low in RSI
    if price_low_recent < price_low_earlier and rsi_at_low_recent > rsi_at_low_earlier + 2:
        return "bullish"

    # Bearish divergence: higher high in price + lower high in RSI
    if price_high_recent > price_high_earlier and rsi_at_high_recent < rsi_at_high_earlier - 2:
        return "bearish"

    return "none"


def find_support_resistance(high: pd.Series, low: pd.Series, close: pd.Series,
                              lookback: int = 50) -> dict:
    """
    Find key S/R levels from recent price action using pivot points clustering.
    Returns dict with 'support' and 'resistance' lists.
    """
    h = high.values[-lookback:]
    l = low.values[-lookback:]
    c = close.values[-lookback:]
    current = float(c[-1])

    # Collect swing highs and lows
    swing_highs = []
    swing_lows = []
    for i in range(2, len(h) - 2):
        if h[i] > h[i-1] and h[i] > h[i-2] and h[i] > h[i+1] and h[i] > h[i+2]:
            swing_highs.append(float(h[i]))
        if l[i] < l[i-1] and l[i] < l[i-2] and l[i] < l[i+1] and l[i] < l[i+2]:
            swing_lows.append(float(l[i]))

    # Cluster nearby levels (within 0.15% ATR)
    atr_approx = float(np.mean(h - l)) * 2
    support = _cluster_levels([lv for lv in swing_lows if lv < current], atr_approx)
    resistance = _cluster_levels([lv for lv in swing_highs if lv > current], atr_approx)

    # Sort: support descending (closest first), resistance ascending
    support.sort(reverse=True)
    resistance.sort()

    return {"support": support[:3], "resistance": resistance[:3]}


def _cluster_levels(levels: list, threshold: float) -> list:
    """Cluster nearby price levels into single levels."""
    if not levels:
        return []
    levels = sorted(levels)
    clusters = [[levels[0]]]
    for lv in levels[1:]:
        if lv - clusters[-1][-1] < threshold:
            clusters[-1].append(lv)
        else:
            clusters.append([lv])
    return [round(np.mean(c), 2) for c in clusters]


def volume_confirmation(volume: pd.Series, lookback: int = 20) -> float:
    """
    Returns volume ratio: current vs average.
    > 1.5 = strong confirmation, < 0.7 = weak/suspect signal
    """
    if len(volume) < lookback + 1:
        return 1.0
    avg_vol = float(volume.iloc[-(lookback+1):-1].mean())
    curr_vol = float(volume.iloc[-1])
    if avg_vol <= 0:
        return 1.0
    return round(curr_vol / avg_vol, 2)


def compute_vwap(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series) -> pd.Series:
    typical_price = (high + low + close) / 3
    cumulative_tp_vol = (typical_price * volume).cumsum()
    cumulative_vol = volume.cumsum()
    return cumulative_tp_vol / cumulative_vol


def compute_pivot_points(high: float, low: float, close: float):
    pivot = (high + low + close) / 3
    s1 = 2 * pivot - high
    r1 = 2 * pivot - low
    s2 = pivot - (high - low)
    r2 = pivot + (high - low)
    s3 = low - 2 * (high - pivot)
    r3 = high + 2 * (pivot - low)
    return {
        "pivot": round(pivot, 2),
        "R1": round(r1, 2), "R2": round(r2, 2), "R3": round(r3, 2),
        "S1": round(s1, 2), "S2": round(s2, 2), "S3": round(s3, 2),
    }


def analyze(df: pd.DataFrame, pair: str = "XAUUSD") -> Optional[Signal]:
    """
    Przeprowadza pełną analizę techniczną i generuje sygnał.
    pair: 'XAUUSD' lub 'BTCUSD' — dostosowuje progi ATR.
    DataFrame musi mieć kolumny: Open, High, Low, Close, Volume
    """
    if df is None or len(df) < 60:
        return None

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    volume = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series([1] * len(df))

    current_price = float(close.iloc[-1])
    prev_price = float(close.iloc[-2])

    # Pair-specific ATR floor
    min_atr = 5.0 if pair == "XAUUSD" else 50.0  # gold ~$5, BTC ~$200-2000

    # ========== INDICATORS (z NaN safety) ==========
    def _safe(val, default=50.0):
        v = float(val)
        return default if (np.isnan(v) or np.isinf(v)) else v

    rsi = compute_rsi(close, 14)
    rsi_val = _safe(rsi.iloc[-1], 50.0)

    macd_line, macd_signal, macd_hist = compute_macd(close)
    macd_val = _safe(macd_line.iloc[-1], 0.0)
    macd_sig_val = _safe(macd_signal.iloc[-1], 0.0)
    macd_hist_val = _safe(macd_hist.iloc[-1], 0.0)
    macd_hist_prev = _safe(macd_hist.iloc[-2], 0.0)

    bb_upper, bb_mid, bb_lower = compute_bollinger_bands(close)
    bb_upper_val = _safe(bb_upper.iloc[-1], current_price + 10)
    bb_mid_val = _safe(bb_mid.iloc[-1], current_price)
    bb_lower_val = _safe(bb_lower.iloc[-1], current_price - 10)

    stoch_k, stoch_d = compute_stochastic(high, low, close)
    stoch_k_val = _safe(stoch_k.iloc[-1], 50.0)
    stoch_d_val = _safe(stoch_d.iloc[-1], 50.0)

    atr = compute_atr(high, low, close, 14)
    atr_val = _safe(atr.iloc[-1], min_atr)
    if atr_val < min_atr:
        atr_val = min_atr

    adx, plus_di, minus_di = compute_adx(high, low, close, 14)
    adx_val = _safe(adx.iloc[-1], 20.0)
    plus_di_val = _safe(plus_di.iloc[-1], 25.0)
    minus_di_val = _safe(minus_di.iloc[-1], 25.0)

    ema_9 = _safe(compute_ema(close, 9).iloc[-1], current_price)
    ema_21 = _safe(compute_ema(close, 21).iloc[-1], current_price)
    ema_50 = _safe(compute_ema(close, 50).iloc[-1], current_price)
    sma_200 = _safe(compute_sma(close, 200).iloc[-1], current_price) if len(close) >= 200 else _safe(compute_sma(close, 100).iloc[-1], current_price) if len(close) >= 100 else current_price

    tenkan, kijun, senkou_a, senkou_b_line, chikou = compute_ichimoku(high, low)
    tenkan_val = _safe(tenkan.iloc[-1], current_price)
    kijun_val = _safe(kijun.iloc[-1], current_price)

    pivot_data = compute_pivot_points(float(high.iloc[-1]), float(low.iloc[-1]), current_price)

    # ========== MOMENTUM & PRICE ACTION ==========
    # Rate of Change (momentum)
    roc_3 = (current_price - float(close.iloc[-4])) / float(close.iloc[-4]) * 100 if len(close) > 4 else 0
    roc_5 = (current_price - float(close.iloc[-6])) / float(close.iloc[-6]) * 100 if len(close) > 6 else 0

    # Recent high/low analysis (20 bars)
    lookback = min(20, len(df) - 1)
    recent_high = float(high.tail(lookback).max())
    recent_low = float(low.tail(lookback).min())
    pct_from_high = (recent_high - current_price) / recent_high * 100 if recent_high > 0 else 0
    pct_from_low = (current_price - recent_low) / recent_low * 100 if recent_low > 0 else 0

    # Price distance from EMA (mean-reversion pressure)
    ema_21_dist_pct = (current_price - ema_21) / ema_21 * 100 if ema_21 > 0 else 0

    # Candle pressure — count bearish/bullish candles in last 5 bars
    last_n = min(5, len(df) - 1)
    recent_closes = close.tail(last_n + 1)
    recent_opens = df["Open"].astype(float).tail(last_n + 1)
    bearish_candles = sum(1 for i in range(-last_n, 0) if float(recent_closes.iloc[i]) < float(recent_opens.iloc[i]))
    bullish_candles = last_n - bearish_candles

    # RSI momentum (direction of RSI change)
    rsi_prev = float(rsi.iloc[-2]) if len(rsi) > 1 else rsi_val
    rsi_prev2 = float(rsi.iloc[-3]) if len(rsi) > 2 else rsi_prev
    rsi_falling = rsi_val < rsi_prev < rsi_prev2
    rsi_rising = rsi_val > rsi_prev > rsi_prev2

    # MACD histogram momentum (accelerating or decelerating)
    macd_hist_prev2 = float(macd_hist.iloc[-3]) if len(macd_hist) > 2 else macd_hist_prev
    macd_accel = macd_hist_val - macd_hist_prev
    macd_accel_prev = macd_hist_prev - macd_hist_prev2

    # Stochastic previous values for crossover detection
    stoch_k_prev = float(stoch_k.iloc[-2]) if len(stoch_k) > 1 else stoch_k_val
    stoch_d_prev = float(stoch_d.iloc[-2]) if len(stoch_d) > 1 else stoch_d_val

    # ========== ADVANCED ANALYSIS (v4.0) ==========
    rsi_divergence = detect_rsi_divergence(close, rsi, lookback=20)

    sr_levels = find_support_resistance(high, low, close, lookback=50)
    nearest_support = sr_levels["support"][0] if sr_levels["support"] else current_price - atr_val * 3
    nearest_resistance = sr_levels["resistance"][0] if sr_levels["resistance"] else current_price + atr_val * 3

    vol_ratio = volume_confirmation(volume, lookback=20)

    # Trend filter: EMA alignment + ADX
    strong_uptrend = ema_9 > ema_21 > ema_50 and adx_val > 25 and plus_di_val > minus_di_val
    strong_downtrend = ema_9 < ema_21 < ema_50 and adx_val > 25 and minus_di_val > plus_di_val
    moderate_uptrend = ema_9 > ema_21 and current_price > sma_200
    moderate_downtrend = ema_9 < ema_21 and current_price < sma_200

    # ========== SCORING SYSTEM (v4.0 — multi-confirmation) ==========
    buy_score = 0
    sell_score = 0
    total_weight = 0

    # --- LEADING INDICATORS ---

    # 1. RSI (waga 12) — symetryczne progi
    w = 12
    total_weight += w
    if rsi_val < 20:
        buy_score += w
    elif rsi_val < 25:
        buy_score += w * 0.85
    elif rsi_val < 30:
        buy_score += w * 0.7
    elif rsi_val < 35 and rsi_rising:
        buy_score += w * 0.4
    elif rsi_val < 40 and rsi_rising:
        buy_score += w * 0.2
    elif rsi_val > 80:
        sell_score += w
    elif rsi_val > 75:
        sell_score += w * 0.85
    elif rsi_val > 70:
        sell_score += w * 0.7
    elif rsi_val > 65 and rsi_falling:
        sell_score += w * 0.4
    elif rsi_val > 60 and rsi_falling:
        sell_score += w * 0.2

    # 2. RSI Divergence (waga 10) — silny sygnał odwrócenia
    w = 10
    total_weight += w
    if rsi_divergence == "bullish":
        buy_score += w
    elif rsi_divergence == "bearish":
        sell_score += w

    # 3. Stochastic (waga 12)
    w = 12
    total_weight += w
    stoch_cross_down = stoch_k_val < stoch_d_val and stoch_k_prev >= stoch_d_prev
    stoch_cross_up = stoch_k_val > stoch_d_val and stoch_k_prev <= stoch_d_prev
    if stoch_k_val > 90:
        sell_score += w
    elif stoch_k_val > 80 and stoch_cross_down:
        sell_score += w
    elif stoch_k_val > 80:
        sell_score += w * 0.7
    elif stoch_k_val > 75 and stoch_k_val < stoch_d_val:
        sell_score += w * 0.4
    elif stoch_k_val < 10:
        buy_score += w
    elif stoch_k_val < 20 and stoch_cross_up:
        buy_score += w
    elif stoch_k_val < 20:
        buy_score += w * 0.7
    elif stoch_k_val < 25 and stoch_k_val > stoch_d_val:
        buy_score += w * 0.4

    # 4. Bollinger Bands (waga 8)
    w = 8
    total_weight += w
    bb_range = bb_upper_val - bb_lower_val if (bb_upper_val - bb_lower_val) > 0 else 1
    bb_position = (current_price - bb_lower_val) / bb_range
    if bb_position >= 1.05:
        sell_score += w
    elif bb_position >= 0.95:
        sell_score += w * 0.75
    elif bb_position >= 0.85:
        sell_score += w * 0.4
    elif bb_position <= -0.05:
        buy_score += w
    elif bb_position <= 0.05:
        buy_score += w * 0.75
    elif bb_position <= 0.15:
        buy_score += w * 0.4

    # 5. Mean Reversion — odległość od EMA21 (waga 6)
    w = 6
    total_weight += w
    if ema_21_dist_pct > 0.5:
        sell_score += w
    elif ema_21_dist_pct > 0.35:
        sell_score += w * 0.6
    elif ema_21_dist_pct > 0.25:
        sell_score += w * 0.25
    elif ema_21_dist_pct < -0.5:
        buy_score += w
    elif ema_21_dist_pct < -0.35:
        buy_score += w * 0.6
    elif ema_21_dist_pct < -0.25:
        buy_score += w * 0.25

    # --- MOMENTUM ---

    # 6. MACD (waga 10)
    w = 10
    total_weight += w
    macd_decel_sell = macd_accel < 0 and macd_accel_prev < 0
    macd_decel_buy = macd_accel > 0 and macd_accel_prev > 0
    if macd_val > macd_sig_val and macd_hist_val > macd_hist_prev:
        buy_score += w
    elif macd_val > macd_sig_val and macd_decel_sell:
        buy_score += w * 0.15
    elif macd_val > macd_sig_val:
        buy_score += w * 0.5
    elif macd_val < macd_sig_val and macd_hist_val < macd_hist_prev:
        sell_score += w
    elif macd_val < macd_sig_val and macd_decel_buy:
        sell_score += w * 0.15
    elif macd_val < macd_sig_val:
        sell_score += w * 0.5

    # 7. ROC Momentum (waga 8)
    w = 8
    total_weight += w
    if roc_3 < -0.12 and roc_5 < -0.08:
        sell_score += w
    elif roc_3 < -0.06:
        sell_score += w * 0.6
    elif roc_3 < -0.02:
        sell_score += w * 0.25
    elif roc_3 > 0.12 and roc_5 > 0.08:
        buy_score += w
    elif roc_3 > 0.06:
        buy_score += w * 0.6
    elif roc_3 > 0.02:
        buy_score += w * 0.25

    # --- STRUCTURE ---

    # 8. Support / Resistance proximity (waga 10)
    w = 10
    total_weight += w
    dist_to_support = (current_price - nearest_support) / atr_val if atr_val > 0 else 5
    dist_to_resistance = (nearest_resistance - current_price) / atr_val if atr_val > 0 else 5
    if dist_to_support < 0.8:      # very near support
        buy_score += w
    elif dist_to_support < 1.5:
        buy_score += w * 0.6
    elif dist_to_support < 2.5:
        buy_score += w * 0.2
    if dist_to_resistance < 0.8:   # very near resistance
        sell_score += w
    elif dist_to_resistance < 1.5:
        sell_score += w * 0.6
    elif dist_to_resistance < 2.5:
        sell_score += w * 0.2

    # 9. EMA Cross (waga 5)
    w = 5
    total_weight += w
    if ema_9 > ema_21 > ema_50:
        buy_score += w
    elif ema_9 > ema_21:
        buy_score += w * 0.5
    elif ema_9 < ema_21 < ema_50:
        sell_score += w
    elif ema_9 < ema_21:
        sell_score += w * 0.5

    # 10. SMA 200 (waga 3)
    w = 3
    total_weight += w
    if current_price > sma_200:
        buy_score += w
    else:
        sell_score += w

    # 11. ADX + DI (waga 5)
    w = 5
    total_weight += w
    if adx_val > 25:
        if plus_di_val > minus_di_val:
            buy_score += w
        else:
            sell_score += w

    # 12. Ichimoku (waga 3)
    w = 3
    total_weight += w
    if tenkan_val > kijun_val:
        buy_score += w
    elif tenkan_val < kijun_val:
        sell_score += w

    # 13. Presja świecowa (waga 3)
    w = 3
    total_weight += w
    if bearish_candles >= 4:
        sell_score += w
    elif bearish_candles >= 3:
        sell_score += w * 0.6
    elif bullish_candles >= 4:
        buy_score += w
    elif bullish_candles >= 3:
        buy_score += w * 0.6

    # --- CONVERGENCE BONUS (waga 12) ---
    sell_signals = 0
    buy_signals = 0
    if rsi_val > 70: sell_signals += 1
    if rsi_val < 30: buy_signals += 1
    if stoch_k_val > 80: sell_signals += 1
    if stoch_k_val < 20: buy_signals += 1
    if bb_position > 0.9: sell_signals += 1
    if bb_position < 0.1: buy_signals += 1
    if ema_21_dist_pct > 0.35: sell_signals += 1
    if ema_21_dist_pct < -0.35: buy_signals += 1
    if macd_val < macd_sig_val and macd_hist_val < macd_hist_prev: sell_signals += 1
    if macd_val > macd_sig_val and macd_hist_val > macd_hist_prev: buy_signals += 1
    if rsi_divergence == "bearish": sell_signals += 1
    if rsi_divergence == "bullish": buy_signals += 1

    w = 12
    total_weight += w
    if sell_signals >= 5:
        sell_score += w
    elif sell_signals >= 4:
        sell_score += w * 0.8
    elif sell_signals >= 3:
        sell_score += w * 0.5
    elif sell_signals >= 2:
        sell_score += w * 0.15
    if buy_signals >= 5:
        buy_score += w
    elif buy_signals >= 4:
        buy_score += w * 0.8
    elif buy_signals >= 3:
        buy_score += w * 0.5
    elif buy_signals >= 2:
        buy_score += w * 0.15

    # ========== VOLUME MODIFIER ==========
    # Volume doesn't add score — it amplifies or dampens existing score
    if vol_ratio > 1.8:
        vol_mult = 1.15  # strong volume = amplify signal by 15%
    elif vol_ratio > 1.3:
        vol_mult = 1.08
    elif vol_ratio < 0.5:
        vol_mult = 0.80  # very low volume = dampen signal by 20%
    elif vol_ratio < 0.7:
        vol_mult = 0.90
    else:
        vol_mult = 1.0

    buy_score *= vol_mult
    sell_score *= vol_mult

    # ========== TREND FILTER ==========
    # Penalize counter-trend signals unless extreme readings
    if strong_uptrend and sell_score > buy_score:
        extreme_sell = rsi_val > 75 or (stoch_k_val > 85 and rsi_divergence == "bearish")
        if not extreme_sell:
            sell_score *= 0.6  # reduce counter-trend sell by 40%
    elif strong_downtrend and buy_score > sell_score:
        extreme_buy = rsi_val < 25 or (stoch_k_val < 15 and rsi_divergence == "bullish")
        if not extreme_buy:
            buy_score *= 0.6  # reduce counter-trend buy by 40%

    # ========== DETERMINE SIGNAL ==========
    buy_pct = (buy_score / total_weight) * 100
    sell_pct = (sell_score / total_weight) * 100

    if buy_pct > sell_pct and buy_pct >= 35:
        direction = "BUY"
        strength = min(int(buy_pct), 100)
    elif sell_pct > buy_pct and sell_pct >= 35:
        direction = "SELL"
        strength = min(int(sell_pct), 100)
    else:
        direction = "NEUTRAL"
        strength = max(int(buy_pct), int(sell_pct))

    # ========== DYNAMIC SL/TP based on volatility + S/R ==========
    # ATR-based risk, adjusted by volatility regime
    atr_20 = float(compute_atr(high, low, close, 20).iloc[-1]) if len(close) >= 20 else atr_val
    atr_ratio = atr_val / atr_20 if atr_20 > 0 else 1.0

    # High vol → wider SL, low vol → tighter SL
    if atr_ratio > 1.3:
        sl_mult = 2.0   # volatile — wider stop
        tp_mults = (2.5, 3.5, 5.0)
    elif atr_ratio < 0.7:
        sl_mult = 1.2   # quiet — tighter stop
        tp_mults = (1.8, 2.5, 3.5)
    else:
        sl_mult = 1.5   # normal
        tp_mults = (2.0, 3.0, 4.5)

    risk = atr_val * sl_mult

    if direction == "BUY":
        entry = current_price
        # SL at nearest support or ATR-based, whichever is closer (but at least 0.5*ATR)
        sr_stop = nearest_support - atr_val * 0.3
        atr_stop = entry - risk
        stop_loss = round(max(sr_stop, atr_stop, entry - atr_val * 3), 2)
        if entry - stop_loss < atr_val * 0.5:
            stop_loss = round(entry - atr_val * 0.5, 2)
        actual_risk = entry - stop_loss
        tp1 = round(entry + actual_risk * tp_mults[0], 2)
        tp2 = round(entry + actual_risk * tp_mults[1], 2)
        tp3 = round(entry + actual_risk * tp_mults[2], 2)
        # Snap TP to nearest resistance if very close
        if sr_levels["resistance"] and abs(tp1 - nearest_resistance) < atr_val * 0.5:
            tp1 = round(nearest_resistance, 2)
    elif direction == "SELL":
        entry = current_price
        sr_stop = nearest_resistance + atr_val * 0.3
        atr_stop = entry + risk
        stop_loss = round(min(sr_stop, atr_stop, entry + atr_val * 3), 2)
        if stop_loss - entry < atr_val * 0.5:
            stop_loss = round(entry + atr_val * 0.5, 2)
        actual_risk = stop_loss - entry
        tp1 = round(entry - actual_risk * tp_mults[0], 2)
        tp2 = round(entry - actual_risk * tp_mults[1], 2)
        tp3 = round(entry - actual_risk * tp_mults[2], 2)
        if sr_levels["support"] and abs(tp1 - nearest_support) < atr_val * 0.5:
            tp1 = round(nearest_support, 2)
    else:
        entry = current_price
        stop_loss = round(entry - risk, 2)
        tp1 = round(entry + risk * tp_mults[0], 2)
        tp2 = round(entry + risk * tp_mults[1], 2)
        tp3 = round(entry + risk * tp_mults[2], 2)

    # ========== INDICATOR DICT ==========
    indicators = {
        "RSI(14)": round(rsi_val, 2),
        "RSI Divergence": rsi_divergence,
        "MACD": round(macd_val, 4),
        "MACD Signal": round(macd_sig_val, 4),
        "MACD Hist": round(macd_hist_val, 4),
        "BB Upper": round(bb_upper_val, 2),
        "BB Mid": round(bb_mid_val, 2),
        "BB Lower": round(bb_lower_val, 2),
        "Stoch %K": round(stoch_k_val, 2),
        "Stoch %D": round(stoch_d_val, 2),
        "EMA 9": round(ema_9, 2),
        "EMA 21": round(ema_21, 2),
        "EMA 50": round(ema_50, 2),
        "ADX": round(adx_val, 2),
        "+DI": round(plus_di_val, 2),
        "-DI": round(minus_di_val, 2),
        "ATR(14)": round(atr_val, 2),
        "Ichimoku Tenkan": round(tenkan_val, 2),
        "Ichimoku Kijun": round(kijun_val, 2),
        "ROC(3)": round(roc_3, 3),
        "ROC(5)": round(roc_5, 3),
        "Dist EMA21%": round(ema_21_dist_pct, 3),
        "Candle Pressure": f"{bullish_candles}B/{bearish_candles}S",
        "Volume Ratio": vol_ratio,
        "Support": sr_levels["support"],
        "Resistance": sr_levels["resistance"],
        "Trend": "UP" if strong_uptrend else "DOWN" if strong_downtrend else "MOD UP" if moderate_uptrend else "MOD DOWN" if moderate_downtrend else "MIXED",
    }

    # ========== SUMMARY ==========
    reasons = []
    if direction == "BUY":
        if rsi_val < 40:
            reasons.append(f"RSI wyprzedanie ({rsi_val:.1f})")
        if rsi_divergence == "bullish":
            reasons.append("Dywergencja RSI bycza")
        if macd_val > macd_sig_val:
            reasons.append("MACD bycze skrzyżowanie")
        if current_price <= bb_lower_val:
            reasons.append("Cena przy dolnym BB")
        if stoch_k_val < 30:
            reasons.append(f"Stochastic wyprzedanie ({stoch_k_val:.1f})")
        if ema_9 > ema_21:
            reasons.append("EMA9 > EMA21 (trend wzrostowy)")
        if adx_val > 25 and plus_di_val > minus_di_val:
            reasons.append(f"Silny trend wzrostowy (ADX: {adx_val:.1f})")
        if roc_3 > 0.08:
            reasons.append(f"Silne momentum wzrostowe (ROC: {roc_3:.2f}%)")
        if ema_21_dist_pct < -0.15:
            reasons.append("Cena nisko vs EMA21 — potencjał odbicia")
        if bullish_candles >= 3:
            reasons.append(f"Presja bycza ({bullish_candles}/5 wzrostowych)")
        if dist_to_support < 1.5:
            reasons.append(f"Blisko wsparcia ${nearest_support:.2f}")
        if vol_ratio > 1.5:
            reasons.append(f"Potwierdzenie wolumenu ({vol_ratio:.1f}x)")
    elif direction == "SELL":
        if rsi_val > 60:
            reasons.append(f"RSI wykupienie ({rsi_val:.1f})")
        if rsi_divergence == "bearish":
            reasons.append("Dywergencja RSI niedźwiedzia")
        if macd_val < macd_sig_val:
            reasons.append("MACD niedźwiedzie skrzyżowanie")
        if current_price >= bb_upper_val:
            reasons.append("Cena przy górnym BB")
        if stoch_k_val > 70:
            reasons.append(f"Stochastic wykupienie ({stoch_k_val:.1f})")
        if ema_9 < ema_21:
            reasons.append("EMA9 < EMA21 (trend spadkowy)")
        if adx_val > 25 and minus_di_val > plus_di_val:
            reasons.append(f"Silny trend spadkowy (ADX: {adx_val:.1f})")
        if roc_3 < -0.08:
            reasons.append(f"Silne momentum spadkowe (ROC: {roc_3:.2f}%)")
        if ema_21_dist_pct > 0.15:
            reasons.append("Cena wysoko vs EMA21 — mean reversion")
        if bearish_candles >= 3:
            reasons.append(f"Presja niedźwiedzia ({bearish_candles}/5 spadkowych)")
        if stoch_k_val > 90:
            reasons.append(f"Stoch ekstremalnie wykupiony ({stoch_k_val:.0f})")
        if pct_from_high < 0.1 and pct_from_high > 0:
            reasons.append("Blisko szczytu — ryzyko odwrócenia")
        if dist_to_resistance < 1.5:
            reasons.append(f"Blisko oporu ${nearest_resistance:.2f}")
        if vol_ratio > 1.5:
            reasons.append(f"Potwierdzenie wolumenu ({vol_ratio:.1f}x)")

    if vol_ratio < 0.7:
        reasons.append(f"⚠ Niski wolumen ({vol_ratio:.1f}x) — ostrożnie")

    if not reasons:
        reasons.append("Brak silnych sygnałów — zachowaj ostrożność")

    summary = " | ".join(reasons)

    return Signal(
        direction=direction,
        strength=strength,
        entry=round(entry, 2),
        stop_loss=stop_loss,
        take_profit_1=tp1,
        take_profit_2=tp2,
        take_profit_3=tp3,
        indicators=indicators,
        summary=summary,
    )
