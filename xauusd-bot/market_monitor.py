"""
MARKET MONITOR — Backend Engine
═══════════════════════════════════════
Automatycznie w tle:
  • Monitoruje rynek co 30s
  • Robi analizę na wszystkich timeframe'ach
  • Wykrywa zmiany sygnałów (BUY↔SELL)
  • Wysyła alerty do subskrybentów
  • Cache'uje wyniki dla instant response
"""

import threading
import time
import json
import os
import traceback
from datetime import datetime
from dataclasses import dataclass, field

from data_fetcher import fetch_xauusd, get_live_price, get_current_price

# ═══════════════════════════════════════
# KONFIGURACJA
# ═══════════════════════════════════════

MONITOR_INTERVAL = 30        # co 30s analiza
ALERT_COOLDOWN = 300         # min 5 min między alertami tego samego typu
STRONG_SIGNAL_THRESHOLD = 60 # siła sygnału >= 60% = alert
TIMEFRAMES = ["5m", "15m", "1h"]
SUBS_FILE = os.path.join(os.path.dirname(__file__), "subscribers.json")

# ═══════════════════════════════════════
# STATE
# ═══════════════════════════════════════

_monitor_thread = None
_monitor_running = False
_bot_app = None  # set by bot.py

# Cached analysis results — used by bot for instant response
_analysis_cache = {}   # {tf: {"signal": sig, "df": df, "ts": timestamp}}
_pro_cache = {}        # {tf: {"signal": pro_sig, "df": df, "ts": timestamp}}
_cache_lock = threading.Lock()

# Signal state for change detection
_last_signals = {}     # {tf: "BUY"/"SELL"/"NEUTRAL"}
_last_strengths = {}   # {tf: int}
_last_alert_time = {}  # {alert_key: timestamp}

# Subscribers
_subscribers = set()
_subs_lock = threading.Lock()

# Stats
_stats = {
    "cycles": 0,
    "alerts_sent": 0,
    "last_cycle": 0,
    "errors": 0,
    "started": 0,
}


# ═══════════════════════════════════════
# SUBSCRIBER MANAGEMENT
# ═══════════════════════════════════════

def _load_subscribers():
    global _subscribers
    try:
        if os.path.exists(SUBS_FILE):
            with open(SUBS_FILE, "r") as f:
                data = json.load(f)
                _subscribers = set(data)
    except Exception:
        _subscribers = set()


def _save_subscribers():
    try:
        with open(SUBS_FILE, "w") as f:
            json.dump(list(_subscribers), f)
    except Exception:
        pass


def subscribe(chat_id: int) -> bool:
    """Subscribe chat to alerts. Returns True if newly subscribed."""
    with _subs_lock:
        if chat_id in _subscribers:
            return False
        _subscribers.add(chat_id)
        _save_subscribers()
        return True


def unsubscribe(chat_id: int) -> bool:
    """Unsubscribe chat. Returns True if was subscribed."""
    with _subs_lock:
        if chat_id not in _subscribers:
            return False
        _subscribers.discard(chat_id)
        _save_subscribers()
        return True


def is_subscribed(chat_id: int) -> bool:
    with _subs_lock:
        return chat_id in _subscribers


def get_subscriber_count() -> int:
    with _subs_lock:
        return len(_subscribers)


# ═══════════════════════════════════════
# CACHE ACCESS (used by bot.py for instant response)
# ═══════════════════════════════════════

def get_cached_analysis(tf: str):
    """Get cached analysis result. Returns (signal, df, age_seconds) or (None, None, 999)."""
    with _cache_lock:
        cached = _analysis_cache.get(tf)
        if cached:
            age = time.time() - cached["ts"]
            return cached["signal"], cached["df"], age
    return None, None, 999


def get_cached_pro(tf: str):
    """Get cached PRO analysis result."""
    with _cache_lock:
        cached = _pro_cache.get(tf)
        if cached:
            age = time.time() - cached["ts"]
            return cached["signal"], cached["df"], age
    return None, None, 999


def get_all_cached_signals():
    """Get all cached signals for all TFs — for multi-TF view."""
    with _cache_lock:
        result = {}
        for tf, cached in _analysis_cache.items():
            result[tf] = {
                "signal": cached["signal"],
                "age": time.time() - cached["ts"],
            }
        return result


def get_monitor_stats():
    return _stats.copy()


