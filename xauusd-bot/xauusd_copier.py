"""
╔══════════════════════════════════════════════════════════════╗
║  XAUUSD COPIER v113.0 — MT5 Bridge Executor                  ║
║                                                              ║
║  Uniwersalny copier dla WSZYSTKICH brokerów MT5:             ║
║  • FTMO, The Funded Trader, MyForexFunds                     ║
║  • True Forex Funds, E8 Funding, Funding Pips                ║
║  • IC Markets, Pepperstone, XM, Exness, i inne               ║
║                                                              ║
║  Wymagania:                                                  ║
║    pip install MetaTrader5 requests                          ║
║                                                              ║
║  Użycie:                                                     ║
║    1. Uruchom: python xauusd_copier.py                       ║
║    2. Wpisz URL z bota Telegram                              ║
║    3. Opcjonalnie: dane logowania MT5                        ║
║    4. Copier automatycznie połączy się z MT5                 ║
║                                                              ║
║  Config zapisywany do copier_config.json                     ║
╚══════════════════════════════════════════════════════════════╝
"""

import MetaTrader5 as mt5
import requests
import time
import sys
import os
import json
from datetime import datetime

# ══════════════════════════════════
#  KONFIGURACJA
# ══════════════════════════════════

BRIDGE_URL = ""
MT5_LOGIN = 0
MT5_PASSWORD = ""
MT5_SERVER = ""

# ─── ŚCIEŻKA MT5 (FTMO / inne brokery) ───
# Ustaw ręcznie lub zostaw "" dla auto-detekcji
MT5_PATH = ""

# Auto-detekcja popularnych ścieżek MT5 (różni brokerzy)
MT5_PATHS_TO_TRY = [
    # FTMO
    r"C:\Program Files\FTMO Global Markets MT5 Terminal\terminal64.exe",
    r"C:\Program Files\FTMO Global Markets MT5\terminal64.exe",
    r"C:\Program Files\FTMO MT5 Terminal\terminal64.exe",
    r"C:\Program Files\MetaTrader 5 FTMO\terminal64.exe",
    # The Funded Trader
    r"C:\Program Files\The Funded Trader MT5\terminal64.exe",
    r"C:\Program Files\TFT MT5\terminal64.exe",
    # MyForexFunds
    r"C:\Program Files\MyForexFunds MT5\terminal64.exe",
    r"C:\Program Files\MFF MT5\terminal64.exe",
    # True Forex Funds
    r"C:\Program Files\True Forex Funds MT5\terminal64.exe",
    # Funding Pips
    r"C:\Program Files\FundingPips MT5\terminal64.exe",
    # E8 Funding
    r"C:\Program Files\E8 Funding MT5\terminal64.exe",
    # Standardowe
    r"C:\Program Files\MetaTrader 5\terminal64.exe",
    r"C:\Program Files (x86)\MetaTrader 5\terminal64.exe",
    r"C:\Program Files\MetaQuotes\MT5\terminal64.exe",
    # IC Markets, Pepperstone, etc.
    r"C:\Program Files\IC Markets MT5\terminal64.exe",
    r"C:\Program Files\Pepperstone MT5\terminal64.exe",
    r"C:\Program Files\XM MT5\terminal64.exe",
    r"C:\Program Files\Exness MT5\terminal64.exe",
]

POLL_INTERVAL = 3     # Poll co 3 sekundy
STATUS_INTERVAL = 10  # Status co 10 sekund
MAX_VOLUME = 0.50

