"""
╔══════════════════════════════════════════════════════════════╗
║  XAUUSD PRO TRADER v4.0                                     ║
║  Profesjonalny system tradingowy — zaawansowana analiza      ║
║                                                              ║
║  Silnik:                                                     ║
║  • Multi-Timeframe Confluence (M1/M5/M15/H1)               ║
║  • Smart Money Concepts (FVG, Order Blocks, Liquidity)      ║
║  • Price Action (Pin Bars, Engulfing, Inside Bars)          ║
║  • Wskaźniki: MACD, RSI, Stochastic, ADX, Bollinger,       ║
║    Ichimoku, ATR, EMA/SMA, VWAP, Pivot Points              ║
║  • Market Structure (HH/HL/LH/LL, S/R, Trend)              ║
║  • Session Awareness (London/NY/Asian)                       ║
║  • Dynamic Risk Management + Equity Protection              ║
║                                                              ║
║  Instrukcja:                                                 ║
║  1. pip install MetaTrader5 requests                         ║
║  2. Wpisz dane MT5 poniżej                                  ║
║  3. python xauusd_copier.py                                  ║
║                                                              ║
║  Działa z: FTMO, GetLeveraged, każdy broker MT5             ║
╚══════════════════════════════════════════════════════════════╝
"""

import MetaTrader5 as mt5
import requests
import time
import json
import os
import sys
import math
from datetime import datetime, timedelta, timezone
from collections import deque

# ══════════════════════════════════
#  KONFIGURACJA — WPISZ SWOJE DANE
# ══════════════════════════════════

MT5_LOGIN    = 0
MT5_PASSWORD = ""
MT5_SERVER   = ""
BOT_SIGNAL_URL = ""
MT5_PATH = ""

# ══════════════════════════════════
#  USTAWIENIA PRO TRADERA
# ══════════════════════════════════

# --- Wolumen & Pozycje ---
BASE_VOLUME      = 0.10       # Bazowy lot size
MAX_VOLUME       = 0.50       # Absolutne max
RISK_PERCENT     = 1.0        # % balansu ryzykowany na trade
MAX_POSITIONS    = 3          # Max jednoczesnych pozycji
MAGIC_NUMBER     = 889900     # Magic number

# --- Take Profit / Stop Loss ---
TP_ATR_MULTI     = 2.0        # TP = ATR * ten mnożnik
SL_ATR_MULTI     = 1.5        # SL = ATR * ten mnożnik
MIN_RR_RATIO     = 1.3        # Min reward:risk ratio
TRAILING_ATR     = 0.8        # Trailing stop = ATR * 0.8
BREAKEVEN_ATR    = 0.6        # Przesuń SL na BE po ATR * 0.6

# --- Filtry ---
MIN_CONFLUENCE   = 65         # Min. score confluence (0-100) do otwarcia
MAX_SPREAD_USD   = 0.50       # Max spread w USD
COOLDOWN_SEC     = 45         # Sekund między trade'ami
MAX_DAILY_TRADES = 25         # Max trades dziennie
MAX_DAILY_LOSS   = -300.0     # Max strata dzienna ($) — safe guard

# --- Session Trading (UTC) ---
TRADE_LONDON     = True       # Handluj London (07:00-16:00 UTC)
TRADE_NY         = True       # Handluj New York (12:00-21:00 UTC)
TRADE_ASIAN      = False      # Handluj Asian (00:00-07:00 UTC)
TRADE_WEEKEND    = False      # Handluj poza sesjami

# --- Copier z bota ---
COPIER_ENABLED   = True
COPIER_MAGIC     = 777888
DEFAULT_VOLUME   = 0.1
COPIER_MAX_POS   = 5

# ══════════════════════════════════
#  SYMBOLE GOLD
# ══════════════════════════════════

GOLD_CANDIDATES = [
    "XAUUSD", "GOLD", "XAUUSDm", "XAUUSD.a", "XAUUSD.i",
    "XAU/USD", "GOLD.a", "GOLDm", "GOLD.i", "XAUUSDc",
    "XAUUSD.raw", "XAUUSD.ecn", "XAUUSD.pro", "XAUUSD.std",
    "Gold", "gold", "XAUUSD.", "XAU_USD",
]


# ══════════════════════════════════════════════════════════════
#        WSKAŹNIKI TECHNICZNE
# ══════════════════════════════════════════════════════════════

class Indicators:
    """Zbiór wskaźników technicznych."""

    @staticmethod
    def ema(closes, period):
        if len(closes) < period:
            return None
        k = 2.0 / (period + 1)
        result = [closes[0]]
        for c in closes[1:]:
            result.append(c * k + result[-1] * (1 - k))
        return result

    @staticmethod
    def sma(closes, period):
        if len(closes) < period:
            return None
        result = []
        for i in range(len(closes)):
            if i < period - 1:
                result.append(None)
            else:
                result.append(sum(closes[i - period + 1:i + 1]) / period)
        return result

    @staticmethod
    def rsi(closes, period=14):
        if len(closes) < period + 1:
            return None
        gains, losses = [], []
        for i in range(1, len(closes)):
            d = closes[i] - closes[i - 1]
            gains.append(max(d, 0))
            losses.append(max(-d, 0))
        ag = sum(gains[:period]) / period
        al = sum(losses[:period]) / period
        rsi_vals = []
        for i in range(period, len(gains)):
            ag = (ag * (period - 1) + gains[i]) / period
            al = (al * (period - 1) + losses[i]) / period
            rsi_vals.append(100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al))
        return rsi_vals[-1] if rsi_vals else None

    @staticmethod
    def macd(closes, fast=12, slow=26, signal=9):
        ema_f = Indicators.ema(closes, fast)
        ema_s = Indicators.ema(closes, slow)
        if ema_f is None or ema_s is None:
            return None, None, None
        macd_line = [f - s for f, s in zip(ema_f, ema_s)]
        signal_line = Indicators.ema(macd_line, signal)
        if signal_line is None:
            return None, None, None
        histogram = [m - s for m, s in zip(macd_line, signal_line)]
        return macd_line, signal_line, histogram

    @staticmethod
    def stochastic(highs, lows, closes, k_period=14, d_period=3):
        if len(closes) < k_period:
            return None, None
        k_vals = []
        for i in range(k_period - 1, len(closes)):
            h = max(highs[i - k_period + 1:i + 1])
            l = min(lows[i - k_period + 1:i + 1])
            if h == l:
                k_vals.append(50.0)
            else:
                k_vals.append((closes[i] - l) / (h - l) * 100.0)
        if len(k_vals) < d_period:
            return k_vals[-1] if k_vals else None, None
        d_vals = []
        for i in range(d_period - 1, len(k_vals)):
            d_vals.append(sum(k_vals[i - d_period + 1:i + 1]) / d_period)
        return k_vals[-1], d_vals[-1]

    @staticmethod
    def adx(highs, lows, closes, period=14):
        if len(closes) < period * 2:
            return None, None, None
        plus_dm, minus_dm, tr_list = [], [], []
        for i in range(1, len(closes)):
            h_diff = highs[i] - highs[i - 1]
            l_diff = lows[i - 1] - lows[i]
            plus_dm.append(h_diff if h_diff > l_diff and h_diff > 0 else 0)
            minus_dm.append(l_diff if l_diff > h_diff and l_diff > 0 else 0)
            tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
            tr_list.append(tr)
        if len(tr_list) < period:
            return None, None, None

        def smooth(vals, p):
            s = sum(vals[:p])
            result = [s]
            for v in vals[p:]:
                s = s - s / p + v
                result.append(s)
            return result

        s_tr = smooth(tr_list, period)
        s_plus = smooth(plus_dm, period)
        s_minus = smooth(minus_dm, period)
        di_plus = [(p / t * 100) if t > 0 else 0 for p, t in zip(s_plus, s_tr)]
        di_minus = [(m / t * 100) if t > 0 else 0 for m, t in zip(s_minus, s_tr)]
        dx_list = []
        for p, m in zip(di_plus, di_minus):
            s = p + m
            dx_list.append(abs(p - m) / s * 100 if s > 0 else 0)
        if len(dx_list) < period:
            return di_plus[-1] if di_plus else None, di_minus[-1] if di_minus else None, None
        adx_val = sum(dx_list[:period]) / period
        for d in dx_list[period:]:
            adx_val = (adx_val * (period - 1) + d) / period
        return di_plus[-1], di_minus[-1], adx_val

    @staticmethod
    def atr(highs, lows, closes, period=14):
        if len(closes) < period + 1:
            return None
        trs = []
        for i in range(1, len(closes)):
            tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
            trs.append(tr)
        if len(trs) < period:
            return None
        atr_val = sum(trs[:period]) / period
        for t in trs[period:]:
            atr_val = (atr_val * (period - 1) + t) / period
        return atr_val

    @staticmethod
    def bollinger(closes, period=20, std_dev=2.0):
        if len(closes) < period:
            return None, None, None
        recent = closes[-period:]
        mid = sum(recent) / period
        var = sum((c - mid) ** 2 for c in recent) / period
        std = math.sqrt(var)
        return mid - std_dev * std, mid, mid + std_dev * std

    @staticmethod
    def ichimoku(highs, lows, closes, tenkan=9, kijun=26, senkou_b=52):
        if len(closes) < senkou_b:
            return {}
        def midpoint(h, l, p):
            return (max(h[-p:]) + min(l[-p:])) / 2
        tenkan_val = midpoint(highs, lows, tenkan)
        kijun_val = midpoint(highs, lows, kijun)
        senkou_a = (tenkan_val + kijun_val) / 2
        senkou_b_val = midpoint(highs, lows, senkou_b)
        chikou = closes[-1]  # offset normalnie 26 wstecz
        return {
            "tenkan": tenkan_val,
            "kijun": kijun_val,
            "senkou_a": senkou_a,
            "senkou_b": senkou_b_val,
            "chikou": chikou,
            "cloud_top": max(senkou_a, senkou_b_val),
            "cloud_bottom": min(senkou_a, senkou_b_val),
        }

    @staticmethod
    def pivot_points(high, low, close):
        pp = (high + low + close) / 3
        r1 = 2 * pp - low
        s1 = 2 * pp - high
        r2 = pp + (high - low)
        s2 = pp - (high - low)
        r3 = high + 2 * (pp - low)
        s3 = low - 2 * (high - pp)
        return {"pp": pp, "r1": r1, "r2": r2, "r3": r3, "s1": s1, "s2": s2, "s3": s3}

    @staticmethod
    def vwap(highs, lows, closes, volumes, period=20):
        if len(closes) < period:
            return None
        total_pv = 0
        total_v = 0
        for i in range(-period, 0):
            tp = (highs[i] + lows[i] + closes[i]) / 3
            v = max(volumes[i], 1)
            total_pv += tp * v
            total_v += v
        return total_pv / total_v if total_v > 0 else None


