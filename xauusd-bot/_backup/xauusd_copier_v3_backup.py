"""
╔══════════════════════════════════════════════════════════════╗
║  XAUUSD SCALPER v3.0                                        ║
║  Autonomiczny scalper + odbieranie sygnałów z bota           ║
║                                                              ║
║  Instrukcja:                                                 ║
║  1. Zainstaluj: pip install MetaTrader5 requests numpy       ║
║  2. Wpisz swoje dane poniżej (login, hasło, serwer)        ║
║  3. Uruchom: python xauusd_copier.py                        ║
║  4. Gotowe — scalper handluje automatycznie!                ║
║                                                              ║
║  v3.0: Wbudowany silnik scalpingowy + sygnały z bota        ║
║        Auto-detekcja symbolu, filling, AutoTrading           ║
║                                                              ║
║  Działa z: FTMO, GetLeveraged, każdy broker MT5             ║
║  Zero MetaApi, zero EA — oficjalne MetaQuotes API           ║
╚══════════════════════════════════════════════════════════════╝
"""

import MetaTrader5 as mt5
import requests
import time
import json
import os
import sys
import math
from datetime import datetime, timedelta
from collections import deque

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

# ══════════════════════════════════
#  KONFIGURACJA — WPISZ SWOJE DANE
# ══════════════════════════════════

MT5_LOGIN    = 0          # ← Twój numer konta MT5 (np. 12345678)
MT5_PASSWORD = ""         # ← Hasło do konta MT5
MT5_SERVER   = ""         # ← Serwer brokera (np. "FTMO-Server", "Leveraged-Live")

# URL bota — dostaniesz z Telegrama po kliknięciu 🔗 Copier Setup
BOT_SIGNAL_URL = ""       # ← np. "https://xxx.trycloudflare.com"

# Opcjonalne — ścieżka do MT5 (auto-detect jeśli puste)
MT5_PATH = ""             # ← np. "C:\\Program Files\\MetaTrader 5\\terminal64.exe"

# ══════════════════════════════════
#  USTAWIENIA SCALPERA
# ══════════════════════════════════

SCALP_ENABLED    = True        # Włącz autonomiczny scalping
SCALP_VOLUME     = 0.10        # Lot size na scalp (0.05-0.2 bezpieczne)
SCALP_TP_POINTS  = 2.0         # Take Profit w USD na cenę złota ($2.0 = ~$20 na 0.1 lot)
SCALP_SL_POINTS  = 3.0         # Stop Loss w USD na cenę ($3.0 = ~$30 na 0.1 lot)
SCALP_TRAILING   = 1.0         # Trailing stop — aktywacja po $1.0 w proficie
SCALP_BREAKEVEN  = 0.8         # Przesuń SL na BE po $0.80 profitu
SCALP_MAX_POS    = 3           # Max jednoczesnych pozycji scalpera
SCALP_COOLDOWN   = 30          # Sekund między scalpami (min)
SCALP_MAX_SPREAD = 50          # Max spread w punktach (0.50 USD)
SCALP_MAX_DAILY  = 30          # Max scalpów dziennie
SCALP_MAGIC      = 888999      # Magic number scalpera (oddzielny od copiera)

# ══════════════════════════════════
#  USTAWIENIA COPIERA (sygnały z bota)
# ══════════════════════════════════

COPIER_ENABLED  = True         # Odbieraj też sygnały z Telegram bota
DEFAULT_VOLUME  = 0.1          # Domyślny lot dla sygnałów z bota
MAX_VOLUME      = 1.0
MAX_POSITIONS   = 5
COPIER_MAGIC    = 777888

# ══════════════════════════════════
#  SYMBOLE GOLD
# ══════════════════════════════════

GOLD_SYMBOL_CANDIDATES = [
    "XAUUSD", "GOLD", "XAUUSDm", "XAUUSD.a", "XAUUSD.i",
    "XAU/USD", "GOLD.a", "GOLDm", "GOLD.i", "XAUUSDc",
    "XAUUSD.raw", "XAUUSD.ecn", "XAUUSD.pro", "XAUUSD.std",
    "Gold", "gold", "XAUUSD.", "XAU_USD",
]


# ══════════════════════════════════════════════════════════════
#  SILNIK SCALPINGOWY
# ══════════════════════════════════════════════════════════════

