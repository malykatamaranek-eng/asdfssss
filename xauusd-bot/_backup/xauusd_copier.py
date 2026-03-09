"""
╔══════════════════════════════════════════════════════════════╗
║  XAUUSD COPIER v5.0 — Executor Bridge                       ║
║                                                              ║
║  Cienki executor: łączy się z MT5, wykonuje rozkazy bota.   ║
║  Cała logika tradingowa jest w Telegram Bocie.               ║
║                                                              ║
║  Obsługuje sygnały:                                          ║
║  • BUY / SELL (z SL/TP)                                     ║
║  • CLOSE (pojedyncza pozycja)                                ║
║  • CLOSE_ALL (wszystkie pozycje)                             ║
║  • MODIFY (zmiana SL/TP — trailing, breakeven)              ║
║                                                              ║
║  Instrukcja:                                                 ║
║  1. pip install MetaTrader5 requests                         ║
║  2. python xauusd_copier.py                                  ║
║  3. Wpisz dane MT5 + URL bota                                ║
║                                                              ║
║  Działa z: FTMO, GetLeveraged, każdy broker MT5             ║
╚══════════════════════════════════════════════════════════════╝
"""

import MetaTrader5 as mt5
import requests
import time
import sys
from datetime import datetime

# ══════════════════════════════════
#  KONFIGURACJA — WPISZ SWOJE DANE
# ══════════════════════════════════

MT5_LOGIN    = 0
MT5_PASSWORD = ""
MT5_SERVER   = ""
BOT_SIGNAL_URL = ""
MT5_PATH = ""

# ══════════════════════════════════
#  USTAWIENIA COPIERA
# ══════════════════════════════════

MAX_VOLUME       = 0.50       # Absolutne max lot
STATUS_INTERVAL  = 10         # Status co X sekund
SIGNAL_POLL      = 3          # Poll co X sekund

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
#        COPIER EXECUTOR
# ══════════════════════════════════════════════════════════════