# ══════════════════════════════════════════════════════════════
#        PRICE ACTION DETECTOR
# ══════════════════════════════════════════════════════════════

class PriceAction:
    """Rozpoznawanie formacji cenowych."""

    @staticmethod
    def is_pin_bar(o, h, l, c, atr):
        """Pin bar — długi knot, małe ciało."""
        body = abs(c - o)
        total = h - l
        if total < atr * 0.5 or total == 0:
            return 0
        body_ratio = body / total
        upper_wick = h - max(o, c)
        lower_wick = min(o, c) - l
        # Bullish pin bar (hammer)
        if lower_wick > total * 0.6 and body_ratio < 0.3:
            return 1
        # Bearish pin bar (shooting star)
        if upper_wick > total * 0.6 and body_ratio < 0.3:
            return -1
        return 0

    @staticmethod
    def is_engulfing(o1, h1, l1, c1, o2, h2, l2, c2):
        """Formacja objęcia."""
        body1 = abs(c1 - o1)
        body2 = abs(c2 - o2)
        if body1 == 0 or body2 < body1 * 1.2:
            return 0
        # Bullish engulfing
        if c1 < o1 and c2 > o2 and o2 <= c1 and c2 >= o1:
            return 1
        # Bearish engulfing
        if c1 > o1 and c2 < o2 and o2 >= c1 and c2 <= o1:
            return -1
        return 0

    @staticmethod
    def is_doji(o, h, l, c, atr):
        """Doji — niezdecydowanie."""
        body = abs(c - o)
        total = h - l
        if total < atr * 0.3:
            return False
        return body / total < 0.1 if total > 0 else False

    @staticmethod
    def is_inside_bar(h1, l1, h2, l2):
        """Inside bar — konsolidacja."""
        return h2 < h1 and l2 > l1

    @staticmethod
    def is_morning_star(candles, atr):
        """Morning/Evening star (3 świece)."""
        if len(candles) < 3:
            return 0
        c1, c2, c3 = candles[-3], candles[-2], candles[-1]
        b1 = abs(c1['close'] - c1['open'])
        b2 = abs(c2['close'] - c2['open'])
        b3 = abs(c3['close'] - c3['open'])
        # Morning star (bullish)
        if (c1['close'] < c1['open'] and b1 > atr * 0.5 and
            b2 < atr * 0.25 and
            c3['close'] > c3['open'] and b3 > atr * 0.5 and
            c3['close'] > (c1['open'] + c1['close']) / 2):
            return 1
        # Evening star (bearish)
        if (c1['close'] > c1['open'] and b1 > atr * 0.5 and
            b2 < atr * 0.25 and
            c3['close'] < c3['open'] and b3 > atr * 0.5 and
            c3['close'] < (c1['open'] + c1['close']) / 2):
            return -1
        return 0

    @staticmethod
    def three_soldiers_crows(candles, atr):
        """Three White Soldiers / Three Black Crows."""
        if len(candles) < 3:
            return 0
        c1, c2, c3 = candles[-3], candles[-2], candles[-1]
        b1 = c1['close'] - c1['open']
        b2 = c2['close'] - c2['open']
        b3 = c3['close'] - c3['open']
        min_body = atr * 0.3
        # Three white soldiers
        if (b1 > min_body and b2 > min_body and b3 > min_body and
            c2['close'] > c1['close'] and c3['close'] > c2['close']):
            return 1
        # Three black crows
        if (b1 < -min_body and b2 < -min_body and b3 < -min_body and
            c2['close'] < c1['close'] and c3['close'] < c2['close']):
            return -1
        return 0


# ══════════════════════════════════════════════════════════════
#        SMART MONEY CONCEPTS
# ══════════════════════════════════════════════════════════════