# ═══════════════════════════════════════
# ALERT QUEUE
# ═══════════════════════════════════════

_alert_queue = []
_alert_lock = threading.Lock()


def _queue_alert(text: str, alert_key: str = ""):
    """Queue an alert for sending to all subscribers."""
    now = time.time()

    # Cooldown check
    if alert_key:
        last = _last_alert_time.get(alert_key, 0)
        if now - last < ALERT_COOLDOWN:
            return
        _last_alert_time[alert_key] = now

    with _alert_lock:
        _alert_queue.append(text)
    _stats["alerts_sent"] += 1


def pop_alerts():
    """Pop all pending alerts (called by bot's async loop)."""
    with _alert_lock:
        alerts = _alert_queue.copy()
        _alert_queue.clear()
    return alerts


# ═══════════════════════════════════════
# MONITOR WORKER
# ═══════════════════════════════════════

def _run_analysis_cycle():
    """One monitoring cycle — fetch, analyze, detect changes, alert."""
    from analysis import analyze
    from analysis_pro import analyze_pro

    now = time.time()
    price = get_current_price()

    for tf in TIMEFRAMES:
        try:
            df = fetch_xauusd(tf)
            if df is None or df.empty or len(df) < 30:
                continue

            # ── Classic analysis ──
            sig = analyze(df)
            if sig:
                with _cache_lock:
                    _analysis_cache[tf] = {
                        "signal": sig,
                        "df": df.copy(),
                        "ts": now,
                    }

                # Detect signal change
                prev_dir = _last_signals.get(tf, "NEUTRAL")
                new_dir = sig.direction
                prev_str = _last_strengths.get(tf, 0)
                new_str = sig.strength

                # Alert: Direction changed
                if prev_dir != "NEUTRAL" and new_dir != prev_dir and prev_dir != new_dir:
                    icon = "🟢" if new_dir == "BUY" else "🔴" if new_dir == "SELL" else "⚪"
                    _queue_alert(
                        f"🔔 <b>ZMIANA SYGNAŁU</b>\n\n"
                        f"  ⏱ {tf.upper()}\n"
                        f"  {icon} {prev_dir} → <b>{new_dir}</b>\n"
                        f"  💪 Siła: <b>{new_str}%</b>\n"
                        f"  💰 Cena: <b>${price:.2f}</b>\n\n"
                        f"  ▶️ Entry: ${sig.entry:.2f}\n"
                        f"  🛑 SL: ${sig.stop_loss:.2f}\n"
                        f"  ✅ TP1: ${sig.take_profit_1:.2f}\n"
                        f"  ✅ TP2: ${sig.take_profit_2:.2f}\n\n"
                        f"  📡 Auto-Monitor · {datetime.utcnow().strftime('%H:%M UTC')}",
                        alert_key=f"dir_change_{tf}",
                    )

                # Alert: Strong signal
                if new_str >= STRONG_SIGNAL_THRESHOLD and (
                    prev_str < STRONG_SIGNAL_THRESHOLD or abs(new_str - prev_str) > 15
                ):
                    icon = "🟢" if new_dir == "BUY" else "🔴"
                    _queue_alert(
                        f"⚡ <b>SILNY SYGNAŁ</b>\n\n"
                        f"  ⏱ {tf.upper()}\n"
                        f"  {icon} <b>{new_dir}</b> — {new_str}%\n"
                        f"  💰 ${price:.2f}\n"
                        f"  ▶️ Entry: ${sig.entry:.2f}  🛑 SL: ${sig.stop_loss:.2f}\n"
                        f"  ✅ TP1: ${sig.take_profit_1:.2f}\n\n"
                        f"  📡 Auto-Monitor · {datetime.utcnow().strftime('%H:%M UTC')}",
                        alert_key=f"strong_{tf}",
                    )

                _last_signals[tf] = new_dir
                _last_strengths[tf] = new_str

            # ── PRO analysis (heavier, every other cycle) ──
            if _stats["cycles"] % 2 == 0:
                try:
                    pro_sig = analyze_pro(df, tf)
                    if pro_sig:
                        with _cache_lock:
                            _pro_cache[tf] = {
                                "signal": pro_sig,
                                "df": df.copy(),
                                "ts": now,
                            }
                except Exception:
                    pass

        except Exception as e:
            _stats["errors"] += 1
            print(f"[Monitor] ❌ {tf}: {e}")

    _stats["cycles"] += 1
    _stats["last_cycle"] = now