class XAUUSDCopier:
    def __init__(self):
        self.connected = False
        self.symbol = None
        self.filling_type = None
        self.executed_signals = set()
        self.session_trades = 0
        self.start_time = time.time()

    def banner(self):
        print("\n" + "=" * 60)
        print("  📡 XAUUSD COPIER v5.0 — Executor Bridge")
        print("  🔌 Łączy MT5 z Telegram Botem")
        print("  🧠 Logika tradingowa → Bot (PRO Engine)")
        print("  ⚡ Copier → tylko wykonuje rozkazy")
        print("=" * 60)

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

        # Deep search
        print("   🔎 Przeszukuję wszystkie symbole brokera...")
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
            # Show candidates
            print("   ❌ Nie znaleziono złota!")
            gold_like = [s.name for s in all_sym if "XAU" in s.name.upper() or "GOLD" in s.name.upper()]
            for name in gold_like[:10]:
                print("      • " + name)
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
            print("\n" + "!" * 60)
            print("  ⚠️  AUTOTRADING WYŁĄCZONY! Włącz: Ctrl+E w MT5")
            print("!" * 60)
            print("  ⏳ Czekam na włączenie...")
            for i in range(60):
                time.sleep(2)
                t = mt5.terminal_info()
                if t and t.trade_allowed:
                    print("  ✅ AutoTrading WŁĄCZONY!")
                    return True
                if i % 5 == 0 and i > 0:
                    print("  ⏳ (" + str(i * 2) + "s) Ctrl+E w MT5...")
            print("  ❌ Timeout — włącz AutoTrading ręcznie.")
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

        # Symbol info
        sym = mt5.symbol_info(self.symbol)
        if sym:
            tick = mt5.symbol_info_tick(self.symbol)
            spread = round(tick.ask - tick.bid, 3) if tick else 0
            print("\n   📊 " + self.symbol + " | Spread: $" + str(spread) +
                  " | Digits: " + str(sym.digits))
            print("   📏 Vol: " + str(sym.volume_min) + " - " + str(sym.volume_max) +
                  " (step " + str(sym.volume_step) + ")")

        return True

    # ─── SIGNAL POLLING ───

    def get_signals(self):
        if not BOT_SIGNAL_URL:
            return []
        url = BOT_SIGNAL_URL.rstrip('/') + '/api/signals'
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                return resp.json().get('signals', [])
        except requests.exceptions.ConnectionError:
            pass
        except Exception as e:
            print("  ⚠️  Signal poll error: " + str(e)[:50])
        return []

    def ack_signal(self, sig_id, status="executed", **extra):
        if not BOT_SIGNAL_URL or not sig_id:
            return
        data = {"id": sig_id, "status": status}
        data.update(extra)
        try:
            requests.post(BOT_SIGNAL_URL.rstrip('/') + '/api/ack',
                          json=data, timeout=5)
        except Exception:
            pass

    # ─── EXECUTE: BUY / SELL ───

    def execute_trade(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False

        action = signal.get('action', '').upper()
        volume = min(signal.get('volume', 0.1), MAX_VOLUME)
        sl = signal.get('sl', 0)
        tp = signal.get('tp', 0)
        comment = signal.get('comment', 'Copier')

        if action not in ('BUY', 'SELL'):
            return False

        # AutoTrading check
        t = mt5.terminal_info()
        if t and not t.trade_allowed:
            print("  ⚠️  AutoTrading wyłączony! Ctrl+E")
            return False

        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            mt5.symbol_select(self.symbol, True)
            time.sleep(0.5)
            tick = mt5.symbol_info_tick(self.symbol)
            if tick is None:
                print("  ❌ Brak ticka dla " + self.symbol)
                return False

        order_type = mt5.ORDER_TYPE_BUY if action == 'BUY' else mt5.ORDER_TYPE_SELL
        price = tick.ask if action == 'BUY' else tick.bid

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "magic": signal.get('magic', 777888),
            "comment": comment[:31],
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }
        if sl and sl > 0:
            request["sl"] = round(sl, 2)
        if tp and tp > 0:
            request["tp"] = round(tp, 2)

        result = mt5.order_send(request)

        if result is None:
            print("  ❌ order_send error: " + str(mt5.last_error()))
            self.ack_signal(sig_id, "error", error=str(mt5.last_error()))
            return False

        if result.retcode == mt5.TRADE_RETCODE_DONE:
            self.executed_signals.add(sig_id)
            self.session_trades += 1
            icon = "🟢" if action == "BUY" else "🔴"
            print("\n  " + icon + " " + action + " " + str(volume) +
                  " lot @ " + str(round(result.price, 2)))
            parts = []
            if sl and sl > 0:
                parts.append("SL: $" + str(round(sl, 2)))
            if tp and tp > 0:
                parts.append("TP: $" + str(round(tp, 2)))
            if parts:
                print("     " + " | ".join(parts) + " | #" + str(result.order))
            else:
                print("     #" + str(result.order))
            self.ack_signal(sig_id, "executed",
                            order=str(result.order),
                            position=str(getattr(result, 'deal', result.order)),
                            price=result.price)
            return True
        else:
            code = result.retcode
            if code == 10027:
                print("  ⚠️  AutoTrading wyłączony! Ctrl+E w MT5")
            elif code == 10016:
                print("  ⚠️  Niepoprawny SL/TP")
            else:
                print("  ❌ Trade failed: " + str(code) + " — " +
                      str(getattr(result, 'comment', '')))
            self.ack_signal(sig_id, "error",
                            error=str(code) + " " + str(getattr(result, 'comment', '')))
            return False

    # ─── EXECUTE: CLOSE ───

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
                self.ack_signal(sig_id, "executed")
                return True
            closed = 0
            for pos in positions:
                if self._close_position(pos):
                    closed += 1
            print("  🔒 Zamknięto " + str(closed) + "/" + str(len(positions)) + " poz.")
            self.executed_signals.add(sig_id)
            self.ack_signal(sig_id, "executed")
            return True

        elif position_id:
            try:
                tid = int(position_id)
            except (ValueError, TypeError):
                self.executed_signals.add(sig_id)
                return False

            positions = mt5.positions_get(ticket=tid)
            if not positions:
                self.executed_signals.add(sig_id)
                self.ack_signal(sig_id, "executed")
                return False

            if self._close_position(positions[0]):
                print("  🔒 Zamknięto #" + str(position_id))
                self.executed_signals.add(sig_id)
                self.ack_signal(sig_id, "executed")
                return True

        return False

    def _close_position(self, pos):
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
            "magic": pos.magic,
            "comment": "Close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }
        result = mt5.order_send(request)
        return result and result.retcode == mt5.TRADE_RETCODE_DONE

    # ─── EXECUTE: MODIFY (SL/TP) ───

    def execute_modify(self, signal):
        sig_id = signal.get('id', '')
        if sig_id in self.executed_signals:
            return False

        position_id = signal.get('position_id', '')
        new_sl = signal.get('sl', None)
        new_tp = signal.get('tp', None)

        if not position_id:
            self.executed_signals.add(sig_id)
            return False

        try:
            tid = int(position_id)
        except (ValueError, TypeError):
            self.executed_signals.add(sig_id)
            return False

        positions = mt5.positions_get(ticket=tid)
        if not positions:
            self.executed_signals.add(sig_id)
            self.ack_signal(sig_id, "executed")
            return False

        pos = positions[0]
        sl = round(new_sl, 2) if new_sl and new_sl > 0 else pos.sl
        tp = round(new_tp, 2) if new_tp and new_tp > 0 else pos.tp

        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": self.symbol,
            "position": pos.ticket,
            "sl": sl,
            "tp": tp,
        }

        result = mt5.order_send(request)
        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            side = "BUY" if pos.type == 0 else "SELL"
            parts = []
            if new_sl and new_sl > 0:
                parts.append("SL->$" + str(round(sl, 2)))
            if new_tp and new_tp > 0:
                parts.append("TP->$" + str(round(tp, 2)))
            print("  🔄 MODIFY #" + str(tid) + " (" + side + ") " + " ".join(parts))
            self.executed_signals.add(sig_id)
            self.ack_signal(sig_id, "executed")
            return True
        else:
            code = getattr(result, 'retcode', 0) if result else 0
            print("  ❌ Modify failed: " + str(code))
            self.executed_signals.add(sig_id)
            self.ack_signal(sig_id, "error", error=str(code))
            return False

    # ─── STATUS REPORTING ───

    def report_status(self):
        if not BOT_SIGNAL_URL or not self.connected:
            return
        info = mt5.account_info()
        if info is None:
            return

        tick = mt5.symbol_info_tick(self.symbol)
        positions = mt5.positions_get(symbol=self.symbol)
        pos_list = []
        for p in (positions or []):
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
            "uptime": int(time.time() - self.start_time),
        }

        # Add bid/ask for bot's price display
        if tick:
            status["bid"] = tick.bid
            status["ask"] = tick.ask

        try:
            requests.post(BOT_SIGNAL_URL.rstrip('/') + '/api/copier-status',
                          json=status, timeout=5)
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
        uptime = int(time.time() - self.start_time)
        h, m = uptime // 3600, (uptime % 3600) // 60
        pnl_icon = "🟢" if info.profit >= 0 else "🔴"

        print("\n  💰 $" + "{:,.2f}".format(info.balance) +
              " | 📊 $" + "{:,.2f}".format(info.equity) +
              " | " + pnl_icon + " $" + "{:+,.2f}".format(info.profit) +
              " | Poz: " + str(pos_count) +
              " | Trades: " + str(self.session_trades) +
              " | ⏱ " + str(h) + "h" + str(m).zfill(2) + "m")

    # ─── MAIN LOOP ───

    def run(self):
        self.banner()

        if not MT5_LOGIN or not MT5_PASSWORD or not MT5_SERVER:
            print("\n❌ BRAK KONFIGURACJI!")
            print("   Wpisz MT5_LOGIN, MT5_PASSWORD, MT5_SERVER na górze pliku")
            print("   lub uruchom ponownie — zostajesz zapytany o dane.")
            sys.exit(1)

        if not BOT_SIGNAL_URL:
            print("\n❌ BRAK BOT_SIGNAL_URL!")
            print("   Podaj adres tunelu z bota (np. https://xyz.trycloudflare.com)")
            sys.exit(1)

        if not self.connect_mt5():
            sys.exit(1)

        print("\n" + "=" * 60)
        print("  📡 COPIER AKTYWNY — czekam na rozkazy z bota")
        print("  🔌 MT5: " + self.symbol + " | " + str(mt5.account_info().server))
        print("  🌐 Bot: " + BOT_SIGNAL_URL)
        print("  ⏹  Ctrl+C aby zatrzymać")
        print("=" * 60 + "\n")

        last_status = 0
        status_counter = 0

        try:
            while True:
                now = time.time()

                # ─── POLL SIGNALS ───
                signals = self.get_signals()
                for sig in signals:
                    action = sig.get('action', '').upper()
                    if action in ('BUY', 'SELL'):
                        self.execute_trade(sig)
                    elif action == 'CLOSE':
                        self.execute_close(sig)
                    elif action == 'CLOSE_ALL':
                        sig['close_all'] = True
                        self.execute_close(sig)
                    elif action == 'MODIFY':
                        self.execute_modify(sig)

                # ─── STATUS ───
                if now - last_status >= STATUS_INTERVAL:
                    self.report_status()
                    last_status = now
                    status_counter += 1
                    if status_counter % 3 == 0:
                        self.show_status()

                # ─── RECONNECT CHECK ───
                if not self.connected:
                    print("  🔄 Reconnecting...")
                    if self.connect_mt5():
                        print("  ✅ Reconnected!")
                    else:
                        time.sleep(10)
                        continue

                time.sleep(SIGNAL_POLL)

        except KeyboardInterrupt:
            print("\n\n⏹  Copier zatrzymany.")
            print("   📡 Trades wykonanych: " + str(self.session_trades))
            mt5.shutdown()
            print("   🔌 MT5 rozłączony.")