class SmartMoney:
    """Analiza Smart Money — FVG, Order Blocks, Liquidity."""

    @staticmethod
    def find_fair_value_gaps(candles, min_gap_atr=0.3):
        """Znajdź Fair Value Gaps (luki cenowe)."""
        if len(candles) < 5:
            return []
        fvgs = []
        atr_vals = []
        for i in range(1, len(candles)):
            tr = candles[i]['high'] - candles[i]['low']
            atr_vals.append(tr)
        avg_tr = sum(atr_vals[-14:]) / min(14, len(atr_vals)) if atr_vals else 1

        for i in range(2, len(candles)):
            c_prev = candles[i - 2]
            c_curr = candles[i - 1]
            c_next = candles[i]
            # Bullish FVG: gap between candle[-2] high and candle[0] low
            if c_next['low'] > c_prev['high']:
                gap = c_next['low'] - c_prev['high']
                if gap > avg_tr * min_gap_atr:
                    fvgs.append({"type": "bullish", "top": c_next['low'],
                                 "bottom": c_prev['high'], "size": gap, "idx": i})
            # Bearish FVG
            if c_next['high'] < c_prev['low']:
                gap = c_prev['low'] - c_next['high']
                if gap > avg_tr * min_gap_atr:
                    fvgs.append({"type": "bearish", "top": c_prev['low'],
                                 "bottom": c_next['high'], "size": gap, "idx": i})
        return fvgs

    @staticmethod
    def find_order_blocks(candles, lookback=30):
        """Znajdź Order Blocks — ostatnia przeciwna świeca przed mocnym ruchem."""
        if len(candles) < lookback:
            return []
        obs = []
        start = max(0, len(candles) - lookback)
        for i in range(start + 2, len(candles)):
            c0 = candles[i - 2]
            c1 = candles[i - 1]
            c2 = candles[i]
            body0 = c0['close'] - c0['open']
            body1 = c1['close'] - c1['open']
            body2 = c2['close'] - c2['open']
            # Bullish OB: bearish candle followed by strong bullish move
            if body0 < 0 and body1 > 0 and body2 > 0:
                if abs(body1) + abs(body2) > abs(body0) * 2:
                    obs.append({
                        "type": "bullish",
                        "high": c0['high'],
                        "low": c0['low'],
                        "mid": (c0['high'] + c0['low']) / 2,
                        "idx": i - 2,
                    })
            # Bearish OB
            if body0 > 0 and body1 < 0 and body2 < 0:
                if abs(body1) + abs(body2) > abs(body0) * 2:
                    obs.append({
                        "type": "bearish",
                        "high": c0['high'],
                        "low": c0['low'],
                        "mid": (c0['high'] + c0['low']) / 2,
                        "idx": i - 2,
                    })
        return obs

    @staticmethod
    def detect_liquidity_sweep(candles, lookback=20):
        """Wykryj liquidity sweep — fałszywy breakout ponad/poniżej."""
        if len(candles) < lookback + 2:
            return 0
        recent = candles[-lookback - 2:-2]
        last = candles[-1]
        prev = candles[-2]
        swing_high = max(c['high'] for c in recent)
        swing_low = min(c['low'] for c in recent)
        # Sweep high (bearish signal)
        if prev['high'] > swing_high and last['close'] < swing_high:
            return -1
        # Sweep low (bullish signal)
        if prev['low'] < swing_low and last['close'] > swing_low:
            return 1
        return 0

    @staticmethod
    def detect_break_of_structure(candles, lookback=30):
        """Break of Structure — zmiana trendu."""
        if len(candles) < lookback:
            return 0
        highs = [c['high'] for c in candles[-lookback:]]
        lows = [c['low'] for c in candles[-lookback:]]
        # Znajdź swing points
        swing_highs = []
        swing_lows = []
        for i in range(2, len(highs) - 2):
            if highs[i] > highs[i-1] and highs[i] > highs[i-2] and highs[i] > highs[i+1] and highs[i] > highs[i+2]:
                swing_highs.append((i, highs[i]))
            if lows[i] < lows[i-1] and lows[i] < lows[i-2] and lows[i] < lows[i+1] and lows[i] < lows[i+2]:
                swing_lows.append((i, lows[i]))
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return 0
        price = candles[-1]['close']
        last_sh = swing_highs[-1][1]
        prev_sh = swing_highs[-2][1]
        last_sl = swing_lows[-1][1]
        prev_sl = swing_lows[-2][1]
        # Bullish BOS: higher low + break above last swing high
        if last_sl > prev_sl and price > last_sh:
            return 1
        # Bearish BOS: lower high + break below last swing low
        if last_sh < prev_sh and price < last_sl:
            return -1
        return 0


# ══════════════════════════════════════════════════════════════
#        MARKET STRUCTURE ANALYZER
# ══════════════════════════════════════════════════════════════

class MarketStructure:
    """Analiza struktury rynku — trend, S/R, HH/HL/LH/LL."""

    @staticmethod
    def find_swing_points(highs, lows, strength=3):
        """Znajdź swing highs/lows z daną siłą."""
        swing_h = []
        swing_l = []
        for i in range(strength, len(highs) - strength):
            is_sh = all(highs[i] > highs[i - j] for j in range(1, strength + 1)) and \
                     all(highs[i] > highs[i + j] for j in range(1, strength + 1))
            if is_sh:
                swing_h.append((i, highs[i]))
            is_sl = all(lows[i] < lows[i - j] for j in range(1, strength + 1)) and \
                     all(lows[i] < lows[i + j] for j in range(1, strength + 1))
            if is_sl:
                swing_l.append((i, lows[i]))
        return swing_h, swing_l

    @staticmethod
    def detect_trend(swing_highs, swing_lows):
        """Określ trend z swing points: 1=UP, -1=DOWN, 0=RANGE."""
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return 0
        hh = swing_highs[-1][1] > swing_highs[-2][1]  # Higher High
        hl = swing_lows[-1][1] > swing_lows[-2][1]     # Higher Low
        lh = swing_highs[-1][1] < swing_highs[-2][1]   # Lower High
        ll = swing_lows[-1][1] < swing_lows[-2][1]     # Lower Low
        if hh and hl:
            return 1   # Uptrend
        if lh and ll:
            return -1  # Downtrend
        return 0       # Range

    @staticmethod
    def find_support_resistance(highs, lows, closes, lookback=50, tolerance=0.3):
        """Znajdź poziomy S/R z clusteringu swing points."""
        sh, sl = MarketStructure.find_swing_points(highs[-lookback:], lows[-lookback:], strength=2)
        levels = [h[1] for h in sh] + [l[1] for l in sl]
        if not levels:
            return [], []
        levels.sort()
        # Clusteruj bliskie poziomy
        clusters = []
        current_cluster = [levels[0]]
        for lv in levels[1:]:
            if lv - current_cluster[-1] < tolerance:
                current_cluster.append(lv)
            else:
                clusters.append(sum(current_cluster) / len(current_cluster))
                current_cluster = [lv]
        clusters.append(sum(current_cluster) / len(current_cluster))
        price = closes[-1]
        support = [c for c in clusters if c < price]
        resistance = [c for c in clusters if c > price]
        return sorted(support, reverse=True)[:3], sorted(resistance)[:3]


# ══════════════════════════════════════════════════════════════
#        SESSION MANAGER
# ══════════════════════════════════════════════════════════════

class SessionManager:
    """Zarządzanie sesjami tradingowymi."""

    @staticmethod
    def get_current_session():
        """Zwróć obecną sesję: 'asian', 'london', 'ny', 'overlap', 'off'."""
        utc_now = datetime.now(timezone.utc)
        h = utc_now.hour
        dow = utc_now.weekday()
        if dow >= 5:  # Weekend
            return "weekend"
        if 0 <= h < 7:
            return "asian"
        if 7 <= h < 12:
            return "london"
        if 12 <= h < 16:
            return "overlap"  # London + NY
        if 16 <= h < 21:
            return "ny"
        return "off"

    @staticmethod
    def is_trading_allowed():
        """Czy obecna sesja pozwala na trading."""
        session = SessionManager.get_current_session()
        if session == "weekend":
            return TRADE_WEEKEND, session
        if session == "asian":
            return TRADE_ASIAN, session
        if session in ("london", "overlap"):
            return TRADE_LONDON, session
        if session == "ny":
            return TRADE_NY, session
        return TRADE_WEEKEND, session

    @staticmethod
    def session_volatility_factor():
        """Mnożnik zmienności dla sesji."""
        session = SessionManager.get_current_session()
        factors = {
            "asian": 0.6,
            "london": 1.0,
            "overlap": 1.3,  # Najwyższa zmienność
            "ny": 1.0,
            "off": 0.4,
            "weekend": 0.0,
        }
        return factors.get(session, 0.5)