GOLD_CANDIDATES = [
    "XAUUSD", "GOLD", "XAUUSDm", "XAUUSD.a", "XAUUSD.i",
    "XAU/USD", "GOLD.a", "GOLDm", "GOLD.i", "XAUUSDc",
    "XAUUSD.raw", "XAUUSD.ecn", "XAUUSD.pro", "XAUUSD.std",
    "Gold", "gold", "XAUUSD.", "XAU_USD",
]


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
        print("  📡 XAUUSD COPIER v113.0 — Uniwersalny MT5 Executor")
        print("  🔌 Działa z każdym brokerem MT5")
        print("  🧠 Bot → sygnały | Copier → wykonuje")
        print("=" * 60)

    # ─── DETECT GOLD SYMBOL ───

    def detect_symbol(self):
        for sym in GOLD_CANDIDATES:
            info = mt5.symbol_info(sym)
            if info is not None and info.visible:
                self.symbol = sym
                print(f"  ✅ Znaleziono symbol: {sym}")
                return True
        # Activate hidden symbols
        for sym in GOLD_CANDIDATES:
            if mt5.symbol_select(sym, True):
                info = mt5.symbol_info(sym)
                if info is not None:
                    self.symbol = sym
                    print(f"  ✅ Aktywowano symbol: {sym}")
                    return True
        print("  ❌ Nie znaleziono symbolu XAUUSD/GOLD!")
        return False

    def detect_filling(self):
        info = mt5.symbol_info(self.symbol)
        if info is None:
            self.filling_type = mt5.ORDER_FILLING_IOC
            return
        fill = info.filling_mode
        # SYMBOL_FILLING_FOK=1, SYMBOL_FILLING_IOC=2
        if fill & 1:
            self.filling_type = mt5.ORDER_FILLING_FOK
        elif fill & 2:
            self.filling_type = mt5.ORDER_FILLING_IOC
        else:
            self.filling_type = mt5.ORDER_FILLING_RETURN
        print(f"  📋 Filling type: {self.filling_type}")

    # ─── MT5 CONNECTION ───

    def find_mt5_path(self):
        """Auto-detekcja ścieżki MT5 (FTMO i inne brokery)"""
        # Jeśli ustawiono ręcznie, użyj tej ścieżki
        if MT5_PATH:
            if os.path.exists(MT5_PATH):
                print(f"  📂 Używam ścieżki: {MT5_PATH}")
                return MT5_PATH
            else:
                print(f"  ⚠️ Ścieżka nie istnieje: {MT5_PATH}")
        
        # Szukaj w popularnych lokalizacjach
        for path in MT5_PATHS_TO_TRY:
            if os.path.exists(path):
                print(f"  📂 Znaleziono MT5: {path}")
                return path
        
        # Szukaj w Program Files dynamicznie
        program_files = [
            os.environ.get('PROGRAMFILES', r'C:\Program Files'),
            os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)'),
        ]
        
        for pf in program_files:
            if not os.path.exists(pf):
                continue
            for folder in os.listdir(pf):
                folder_lower = folder.lower()
                if 'mt5' in folder_lower or 'metatrader' in folder_lower or 'ftmo' in folder_lower:
                    terminal_path = os.path.join(pf, folder, 'terminal64.exe')
                    if os.path.exists(terminal_path):
                        print(f"  📂 Znaleziono MT5: {terminal_path}")
                        return terminal_path
        
        print("  ⚠️ Nie znaleziono MT5, próbuję bez ścieżki...")
        return None

    def connect_mt5(self):
        print(f"\n  🔌 Łączenie z MT5...")
        
        # Znajdź ścieżkę MT5
        mt5_path = self.find_mt5_path()
        
        kwargs = {}
        if MT5_LOGIN:
            kwargs['login'] = MT5_LOGIN
        if MT5_PASSWORD:
            kwargs['password'] = MT5_PASSWORD
        if MT5_SERVER:
            kwargs['server'] = MT5_SERVER
        if mt5_path:
            kwargs['path'] = mt5_path

        if not mt5.initialize(**kwargs):
            err = mt5.last_error()
            print(f"  ❌ MT5 init failed: {err}")
            
            # Jeśli problem ze ścieżką, pokaż instrukcję
            if 'IPC' in str(err) or 'Process' in str(err):
                print("\n  ═══════════════════════════════════════════════════")
                print("  💡 ROZWIĄZANIE:")
                print("  1. Otwórz xauusd_copier.py")
                print("  2. Ustaw MT5_PATH na właściwą ścieżkę, np:")
                print('     MT5_PATH = r"C:\\Program Files\\FTMO Global Markets MT5 Terminal\\terminal64.exe"')
                print("  3. Upewnij się że MT5 jest zamknięty przed uruchomieniem copiera")
                print("  ═══════════════════════════════════════════════════\n")
            return False

        info = mt5.account_info()
        if info is None:
            print(f"  ❌ Brak konta MT5: {mt5.last_error()}")
            return False

        print(f"  ✅ MT5 połączony!")
        print(f"  👤 Login: {info.login}")
        print(f"  🏦 Serwer: {info.server}")
        print(f"  💰 Balance: ${info.balance:,.2f}")
        print(f"  📊 Equity:  ${info.equity:,.2f}")

        if not self.detect_symbol():
            return False
        self.detect_filling()

        self.connected = True
        return True

    # ─── EXECUTE TRADE ───

    def execute_buy(self, volume, sl=0, tp=0, comment="XAUUSD-Bot"):
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return {'status': 'error', 'error': 'No tick data'}

        volume = min(volume, MAX_VOLUME)
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": mt5.ORDER_TYPE_BUY,
            "price": tick.ask,
            "deviation": 20,
            "magic": 777,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }
        if sl and sl > 0:
            request["sl"] = sl
        if tp and tp > 0:
            request["tp"] = tp

        result = mt5.order_send(request)
        if result is None:
            return {'status': 'error', 'error': str(mt5.last_error())}
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return {'status': 'error', 'error': f"Code {result.retcode}: {result.comment}"}

        self.session_trades += 1
        print(f"  ✅ BUY {volume} @ {result.price} | Order #{result.order}")
        return {
            'status': 'executed',
            'order': result.order,
            'position': result.order,
            'price': result.price,
        }

    def execute_sell(self, volume, sl=0, tp=0, comment="XAUUSD-Bot"):
        tick = mt5.symbol_info_tick(self.symbol)
        if tick is None:
            return {'status': 'error', 'error': 'No tick data'}

        volume = min(volume, MAX_VOLUME)
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": self.symbol,
            "volume": volume,
            "type": mt5.ORDER_TYPE_SELL,
            "price": tick.bid,
            "deviation": 20,
            "magic": 777,
            "comment": comment,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }
        if sl and sl > 0:
            request["sl"] = sl
        if tp and tp > 0:
            request["tp"] = tp

        result = mt5.order_send(request)
        if result is None:
            return {'status': 'error', 'error': str(mt5.last_error())}
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return {'status': 'error', 'error': f"Code {result.retcode}: {result.comment}"}

        self.session_trades += 1
        print(f"  ✅ SELL {volume} @ {result.price} | Order #{result.order}")
        return {
            'status': 'executed',
            'order': result.order,
            'position': result.order,
            'price': result.price,
        }

    def execute_close(self, position_id):
        position_id = int(position_id)
        positions = mt5.positions_get(ticket=position_id)
        if not positions:
            return {'status': 'error', 'error': f'Position {position_id} not found'}

        pos = positions[0]
        tick = mt5.symbol_info_tick(pos.symbol)
        if tick is None:
            return {'status': 'error', 'error': 'No tick data'}

        close_type = mt5.ORDER_TYPE_SELL if pos.type == 0 else mt5.ORDER_TYPE_BUY
        close_price = tick.bid if pos.type == 0 else tick.ask

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": pos.symbol,
            "volume": pos.volume,
            "type": close_type,
            "position": position_id,
            "price": close_price,
            "deviation": 20,
            "magic": 777,
            "comment": "Close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self.filling_type,
        }

        result = mt5.order_send(request)
        if result is None:
            return {'status': 'error', 'error': str(mt5.last_error())}
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return {'status': 'error', 'error': f"Code {result.retcode}: {result.comment}"}

        print(f"  ✅ Closed #{position_id} @ {result.price}")
        return {'status': 'executed', 'price': result.price}

    def execute_close_all(self):
        positions = mt5.positions_get()
        if not positions:
            return {'status': 'executed', 'closed': 0}

        closed = 0
        for pos in positions:
            sym = pos.symbol.upper()
            if 'XAU' not in sym and 'GOLD' not in sym:
                continue
            res = self.execute_close(pos.ticket)
            if res.get('status') == 'executed':
                closed += 1

        print(f"  ✅ Zamknięto {closed} pozycji")
        return {'status': 'executed', 'closed': closed}

    def execute_modify(self, position_id, sl=None, tp=None):
        position_id = int(position_id)
        positions = mt5.positions_get(ticket=position_id)
        if not positions:
            return {'status': 'error', 'error': f'Position {position_id} not found'}

        pos = positions[0]
        new_sl = sl if sl and sl > 0 else pos.sl
        new_tp = tp if tp and tp > 0 else pos.tp

        request = {
            "action": mt5.TRADE_ACTION_SLTP,
            "symbol": pos.symbol,
            "position": position_id,
            "sl": new_sl,
            "tp": new_tp,
        }

        result = mt5.order_send(request)
        if result is None:
            return {'status': 'error', 'error': str(mt5.last_error())}
        if result.retcode != mt5.TRADE_RETCODE_DONE:
            return {'status': 'error', 'error': f"Code {result.retcode}: {result.comment}"}

        print(f"  ✅ Modified #{position_id} SL={new_sl} TP={new_tp}")
        return {'status': 'executed'}

    # ─── PROCESS SIGNAL ───

    def process_signal(self, signal):
        sig_id = signal.get('id', '')
        action = signal.get('action', '').upper()

        if sig_id in self.executed_signals:
            return None  # Already executed

        print(f"\n  📩 Signal: {action} (#{sig_id})")

        result = None
        if action == 'BUY':
            result = self.execute_buy(
                signal.get('volume', 0.01),
                signal.get('sl', 0),
                signal.get('tp', 0),
                signal.get('comment', 'XAUUSD-Bot'),
            )
        elif action == 'SELL':
            result = self.execute_sell(
                signal.get('volume', 0.01),
                signal.get('sl', 0),
                signal.get('tp', 0),
                signal.get('comment', 'XAUUSD-Bot'),
            )
        elif action == 'CLOSE':
            pid = signal.get('position_id', '')
            if pid:
                result = self.execute_close(pid)
        elif action == 'CLOSE_ALL':
            result = self.execute_close_all()
        elif action == 'MODIFY':
            pid = signal.get('position_id', '')
            if pid:
                result = self.execute_modify(
                    pid,
                    signal.get('sl'),
                    signal.get('tp'),
                )

        if result:
            result['id'] = sig_id
            self.executed_signals.add(sig_id)
            # Ack back to bridge
            try:
                requests.post(f"{BRIDGE_URL}/api/ack", json=result, timeout=5)
            except Exception as e:
                print(f"  ⚠️ Ack failed: {e}")

        return result

    # ─── REPORT STATUS ───

    def report_status(self):
        info = mt5.account_info()
        if info is None:
            return

        # Get XAUUSD positions
        all_pos = mt5.positions_get() or []
        positions = []
        for p in all_pos:
            sym = p.symbol.upper()
            if 'XAU' not in sym and 'GOLD' not in sym:
                continue
            tick = mt5.symbol_info_tick(p.symbol)
            cp = 0
            if tick:
                cp = tick.bid if p.type == 0 else tick.ask
            positions.append({
                'ticket': p.ticket,
                'type': 'BUY' if p.type == 0 else 'SELL',
                'volume': p.volume,
                'open_price': p.price_open,
                'current_price': cp,
                'profit': p.profit,
                'sl': p.sl,
                'tp': p.tp,
                'swap': getattr(p, 'swap', 0),
                'commission': getattr(p, 'commission', 0),
                'time': str(datetime.fromtimestamp(p.time)),
                'magic': p.magic,
                'comment': getattr(p, 'comment', ''),
            })

        # Get tick for bid/ask
        tick = mt5.symbol_info_tick(self.symbol) if self.symbol else None

        status = {
            'connected': True,
            'login': info.login,
            'server': info.server,
            'name': info.name,
            'balance': info.balance,
            'equity': info.equity,
            'margin': info.margin,
            'free_margin': info.margin_free,
            'leverage': info.leverage,
            'currency': info.currency,
            'profit': info.profit,
            'positions': positions,
        }
        if tick:
            status['bid'] = tick.bid
            status['ask'] = tick.ask

        try:
            requests.post(f"{BRIDGE_URL}/api/copier-status", json=status, timeout=5)
        except Exception as e:
            print(f"  ⚠️ Status report failed: {e}")

    # ─── MAIN LOOP ───

    def run(self):
        self.banner()
        print()

        if not self.connect_mt5():
            input("\nNaciśnij Enter aby zamknąć...")
            return

        print(f"\n  🚀 Copier aktywny! Polling co {POLL_INTERVAL}s...")
        print(f"  🌐 Bridge: {BRIDGE_URL}")
        print(f"  💡 Ctrl+C aby zatrzymać\n")

        last_status = 0
        errors = 0

        try:
            while True:
                now = time.time()

                # Report status periodically
                if now - last_status > STATUS_INTERVAL:
                    self.report_status()
                    last_status = now

                # Poll for signals
                try:
                    resp = requests.get(f"{BRIDGE_URL}/api/signals", timeout=10)
                    if resp.status_code == 200:
                        data = resp.json()
                        signals = data.get('signals', [])
                        for sig in signals:
                            self.process_signal(sig)
                        errors = 0
                    else:
                        errors += 1
                        if errors % 10 == 1:
                            print(f"  ⚠️ Bridge HTTP {resp.status_code}")
                except requests.ConnectionError:
                    errors += 1
                    if errors % 10 == 1:
                        print(f"  ⚠️ Bridge niedostępny (próba {errors})")
                except Exception as e:
                    errors += 1
                    if errors % 10 == 1:
                        print(f"  ⚠️ Błąd: {e}")

                time.sleep(POLL_INTERVAL)

        except KeyboardInterrupt:
            print(f"\n\n  ⏹ Copier zatrzymany")
            print(f"  📊 Sesja: {self.session_trades} transakcji")
            print(f"  ⏱ Czas: {int(time.time() - self.start_time)}s")

        mt5.shutdown()


