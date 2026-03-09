"""
╔══════════════════════════════════════════════════════════════╗
║  XAUUSD AUTO-COPIER v2.0                                   ║
║  Odbiera sygnały z Telegram Bota → handluje na MT5          ║
║                                                              ║
║  Instrukcja:                                                 ║
║  1. Zainstaluj: pip install MetaTrader5 requests             ║
║  2. Wpisz swoje dane poniżej (login, hasło, serwer)        ║
║  3. Uruchom: python xauusd_copier.py                        ║
║  4. Gotowe — copier handluje automatycznie!                 ║
║                                                              ║
║  v2.0: Auto-detekcja symbolu, AutoTrading check,            ║
║        auto filling mode, obsługa wszystkich brokerów       ║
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
from datetime import datetime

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
#  USTAWIENIA TRADINGOWE
# ══════════════════════════════════

DEFAULT_VOLUME = 0.1      # Domyślny lot size
MAX_VOLUME     = 1.0      # Maksymalny lot size
MAX_POSITIONS  = 5        # Max jednoczesnych pozycji
MAGIC_NUMBER   = 777888   # Magic number dla odróżnienia zleceń copiera

# ══════════════════════════════════
#  LISTA SYMBOLI GOLD DO SPRAWDZENIA
# ══════════════════════════════════

GOLD_SYMBOL_CANDIDATES = [
    "XAUUSD", "GOLD", "XAUUSDm", "XAUUSD.a", "XAUUSD.i",
    "XAU/USD", "GOLD.a", "GOLDm", "GOLD.i", "XAUUSDc",
    "XAUUSD.raw", "XAUUSD.ecn", "XAUUSD.pro", "XAUUSD.std",
    "Gold", "gold", "XAUUSD.", "XAU_USD",
]

# ══════════════════════════════════
#  COPIER — NIE RUSZAJ PONIŻEJ
# ══════════════════════════════════

class XAUUSDCopier:
    def __init__(self):
        self.connected = False
        self.symbol = None           # Auto-detected gold symbol
        self.filling_type = None     # Auto-detected filling mode
        self.executed_signals = set()
        self.session_trades = 0
        self.session_profit = 0.0
        self.start_time = time.time()

    def banner(self):
        print("\n" + "="*60)
        print("  ⚜️  XAUUSD AUTO-COPIER v2.0")
        print("  📊 Oficjalne MetaTrader5 Python API")
        print("  🔒 Zero MetaApi • Zero EA • 100% bezpośrednie")
        print("  🔍 Auto-detekcja symbolu & filling mode")
        print("="*60)

    # ─── AUTO-DETEKCJA SYMBOLU GOLD ───

    def detect_gold_symbol(self) -> str | None:
        """Automatycznie znajdź symbol złota na danym brokerze."""
        print("\n🔍 Szukam symbolu złota (XAUUSD)...")

        # 1) Najpierw sprawdź kandydatów z listy
        for candidate in GOLD_SYMBOL_CANDIDATES:
            info = mt5.symbol_info(candidate)
            if info is not None:
                # Włącz w Market Watch
                if not mt5.symbol_select(candidate, True):
                    continue
                # Zweryfikuj że ma cenę
                tick = mt5.symbol_info_tick(candidate)
                if tick and tick.bid > 0:
                    print(f"   ✅ Znaleziono: {candidate} (bid: {tick.bid:.2f})")
                    return candidate
                else:
                    print(f"   ⚠️  {candidate} — brak ceny, szukam dalej...")

        # 2) Szukaj wśród WSZYSTKICH symboli brokera
        print("   🔎 Szukam wśród wszystkich symboli brokera...")
        all_symbols = mt5.symbols_get()
        if all_symbols:
            gold_symbols = []
            for s in all_symbols:
                name_up = s.name.upper()
                # Szukaj symboli zawierających XAU lub GOLD
                if ("XAU" in name_up and "USD" in name_up) or \
                   (name_up.startswith("GOLD") and "USD" not in name_up) or \
                   name_up == "GOLD":
                    gold_symbols.append(s.name)

            if gold_symbols:
                print(f"   📋 Znalezione symbole gold: {', '.join(gold_symbols)}")
                for gs in gold_symbols:
                    if not mt5.symbol_select(gs, True):
                        continue
                    time.sleep(0.3)  # Daj czas na subskrypcję
                    tick = mt5.symbol_info_tick(gs)
                    if tick and tick.bid > 0:
                        print(f"   ✅ Używam: {gs} (bid: {tick.bid:.2f})")
                        return gs

            # 3) Pokaż wszystkie dostępne symbole, może user pomoże
            print("\n   ❌ Nie znaleziono symbolu złota automatycznie!")
            print("   📋 Dostępne symbole zawierające 'XAU' lub 'GOLD':")
            for s in all_symbols:
                name_up = s.name.upper()
                if "XAU" in name_up or "GOLD" in name_up:
                    print(f"      • {s.name}")

        return None

    # ─── AUTO-DETEKCJA FILLING MODE ───

    def detect_filling_mode(self) -> int:
        """Automatycznie wykryj obsługiwany tryb filling."""
        if not self.symbol:
            return mt5.ORDER_FILLING_IOC  # fallback

        info = mt5.symbol_info(self.symbol)
        if info is None:
            return mt5.ORDER_FILLING_IOC

        filling = info.filling_mode

        # filling_mode to bitmask:
        # bit 0 (1) = ORDER_FILLING_FOK
        # bit 1 (2) = ORDER_FILLING_IOC
        # bit 2 (4) = ORDER_FILLING_RETURN (nie zawsze w bitach)

        if filling & 1:  # FOK supported
            mode = mt5.ORDER_FILLING_FOK
            name = "FOK"
        elif filling & 2:  # IOC supported
            mode = mt5.ORDER_FILLING_IOC
            name = "IOC"
        else:
            # Spróbuj RETURN jako fallback
            mode = mt5.ORDER_FILLING_RETURN
            name = "RETURN"

        print(f"   ⚙️  Filling mode: {name} (flags: {filling})")
        return mode

    # ─── CHECK AUTOTRADING ───

    def check_autotrading(self) -> bool:
        """Sprawdź czy AutoTrading jest włączony w MT5."""
        terminal = mt5.terminal_info()
        if terminal is None:
            return False

        if not terminal.trade_allowed:
            print("\n" + "!"*60)
            print("  ⚠️  AUTOTRADING JEST WYŁĄCZONY W MT5!")
            print("!"*60)
            print("  Aby włączyć:")
            print("  1. Kliknij przycisk 'AutoTrading' na pasku narzędzi MT5")
            print("     (lub naciśnij Ctrl+E)")
            print("  2. Przycisk powinien być ZIELONY (włączony)")
            print("  3. Sprawdź też: Narzędzia → Opcje → Expert Advisors")
            print("     → zaznacz 'Allow algorithmic trading'")
            print("!"*60)

            # Czekaj aż user włączy
            print("\n  ⏳ Czekam aż włączysz AutoTrading...")
            for i in range(60):  # max 60 sekund
                time.sleep(2)
                terminal = mt5.terminal_info()
                if terminal and terminal.trade_allowed:
                    print("  ✅ AutoTrading WŁĄCZONY! Kontynuuję...")
                    return True
                if i % 5 == 0 and i > 0:
                    print(f"  ⏳ Nadal czekam... ({i*2}s) — włącz AutoTrading w MT5 (Ctrl+E)")

            print("\n  ❌ AutoTrading nadal wyłączony po 2 minutach.")
            print("     Copier będzie próbował dalej, ale trade'y mogą nie przechodzić.")
            return False

        print(f"   ✅ AutoTrading: WŁĄCZONY")
        return True

    # ─── POŁĄCZENIE ───

    def connect_mt5(self) -> bool:
        """Połącz się z MetaTrader 5."""
        print("\n🔌 Łączenie z MetaTrader 5...")

        # Initialize MT5
        init_params = {}
        if MT5_PATH:
            init_params["path"] = MT5_PATH

        if not mt5.initialize(**init_params):
            print(f"❌ Nie mogę uruchomić MT5: {mt5.last_error()}")
            print("   Upewnij się, że MetaTrader 5 jest zainstalowany i zamknięty.")
            print(f"   Lub podaj ścieżkę w MT5_PATH")
            return False

        # Login
        if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
            authorized = mt5.login(
                login=MT5_LOGIN,
                password=MT5_PASSWORD,
                server=MT5_SERVER,
            )
            if not authorized:
                print(f"❌ Błąd logowania: {mt5.last_error()}")
                print("   Sprawdź login, hasło i nazwę serwera.")
                mt5.shutdown()
                return False

        # Check connection
        info = mt5.account_info()
        if info is None:
            print(f"❌ Nie mogę pobrać info o koncie: {mt5.last_error()}")
            mt5.shutdown()
            return False

        self.connected = True
        print(f"\n✅ POŁĄCZONO!")
        print(f"   👤 {info.name}")
        print(f"   🏦 {info.server}")
        print(f"   📋 Login: {info.login}")
        print(f"   💰 Balans: ${info.balance:,.2f}")
        print(f"   📊 Equity: ${info.equity:,.2f}")
        print(f"   ⚙️  Leverage: 1:{info.leverage}")
        print(f"   🏷️  Company: {info.company}")

        # Auto-detect gold symbol
        self.symbol = self.detect_gold_symbol()
        if not self.symbol:
            print("\n❌ KRYTYCZNY BŁĄD: Nie mogę znaleźć symbolu złota!")
            print("   Twój broker może używać innej nazwy.")
            print("   Sprawdź w MT5: Widok → Market Watch → szukaj XAU lub GOLD")
            print("   Następnie wpisz nazwę na dole tego skryptu w GOLD_SYMBOL_CANDIDATES")
            mt5.shutdown()
            return False

        # Auto-detect filling mode
        self.filling_type = self.detect_filling_mode()

        # Check AutoTrading
        self.check_autotrading()

        return True

    def get_signals(self) -> list:
        """Pobierz sygnały z bota."""
        if not BOT_SIGNAL_URL:
            return []

        url = BOT_SIGNAL_URL.rstrip('/') + '/api/signals'
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                return data.get('signals', [])
        except requests.exceptions.ConnectionError:
            pass  # Silent — bot might be restarting
        except Exception as e:
            print(f"⚠️  Błąd pobierania sygnałów: {e}")
        return []

    def _check_autotrading_before_trade(self) -> bool:
        """Szybki check AutoTrading przed każdym trade'm."""
        terminal = mt5.terminal_info()
        if terminal and not terminal.trade_allowed:
            print(f"\n⚠️  AutoTrading wyłączony! Włącz w MT5 (Ctrl+E)")
            return False
        return True

    def execute_signal(self, signal: dict) -> bool:
        """Wykonaj sygnał tradingowy."""
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False

        action = signal.get('action', '').upper()
        volume = signal.get('volume', DEFAULT_VOLUME)
        sl_price = signal.get('sl', 0)
        tp_price = signal.get('tp', 0)
        comment = signal.get('comment', 'XAUUSD-Copier')

        if action not in ('BUY', 'SELL'):
            return False

        volume = min(volume, MAX_VOLUME)

        # Check AutoTrading
        if not self._check_autotrading_before_trade():
            return False

        # Check max positions
        positions = mt5.positions_get(symbol=self.symbol)
        if positions and len(positions) >= MAX_POSITIONS:
            print(f"⚠️  Max pozycji ({MAX_POSITIONS}) — pomijam sygnał")
            self.executed_signals.add(sig_id)
            return False

        # Get current price
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            print(f"❌ Nie mogę pobrać ceny {self.symbol}")
            # Spróbuj ponownie włączyć symbol
            mt5.symbol_select(self.symbol, True)
            time.sleep(0.5)
            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                print(f"❌ Symbol {self.symbol} nadal niedostępny!")
                return False

        # Build order
        if action == 'BUY':
            order_type = mt5.ORDER_TYPE_BUY
            price = tick.ask
        else:
            order_type = mt5.ORDER_TYPE_SELL
            price = tick.bid

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "magic": MAGIC_NUMBER,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }

        if sl_price > 0:
            request["sl"] = sl_price
        if tp_price > 0:
            request["tp"] = tp_price

        # Send order
        result = mt5.order_send(request)

        if result is None:
            print(f"❌ order_send failed: {mt5.last_error()}")
            return False

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            self.executed_signals.add(sig_id)
            self.session_trades += 1
            icon = "🟢" if action == "BUY" else "🔴"
            print(f"\n{icon} {action} {volume} lot {self.symbol} @ {result.price:.2f}")
            if sl_price:
                print(f"   SL: {sl_price:.2f}")
            if tp_price:
                print(f"   TP: {tp_price:.2f}")
            print(f"   Order: #{result.order}")
            self._ack_signal(sig_id)
            return True
        else:
            code = result.retcode
            msg = result.comment
            print(f"❌ Trade failed: {code} — {msg}")

            # Szczegółowe podpowiedzi dla znanych błędów
            if code == 10027:
                print("   ⚠️  Włącz AutoTrading w MT5! (Ctrl+E lub przycisk na pasku)")
            elif code == 10016:
                print(f"   ⚠️  Nieprawidłowy SL/TP — sprawdź odległość od ceny")
            elif code == 10014:
                print(f"   ⚠️  Nieprawidłowy wolumen — min/max lota u brokera")
            elif code == 10018:
                print(f"   ⚠️  Rynek zamknięty — poczekaj na otwarcie sesji")
            elif code == 10019:
                print(f"   ⚠️  Brak środków na otwarcie pozycji")
            elif code == 10006:
                print(f"   ⚠️  Żądanie odrzucone — spróbuj ponownie")
            elif code == 10030:
                # Spróbuj inny filling mode
                print(f"   ⚠️  Nieprawidłowy filling — próbuję alternatywny...")
                self._try_alternative_filling(request)
            return False

    def _try_alternative_filling(self, request: dict) -> bool:
        """Spróbuj alternatywnych filling modes."""
        fill_modes = [
            (mt5.ORDER_FILLING_FOK, "FOK"),
            (mt5.ORDER_FILLING_IOC, "IOC"),
            (mt5.ORDER_FILLING_RETURN, "RETURN"),
        ]
        for mode, name in fill_modes:
            if mode == self.filling_type:
                continue  # Już spróbowaliśmy
            request["type_filling"] = mode
            result = mt5.order_send(request)
            if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                print(f"   ✅ Zadziałało z filling: {name}")
                self.filling_type = mode  # Zapamiętaj na przyszłość
                self.session_trades += 1
                return True
            elif result:
                print(f"   ❌ {name}: {result.retcode} — {result.comment}")
        return False

    def execute_close(self, signal: dict) -> bool:
        """Zamknij pozycję na sygnał."""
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
                if pos.magic == MAGIC_NUMBER or close_all:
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
                        "magic": MAGIC_NUMBER,
                        "comment": "Copier-Close",
                        "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": self.filling_type,
                    }
                    result = mt5.order_send(request)
                    if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                        closed += 1

            print(f"🔒 Zamknięto {closed} pozycji")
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
                "magic": MAGIC_NUMBER,
                "comment": "Copier-Close",
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": self.filling_type,
            }
            result = mt5.order_send(request)
            if result and result.retcode == mt5.TRADE_RETCODE_DONE:
                print(f"🔒 Zamknięto pozycję #{position_id}")
                self.executed_signals.add(sig_id)
                self._ack_signal(sig_id)
                return True

        return False

    def execute_modify(self, signal: dict) -> bool:
        """Modyfikuj SL/TP pozycji."""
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
            print(f"✏️  Zmodyfikowano #{position_id}: SL={sl}, TP={tp}")
            self.executed_signals.add(sig_id)
            self._ack_signal(sig_id)
            return True
        return False

    def _ack_signal(self, sig_id: str):
        """Potwierdź wykonanie sygnału do bota."""
        if not BOT_SIGNAL_URL or not sig_id:
            return
        url = BOT_SIGNAL_URL.rstrip('/') + '/api/ack'
        try:
            requests.post(url, json={"id": sig_id, "status": "executed"}, timeout=5)
        except Exception:
            pass

    def report_status(self):
        """Wyślij status konta do bota."""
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
            "currency": info.currency,
            "positions": pos_list,
            "copier_trades": self.session_trades,
            "uptime": int(time.time() - self.start_time),
        }

        url = BOT_SIGNAL_URL.rstrip('/') + '/api/copier-status'
        try:
            requests.post(url, json=status, timeout=5)
        except Exception:
            pass

    def show_status(self):
        """Pokaż status w konsoli."""
        info = mt5.account_info()
        if info is None:
            print("❌ Utracono połączenie z MT5!")
            self.connected = False
            return

        positions = mt5.positions_get(symbol=self.symbol)
        pos_count = len(positions) if positions else 0
        uptime = int(time.time() - self.start_time)
        h, m = uptime // 3600, (uptime % 3600) // 60

        pnl_icon = "🟢" if info.profit >= 0 else "🔴"
        print(f"\r  💰 ${info.balance:,.2f} | 📊 ${info.equity:,.2f} | "
              f"{pnl_icon} P&L: ${info.profit:+,.2f} | "
              f"📋 Pozycje: {pos_count} | ⏱ {h}h{m:02d}m | "
              f"📤 Trades: {self.session_trades}", end="", flush=True)

    def run(self):
        """Główna pętla copiera."""
        self.banner()

        # Validate config
        if not MT5_LOGIN or not MT5_PASSWORD or not MT5_SERVER:
            print("\n❌ BRAK KONFIGURACJI!")
            print("   Otwórz xauusd_copier.py i wpisz:")
            print("   • MT5_LOGIN    = twój numer konta")
            print("   • MT5_PASSWORD = twoje hasło")
            print("   • MT5_SERVER   = nazwa serwera brokera")
            print("   • BOT_SIGNAL_URL = URL z Telegram bota")
            sys.exit(1)

        if not BOT_SIGNAL_URL:
            print("\n⚠️  BOT_SIGNAL_URL nie ustawiony!")
            print("   Copier będzie czekał na sygnały gdy ustawisz URL.")
            print("   Pobierz URL z bota: Trading → 🔗 Copier Setup")

        # Connect
        if not self.connect_mt5():
            sys.exit(1)

        print(f"\n{'='*60}")
        print(f"  🔄 Copier działa — oczekuję na sygnały...")
        print(f"  📊 Symbol: {self.symbol}")
        if BOT_SIGNAL_URL:
            print(f"  📡 URL: {BOT_SIGNAL_URL}")
        print(f"  ⏹  Zatrzymaj: Ctrl+C")
        print(f"{'='*60}\n")

        poll_interval = 2  # sekundy
        status_interval = 10  # co ile sekund wysyłać status
        last_status = 0
        status_counter = 0

        try:
            while True:
                # Poll for signals
                signals = self.get_signals()
                for sig in signals:
                    action = sig.get('action', '').upper()
                    if action in ('BUY', 'SELL'):
                        self.execute_signal(sig)
                    elif action == 'CLOSE':
                        self.execute_close(sig)
                    elif action == 'MODIFY':
                        self.execute_modify(sig)
                    elif action == 'CLOSE_ALL':
                        sig['close_all'] = True
                        self.execute_close(sig)

                # Report status to bot (every 10s)
                now = time.time()
                if now - last_status >= status_interval:
                    self.report_status()
                    last_status = now
                    status_counter += 1

                    # Show console status every 30s
                    if status_counter % 3 == 0:
                        self.show_status()

                time.sleep(poll_interval)

        except KeyboardInterrupt:
            print(f"\n\n⏹  Copier zatrzymany.")
            print(f"   📊 Trades w sesji: {self.session_trades}")
            mt5.shutdown()
            print("   🔌 MT5 rozłączony.")


# ══════════════════════════════════
#  TRYB INTERAKTYWNY — pytanie o dane
# ══════════════════════════════════

def interactive_setup():
    """Jeśli dane nie są wpisane, zapytaj interaktywnie."""
    global MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, BOT_SIGNAL_URL

    if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER:
        return  # Already configured

    print("\n" + "="*60)
    print("  ⚜️  XAUUSD AUTO-COPIER v2.0 — KONFIGURACJA")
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

    url = input("  🌐 Bot URL (z Telegrama, Enter aby pominąć): ").strip()
    if url:
        BOT_SIGNAL_URL = url

    print()


if __name__ == "__main__":
    interactive_setup()
    copier = XAUUSDCopier()
    copier.run()