class ScalpEngine:
    """Autonomiczny silnik scalpingowy na XAUUSD."""

    def __init__(self, symbol, filling_type):
        self.symbol = symbol
        self.filling_type = filling_type
        self.last_scalp_time = 0
        self.daily_scalps = 0
        self.daily_profit = 0.0
        self.daily_reset_date = datetime.now().date()
        self.wins = 0
        self.losses = 0
        self.total_profit = 0.0

        # Cache świec
        self._candle_cache = {}
        self._last_candle_fetch = 0

    # ─── POBRANIE ŚWIEC ───

    def get_candles(self, timeframe, count=100):
        """Pobierz ostatnie świece."""
        now = time.time()
        cache_key = (timeframe, count)

        # Cache na 2 sekundy
        if cache_key in self._candle_cache and now - self._last_candle_fetch < 2:
            return self._candle_cache[cache_key]

        rates = mt5.copy_rates_from_pos(self.symbol, timeframe, 0, count)
        if rates is None or len(rates) == 0:
            return None

        self._candle_cache[cache_key] = rates
        self._last_candle_fetch = now
        return rates

    # ─── WSKAŹNIKI ───

    def calc_ema(self, closes, period):
        """Oblicz EMA."""
        if len(closes) < period:
            return None
        multiplier = 2.0 / (period + 1)
        ema = [closes[0]]
        for c in closes[1:]:
            ema.append(c * multiplier + ema[-1] * (1 - multiplier))
        return ema

    def calc_rsi(self, closes, period=14):
        """Oblicz RSI."""
        if len(closes) < period + 1:
            return None

        gains = []
        losses = []
        for i in range(1, len(closes)):
            diff = closes[i] - closes[i-1]
            gains.append(max(diff, 0))
            losses.append(max(-diff, 0))

        avg_gain = sum(gains[:period]) / period
        avg_loss = sum(losses[:period]) / period

        for i in range(period, len(gains)):
            avg_gain = (avg_gain * (period - 1) + gains[i]) / period
            avg_loss = (avg_loss * (period - 1) + losses[i]) / period

        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        return 100.0 - (100.0 / (1.0 + rs))

    def calc_atr(self, rates, period=14):
        """Oblicz ATR z OHLC."""
        if len(rates) < period + 1:
            return None

        trs = []
        for i in range(1, len(rates)):
            h = rates[i]['high']
            l = rates[i]['low']
            pc = rates[i-1]['close']
            tr = max(h - l, abs(h - pc), abs(l - pc))
            trs.append(tr)

        if len(trs) < period:
            return None

        atr = sum(trs[:period]) / period
        for i in range(period, len(trs)):
            atr = (atr * (period - 1) + trs[i]) / period
        return atr

    def calc_bollinger(self, closes, period=20, std_dev=2.0):
        """Oblicz Bollinger Bands."""
        if len(closes) < period:
            return None, None, None
        recent = closes[-period:]
        mid = sum(recent) / period
        variance = sum((c - mid) ** 2 for c in recent) / period
        std = math.sqrt(variance)
        return mid - std_dev * std, mid, mid + std_dev * std

    def calc_vwap_approx(self, rates, period=20):
        """Przybliżony VWAP z wolumenu tickowego."""
        if len(rates) < period:
            return None
        recent = rates[-period:]
        total_vol = 0
        total_pv = 0
        for r in recent:
            typical = (r['high'] + r['low'] + r['close']) / 3
            vol = r['tick_volume'] if r['tick_volume'] > 0 else 1
            total_pv += typical * vol
            total_vol += vol
        if total_vol == 0:
            return None
        return total_pv / total_vol

    # ─── ANALIZA MOMENTUM ───

    def analyze_momentum(self, rates_m1):
        """Analiza momentum — szybkość i kierunek ruchu ceny."""
        if rates_m1 is None or len(rates_m1) < 20:
            return 0, 0

        closes = [r['close'] for r in rates_m1]

        # Momentum ostatnich 5 świec
        mom5 = closes[-1] - closes[-6] if len(closes) > 5 else 0
        # Momentum ostatnich 3 świec
        mom3 = closes[-1] - closes[-4] if len(closes) > 3 else 0

        # Zlicz świece w jednym kierunku (streak)
        streak = 0
        direction = 0
        for i in range(len(closes) - 1, max(0, len(closes) - 8), -1):
            diff = closes[i] - closes[i-1]
            if diff > 0.05:
                if direction == 0:
                    direction = 1
                if direction == 1:
                    streak += 1
                else:
                    break
            elif diff < -0.05:
                if direction == 0:
                    direction = -1
                if direction == -1:
                    streak += 1
                else:
                    break
            else:
                break

        strength = min(100, abs(mom5) * 30 + streak * 15)
        return direction, strength

    # ─── ANALIZA MEAN REVERSION ───

    def analyze_mean_reversion(self, rates_m1):
        """Sprawdź czy cena odchyliła się za daleko od średniej."""
        if rates_m1 is None or len(rates_m1) < 30:
            return 0, 0

        closes = [r['close'] for r in rates_m1]
        price = closes[-1]

        bb_low, bb_mid, bb_high = self.calc_bollinger(closes, period=20, std_dev=2.0)
        if bb_low is None:
            return 0, 0

        bb_width = bb_high - bb_low
        if bb_width < 0.5:
            return 0, 0

        bb_position = (price - bb_mid) / (bb_width / 2) if bb_width > 0 else 0

        rsi = self.calc_rsi(closes, 14)
        if rsi is None:
            return 0, 0

        direction = 0
        strength = 0

        # Oversold — BUY
        if bb_position < -0.85 and rsi < 30:
            direction = 1
            strength = min(100, int(abs(bb_position) * 40 + (30 - rsi)))
        # Overbought — SELL
        elif bb_position > 0.85 and rsi > 70:
            direction = -1
            strength = min(100, int(abs(bb_position) * 40 + (rsi - 70)))

        return direction, strength

    # ─── ANALIZA BREAKOUT ───

    def analyze_breakout(self, rates_m1, rates_m5):
        """Wykryj breakout z konsolidacji."""
        if rates_m1 is None or len(rates_m1) < 30:
            return 0, 0
        if rates_m5 is None or len(rates_m5) < 20:
            return 0, 0

        highs_m5 = [r['high'] for r in rates_m5[-20:]]
        lows_m5 = [r['low'] for r in rates_m5[-20:]]

        recent_high = max(highs_m5[-10:])
        recent_low = min(lows_m5[-10:])
        recent_range = recent_high - recent_low

        price = rates_m1[-1]['close']

        atr = self.calc_atr(rates_m5, 14)
        if atr is None or atr < 0.1:
            return 0, 0

        if recent_range > 1.5 * atr:
            return 0, 0

        direction = 0
        strength = 0

        if price > recent_high + 0.3:
            direction = 1
            strength = min(100, int((price - recent_high) / atr * 60 + 30))
        elif price < recent_low - 0.3:
            direction = -1
            strength = min(100, int((recent_low - price) / atr * 60 + 30))

        return direction, strength

    # ─── EMA CROSSOVER ───

    def analyze_ema_cross(self, rates_m1):
        """EMA fast/slow crossover na M1."""
        if rates_m1 is None or len(rates_m1) < 30:
            return 0, 0

        closes = [r['close'] for r in rates_m1]

        ema_fast = self.calc_ema(closes, 8)
        ema_slow = self.calc_ema(closes, 21)

        if ema_fast is None or ema_slow is None:
            return 0, 0

        fast_now = ema_fast[-1]
        slow_now = ema_slow[-1]
        fast_prev = ema_fast[-2]
        slow_prev = ema_slow[-2]
        fast_prev2 = ema_fast[-3]
        slow_prev2 = ema_slow[-3]

        direction = 0
        strength = 0

        # Bullish cross
        if fast_prev2 <= slow_prev2 and fast_prev > slow_prev and fast_now > slow_now:
            direction = 1
            gap = fast_now - slow_now
            strength = min(100, int(gap * 50 + 40))
        # Bearish cross
        elif fast_prev2 >= slow_prev2 and fast_prev < slow_prev and fast_now < slow_now:
            direction = -1
            gap = slow_now - fast_now
            strength = min(100, int(gap * 50 + 40))
        # Trwający trend
        elif fast_now > slow_now and fast_now > fast_prev:
            direction = 1
            strength = min(60, int((fast_now - slow_now) * 30))
        elif fast_now < slow_now and fast_now < fast_prev:
            direction = -1
            strength = min(60, int((slow_now - fast_now) * 30))

        return direction, strength

    # ─── GŁÓWNA DECYZJA ───

    def should_scalp(self):
        """
        Główna logika: czy otworzyć scalp?
        Zwraca: (action, confidence) — 'BUY'/'SELL'/None, 0-100.
        """
        # Reset dzienny
        today = datetime.now().date()
        if today != self.daily_reset_date:
            self.daily_scalps = 0
            self.daily_profit = 0.0
            self.daily_reset_date = today

        if self.daily_scalps >= SCALP_MAX_DAILY:
            return None, 0

        if time.time() - self.last_scalp_time < SCALP_COOLDOWN:
            return None, 0

        # Sprawdź spread
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return None, 0
        spread = (tick.ask - tick.bid) * 100
        if spread > SCALP_MAX_SPREAD:
            return None, 0

        # Sprawdź otwarte scalpy
        positions = mt5.positions_get(symbol=self.symbol)
        scalp_positions = 0
        if positions:
            for p in positions:
                if p.magic == SCALP_MAGIC:
                    scalp_positions += 1
        if scalp_positions >= SCALP_MAX_POS:
            return None, 0

        # Pobierz świece
        rates_m1 = self.get_candles(mt5.TIMEFRAME_M1, 100)
        rates_m5 = self.get_candles(mt5.TIMEFRAME_M5, 50)

        if rates_m1 is None or len(rates_m1) < 30:
            return None, 0

        # ─── MULTI-STRATEGIA ───

        mom_dir, mom_str = self.analyze_momentum(rates_m1)
        mr_dir, mr_str = self.analyze_mean_reversion(rates_m1)
        bo_dir, bo_str = self.analyze_breakout(rates_m1, rates_m5)
        ema_dir, ema_str = self.analyze_ema_cross(rates_m1)

        # ─── SCORING ───

        buy_score = 0
        sell_score = 0
        signals_count = 0

        strategies = [
            ("MOM", mom_dir, mom_str, 1.5),
            ("MR",  mr_dir,  mr_str,  1.2),
            ("BO",  bo_dir,  bo_str,  1.8),
            ("EMA", ema_dir, ema_str, 1.3),
        ]

        for name, direction, strength, weight in strategies:
            if strength < 25:
                continue
            signals_count += 1
            if direction == 1:
                buy_score += strength * weight
            elif direction == -1:
                sell_score += strength * weight

        if signals_count < 2:
            return None, 0

        # M5 trend confirmation
        m5_trend = 0
        if rates_m5 is not None and len(rates_m5) >= 5:
            m5_closes = [r['close'] for r in rates_m5]
            m5_ema5 = self.calc_ema(m5_closes, 5)
            if m5_ema5:
                if m5_ema5[-1] > m5_ema5[-3]:
                    m5_trend = 1
                elif m5_ema5[-1] < m5_ema5[-3]:
                    m5_trend = -1

        if m5_trend == 1:
            buy_score *= 1.2
        elif m5_trend == -1:
            sell_score *= 1.2

        # Decyzja
        min_score = 80
        action = None
        confidence = 0

        if buy_score > sell_score and buy_score >= min_score:
            action = 'BUY'
            confidence = min(100, int(buy_score / 3))
        elif sell_score > buy_score and sell_score >= min_score:
            action = 'SELL'
            confidence = min(100, int(sell_score / 3))

        return action, confidence

    # ─── WYKONANIE SCALPA ───

    def execute_scalp(self, action, confidence):
        """Otwórz pozycję scalpingową."""
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return False

        if action == 'BUY':
            order_type = mt5.ORDER_TYPE_BUY
            price = tick.ask
            sl = price - SCALP_SL_POINTS
            tp = price + SCALP_TP_POINTS
        else:
            order_type = mt5.ORDER_TYPE_SELL
            price = tick.bid
            sl = price + SCALP_SL_POINTS
            tp = price - SCALP_TP_POINTS

        volume = SCALP_VOLUME

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "sl": round(sl, 2),
            "tp": round(tp, 2),
            "magic": SCALP_MAGIC,
            "comment": "Scalp-" + str(confidence),
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }

        result = mt5.order_send(request)

        if result is None:
            print("  ❌ Scalp order_send failed: " + str(mt5.last_error()))
            return False

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            self.last_scalp_time = time.time()
            self.daily_scalps += 1
            icon = "🟢" if action == "BUY" else "🔴"
            print("")
            print("  " + icon + " SCALP " + action + " " + str(volume) + " lot @ " +
                  str(round(result.price, 2)) +
                  " | SL: " + str(round(sl, 2)) +
                  " | TP: " + str(round(tp, 2)) +
                  " | Conf: " + str(confidence) + "%" +
                  " | #" + str(result.order))
            return True
        else:
            code = result.retcode
            if code == 10027:
                print("  ⚠️  AutoTrading wyłączony! Włącz w MT5 (Ctrl+E)")
            elif code != 10018:
                print("  ❌ Scalp failed: " + str(code) + " — " + str(result.comment))
            return False

    # ─── ZARZĄDZANIE POZYCJAMI (trailing SL, breakeven) ───

    def manage_positions(self):
        """Przesuń SL na breakeven / trailing stop."""
        positions = mt5.positions_get(symbol=self.symbol)
        if not positions:
            return

        for pos in positions:
            if pos.magic != SCALP_MAGIC:
                continue

            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                continue

            if pos.type == 0:  # BUY
                profit_points = tick.bid - pos.price_open
                # Breakeven
                if profit_points >= SCALP_BREAKEVEN and pos.sl < pos.price_open:
                    new_sl = pos.price_open + 0.10
                    self._modify_sl(pos, round(new_sl, 2))
                # Trailing stop
                elif profit_points >= SCALP_TRAILING:
                    trail_sl = tick.bid - SCALP_TRAILING
                    if trail_sl > pos.sl + 0.10:
                        self._modify_sl(pos, round(trail_sl, 2))

            elif pos.type == 1:  # SELL
                profit_points = pos.price_open - tick.ask
                # Breakeven
                if profit_points >= SCALP_BREAKEVEN and (pos.sl > pos.price_open or pos.sl == 0):
                    new_sl = pos.price_open - 0.10
                    self._modify_sl(pos, round(new_sl, 2))
                # Trailing stop
                elif profit_points >= SCALP_TRAILING:
                    trail_sl = tick.ask + SCALP_TRAILING
                    if pos.sl == 0 or trail_sl < pos.sl - 0.10:
                        self._modify_sl(pos, round(trail_sl, 2))

    def _modify_sl(self, pos, new_sl):
        """Przesuń SL pozycji."""
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": self.symbol,
            "position": pos.ticket,
            "sl": new_sl,
            "tp": pos.tp,
        }
        result = mt5.order_send(request)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            tp_str = "BUY" if pos.type == 0 else "SELL"
            print("  🔄 Trailing #" + str(pos.ticket) + " (" + tp_str + ") → SL: " + str(new_sl))