# ══════════════════════════════════
#  SETUP + CONFIG SAVE
# ══════════════════════════════════

CONFIG_FILE = "copier_config.json"

def load_config():
    """Wczytaj zapisaną konfigurację."""
    global BRIDGE_URL, MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, MT5_PATH
    
    if not os.path.exists(CONFIG_FILE):
        return False
    
    try:
        with open(CONFIG_FILE, 'r') as f:
            cfg = json.load(f)
        BRIDGE_URL = cfg.get('bridge_url', '')
        MT5_LOGIN = cfg.get('login', 0)
        MT5_PASSWORD = cfg.get('password', '')
        MT5_SERVER = cfg.get('server', '')
        MT5_PATH = cfg.get('path', '')
        return bool(BRIDGE_URL)
    except Exception:
        return False


def save_config():
    """Zapisz konfigurację do pliku."""
    cfg = {
        'bridge_url': BRIDGE_URL,
        'login': MT5_LOGIN,
        'password': MT5_PASSWORD,
        'server': MT5_SERVER,
        'path': MT5_PATH,
    }
    try:
        with open(CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=2)
        print(f"  💾 Config zapisany do {CONFIG_FILE}")
    except Exception as e:
        print(f"  ⚠️ Nie można zapisać config: {e}")


def setup():
    global BRIDGE_URL, MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, MT5_PATH

    print("\n" + "=" * 60)
    print("  🤖 XAUUSD COPIER — Konfiguracja")
    print("=" * 60)
    
    # Sprawdź czy jest zapisany config
    if load_config():
        print(f"\n  📁 Znaleziono zapisaną konfigurację:")
        print(f"     URL: {BRIDGE_URL}")
        print(f"     Login: {MT5_LOGIN or '(brak)'}")
        print(f"     Serwer: {MT5_SERVER or '(brak)'}")
        use_saved = input("\n  Użyć zapisanej konfiguracji? (T/n): ").strip().lower()
        if use_saved != 'n':
            # Tylko pytaj o nowy URL jeśli stary nie działa
            try:
                resp = requests.get(f"{BRIDGE_URL}/api/status", timeout=5)
                if resp.status_code == 200:
                    print(f"  ✅ Bridge dostępny!")
                    return True
            except Exception:
                pass
            print(f"  ⚠️ Stary URL nie działa. Podaj nowy:")
            new_url = input("  🌐 Nowy URL Bridge: ").strip()
            if new_url:
                BRIDGE_URL = new_url.rstrip('/')
                save_config()
            return True

    # Nowa konfiguracja
    print("\n  📋 Podaj dane do połączenia:\n")

    BRIDGE_URL = input("  🌐 URL Bridge (z bota Telegram): ").strip()
    if not BRIDGE_URL:
        print("  ❌ URL wymagany!")
        return False

    BRIDGE_URL = BRIDGE_URL.rstrip('/')

    # Test connection
    print(f"  📡 Testuję połączenie...")
    try:
        resp = requests.get(f"{BRIDGE_URL}/api/status", timeout=10)
        if resp.status_code == 200:
            print(f"  ✅ Bridge dostępny!")
        else:
            print(f"  ⚠️ Bridge odpowiedział {resp.status_code}")
    except Exception as e:
        print(f"  ⚠️ Nie można połączyć: {e}")
        cont = input("  Kontynuować? (t/N): ").strip().lower()
        if cont != 't':
            return False

    print("\n  📋 Dane MT5 (opcjonalne - Enter = pomiń):\n")
    login = input("  👤 Login MT5: ").strip()
    if login:
        try:
            MT5_LOGIN = int(login)
            MT5_PASSWORD = input("  🔑 Hasło MT5: ").strip()
            MT5_SERVER = input("  🏦 Serwer MT5: ").strip()
        except ValueError:
            print("  ⚠️ Login musi być liczbą")
            MT5_LOGIN = 0

    path = input("\n  📂 Ścieżka MT5 (Enter = auto): ").strip()
    if path:
        path = path.strip('"').strip("'")
        if os.path.isdir(path):
            path = os.path.join(path, "terminal64.exe")
        MT5_PATH = path

    # Zapisz config
    save_config()
    
    return True


if __name__ == "__main__":
    if setup():
        copier = XAUUSDCopier()
        copier.run()
    else:
        print("\n  ❌ Konfiguracja przerwana")
        input("\nNaciśnij Enter aby zamknąć...")