# ══════════════════════════════════
#  SETUP
# ══════════════════════════════════

def interactive_setup():
    global MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, BOT_SIGNAL_URL
    if MT5_LOGIN and MT5_PASSWORD and MT5_SERVER and BOT_SIGNAL_URL:
        return
    print("\n" + "=" * 60)
    print("  📡 XAUUSD COPIER v5.0 — KONFIGURACJA")
    print("=" * 60 + "\n")

    if not MT5_LOGIN:
        try:
            login = input("  📋 Login MT5 (numer konta): ").strip()
            MT5_LOGIN = int(login)
        except (ValueError, EOFError):
            print("❌ Login musi być liczbą!")
            sys.exit(1)

    if not MT5_PASSWORD:
        MT5_PASSWORD = input("  🔑 Hasło MT5: ").strip()
        if not MT5_PASSWORD:
            print("❌ Puste hasło!")
            sys.exit(1)

    if not MT5_SERVER:
        MT5_SERVER = input("  🏦 Serwer MT5: ").strip()
        if not MT5_SERVER:
            print("❌ Pusty serwer!")
            sys.exit(1)

    if not BOT_SIGNAL_URL:
        BOT_SIGNAL_URL = input("  🌐 URL bota (z tunelu): ").strip()
        if not BOT_SIGNAL_URL:
            print("❌ Pusty URL!")
            sys.exit(1)

    print()


if __name__ == "__main__":
    interactive_setup()
    copier = XAUUSDCopier()
    copier.run()