def _monitor_worker():
    """Background thread — continuous market monitoring."""
    global _monitor_running
    _monitor_running = True
    print("[Monitor] 🚀 Backend monitor started")
    print(f"[Monitor]    Interwały: {TIMEFRAMES}")
    print(f"[Monitor]    Cykl: co {MONITOR_INTERVAL}s")
    print(f"[Monitor]    Alert próg: {STRONG_SIGNAL_THRESHOLD}%")

    # Initial cycle immediately
    try:
        _run_analysis_cycle()
        print(f"[Monitor] ✅ Pierwsza analiza zakończona — {len(_analysis_cache)} TF")
    except Exception as e:
        print(f"[Monitor] ❌ Błąd pierwszego cyklu: {e}")

    while _monitor_running:
        time.sleep(MONITOR_INTERVAL)
        if not _monitor_running:
            break
        try:
            _run_analysis_cycle()
        except Exception as e:
            _stats["errors"] += 1
            print(f"[Monitor] ❌ Cycle error: {e}")

    print("[Monitor] ⏹ Monitor stopped")


# ═══════════════════════════════════════
# PUBLIC API
# ═══════════════════════════════════════

def start_monitor():
    """Start the background market monitor."""
    global _monitor_thread, _monitor_running
    _load_subscribers()
    if _monitor_thread is not None and _monitor_thread.is_alive():
        return
    _stats["started"] = time.time()
    _monitor_running = True
    _monitor_thread = threading.Thread(target=_monitor_worker, daemon=True)
    _monitor_thread.start()


def stop_monitor():
    """Stop the background monitor."""
    global _monitor_running
    _monitor_running = False


def is_running():
    return _monitor_running and _monitor_thread is not None and _monitor_thread.is_alive()


def format_monitor_status():
    """Format monitor status for display."""
    running = is_running()
    stats = get_monitor_stats()
    subs = get_subscriber_count()

    status = "🟢 AKTYWNY" if running else "🔴 ZATRZYMANY"
    cycles = stats.get("cycles", 0)
    alerts = stats.get("alerts_sent", 0)
    errors = stats.get("errors", 0)
    last = stats.get("last_cycle", 0)
    started = stats.get("started", 0)

    uptime = ""
    if started > 0:
        up_s = int(time.time() - started)
        hours = up_s // 3600
        mins = (up_s % 3600) // 60
        uptime = f"{hours}h {mins}m" if hours > 0 else f"{mins}m"

    last_ago = ""
    if last > 0:
        last_ago = f"{int(time.time() - last)}s temu"

    # Cached signals summary
    cached = get_all_cached_signals()
    signals_text = ""
    for tf in TIMEFRAMES:
        c = cached.get(tf)
        if c:
            sig = c["signal"]
            age = int(c["age"])
            icon = "🟢" if sig.direction == "BUY" else "🔴" if sig.direction == "SELL" else "⚪"
            signals_text += f"  {icon} <b>{tf.upper()}</b>: {sig.direction} {sig.strength}% ({age}s)\n"
        else:
            signals_text += f"  ⚪ <b>{tf.upper()}</b>: oczekiwanie...\n"

    price_data = get_live_price()
    price = price_data.get("price", 0)
    source = price_data.get("source", "?")

    t = f"🖥 <b>BACKEND MONITOR</b>\n"
    t += f"  Status: {status}\n"
    t += f"  Uptime: {uptime}\n" if uptime else ""
    t += f"\n"
    t += f"💰 <b>Cena LIVE</b>\n"
    t += f"  <b>${price:.2f}</b> ({source})\n"
    t += f"\n"
    t += f"📊 <b>Aktualne sygnały</b>\n"
    t += signals_text
    t += f"\n"
    t += f"📈 <b>Statystyki</b>\n"
    t += f"  Cykle:  {cycles}\n"
    t += f"  Alerty: {alerts}\n"
    t += f"  Błędy:  {errors}\n"
    t += f"  Ostatni: {last_ago}\n" if last_ago else ""
    t += f"\n"
    t += f"🔔 <b>Subskrybenci</b>: {subs}\n"
    t += f"\n  ⏱ {datetime.utcnow().strftime('%H:%M:%S UTC')}"
    return t