# ══════════════════════════════════════════════════════════════
#  GŁÓWNA KLASA — COPIER + SCALPER
# ══════════════════════════════════════════════════════════════

class XAUUSDCopier:
    def __init__(self):
        self.connected = False
        self.symbol = None
        self.filling_type = None
        self.scalp_engine = None
        self.executed_signals = set()
        self.session_trades = 0
        self.session_scalps = 0
        self.session_profit = 0.0
        self.start_time = time.time()

    def banner(self):
        print("\n" + "="*60)
        print("  ⚜️  XAUUSD SCALPER v3.0")
        print("  📊 Autonomiczny Scalping + Sygnały z Bota")
        print("  🔒 Zero MetaApi • Zero EA • 100% bezpośrednie")
        mode = []
        if SCALP_ENABLED:
            mode.append("⚡ Scalper")
        if COPIER_ENABLED:
            mode.append("📡 Copier")
        print("  🎯 Tryb: " + " + ".join(mode))
        print("="*60)

    # ─── AUTO-DETEKCJA SYMBOLU GOLD ───

    def detect_gold_symbol(self):
        print("\n🔍 Szukam symbolu złota (XAUUSD)...")

        for candidate in GOLD_SYMBOL_CANDIDATES:
            info = mt5.symbol_info(candidate)
            if info is not None:
                if not mt5.symbol_select(candidate, True):
                    continue
                tick = mt5.symbol_info_tick(candidate)
                if tick and tick.bid > 0:
                    print("   ✅ Znaleziono: " + candidate + " (bid: " + str(round(tick.bid, 2)) + ")")
                    return candidate
                else:
                    print("   ⚠️  " + candidate + " — brak ceny, szukam dalej...")

        print("   🔎 Szukam wśród wszystkich symboli brokera...")
        all_symbols = mt5.symbols_get()
        if all_symbols:
            gold_symbols = []
            for s in all_symbols:
                name_up = s.name.upper()
                if ("XAU" in name_up and "USD" in name_up) or \
                   (name_up.startswith("GOLD") and "USD" not in name_up) or \
                   name_up == "GOLD":
                    gold_symbols.append(s.name)

            if gold_symbols:
                print("   📋 Znalezione: " + ", ".join(gold_symbols))
                for gs in gold_symbols:
                    if not mt5.symbol_select(gs, True):
                        continue
                    time.sleep(0.3)
                    tick = mt5.symbol_info_tick(gs)
                    if tick and tick.bid > 0:
                        print("   ✅ Używam: " + gs + " (bid: " + str(round(tick.bid, 2)) + ")")
                        return gs

            print("\n   ❌ Nie znaleziono symbolu złota!")
            print("   Sprawdź Market Watch w MT5")
            if all_symbols:
                for s in all_symbols:
                    if "XAU" in s.name.upper() or "GOLD" in s.name.upper():
                        print("      • " + s.name)

        return None

    def detect_filling_mode(self):
        if not self.symbol:
            return mt5.ORDER_FILLING_IOC

        info = mt5.symbol_info(self.symbol)
        if info is None:
            return mt5.ORDER_FILLING_IOC

        filling = info.filling_mode

        if filling & 1:
            mode = mt5.ORDER_FILLING_FOK
            name = "FOK"
        elif filling & 2:
            mode = mt5.ORDER_FILLING_IOC
            name = "IOC"
        else:
            mode = mt5.ORDER_FILLING_RETURN
            name = "RETURN"

        print("   ⚙️  Filling mode: " + name + " (flags: " + str(filling) + ")")
        return mode

    def check_autotrading(self):
        terminal = mt5.terminal_info()
        if terminal is None:
            return False

        if not terminal.trade_allowed:
            print("\n" + "!"*60)
            print("  ⚠️  AUTOTRADING JEST WYŁĄCZONY W MT5!")
            print("!"*60)
            print("  Włącz: Ctrl+E lub przycisk AutoTrading na pasku")
            print("  Sprawdź też: Narzędzia → Opcje → Expert Advisors")
            print("  → zaznacz 'Allow algorithmic trading'")
            print("!"*60)

            print("\n  ⏳ Czekam aż włączysz AutoTrading...")
            for i in range(60):
                time.sleep(2)
                terminal = mt5.terminal_info()
                if terminal and terminal.trade_allowed:
                    print("  ✅ AutoTrading WŁĄCZONY!")
                    return True
                if i % 5 == 0 and i > 0:
                    print("  ⏳ Nadal czekam... (" + str(i*2) + "s) — Ctrl+E w MT5")

            print("\n  ❌ AutoTrading nadal wyłączony po 2 min.")
            return False

        print("   ✅ AutoTrading: WŁĄCZONY")
        return True

    # ─── POŁĄCZENIE ───

    def connect_mt5(self):
        print("\n🔌 Łączenie z MetaTrader 5...")

        init_params = {}
        if MT5_PATH:
            init_params["path"] = MT5_PATH

        if not mt5.initialize(**init_params):
            print("❌ Nie mogę uruchomić MT5: " + str(mt5.last_error()))
            print("   Upewnij się, że MT5 jest zainstalowany.")
            return False

        if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
            authorized = mt5.login(
                login=MT5_LOGIN,
                password=MT5_PASSWORD,
                server=MT5_SERVER,
            )
            if not authorized:
                print("❌ Błąd logowania: " + str(mt5.last_error()))
                mt5.shutdown()
                return False

        info = mt5.account_info()
        if info is None:
            print("❌ Brak info o koncie: " + str(mt5.last_error()))
            mt5.shutdown()
            return False

        self.connected = True
        print("\n✅ POŁĄCZONO!")
        print("   👤 " + str(info.name))
        print("   🏦 " + str(info.server))
        print("   📋 Login: " + str(info.login))
        bal = "{:,.2f}".format(info.balance)
        eq = "{:,.2f}".format(info.equity)
        print("   💰 Balans: $" + bal)
        print("   📊 Equity: $" + eq)
        print("   ⚙️  Leverage: 1:" + str(info.leverage))
        print("   🏷️  Company: " + str(getattr(info, 'company', 'N/A')))

        self.symbol = self.detect_gold_symbol()
        if not self.symbol:
            print("\n❌ Nie mogę znaleźć symbolu złota!")
            mt5.shutdown()
            return False

        self.filling_type = self.detect_filling_mode()
        self.check_autotrading()

        # Inicjalizuj scalper
        if SCALP_ENABLED:
            self.scalp_engine = ScalpEngine(self.symbol, self.filling_type)
            print("\n   ⚡ Scalper: WŁĄCZONY")
            print("      Lot: " + str(SCALP_VOLUME) +
                  " | TP: $" + str(SCALP_TP_POINTS) +
                  " | SL: $" + str(SCALP_SL_POINTS))
            print("      Trailing: $" + str(SCALP_TRAILING) +
                  " | BE: $" + str(SCALP_BREAKEVEN))
            print("      Max pozycji: " + str(SCALP_MAX_POS) +
                  " | Max dziennie: " + str(SCALP_MAX_DAILY))

        return True

    # ─── COPIER: SYGNAŁY Z BOTA ───

    def get_signals(self):
        if not BOT_SIGNAL_URL or not COPIER_ENABLED:
            return []
        url = BOT_SIGNAL_URL.rstrip('/') + '/api/signals'
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                return resp.json().get('signals', [])
        except requests.exceptions.ConnectionError:
            pass
        except Exception:
            pass
        return []

    def _check_autotrading_before_trade(self):
        terminal = mt5.terminal_info()
        if terminal and not terminal.trade_allowed:
            print("\n  ⚠️  AutoTrading wyłączony! Ctrl+E w MT5")
            return False
        return True

    def execute_signal(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False

        action = signal.get('action', '').upper()
        volume = min(signal.get('volume', DEFAULT_VOLUME), MAX_VOLUME)
        sl_price = signal.get('sl', 0)
        tp_price = signal.get('tp', 0)
        comment = signal.get('comment', 'XAUUSD-Copier')

        if action not in ('BUY', 'SELL'):
            return False

        if not self._check_autotrading_before_trade():
            return False

        positions = mt5.positions_get(symbol=self.symbol)
        if positions and len(positions) >= MAX_POSITIONS:
            self.executed_signals.add(sig_id)
            return False

        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            mt5.symbol_select(self.symbol, True)
            time.sleep(0.5)
            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                return False

        order_type = mt5.ORDER_TYPE_BUY if action == 'BUY' else mt5.ORDER_TYPE_SELL
        price = tick.ask if action == 'BUY' else tick.bid

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "magic": COPIER_MAGIC,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }
        if sl_price > 0:
            request["sl"] = sl_price
        if tp_price > 0:
            request["tp"] = tp_price

        result = mt5.order_send(request)
        if result is None:
            return False

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            self.executed_signals.add(sig_id)
            self.session_trades += 1
            icon = "🟢" if action == "BUY" else "🔴"
            print("\n  " + icon + " SIGNAL " + action + " " + str(volume) +
                  " lot @ " + str(round(result.price, 2)) + " | #" + str(result.order))
            self._ack_signal(sig_id)
            return True
        else:
            print("  ❌ Signal failed: " + str(result.retcode) + " — " + str(result.comment))
            return False

    def execute_close(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False

        position_id = signal.get('position_id', '')
        close_all = signal.get('close_all', False)

        if not self._check_autotrading_before_trade():
            return False

        if close_all:
            positions = mt5.positions_get(symbol=self.symbol)
            if not positions:
                self.executed_signals.add(sig_id)
                return True

            closed = 0
            for pos in positions:
                if pos.magic == COPIER_MAGIC or close_all:
                    tick = mt5.symbol_info_tick(self.symbol)
                    if tick is None:
                        continue
                    close_type = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
                    close_price = tick.bid if pos.type == 0 else tick.ask

                    request = {
                        "action": mt5.TRADE_ACTION_DEAL,
                        "symbol": self.symbol,
                        "volume": pos.volume,
                        "type": close_type,
                        "position": pos.ticket,
                        "price": close_price,
                        "magic": COPIER_MAGIC,
                        "comment": "Copier-Close",
                        "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": self.filling_type,
                    }
                    result = mt5.order_send(request)
                    if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                        closed += 1

            print("  🔒 Zamknięto " + str(closed) + " pozycji")
            self.executed_signals.add(sig_id)
            self._ack_signal(sig_id)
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
            close_type = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
            close_price = tick.bid if pos.type == 0 else tick.ask

            request = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": self.symbol,
                "volume": pos.volume,
                "type": close_type,
                "position": pos.ticket,
                "price": close_price,
                "magic": COPIER_MAGIC,
                "comment": "Copier-Close",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": self.filling_type,
            }
            result = mt5.order_send(request)
            if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                print("  🔒 Zamknięto #" + str(position_id))
                self.executed_signals.add(sig_id)
                self._ack_signal(sig_id)
                return True

        return False

    def execute_modify(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False

        position_id = signal.get('position_id', '')
        sl = signal.get('sl', 0)
        tp = signal.get('tp', 0)

        if not position_id:
            return False

        positions = mt5.positions_get(ticket=int(position_id))
        if not positions:
            self.executed_signals.add(sig_id)
            return False

        pos = positions[0]
        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": self.symbol,
            "position": pos.ticket,
            "sl": sl if sl > 0 else pos.sl,
            "tp": tp if tp > 0 else pos.tp,
        }

        result = mt5.order_send(request)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            self.executed_signals.add(sig_id)
            self._ack_signal(sig_id)
            return True
        return False

    def _ack_signal(self, sig_id):
        if not BOT_SIGNAL_URL or not sig_id:
            return
        url = BOT_SIGNAL_URL.rstrip('/') + '/api/ack'
        try:
            requests.post(url, json={"id": sig_id, "status": "executed"}, timeout=5)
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
        if positions:
            for p in positions:
                pos_list.append({
                    "ticket": p.ticket,
                    "type": "buy" if p.type == 0 else "sell",
                    "volume": p.volume,
                    "open_price": p.price_open,
                    "current_price": p.price_current,
                    "profit": p.profit,
                    "sl": p.sl,
                    "tp": p.tp,
                    "swap": getattr(p, 'swap', 0.0),
                    "commission": getattr(p, 'commission', 0.0),
                    "magic": p.magic,
                    "comment": getattr(p, 'comment', ''),
                    "time": str(datetime.fromtimestamp(p.time)),
                })

        status = {
            "connected": True,
            "symbol": self.symbol,
            "balance": info.balance,
            "equity": info.equity,
            "margin": info.margin,
            "free_margin": info.margin_free,
            "profit": info.profit,
            "leverage": info.leverage,
            "name": info.name,
            "server": info.server,
            "login": info.login,
            "currency": getattr(info, 'currency', 'USD'),
            "positions": pos_list,
            "copier_trades": self.session_trades,
            "scalp_trades": self.session_scalps,
            "scalp_daily": self.scalp_engine.daily_scalps if self.scalp_engine else 0,
            "uptime": int(time.time() - self.start_time),
        }

        url = BOT_SIGNAL_URL.rstrip('/') + '/api/copier-status'
        try:
            requests.post(url, json=status, timeout=5)
        except Exception:
            pass

    def show_status(self):
        info = mt5.account_info()
        if info is None:
            print("\n❌ Utracono połączenie z MT5!")
            self.connected = False
            return

        positions = mt5.positions_get(symbol=self.symbol)
        pos_count = len(positions) if positions else 0

        scalp_pos = sum(1 for p in (positions or []) if p.magic == SCALP_MAGIC)
        copier_pos = sum(1 for p in (positions or []) if p.magic == COPIER_MAGIC)

        uptime = int(time.time() - self.start_time)
        h, m = uptime // 3600, (uptime % 3600) // 60

        daily_scalps = self.scalp_engine.daily_scalps if self.scalp_engine else 0

        pnl_icon = "🟢" if info.profit >= 0 else "🔴"
        bal = "{:,.2f}".format(info.balance)
        eq = "{:,.2f}".format(info.equity)
        pnl = "{:+,.2f}".format(info.profit)
        print("\n  💰 $" + bal + " | 📊 $" + eq + " | " +
              pnl_icon + " P&L: $" + pnl)
        print("  ⚡ Scalps: " + str(scalp_pos) + " otwarte / " + str(daily_scalps) +
              " dziś | 📡 Copier: " + str(copier_pos) +
              " | ⏱ " + str(h) + "h" + str(m).zfill(2) + "m")

    # ─── GŁÓWNA PĘTLA ───

    def run(self):
        self.banner()

        if not MT5_LOGIN or not MT5_PASSWORD or not MT5_SERVER:
            print("\n❌ BRAK KONFIGURACJI!")
            print("   Wpisz MT5_LOGIN, MT5_PASSWORD, MT5_SERVER")
            sys.exit(1)

        if not BOT_SIGNAL_URL and COPIER_ENABLED:
            print("\n⚠️  BOT_SIGNAL_URL nie ustawiony — copier wyłączony")

        if not self.connect_mt5():
            sys.exit(1)

        print("\n" + "="*60)
        print("  🔄 SCALPER DZIAŁA — " + str(self.symbol))
        if SCALP_ENABLED:
            print("  ⚡ Scalping: AKTYWNY (TP: $" + str(SCALP_TP_POINTS) +
                  " | SL: $" + str(SCALP_SL_POINTS) + ")")
        if COPIER_ENABLED and BOT_SIGNAL_URL:
            print("  📡 Copier: " + BOT_SIGNAL_URL)
        print("  ⏹  Zatrzymaj: Ctrl+C")
        print("="*60 + "\n")

        poll_interval = 2
        scalp_interval = 3
        status_interval = 10
        manage_interval = 2

        last_status = 0
        last_scalp_check = 0
        last_manage = 0
        status_counter = 0

        try:
            while True:
                now = time.time()

                # ─── SCALPING ───
                if SCALP_ENABLED and self.scalp_engine and now - last_scalp_check >= scalp_interval:
                    last_scalp_check = now

                    action, confidence = self.scalp_engine.should_scalp()
                    if action and confidence >= 30:
                        if self.scalp_engine.execute_scalp(action, confidence):
                            self.session_scalps += 1

                # ─── ZARZĄDZANIE POZYCJAMI (trailing SL) ───
                if SCALP_ENABLED and self.scalp_engine and now - last_manage >= manage_interval:
                    last_manage = now
                    self.scalp_engine.manage_positions()

                # ─── COPIER — SYGNAŁY Z BOTA ───
                if COPIER_ENABLED and BOT_SIGNAL_URL:
                    signals = self.get_signals()
                    for sig in signals:
                        action_sig = sig.get('action', '').upper()
                        if action_sig in ('BUY', 'SELL'):
                            self.execute_signal(sig)
                        elif action_sig == 'CLOSE':
                            self.execute_close(sig)
                        elif action_sig == 'MODIFY':
                            self.execute_modify(sig)
                        elif action_sig == 'CLOSE_ALL':
                            sig['close_all'] = True
                            self.execute_close(sig)

                # ─── STATUS ───
                if now - last_status >= status_interval:
                    self.report_status()
                    last_status = now
                    status_counter += 1

                    if status_counter % 3 == 0:
                        self.show_status()

                time.sleep(poll_interval)

        except KeyboardInterrupt:
            print("\n\n⏹  Scalper zatrzymany.")
            print("   ⚡ Scalps w sesji: " + str(self.session_scalps))
            print("   📡 Sygnały z bota: " + str(self.session_trades))
            if self.scalp_engine:
                print("   📊 Dziś scalpów: " + str(self.scalp_engine.daily_scalps))
            mt5.shutdown()
            print("   🔌 MT5 rozłączony.")


# ══════════════════════════════════
#  SETUP INTERAKTYWNY
# ══════════════════════════════════

def interactive_setup():
    global MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, BOT_SIGNAL_URL

    if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
        return

    print("\n" + "="*60)
    print("  ⚜️  XAUUSD SCALPER v3.0 — KONFIGURACJA")
    print("="*60)
    print("\n  Podaj dane konta MetaTrader 5:\n")

    try:
        login = input("  📋 Login (numer konta): ").strip()
        MT5_LOGIN = int(login)
    except (ValueError, EOFError):
        print("❌ Login musi być liczbą!")
        sys.exit(1)

    MT5_PASSWORD = input("  🔑 Hasło: ").strip()
    if not MT5_PASSWORD:
        print("❌ Hasło nie może być puste!")
        sys.exit(1)

    MT5_SERVER = input("  🏦 Serwer (np. FTMO-Server): ").strip()
    if not MT5_SERVER:
        print("❌ Serwer nie może być pusty!")
        sys.exit(1)

    url = input("  🌐 Bot URL (Enter aby pominąć): ").strip()
    if url:
        BOT_SIGNAL_URL = url

    print()


if __name__ == "__main__":
    interactive_setup()
    copier = XAUUSDCopier()
    copier.run()