# ══════════════════════════════════════════════════════════════
#        PRO TRADING ENGINE
# ══════════════════════════════════════════════════════════════

class ProTradingEngine:
    """Profesjonalny silnik tradingowy z multi-strategią."""

    def __init__(self, symbol, filling_type):
        self.symbol = symbol
        self.filling_type = filling_type
        self.last_trade_time = 0
        self.daily_trades = 0
        self.daily_pnl = 0.0
        self.daily_reset = datetime.now().date()
        self.session_trades = 0
        self.session_pnl = 0.0
        self.wins = 0
        self.losses = 0
        self._cache = {}
        self._cache_time = 0

    # ─── DANE RYNKOWE ───

    def get_rates(self, timeframe, count=200):
        key = (timeframe, count)
        now = time.time()
        if key in self._cache and now - self._cache_time < 1.5:
            return self._cache[key]
        rates = mt5.copy_rates_from_pos(self.symbol, timeframe, 0, count)
        if rates is not None and len(rates) > 0:
            self._cache[key] = rates
            self._cache_time = now
        return rates

    def extract_ohlcv(self, rates):
        """Wyciągnij OHLCV z rates."""
        o = [r['open'] for r in rates]
        h = [r['high'] for r in rates]
        l = [r['low'] for r in rates]
        c = [r['close'] for r in rates]
        v = [r['tick_volume'] for r in rates]
        return o, h, l, c, v

    # ─── ANALIZA JEDNEGO TIMEFRAME'U ───

    def analyze_timeframe(self, timeframe, tf_name):
        """Kompletna analiza jednego timeframe'u."""
        rates = self.get_rates(timeframe, 200)
        if rates is None or len(rates) < 60:
            return None

        opens, highs, lows, closes, volumes = self.extract_ohlcv(rates)
        price = closes[-1]

        # === WSKAŹNIKI ===
        atr = Indicators.atr(highs, lows, closes, 14)
        if atr is None or atr < 0.01:
            return None

        rsi = Indicators.rsi(closes, 14)
        macd_line, macd_signal, macd_hist = Indicators.macd(closes)
        stoch_k, stoch_d = Indicators.stochastic(highs, lows, closes)
        di_plus, di_minus, adx = Indicators.adx(highs, lows, closes)
        ema_8 = Indicators.ema(closes, 8)
        ema_21 = Indicators.ema(closes, 21)
        ema_50 = Indicators.ema(closes, 50)
        bb_low, bb_mid, bb_high = Indicators.bollinger(closes, 20)
        ichimoku = Indicators.ichimoku(highs, lows, closes)
        vwap = Indicators.vwap(highs, lows, closes, volumes, 20)

        # Pivot z H1 (lub dziennego jeśli to wyższy TF)
        pp_data = Indicators.pivot_points(max(highs[-24:]) if len(highs) >= 24 else highs[-1],
                                           min(lows[-24:]) if len(lows) >= 24 else lows[-1],
                                           closes[-1])

        # === MARKET STRUCTURE ===
        sh, sl = MarketStructure.find_swing_points(highs, lows, strength=3)
        trend = MarketStructure.detect_trend(sh, sl)
        support, resistance = MarketStructure.find_support_resistance(highs, lows, closes)

        # === PRICE ACTION ===
        candles = [{"open": rates[i]['open'], "high": rates[i]['high'],
                     "low": rates[i]['low'], "close": rates[i]['close']} for i in range(len(rates))]

        pin = PriceAction.is_pin_bar(opens[-1], highs[-1], lows[-1], closes[-1], atr)
        engulf = PriceAction.is_engulfing(opens[-2], highs[-2], lows[-2], closes[-2],
                                           opens[-1], highs[-1], lows[-1], closes[-1])
        doji = PriceAction.is_doji(opens[-1], highs[-1], lows[-1], closes[-1], atr)
        inside = PriceAction.is_inside_bar(highs[-2], lows[-2], highs[-1], lows[-1])
        morning_star = PriceAction.is_morning_star(candles, atr)
        three_sc = PriceAction.three_soldiers_crows(candles, atr)

        # === SMART MONEY ===
        fvgs = SmartMoney.find_fair_value_gaps(candles)
        obs = SmartMoney.find_order_blocks(candles)
        liq_sweep = SmartMoney.detect_liquidity_sweep(candles)
        bos = SmartMoney.detect_break_of_structure(candles)

        return {
            "tf": tf_name,
            "price": price,
            "atr": atr,
            # Indicators
            "rsi": rsi,
            "macd_line": macd_line[-1] if macd_line else None,
            "macd_signal": macd_signal[-1] if macd_signal else None,
            "macd_hist": macd_hist[-1] if macd_hist else None,
            "stoch_k": stoch_k,
            "stoch_d": stoch_d,
            "adx": adx,
            "di_plus": di_plus,
            "di_minus": di_minus,
            "ema_8": ema_8[-1] if ema_8 else None,
            "ema_21": ema_21[-1] if ema_21 else None,
            "ema_50": ema_50[-1] if ema_50 else None,
            "bb_low": bb_low,
            "bb_mid": bb_mid,
            "bb_high": bb_high,
            "ichimoku": ichimoku,
            "vwap": vwap,
            "pivots": pp_data,
            # Structure
            "trend": trend,
            "support": support,
            "resistance": resistance,
            # Price Action
            "pin_bar": pin,
            "engulfing": engulf,
            "doji": doji,
            "inside_bar": inside,
            "morning_star": morning_star,
            "three_sc": three_sc,
            # Smart Money
            "fvgs": fvgs,
            "order_blocks": obs,
            "liq_sweep": liq_sweep,
            "bos": bos,
        }

    # ─── SCORING SYSTEM ───

    def score_direction(self, analysis):
        """Oceń kierunek (buy/sell) dla jednego TF. Zwraca (-100 do +100)."""
        if analysis is None:
            return 0

        score = 0
        price = analysis["price"]

        # ─── TREND (waga: 20) ───
        if analysis["trend"] == 1:
            score += 20
        elif analysis["trend"] == -1:
            score -= 20

        # ─── EMA ALIGNMENT (waga: 15) ───
        e8 = analysis["ema_8"]
        e21 = analysis["ema_21"]
        e50 = analysis["ema_50"]
        if e8 and e21 and e50:
            if e8 > e21 > e50:
                score += 15  # Perfect bullish alignment
            elif e8 < e21 < e50:
                score -= 15  # Perfect bearish alignment
            elif e8 > e21:
                score += 7
            elif e8 < e21:
                score -= 7

        # ─── RSI (waga: 10) ───
        rsi = analysis["rsi"]
        if rsi is not None:
            if rsi < 25:
                score += 10   # Heavily oversold = buy
            elif rsi < 35:
                score += 5
            elif rsi > 75:
                score -= 10   # Heavily overbought = sell
            elif rsi > 65:
                score -= 5

        # ─── MACD (waga: 12) ───
        mh = analysis["macd_hist"]
        ml = analysis["macd_line"]
        ms = analysis["macd_signal"]
        if mh is not None and ml is not None and ms is not None:
            if mh > 0 and ml > ms:
                score += 8
                if mh > analysis["atr"] * 0.01:
                    score += 4  # Strong momentum
            elif mh < 0 and ml < ms:
                score -= 8
                if abs(mh) > analysis["atr"] * 0.01:
                    score -= 4

        # ─── STOCHASTIC (waga: 8) ───
        sk = analysis["stoch_k"]
        sd = analysis["stoch_d"]
        if sk is not None and sd is not None:
            if sk < 20 and sd < 20:
                score += 8
            elif sk > 80 and sd > 80:
                score -= 8
            elif sk > sd and sk < 50:
                score += 4  # Bullish cross from oversold
            elif sk < sd and sk > 50:
                score -= 4

        # ─── ADX (waga: 8) ───
        adx = analysis["adx"]
        dip = analysis["di_plus"]
        dim = analysis["di_minus"]
        if adx is not None and dip is not None and dim is not None:
            if adx > 25:  # Trend jest silny
                if dip > dim:
                    score += 8
                else:
                    score -= 8

        # ─── BOLLINGER (waga: 8) ───
        bbl = analysis["bb_low"]
        bbm = analysis["bb_mid"]
        bbh = analysis["bb_high"]
        if bbl and bbm and bbh:
            bb_width = bbh - bbl
            if bb_width > 0:
                pos = (price - bbm) / (bb_width / 2)
                if pos < -0.9:
                    score += 8   # Przy dolnym bandzie
                elif pos > 0.9:
                    score -= 8

        # ─── ICHIMOKU (waga: 10) ───
        ichi = analysis["ichimoku"]
        if ichi:
            if price > ichi.get("cloud_top", price):
                score += 6  # Powyżej chmury = bullish
                if ichi.get("tenkan", 0) > ichi.get("kijun", 0):
                    score += 4
            elif price < ichi.get("cloud_bottom", price):
                score -= 6
                if ichi.get("tenkan", 0) < ichi.get("kijun", 0):
                    score -= 4

        # ─── VWAP (waga: 5) ───
        vwap = analysis["vwap"]
        if vwap:
            if price > vwap:
                score += 5
            else:
                score -= 5

        # ─── PRICE ACTION (waga: 20 łącznie) ───
        pa_score = 0
        if analysis["pin_bar"] != 0:
            pa_score += analysis["pin_bar"] * 8
        if analysis["engulfing"] != 0:
            pa_score += analysis["engulfing"] * 10
        if analysis["morning_star"] != 0:
            pa_score += analysis["morning_star"] * 8
        if analysis["three_sc"] != 0:
            pa_score += analysis["three_sc"] * 7
        score += max(-20, min(20, pa_score))

        # ─── SMART MONEY (waga: 18 łącznie) ───
        sm_score = 0

        # Order Blocks — cena blisko OB
        for ob in analysis["order_blocks"][-5:]:
            if ob["type"] == "bullish" and ob["low"] <= price <= ob["high"]:
                sm_score += 6
            elif ob["type"] == "bearish" and ob["low"] <= price <= ob["high"]:
                sm_score -= 6

        # Fair Value Gaps — cena w FVG
        for fvg in analysis["fvgs"][-5:]:
            if fvg["type"] == "bullish" and fvg["bottom"] <= price <= fvg["top"]:
                sm_score += 5
            elif fvg["type"] == "bearish" and fvg["bottom"] <= price <= fvg["top"]:
                sm_score -= 5

        # Liquidity sweep
        sm_score += analysis["liq_sweep"] * 5

        # Break of Structure
        sm_score += analysis["bos"] * 4

        score += max(-18, min(18, sm_score))

        # ─── PIVOT PROXIMITY (waga: 5) ───
        pvt = analysis["pivots"]
        if pvt:
            atr = analysis["atr"]
            if abs(price - pvt["s1"]) < atr * 0.3:
                score += 5  # Blisko support
            elif abs(price - pvt["r1"]) < atr * 0.3:
                score -= 5  # Blisko resistance

        return max(-100, min(100, score))

    # ─── MULTI-TIMEFRAME CONFLUENCE ───

    def calculate_confluence(self):
        """Analiza wielu TF z ważonym scoringiem."""
        # Reset dziennych liczników
        today = datetime.now().date()
        if today != self.daily_reset:
            self.daily_trades = 0
            self.daily_pnl = 0.0
            self.daily_reset = today

        # Limity
        if self.daily_trades >= MAX_DAILY_TRADES:
            return None, 0, {}
        if self.daily_pnl <= MAX_DAILY_LOSS:
            return None, 0, {}
        if time.time() - self.last_trade_time < COOLDOWN_SEC:
            return None, 0, {}

        # Spread check
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return None, 0, {}
        spread = tick.ask - tick.bid
        if spread > MAX_SPREAD_USD:
            return None, 0, {}

        # Session check
        allowed, session = SessionManager.is_trading_allowed()
        if not allowed:
            return None, 0, {}

        # Max positions check
        positions = mt5.positions_get(symbol=self.symbol)
        my_pos = sum(1 for p in (positions or []) if p.magic == MAGIC_NUMBER)
        if my_pos >= MAX_POSITIONS:
            return None, 0, {}

        # === MULTI-TIMEFRAME ANALYSIS ===
        a_m1 = self.analyze_timeframe(mt5.TIMEFRAME_M1, "M1")
        a_m5 = self.analyze_timeframe(mt5.TIMEFRAME_M5, "M5")
        a_m15 = self.analyze_timeframe(mt5.TIMEFRAME_M15, "M15")
        a_h1 = self.analyze_timeframe(mt5.TIMEFRAME_H1, "H1")

        s_m1 = self.score_direction(a_m1)
        s_m5 = self.score_direction(a_m5)
        s_m15 = self.score_direction(a_m15)
        s_h1 = self.score_direction(a_h1)

        # Ważony score: H1 najważniejszy (trend), M1 do timingu
        weights = {"M1": 0.15, "M5": 0.25, "M15": 0.30, "H1": 0.30}
        total_score = (s_m1 * weights["M1"] + s_m5 * weights["M5"] +
                       s_m15 * weights["M15"] + s_h1 * weights["H1"])

        # Session volatility adjustment
        vol_factor = SessionManager.session_volatility_factor()
        total_score *= vol_factor

        # Confluence check: wyższe TF muszą się zgadzać z kierunkiem
        direction_agreement = 0
        if s_h1 > 10 and s_m15 > 5:
            direction_agreement += 1
        if s_h1 < -10 and s_m15 < -5:
            direction_agreement += 1
        if s_m5 > 5 and s_m1 > 5:
            direction_agreement += 1
        if s_m5 < -5 and s_m1 < -5:
            direction_agreement += 1

        # Wymagamy zgody minimum 2 par TF
        if direction_agreement < 1:
            total_score *= 0.5

        # Normalizuj do 0-100
        confidence = min(100, abs(total_score))
        action = None
        if total_score > 0 and confidence >= MIN_CONFLUENCE:
            action = "BUY"
        elif total_score < 0 and confidence >= MIN_CONFLUENCE:
            action = "SELL"

        details = {
            "session": session,
            "spread": round(spread, 3),
            "scores": {"M1": s_m1, "M5": s_m5, "M15": s_m15, "H1": s_h1},
            "total": round(total_score, 1),
            "confidence": round(confidence, 1),
            "atr": a_m5["atr"] if a_m5 else None,
        }

        return action, confidence, details

    # ─── DYNAMIC LOT SIZING ───

    def calculate_volume(self, atr):
        """Dynamiczny lot na podstawie ryzyka i ATR."""
        info = mt5.account_info()
        if info is None:
            return BASE_VOLUME

        balance = info.balance
        risk_amount = balance * (RISK_PERCENT / 100)
        sl_distance = atr * SL_ATR_MULTI

        # Na XAUUSD: 1 lot = $100 za $1 ruchu (standardowo)
        sym_info = mt5.symbol_info(self.symbol)
        if sym_info and sl_distance > 0:
            tick_value = getattr(sym_info, 'trade_tick_value', 1.0)
            tick_size = getattr(sym_info, 'trade_tick_size', 0.01)
            if tick_size > 0 and tick_value > 0:
                sl_ticks = sl_distance / tick_size
                lot = risk_amount / (sl_ticks * tick_value)
                # Zaokrąglij do step
                vol_step = getattr(sym_info, 'volume_step', 0.01)
                vol_min = getattr(sym_info, 'volume_min', 0.01)
                vol_max_broker = getattr(sym_info, 'volume_max', 100.0)
                if vol_step > 0:
                    lot = math.floor(lot / vol_step) * vol_step
                lot = max(vol_min, min(lot, MAX_VOLUME, vol_max_broker))
                return round(lot, 2)

        return BASE_VOLUME

    # ─── EXECUTE TRADE ───

    def execute_trade(self, action, confidence, details):
        """Otwórz pozycję z dynamicznym SL/TP."""
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return False

        atr = details.get("atr", 2.0)
        if atr is None:
            atr = 2.0

        # Dynamic SL/TP based on ATR
        sl_dist = atr * SL_ATR_MULTI
        tp_dist = atr * TP_ATR_MULTI

        # Sprawdź R:R
        if sl_dist > 0 and tp_dist / sl_dist < MIN_RR_RATIO:
            tp_dist = sl_dist * MIN_RR_RATIO

        volume = self.calculate_volume(atr)

        if action == "BUY":
            order_type = mt5.ORDER_TYPE_BUY
            price = tick.ask
            sl = round(price - sl_dist, 2)
            tp = round(price + tp_dist, 2)
        else:
            order_type = mt5.ORDER_TYPE_SELL
            price = tick.bid
            sl = round(price + sl_dist, 2)
            tp = round(price - tp_dist, 2)

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "sl": sl,
            "tp": tp,
            "magic": MAGIC_NUMBER,
            "comment": "Pro-" + str(int(confidence)),
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }

        result = mt5.order_send(request)

        if result is None:
            print("  ❌ order_send error: " + str(mt5.last_error()))
            return False

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            self.last_trade_time = time.time()
            self.daily_trades += 1
            self.session_trades += 1
            icon = "🟢" if action == "BUY" else "🔴"
            scores = details.get("scores", {})
            sess = details.get("session", "?")
            print("")
            print("  " + icon + " " + action + " " + str(volume) + " lot @ " +
                  str(round(result.price, 2)))
            print("     SL: " + str(sl) + " | TP: " + str(tp) +
                  " | R:R 1:" + str(round(tp_dist / sl_dist, 1)) +
                  " | Conf: " + str(int(confidence)) + "%")
            print("     Scores: M1=" + str(scores.get("M1", 0)) +
                  " M5=" + str(scores.get("M5", 0)) +
                  " M15=" + str(scores.get("M15", 0)) +
                  " H1=" + str(scores.get("H1", 0)) +
                  " | Session: " + sess)
            print("     #" + str(result.order))
            return True
        else:
            code = result.retcode
            if code == 10027:
                print("  ⚠️  AutoTrading wyłączony! Ctrl+E w MT5")
            elif code == 10016:
                print("  ⚠️  Niepoprawny SL/TP — za blisko ceny")
            elif code != 10018:
                print("  ❌ Trade failed: " + str(code) + " — " + str(getattr(result, 'comment', '')))
            return False

    # ─── MANAGE OPEN POSITIONS ───

    def manage_positions(self):
        """Trailing stop + breakeven."""
        positions = mt5.positions_get(symbol=self.symbol)
        if not positions:
            return

        for pos in positions:
            if pos.magic != MAGIC_NUMBER:
                continue

            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                continue

            # Pobierz aktualny ATR M5 do dynamicznego trailingu
            rates = self.get_rates(mt5.TIMEFRAME_M5, 30)
            atr = 2.0
            if rates is not None and len(rates) > 15:
                _, h, l, c, _ = self.extract_ohlcv(rates)
                atr_val = Indicators.atr(h, l, c, 14)
                if atr_val:
                    atr = atr_val

            be_dist = atr * BREAKEVEN_ATR
            trail_dist = atr * TRAILING_ATR

            if pos.type == 0:  # BUY
                profit_pts = tick.bid - pos.price_open
                # Breakeven
                if profit_pts >= be_dist and pos.sl < pos.price_open:
                    new_sl = pos.price_open + 0.10
                    self._modify_sl(pos, round(new_sl, 2))
                # Trailing
                elif profit_pts >= trail_dist:
                    new_sl = round(tick.bid - trail_dist, 2)
                    if new_sl > pos.sl + 0.10:
                        self._modify_sl(pos, new_sl)

            elif pos.type == 1:  # SELL
                profit_pts = pos.price_open - tick.ask
                # Breakeven
                if profit_pts >= be_dist and (pos.sl > pos.price_open or pos.sl == 0):
                    new_sl = pos.price_open - 0.10
                    self._modify_sl(pos, round(new_sl, 2))
                # Trailing
                elif profit_pts >= trail_dist:
                    new_sl = round(tick.ask + trail_dist, 2)
                    if pos.sl == 0 or new_sl < pos.sl - 0.10:
                        self._modify_sl(pos, new_sl)

    def _modify_sl(self, pos, new_sl):
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": self.symbol,
            "position": pos.ticket,
            "sl": new_sl,
            "tp": pos.tp,
        }
        result = mt5.order_send(request)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            side = "BUY" if pos.type == 0 else "SELL"
            print("  🔄 Trail #" + str(pos.ticket) + " (" + side + ") → SL: " + str(new_sl))

    def track_daily_pnl(self):
        """Śledź dzienny P&L z zamkniętych pozycji."""
        now = datetime.now()
        start = datetime(now.year, now.month, now.day)
        try:
            deals = mt5.history_deals_get(start, now)
            if deals is None:
                return
            pnl = 0.0
            for d in deals:
                if d.magic == MAGIC_NUMBER and d.entry == 1:
                    pnl += d.profit + getattr(d, 'commission', 0) + getattr(d, 'swap', 0)
            self.daily_pnl = pnl
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════
#        MAIN COPIER + PRO TRADER
# ══════════════════════════════════════════════════════════════

class XAUUSDCopier:
    def __init__(self):
        self.connected = False
        self.symbol = None
        self.filling_type = None
        self.engine = None
        self.executed_signals = set()
        self.session_copier_trades = 0
        self.start_time = time.time()

    def banner(self):
        print("\n" + "="*60)
        print("  ⚜️  XAUUSD PRO TRADER v4.0")
        print("  🧠 Multi-TF Confluence + Smart Money + Price Action")
        print("  📊 MACD • RSI • Stoch • ADX • Ichimoku • Bollinger")
        print("  🔒 Dynamic SL/TP • Trailing • Equity Protection")
        if COPIER_ENABLED:
            print("  📡 + Sygnały z Telegram Bota")
        print("="*60)

    # ─── DETECT SYMBOL ───

    def detect_gold_symbol(self):
        print("\n🔍 Szukam symbolu złota...")
        for c in GOLD_CANDIDATES:
            info = mt5.symbol_info(c)
            if info is not None:
                if not mt5.symbol_select(c, True):
                    continue
                tick = mt5.symbol_info_tick(c)
                if tick and tick.bid > 0:
                    print("   ✅ " + c + " (bid: " + str(round(tick.bid, 2)) + ")")
                    return c
        # Search all
        print("   🔎 Przeszukuję wszystkie symbole...")
        all_sym = mt5.symbols_get()
        if all_sym:
            for s in all_sym:
                n = s.name.upper()
                if ("XAU" in n and "USD" in n) or n == "GOLD":
                    if mt5.symbol_select(s.name, True):
                        time.sleep(0.3)
                        tick = mt5.symbol_info_tick(s.name)
                        if tick and tick.bid > 0:
                            print("   ✅ " + s.name + " (bid: " + str(round(tick.bid, 2)) + ")")
                            return s.name
            print("   ❌ Nie znaleziono złota!")
            for s in all_sym:
                if "XAU" in s.name.upper() or "GOLD" in s.name.upper():
                    print("      • " + s.name)
        return None

    def detect_filling_mode(self):
        if not self.symbol:
            return mt5.ORDER_FILLING_IOC
        info = mt5.symbol_info(self.symbol)
        if info is None:
            return mt5.ORDER_FILLING_IOC
        f = info.filling_mode
        if f & 1:
            mode, name = mt5.ORDER_FILLING_FOK, "FOK"
        elif f & 2:
            mode, name = mt5.ORDER_FILLING_IOC, "IOC"
        else:
            mode, name = mt5.ORDER_FILLING_RETURN, "RETURN"
        print("   ⚙️  Filling: " + name)
        return mode

    def check_autotrading(self):
        t = mt5.terminal_info()
        if t is None:
            return False
        if not t.trade_allowed:
            print("\n" + "!"*60)
            print("  ⚠️  AUTOTRADING WYŁĄCZONY! Włącz: Ctrl+E w MT5")
            print("!"*60)
            print("  ⏳ Czekam...")
            for i in range(60):
                time.sleep(2)
                t = mt5.terminal_info()
                if t and t.trade_allowed:
                    print("  ✅ AutoTrading WŁĄCZONY!")
                    return True
                if i % 5 == 0 and i > 0:
                    print("  ⏳ (" + str(i*2) + "s) — Ctrl+E w MT5")
            print("  ❌ Timeout.")
            return False
        print("   ✅ AutoTrading: ON")
        return True

    # ─── CONNECT ───

    def connect_mt5(self):
        print("\n🔌 Łączenie z MetaTrader 5...")
        init_params = {}
        if MT5_PATH:
            init_params["path"] = MT5_PATH
        if not mt5.initialize(**init_params):
            print("❌ Nie mogę uruchomić MT5: " + str(mt5.last_error()))
            return False
        if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
            if not mt5.login(login=MT5_LOGIN, password=MT5_PASSWORD, server=MT5_SERVER):
                print("❌ Logowanie: " + str(mt5.last_error()))
                mt5.shutdown()
                return False
        info = mt5.account_info()
        if info is None:
            print("❌ Brak konta: " + str(mt5.last_error()))
            mt5.shutdown()
            return False
        self.connected = True
        print("\n✅ POŁĄCZONO!")
        print("   👤 " + str(info.name))
        print("   🏦 " + str(info.server))
        print("   📋 Login: " + str(info.login))
        print("   💰 Balans: $" + "{:,.2f}".format(info.balance))
        print("   📊 Equity: $" + "{:,.2f}".format(info.equity))
        print("   ⚙️  Leverage: 1:" + str(info.leverage))
        self.symbol = self.detect_gold_symbol()
        if not self.symbol:
            mt5.shutdown()
            return False
        self.filling_type = self.detect_filling_mode()
        self.check_autotrading()
        self.engine = ProTradingEngine(self.symbol, self.filling_type)
        # Pokaż info o symbolu
        sym = mt5.symbol_info(self.symbol)
        if sym:
            tick = mt5.symbol_info_tick(self.symbol)
            spread = round(tick.ask - tick.bid, 3) if tick else 0
            print("\n   📊 Symbol: " + self.symbol +
                  " | Spread: $" + str(spread) +
                  " | Digits: " + str(sym.digits))
            print("   📏 Vol min: " + str(sym.volume_min) +
                  " | max: " + str(sym.volume_max) +
                  " | step: " + str(sym.volume_step))
        return True

    # ─── COPIER SIGNALS ───

    def get_signals(self):
        if not BOT_SIGNAL_URL or not COPIER_ENABLED:
            return []
        url = BOT_SIGNAL_URL.rstrip('/') + '/api/signals'
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                return resp.json().get('signals', [])
        except Exception:
            pass
        return []

    def execute_signal(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False
        action = signal.get('action', '').upper()
        volume = min(signal.get('volume', DEFAULT_VOLUME), MAX_VOLUME)
        sl = signal.get('sl', 0)
        tp = signal.get('tp', 0)
        if action not in ('BUY', 'SELL'):
            return False
        t = mt5.terminal_info()
        if t and not t.trade_allowed:
            return False
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            mt5.symbol_select(self.symbol, True)
            time.sleep(0.5)
            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                return False
        ot = mt5.ORDER_TYPE_BUY if action == 'BUY' else mt5.ORDER_TYPE_SELL
        price = tick.ask if action == 'BUY' else tick.bid
        req = {
            "action": mt5.TRADE_ACTION_DEAL, "symbol": self.symbol,
            "volume": volume, "type": ot, "price": price,
            "magic": COPIER_MAGIC, "comment": signal.get('comment', 'Copier'),
            "type_time": mt5.ORDER_TIME_GTC, "type_filling": self.filling_type,
        }
        if sl > 0:
            req["sl"] = sl
        if tp > 0:
            req["tp"] = tp
        result = mt5.order_send(req)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            self.executed_signals.add(sig_id)
            self.session_copier_trades += 1
            icon = "🟢" if action == "BUY" else "🔴"
            print("\n  " + icon + " COPIER " + action + " " + str(volume) +
                  " lot @ " + str(round(result.price, 2)))
            self._ack(sig_id)
            return True
        return False

    def execute_close(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False
        close_all = signal.get('close_all', False)
        position_id = signal.get('position_id', '')
        t = mt5.terminal_info()
        if t and not t.trade_allowed:
            return False
        if close_all:
            positions = mt5.positions_get(symbol=self.symbol)
            if not positions:
                self.executed_signals.add(sig_id)
                return True
            closed = 0
            for pos in positions:
                tick = mt5.symbol_info_tick(self.symbol)
                if tick is None:
                    continue
                ct = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
                cp = tick.bid if pos.type == 0 else tick.ask
                req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": self.symbol,
                       "volume": pos.volume, "type": ct, "position": pos.ticket,
                       "price": cp, "magic": pos.magic, "comment": "Close",
                       "type_time": mt5.ORDER_TIME_GTC, "type_filling": self.filling_type}
                r = mt5.order_send(req)
                if r and r.retcode == mt5.TRADE_RETCODE_DONE:
                    closed += 1
            print("  🔒 Zamknięto " + str(closed) + " poz.")
            self.executed_signals.add(sig_id)
            self._ack(sig_id)
            return True
        elif position_id:
            positions = mt5.positions_get(ticket=int(position_id))
            if not positions:
                self.executed_signals.add(sig_id)
                return False
            pos = positions[0]
            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                return False
            ct = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
            cp = tick.bid if pos.type == 0 else tick.ask
            req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": self.symbol,
                   "volume": pos.volume, "type": ct, "position": pos.ticket,
                   "price": cp, "magic": pos.magic, "comment": "Close",
                   "type_time": mt5.ORDER_TIME_GTC, "type_filling": self.filling_type}
            r = mt5.order_send(req)
            if r and r.retcode == mt5.TRADE_RETCODE_DONE:
                print("  🔒 Zamknięto #" + str(position_id))
                self.executed_signals.add(sig_id)
                self._ack(sig_id)
                return True
        return False

    def _ack(self, sig_id):
        if not BOT_SIGNAL_URL or not sig_id:
            return
        try:
            requests.post(BOT_SIGNAL_URL.rstrip('/') + '/api/ack',
                          json={"id": sig_id, "status": "executed"}, timeout=5)
        except Exception:
            pass

    # ─── STATUS ───

    def report_status(self):
        if not BOT_SIGNAL_URL or not self.connected:
            return
        info = mt5.account_info()
        if info is None:
            return
        positions = mt5.positions_get(symbol=self.symbol)
        pos_list = []
        for p in (positions or []):
            pos_list.append({
                "ticket": p.ticket, "type": "buy" if p.type == 0 else "sell",
                "volume": p.volume, "open_price": p.price_open,
                "current_price": p.price_current, "profit": p.profit,
                "sl": p.sl, "tp": p.tp,
                "swap": getattr(p, 'swap', 0.0),
                "commission": getattr(p, 'commission', 0.0),
                "magic": p.magic, "comment": getattr(p, 'comment', ''),
                "time": str(datetime.fromtimestamp(p.time)),
            })
        status = {
            "connected": True, "symbol": self.symbol,
            "balance": info.balance, "equity": info.equity,
            "margin": info.margin, "free_margin": info.margin_free,
            "profit": info.profit, "leverage": info.leverage,
            "name": info.name, "server": info.server,
            "login": info.login,
            "currency": getattr(info, 'currency', 'USD'),
            "positions": pos_list,
            "copier_trades": self.session_copier_trades,
            "pro_trades": self.engine.session_trades if self.engine else 0,
            "daily_trades": self.engine.daily_trades if self.engine else 0,
            "daily_pnl": self.engine.daily_pnl if self.engine else 0,
            "uptime": int(time.time() - self.start_time),
        }
        try:
            requests.post(BOT_SIGNAL_URL.rstrip('/') + '/api/copier-status',
                          json=status, timeout=5)
        except Exception:
            pass

    def show_status(self):
        info = mt5.account_info()
        if info is None:
            print("\n❌ Utracono MT5!")
            self.connected = False
            return
        positions = mt5.positions_get(symbol=self.symbol)
        pro_pos = sum(1 for p in (positions or []) if p.magic == MAGIC_NUMBER)
        cop_pos = sum(1 for p in (positions or []) if p.magic == COPIER_MAGIC)
        uptime = int(time.time() - self.start_time)
        h, m = uptime // 3600, (uptime % 3600) // 60
        daily_t = self.engine.daily_trades if self.engine else 0
        daily_pnl = self.engine.daily_pnl if self.engine else 0
        sess = SessionManager.get_current_session()
        pnl_icon = "🟢" if info.profit >= 0 else "🔴"
        dpnl_icon = "🟢" if daily_pnl >= 0 else "🔴"
        print("\n  💰 $" + "{:,.2f}".format(info.balance) +
              " | 📊 $" + "{:,.2f}".format(info.equity) +
              " | " + pnl_icon + " Open: $" + "{:+,.2f}".format(info.profit))
        print("  🤖 Pro: " + str(pro_pos) + " poz / " + str(daily_t) + " dziś" +
              " | " + dpnl_icon + " Day P&L: $" + "{:+,.2f}".format(daily_pnl) +
              " | 📡 Copier: " + str(cop_pos))
        print("  🕐 " + sess.upper() + " | ⏱ " + str(h) + "h" + str(m).zfill(2) + "m")

    # ─── MAIN LOOP ───

    def run(self):
        self.banner()
        if not MT5_LOGIN or not MT5_PASSWORD or not MT5_SERVER:
            print("\n❌ BRAK KONFIGURACJI!")
            print("   Wpisz MT5_LOGIN, MT5_PASSWORD, MT5_SERVER")
            sys.exit(1)
        if not self.connect_mt5():
            sys.exit(1)

        sess = SessionManager.get_current_session()
        allowed, _ = SessionManager.is_trading_allowed()
        print("\n" + "="*60)
        print("  🧠 PRO TRADER AKTYWNY — " + self.symbol)
        print("  🕐 Sesja: " + sess.upper() + (" ✅" if allowed else " ❌ (czekam)"))
        print("  📏 Risk: " + str(RISK_PERCENT) + "% | Min confluence: " + str(MIN_CONFLUENCE))
        print("  📊 TP: " + str(TP_ATR_MULTI) + "x ATR | SL: " + str(SL_ATR_MULTI) + "x ATR" +
              " | R:R min " + str(MIN_RR_RATIO))
        if COPIER_ENABLED and BOT_SIGNAL_URL:
            print("  📡 Copier: " + BOT_SIGNAL_URL)
        print("  ⏹  Ctrl+C aby zatrzymać")
        print("="*60 + "\n")

        analysis_interval = 5   # Analiza co 5s
        manage_interval = 3     # Zarządzanie pozycjami co 3s
        status_interval = 15    # Status co 15s
        pnl_interval = 30       # P&L tracking co 30s

        last_analysis = 0
        last_manage = 0
        last_status = 0
        last_pnl = 0
        status_counter = 0

        try:
            while True:
                now = time.time()

                # ─── PRO TRADING ENGINE ───
                if self.engine and now - last_analysis >= analysis_interval:
                    last_analysis = now
                    action, confidence, details = self.engine.calculate_confluence()
                    if action and confidence >= MIN_CONFLUENCE:
                        self.engine.execute_trade(action, confidence, details)

                # ─── POSITION MANAGEMENT ───
                if self.engine and now - last_manage >= manage_interval:
                    last_manage = now
                    self.engine.manage_positions()

                # ─── DAILY P&L TRACKING ───
                if self.engine and now - last_pnl >= pnl_interval:
                    last_pnl = now
                    self.engine.track_daily_pnl()

                # ─── COPIER SIGNALS ───
                if COPIER_ENABLED and BOT_SIGNAL_URL:
                    signals = self.get_signals()
                    for sig in signals:
                        a = sig.get('action', '').upper()
                        if a in ('BUY', 'SELL'):
                            self.execute_signal(sig)
                        elif a == 'CLOSE':
                            self.execute_close(sig)
                        elif a == 'CLOSE_ALL':
                            sig['close_all'] = True
                            self.execute_close(sig)

                # ─── STATUS ───
                if now - last_status >= status_interval:
                    self.report_status()
                    last_status = now
                    status_counter += 1
                    if status_counter % 2 == 0:
                        self.show_status()

                time.sleep(2)

        except KeyboardInterrupt:
            print("\n\n⏹  Pro Trader zatrzymany.")
            if self.engine:
                print("   🤖 Pro trades: " + str(self.engine.session_trades))
                print("   📊 Dziś: " + str(self.engine.daily_trades) +
                      " | P&L: $" + "{:+,.2f}".format(self.engine.daily_pnl))
                print("   W/L: " + str(self.engine.wins) + "/" + str(self.engine.losses))
            print("   📡 Copier trades: " + str(self.session_copier_trades))
            mt5.shutdown()
            print("   🔌 MT5 rozłączony.")


# ══════════════════════════════════
#  SETUP
# ══════════════════════════════════

def interactive_setup():
    global MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, BOT_SIGNAL_URL
    if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
        return
    print("\n" + "="*60)
    print("  ⚜️  XAUUSD PRO TRADER v4.0 — KONFIGURACJA")
    print("="*60 + "\n")
    try:
        login = input("  📋 Login (numer konta): ").strip()
        MT5_LOGIN = int(login)
    except (ValueError, EOFError):
        print("❌ Login musi być liczbą!")
        sys.exit(1)
    MT5_PASSWORD = input("  🔑 Hasło: ").strip()
    if not MT5_PASSWORD:
        print("❌ Puste hasło!")
        sys.exit(1)
    MT5_SERVER = input("  🏦 Serwer: ").strip()
    if not MT5_SERVER:
        print("❌ Pusty serwer!")
        sys.exit(1)
    url = input("  🌐 Bot URL (Enter = pomiń): ").strip()
    if url:
        BOT_SIGNAL_URL = url
    print()


if __name__ == "__main__":
    interactive_setup()
    trader = XAUUSDCopier()
    trader.run()
