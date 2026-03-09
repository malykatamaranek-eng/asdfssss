"""
XAUUSD Auto-Trader v2.0 — Advanced Scalping Engine
═══════════════════════════════════════════════════
Features:
 • Multi-strategy entry (confluence + momentum + fast scalp)
 • Spread filter — skip when spread > threshold
 • Volatility filter (ATR) — skip dead/crazy markets
 • Break-even move after X pips profit
 • Trailing stop with start threshold & step
 • Session time filter
 • Per-position close from Telegram
 • Enhanced stats with equity curve
 • Daily auto-summary
"""

import asyncio
import logging
import time
import math
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Callable, Tuple
from threading import Lock
from collections import deque

from mt_connector import get_connector, MTConnector, TradeResult, Position, AccountInfo, PIP_VALUE
from data_fetcher import fetch_xauusd, get_live_price
from analysis import analyze, compute_rsi, compute_macd, compute_atr, compute_ema, compute_adx
try:
    from analysis_pro import analyze_pro
except ImportError:
    analyze_pro = None

logger = logging.getLogger(__name__)


# ═══════════════════════════════════
#  CONFIGURATION
# ═══════════════════════════════════

@dataclass
class TraderConfig:
    """Trading configuration — all adjustable from Telegram."""
    # ── Position sizing ──
    lot_size: float = 0.01
    max_lot_size: float = 0.5
    auto_lot: bool = False
    risk_per_trade: float = 1.0       # % equity risked per trade

    # ── TP / SL ──
    tp_pips: float = 50
    sl_pips: float = 30

    # ── Risk management ──
    max_daily_loss: float = 50.0
    max_total_loss: float = 200.0
    max_concurrent: int = 3
    max_daily_trades: int = 30

    # ── Signal quality ──
    min_signal_strength: int = 45
    scalp_interval: int = 8           # seconds between cycles

    # ── Trailing stop ──
    trailing_stop: bool = True
    trailing_pips: float = 20
    trailing_start: float = 15        # start trailing after X pips
    trailing_step: float = 5          # min SL move per step

    # ── Break-even ──
    breakeven_enabled: bool = True
    breakeven_pips: float = 10        # trigger at X pips profit
    breakeven_offset: float = 2       # lock +2 pips profit

    # ── Filters ──
    max_spread_pips: float = 30
    min_atr_pips: float = 3
    max_atr_pips: float = 200
    session_filter: bool = False
    session_start: int = 7            # UTC
    session_end: int = 20

    # ── Strategy ──
    strategy: str = "pro"             # pro | confluence | momentum | scalp_fast
    cooldown_same_dir: int = 20       # seconds
    cooldown_after_loss: int = 30
    only_xauusd: bool = True

    # ── Pro Strategy ──
    pro_min_strength: int = 55        # Min signal strength for pro
    pro_min_confidence: float = 0.45  # Min ML confidence
    pro_min_rr: float = 1.3           # Min risk:reward ratio
    pro_timeframes: List[str] = field(default_factory=lambda: ['5m', '15m', '1h'])
    pro_require_mtf: int = 2          # Min TFs agreeing
    pro_use_atr_sl: bool = True       # Use ATR-based SL/TP from analysis_pro


# ═══════════════════════════════════
#  STATISTICS
# ═══════════════════════════════════

@dataclass
class TraderStats:
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    total_profit: float = 0
    total_loss: float = 0
    biggest_win: float = 0
    biggest_loss: float = 0
    daily_profit: float = 0
    daily_trades: int = 0
    daily_wins: int = 0
    daily_losses: int = 0
    session_start: float = 0
    last_trade_time: float = 0
    current_drawdown: float = 0
    peak_equity: float = 0
    start_balance: float = 0
    consecutive_wins: int = 0
    consecutive_losses: int = 0
    max_consecutive_wins: int = 0
    max_consecutive_losses: int = 0
    signals_skipped_spread: int = 0
    signals_skipped_atr: int = 0
    signals_skipped_session: int = 0
    signals_skipped_weak: int = 0
    breakeven_moves: int = 0
    trailing_moves: int = 0

    @property
    def net_profit(self) -> float:
        return self.total_profit + self.total_loss

    @property
    def win_rate(self) -> float:
        return (self.winning_trades / self.total_trades * 100) if self.total_trades else 0

    @property
    def daily_win_rate(self) -> float:
        return (self.daily_wins / self.daily_trades * 100) if self.daily_trades else 0

    @property
    def profit_factor(self) -> float:
        if abs(self.total_loss) < 0.01:
            return self.total_profit if self.total_profit > 0 else 0
        return abs(self.total_profit / self.total_loss)

    @property
    def avg_win(self) -> float:
        return self.total_profit / max(self.winning_trades, 1)

    @property
    def avg_loss(self) -> float:
        return self.total_loss / max(self.losing_trades, 1)

    @property
    def expectancy(self) -> float:
        return self.net_profit / self.total_trades if self.total_trades else 0

    def reset_daily(self):
        self.daily_profit = 0
        self.daily_trades = 0
        self.daily_wins = 0
        self.daily_losses = 0


@dataclass
class EquitySnapshot:
    time: float = 0
    equity: float = 0
    balance: float = 0
    positions: int = 0


# ═══════════════════════════════════
#  AUTO-TRADER ENGINE
# ═══════════════════════════════════

class AutoTrader:
    """Advanced XAUUSD auto-trading engine v2.0."""

    def __init__(self):
        self._connector: MTConnector = get_connector()
        self.config = TraderConfig()
        self.stats = TraderStats()
        self._running = False
        self._paused = False
        self._task: Optional[asyncio.Task] = None
        self._lock = Lock()

        # State
        self._last_signal_dir = ""
        self._last_signal_time = 0
        self._last_loss_time = 0
        self._daily_reset_date = ""

        # Trade tracking
        self._trade_log: List[Dict] = []
        self._equity_curve: deque = deque(maxlen=500)
        self._alert_callback: Optional[Callable] = None

        # Position management
        self._position_cache: List[Position] = []
        self._breakeven_applied: set = set()

        # Kill switch
        self._kill_switch = False

        # Market state
        self._last_spread: float = 0
        self._last_atr: float = 0
        self._last_pro_signal = None   # Last ProSignal for ATR-based SL/TP

    # ─── Properties ───

    @property
    def is_running(self) -> bool:
        return self._running and not self._kill_switch

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def is_killed(self) -> bool:
        return self._kill_switch

    @property
    def position_cache(self) -> List[Position]:
        return self._position_cache

    # ─── Control ───

    def set_alert_callback(self, cb: Callable):
        self._alert_callback = cb

    async def start(self) -> str:
        if not self._connector.is_connected:
            return "❌ Nie połączono z MT. Zaloguj się najpierw!"
        if self._kill_switch:
            return "🛑 Kill switch aktywny! Zresetuj aby kontynuować."
        if self._running:
            return "⚠️ Trading już działa!"

        self._check_daily_reset()
        ai = await self._connector.get_account_info()
        if ai.balance > 0:
            self.stats.start_balance = ai.balance
            self.stats.peak_equity = ai.equity
            self.stats.session_start = time.time()

        self._running = True
        self._paused = False
        self._breakeven_applied.clear()
        self._task = asyncio.ensure_future(self._trading_loop())
        logger.info("🚀 Auto-trader v2.0 started!")

        strat = {"confluence": "Multi-TF Confluence", "momentum": "Momentum Scalp",
                 "scalp_fast": "Ultra-Fast Scalp"}.get(self.config.strategy, self.config.strategy)

        return (
            f"🚀 <b>Auto-Trading v2.0 URUCHOMIONY!</b>\n\n"
            f"  📋 Strategia: <b>{strat}</b>\n"
            f"  📦 Lot: {self.config.lot_size}\n"
            f"  🎯 TP: {self.config.tp_pips}p | 🛡 SL: {self.config.sl_pips}p\n"
            f"  🔒 BE: {'✅' if self.config.breakeven_enabled else '❌'}  "
            f"🔄 Trail: {'✅' if self.config.trailing_stop else '❌'}\n"
            f"  ⏱ Interwał: {self.config.scalp_interval}s"
        )

    async def pause(self) -> str:
        if not self._running:
            return "⚠️ Trading nie jest uruchomiony."
        self._paused = True
        return "⏸ <b>Trading WSTRZYMANY.</b>\nPozycje nadal zarządzane (trailing/BE)."

    async def resume(self) -> str:
        if not self._running:
            return "⚠️ Trading nie jest uruchomiony."
        if not self._paused:
            return "⚠️ Trading nie jest wstrzymany."
        self._paused = False
        return "▶️ <b>Trading WZNOWIONY!</b>"

    async def stop(self, close_positions: bool = False) -> str:
        self._running = False
        self._paused = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        msg = "⏹ <b>Auto-Trading ZATRZYMANY.</b>"
        if close_positions:
            closed = await self._connector.close_all_positions()
            msg += f"\n🔒 Zamknięto {closed} pozycji."
        return msg

    def reset_kill_switch(self):
        self._kill_switch = False
        self.stats.current_drawdown = 0

    def update_config(self, **kwargs):
        for k, v in kwargs.items():
            if hasattr(self.config, k):
                setattr(self.config, k, v)

    async def close_position_by_index(self, index: int) -> str:
        """Close position by index (1-based)."""
        xau = [p for p in self._position_cache if p.symbol == 'XAUUSD']
        if index < 1 or index > len(xau):
            return f"❌ Pozycja #{index} nie istnieje."
        pos = xau[index - 1]
        ok = await self._connector.close_position(pos.id)
        if ok:
            icon = "🟢" if pos.type == 'buy' else "🔴"
            return (
                f"✅ <b>Zamknięto #{index}</b>\n"
                f"  {icon} {pos.type.upper()} {pos.volume}lot\n"
                f"  💰 P&L: <b>${pos.profit:+.2f}</b>"
            )
        return f"❌ Nie udało się zamknąć #{index}"

    # ═══════════════════════════
    #  MAIN TRADING LOOP
    # ═══════════════════════════

    async def _trading_loop(self):
        logger.info("Trading loop v2.0 started")
        cycle = 0

        while self._running and not self._kill_switch:
            try:
                cycle += 1
                self._check_daily_reset()

                # 1. Risk check (always)
                if not await self._check_risk():
                    await asyncio.sleep(5)
                    continue

                # 2. Update positions
                self._position_cache = await self._connector.get_positions()
                xau = [p for p in self._position_cache if p.symbol == 'XAUUSD']

                # 3. Manage positions (even when paused)
                if xau:
                    if self.config.breakeven_enabled:
                        await self._manage_breakeven(xau)
                    if self.config.trailing_stop:
                        await self._manage_trailing(xau)

                # 4. Equity snapshot
                if cycle % 10 == 0:
                    await self._take_equity_snapshot()

                # 5. Skip new trades if paused
                if self._paused:
                    await asyncio.sleep(2)
                    continue

                # 6. Daily trade limit
                if self.stats.daily_trades >= self.config.max_daily_trades:
                    await asyncio.sleep(10)
                    continue

                # 7. Session filter
                if not self._session_ok():
                    self.stats.signals_skipped_session += 1
                    await asyncio.sleep(10)
                    continue

                # 8. Spread check
                if not await self._spread_ok():
                    self.stats.signals_skipped_spread += 1
                    await asyncio.sleep(3)
                    continue

                # 9. Volatility check
                if not self._volatility_ok():
                    self.stats.signals_skipped_atr += 1
                    await asyncio.sleep(5)
                    continue

                # 10. Loss cooldown
                if self._last_loss_time > 0 and (time.time() - self._last_loss_time) < self.config.cooldown_after_loss:
                    await asyncio.sleep(2)
                    continue

                # 11. Signal & execute
                if len(xau) < self.config.max_concurrent:
                    signal = await self._get_signal()
                    if signal:
                        direction, strength, reason = signal
                        await self._execute_trade(direction, strength, reason)

                await asyncio.sleep(self.config.scalp_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Loop error: {e}", exc_info=True)
                await asyncio.sleep(5)

        logger.info("Trading loop ended")

    # ═══════════════════════════
    #  SIGNAL GENERATION
    # ═══════════════════════════

    async def _get_signal(self) -> Optional[Tuple[str, float, str]]:
        s = self.config.strategy
        if s == "pro":
            return await self._signal_pro()
        elif s == "momentum":
            return await self._signal_momentum()
        elif s == "scalp_fast":
            return await self._signal_scalp_fast()
        return await self._signal_confluence()

    # ─── PRO STRATEGY ─── Multi-TF + SMC + ML + Price Action ───

    async def _signal_pro(self) -> Optional[Tuple[str, float, str]]:
        """
        Profesjonalna strategia: analyze_pro() na wielu TF z confluence.
        Używa: Technical + ML + Smart Money + Price Action + Fibonacci.
        """
        if analyze_pro is None:
            logger.warning("analysis_pro not available, falling back to confluence")
            return await self._signal_confluence()

        try:
            cfg = self.config
            pro_signals = {}  # tf -> ProSignal

            # Analizuj każdy timeframe
            for tf in cfg.pro_timeframes:
                df = fetch_xauusd(tf)
                if df is not None and len(df) > 50:
                    try:
                        sig = analyze_pro(df, tf)
                        if sig is not None:
                            pro_signals[tf] = sig
                    except Exception as e:
                        logger.debug(f"Pro analyze {tf} error: {e}")

            if len(pro_signals) < 2:
                return None

            # Zlicz głosy kierunkowe po TF
            buy_count = sum(1 for s in pro_signals.values() if s.direction == 'BUY')
            sell_count = sum(1 for s in pro_signals.values() if s.direction == 'SELL')

            # Wymagaj zgody minimum pro_require_mtf TF
            if buy_count < cfg.pro_require_mtf and sell_count < cfg.pro_require_mtf:
                return None

            direction = 'BUY' if buy_count >= cfg.pro_require_mtf else 'SELL'

            # Zbierz sygnały pasujące do kierunku
            matching = {tf: s for tf, s in pro_signals.items() if s.direction == direction}
            if not matching:
                return None

            # Uśrednij score po matching TF
            avg_strength = sum(s.strength for s in matching.values()) / len(matching)
            avg_confidence = sum(s.confidence for s in matching.values()) / len(matching)
            avg_rr = sum(s.risk_reward for s in matching.values()) / len(matching)

            # Filtry jakościowe
            if avg_strength < cfg.pro_min_strength:
                self.stats.signals_skipped_weak += 1
                return None
            if avg_confidence < cfg.pro_min_confidence:
                self.stats.signals_skipped_weak += 1
                return None
            if avg_rr < cfg.pro_min_rr:
                return None
            if not self._cooldown_ok(direction):
                return None

            # Wybierz wiodący TF do SL/TP (najwyższy strength)
            best_tf = max(matching, key=lambda t: matching[t].strength)
            best_sig = matching[best_tf]

            # Store last pro signal for execution
            self._last_pro_signal = best_sig

            # Build reason
            tfs = '+'.join(matching.keys())
            parts = [f"PRO {direction} ({tfs})"]
            parts.append(f"S:{int(avg_strength)}% ML:{avg_confidence:.0%} R:R={avg_rr:.1f}")
            # Top pattern
            if best_sig.patterns:
                parts.append(best_sig.patterns[0][:30])
            # SMC info
            ms = best_sig.market_structure
            if ms and ms.get('structure'):
                parts.append(ms['structure'])
            reason = " | ".join(parts)

            return (direction.lower(), avg_strength, reason)

        except Exception as e:
            logger.error(f"Pro signal error: {e}", exc_info=True)
            return None

    async def _signal_confluence(self) -> Optional[Tuple[str, float, str]]:
        """Multi-TF confluence: 2/3 TF agreement + min strength."""
        try:
            signals = {}
            for tf in ['1m', '5m', '15m']:
                df = fetch_xauusd(tf)
                if df is not None and len(df) > 50:
                    result = analyze(df)
                    if result:
                        signals[tf] = (result.direction, result.strength)

            if len(signals) < 2:
                return None

            buy_count = sum(1 for d, s in signals.values() if d == 'BUY')
            sell_count = sum(1 for d, s in signals.values() if d == 'SELL')

            # Ważona siła — liczone tylko z sygnałów w danym kierunku
            if buy_count >= 2 and self._cooldown_ok('BUY'):
                buy_strs = [s for d, s in signals.values() if d == 'BUY']
                avg_str = sum(buy_strs) / len(buy_strs)
                if avg_str < self.config.min_signal_strength:
                    self.stats.signals_skipped_weak += 1
                    return None
                tfs = [tf for tf, (d, s) in signals.items() if d == 'BUY']
                return ('buy', avg_str, f"Confluence BUY ({'+'.join(tfs)})")

            if sell_count >= 2 and self._cooldown_ok('SELL'):
                sell_strs = [s for d, s in signals.values() if d == 'SELL']
                avg_str = sum(sell_strs) / len(sell_strs)
                if avg_str < self.config.min_signal_strength:
                    self.stats.signals_skipped_weak += 1
                    return None
                tfs = [tf for tf, (d, s) in signals.items() if d == 'SELL']
                return ('sell', avg_str, f"Confluence SELL ({'+'.join(tfs)})")

            return None
        except Exception as e:
            logger.error(f"Confluence error: {e}")
            return None

    async def _signal_momentum(self) -> Optional[Tuple[str, float, str]]:
        """RSI + MACD + EMA momentum."""
        try:
            df = fetch_xauusd('1m')
            if df is None or len(df) < 60:
                return None

            close = df['Close']
            rsi = compute_rsi(close, 14)
            macd_line, signal_line, hist = compute_macd(close)
            ema_fast = compute_ema(close, 8)
            ema_slow = compute_ema(close, 21)

            if rsi is None or macd_line is None or ema_fast is None:
                return None

            last_rsi = rsi.iloc[-1]
            last_hist = hist.iloc[-1]
            prev_hist = hist.iloc[-2]
            ema_diff = (ema_fast.iloc[-1] - ema_slow.iloc[-1]) / PIP_VALUE

            # BUY scoring
            score = 0
            reasons = []
            if last_rsi < 40:
                score += 20; reasons.append(f"RSI={last_rsi:.0f}")
            if last_hist > 0 and prev_hist <= 0:
                score += 25; reasons.append("MACD cross↑")
            elif macd_line.iloc[-1] > signal_line.iloc[-1] and prev_hist < last_hist:
                score += 15; reasons.append("MACD↑")
            if ema_diff > 5:
                score += 15; reasons.append(f"EMA+{ema_diff:.0f}p")

            if score >= self.config.min_signal_strength and self._cooldown_ok('BUY'):
                return ('buy', score, f"Momentum BUY ({', '.join(reasons)})")

            # SELL scoring
            score = 0; reasons = []
            if last_rsi > 60:
                score += 20; reasons.append(f"RSI={last_rsi:.0f}")
            if last_hist < 0 and prev_hist >= 0:
                score += 25; reasons.append("MACD cross↓")
            elif macd_line.iloc[-1] < signal_line.iloc[-1] and prev_hist > last_hist:
                score += 15; reasons.append("MACD↓")
            if ema_diff < -5:
                score += 15; reasons.append(f"EMA{ema_diff:.0f}p")

            if score >= self.config.min_signal_strength and self._cooldown_ok('SELL'):
                return ('sell', score, f"Momentum SELL ({', '.join(reasons)})")

            return None
        except Exception as e:
            logger.error(f"Momentum error: {e}")
            return None

    async def _signal_scalp_fast(self) -> Optional[Tuple[str, float, str]]:
        """Ultra-fast: 1m RSI extremes + candle patterns."""
        try:
            df = fetch_xauusd('1m')
            if df is None or len(df) < 30:
                return None

            close = df['Close']
            open_ = df['Open']
            high = df['High']
            low = df['Low']

            rsi = compute_rsi(close, 7)
            if rsi is None:
                return None

            last_rsi = rsi.iloc[-1]
            prev_rsi = rsi.iloc[-2]
            last_body = close.iloc[-1] - open_.iloc[-1]
            prev_body = close.iloc[-2] - open_.iloc[-2]
            last_range = high.iloc[-1] - low.iloc[-1]

            # BUY
            score = 0; reasons = []
            if last_rsi < 30 and last_rsi > prev_rsi:
                score += 30; reasons.append(f"RSI bounce {last_rsi:.0f}")
            if last_body > 0 and prev_body < 0 and last_body > abs(prev_body) * 0.8:
                score += 25; reasons.append("Bull engulf")
            if last_range > 0 and last_body > 0 and (last_body / last_range) > 0.7:
                score += 15; reasons.append("Strong candle")

            if score >= self.config.min_signal_strength and self._cooldown_ok('BUY'):
                return ('buy', score, f"Fast BUY ({', '.join(reasons)})")

            # SELL
            score = 0; reasons = []
            if last_rsi > 70 and last_rsi < prev_rsi:
                score += 30; reasons.append(f"RSI drop {last_rsi:.0f}")
            if last_body < 0 and prev_body > 0 and abs(last_body) > prev_body * 0.8:
                score += 25; reasons.append("Bear engulf")
            if last_range > 0 and last_body < 0 and (abs(last_body) / last_range) > 0.7:
                score += 15; reasons.append("Strong bear")

            if score >= self.config.min_signal_strength and self._cooldown_ok('SELL'):
                return ('sell', score, f"Fast SELL ({', '.join(reasons)})")

            return None
        except Exception as e:
            logger.error(f"Fast scalp error: {e}")
            return None

    # ═══════════════════════════
    #  EXECUTION
    # ═══════════════════════════

    async def _execute_trade(self, direction: str, strength: float, reason: str):
        try:
            lot = self.config.lot_size
            if self.config.auto_lot:
                lot = await self._calc_lot()

            # Pro strategy: use absolute SL/TP prices from analysis_pro
            pro_sig = getattr(self, '_last_pro_signal', None)
            if self.config.strategy == 'pro' and pro_sig and self.config.pro_use_atr_sl:
                result = await self._connector.open_trade_with_prices(
                    direction=direction, volume=lot,
                    sl_price=pro_sig.stop_loss,
                    tp_price=pro_sig.take_profit_1,
                    comment=f"Pro-{direction[0].upper()}-S{int(strength)}"
                )
                sl_info = f"${pro_sig.stop_loss:.2f}"
                tp_info = f"${pro_sig.take_profit_1:.2f}"
                self._last_pro_signal = None
            else:
                result = await self._connector.open_trade(
                    direction=direction, volume=lot,
                    sl_pips=self.config.sl_pips, tp_pips=self.config.tp_pips,
                    comment=f"Bot-{direction[0].upper()}-S{int(strength)}"
                )
                sl_info = f"{self.config.sl_pips}p"
                tp_info = f"{self.config.tp_pips}p"

            if result.success:
                self._last_signal_dir = direction.upper()
                self._last_signal_time = time.time()
                self.stats.total_trades += 1
                self.stats.daily_trades += 1
                self.stats.last_trade_time = time.time()

                info = {
                    'time': datetime.utcnow().strftime('%H:%M:%S'),
                    'date': datetime.utcnow().strftime('%Y-%m-%d'),
                    'direction': direction.upper(),
                    'volume': lot,
                    'price': result.price,
                    'strength': int(strength),
                    'sl_pips': self.config.sl_pips,
                    'tp_pips': self.config.tp_pips,
                    'position_id': result.position_id,
                    'reason': reason,
                    'spread': self._last_spread,
                    'status': 'OPEN',
                }
                self._trade_log.append(info)
                if len(self._trade_log) > 100:
                    self._trade_log.pop(0)

                logger.info(f"🎯 {direction.upper()} {lot}lot @ {result.price} | {reason}")

                if self._alert_callback:
                    icon = "🟢" if direction == 'buy' else "🔴"
                    await self._alert_callback(
                        f"{icon} <b>NOWY TRADE</b>\n\n"
                        f"  {direction.upper()} {lot} lot XAUUSD\n"
                        f"  📍 Entry: <code>${result.price:.2f}</code>\n"
                        f"  🛡 SL: {sl_info} | 🎯 TP: {tp_info}\n"
                        f"  📊 Siła: {int(strength)}%\n"
                        f"  📋 {reason}\n"
                        f"  📐 Spread: {self._last_spread:.1f}p\n"
                        f"  ⏱ {info['time']} UTC"
                    )
            else:
                logger.warning(f"Trade failed: {result.error}")

        except Exception as e:
            logger.error(f"Execute error: {e}")

    async def _calc_lot(self) -> float:
        try:
            ai = await self._connector.get_account_info()
            if ai.equity <= 0:
                return self.config.lot_size
            risk = ai.equity * (self.config.risk_per_trade / 100)
            pip_val_per_lot = 10.0  # XAUUSD
            lot = risk / (self.config.sl_pips * pip_val_per_lot)
            return round(max(0.01, min(lot, self.config.max_lot_size)), 2)
        except Exception:
            return self.config.lot_size

    # ═══════════════════════════
    #  POSITION MANAGEMENT
    # ═══════════════════════════

    async def _manage_breakeven(self, positions: List[Position]):
        for pos in positions:
            if pos.id in self._breakeven_applied:
                continue
            try:
                if pos.pips >= self.config.breakeven_pips:
                    offset = self.config.breakeven_offset * PIP_VALUE
                    if pos.type == 'buy':
                        new_sl = round(pos.open_price + offset, 2)
                        if pos.sl < new_sl or pos.sl == 0:
                            await self._connector.modify_position(pos.id, sl=new_sl)
                            self._breakeven_applied.add(pos.id)
                            self.stats.breakeven_moves += 1
                            logger.info(f"🔒 BE {pos.id}: SL→${new_sl:.2f}")
                            if self._alert_callback:
                                await self._alert_callback(
                                    f"🔒 <b>Break-Even</b>\n  SL → ${new_sl:.2f} (+{self.config.breakeven_offset}p)")
                    else:
                        new_sl = round(pos.open_price - offset, 2)
                        if pos.sl > new_sl or pos.sl == 0:
                            await self._connector.modify_position(pos.id, sl=new_sl)
                            self._breakeven_applied.add(pos.id)
                            self.stats.breakeven_moves += 1
                            logger.info(f"🔒 BE {pos.id}: SL→${new_sl:.2f}")
            except Exception as e:
                logger.error(f"BE error {pos.id}: {e}")

    async def _manage_trailing(self, positions: List[Position]):
        for pos in positions:
            try:
                if pos.pips < self.config.trailing_start:
                    continue
                trail = self.config.trailing_pips * PIP_VALUE

                if pos.type == 'buy':
                    new_sl = round(pos.current_price - trail, 2)
                    if pos.sl > 0:
                        diff = (new_sl - pos.sl) / PIP_VALUE
                        if diff < self.config.trailing_step:
                            continue
                    if pos.sl == 0 or new_sl > pos.sl:
                        await self._connector.modify_position(pos.id, sl=new_sl)
                        self.stats.trailing_moves += 1
                else:
                    new_sl = round(pos.current_price + trail, 2)
                    if pos.sl > 0:
                        diff = (pos.sl - new_sl) / PIP_VALUE
                        if diff < self.config.trailing_step:
                            continue
                    if pos.sl == 0 or new_sl < pos.sl:
                        await self._connector.modify_position(pos.id, sl=new_sl)
                        self.stats.trailing_moves += 1
            except Exception as e:
                logger.error(f"Trail error {pos.id}: {e}")

    # ═══════════════════════════
    #  FILTERS & RISK
    # ═══════════════════════════

    async def _spread_ok(self) -> bool:
        try:
            tick = await self._connector.get_xauusd_price()
            if not tick:
                return True
            self._last_spread = tick.get('spread', 0)
            return self._last_spread <= self.config.max_spread_pips
        except Exception:
            return True

    def _volatility_ok(self) -> bool:
        try:
            df = fetch_xauusd('5m')
            if df is None or len(df) < 20:
                return True
            atr = compute_atr(df['High'], df['Low'], df['Close'], 14)
            if atr is None:
                return True
            self._last_atr = atr.iloc[-1] / PIP_VALUE
            return self.config.min_atr_pips <= self._last_atr <= self.config.max_atr_pips
        except Exception:
            return True

    def _session_ok(self) -> bool:
        if not self.config.session_filter:
            return True
        h = datetime.utcnow().hour
        if self.config.session_start < self.config.session_end:
            return self.config.session_start <= h < self.config.session_end
        return h >= self.config.session_start or h < self.config.session_end

    def _cooldown_ok(self, direction: str) -> bool:
        if self._last_signal_dir == direction:
            return (time.time() - self._last_signal_time) >= self.config.cooldown_same_dir
        return True

    async def _check_risk(self) -> bool:
        try:
            ai = await self._connector.get_account_info()
            if not ai.connected:
                return False

            if ai.equity > self.stats.peak_equity:
                self.stats.peak_equity = ai.equity
            self.stats.current_drawdown = self.stats.peak_equity - ai.equity
            self.stats.daily_profit = ai.equity - self.stats.start_balance

            if self.stats.daily_profit < -self.config.max_daily_loss:
                self._paused = True
                if self._alert_callback:
                    await self._alert_callback(
                        f"⚠️ <b>DAILY LOSS LIMIT</b>\n"
                        f"${abs(self.stats.daily_profit):.2f} / ${self.config.max_daily_loss:.2f}\n"
                        f"Trading wstrzymany!")
                return False

            total_pnl = ai.equity - self.stats.start_balance
            if total_pnl < -self.config.max_total_loss:
                self._kill_switch = True
                self._running = False
                await self._connector.close_all_positions()
                if self._alert_callback:
                    await self._alert_callback(
                        f"🛑 <b>KILL SWITCH!</b>\n"
                        f"${abs(total_pnl):.2f} / ${self.config.max_total_loss:.2f}\n"
                        f"Pozycje zamknięte!")
                return False

            return True
        except Exception as e:
            logger.error(f"Risk error: {e}")
            return True

    def _check_daily_reset(self):
        today = datetime.utcnow().strftime('%Y-%m-%d')
        if self._daily_reset_date != today:
            self._daily_reset_date = today
            if self.stats.daily_trades > 0 and self._alert_callback:
                asyncio.ensure_future(self._send_daily_summary())
            self.stats.reset_daily()
            self._last_loss_time = 0

    async def _send_daily_summary(self):
        try:
            if self._alert_callback:
                s = self.stats
                icon = "🟢" if s.daily_profit >= 0 else "🔴"
                await self._alert_callback(
                    f"📊 <b>PODSUMOWANIE DNIA</b>\n\n"
                    f"  {icon} P&L: <b>${s.daily_profit:+.2f}</b>\n"
                    f"  📈 Trades: {s.daily_trades} (W:{s.daily_wins} L:{s.daily_losses})\n"
                    f"  🎯 Win Rate: {s.daily_win_rate:.0f}%\n"
                    f"  🔒 BE: {s.breakeven_moves} | 🔄 Trail: {s.trailing_moves}\n"
                    f"  📐 Spread skip: {s.signals_skipped_spread}")
        except Exception as e:
            logger.error(f"Daily summary error: {e}")

    async def _take_equity_snapshot(self):
        try:
            ai = await self._connector.get_account_info()
            if ai.connected:
                self._equity_curve.append(EquitySnapshot(
                    time=time.time(), equity=ai.equity, balance=ai.balance,
                    positions=len([p for p in self._position_cache if p.symbol == 'XAUUSD']),
                ))
        except Exception:
            pass

    # ═══════════════════════════
    #  DISPLAY
    # ═══════════════════════════

    def get_status_text(self) -> str:
        if self._kill_switch:
            status, bar_ = "🛑 KILL SWITCH", "▓▓▓▓▓▓▓▓▓▓"
        elif self._running and not self._paused:
            status, bar_ = "🟢 AKTYWNY", "█████░░░░░"
        elif self._running and self._paused:
            status, bar_ = "⏸ WSTRZYMANY", "███░░░░░░░"
        else:
            status, bar_ = "⏹ WYŁĄCZONY", "░░░░░░░░░░"

        strat = {"confluence": "Confluence", "momentum": "Momentum",
                 "scalp_fast": "Fast Scalp"}.get(self.config.strategy, "?")

        t = f"🤖 <b>AUTO-TRADER v2.0</b>\n<code>{bar_}</code>\n\n"
        t += f"  Stan: <b>{status}</b>\n  📋 Strategia: <b>{strat}</b>\n"

        if self.stats.session_start > 0:
            up = int(time.time() - self.stats.session_start)
            t += f"  ⏱ Uptime: {up // 3600}h {(up % 3600) // 60}m\n"

        t += f"\n{'─' * 26}\n💰 <b>P&L</b>\n"
        pnl = self.stats.daily_profit
        t += f"  {'🟢' if pnl >= 0 else '🔴'} Dziś: <b>${pnl:+.2f}</b>\n"
        t += f"  📊 Trades: {self.stats.daily_trades} (W:{self.stats.daily_wins} L:{self.stats.daily_losses})\n"
        if self.stats.daily_trades > 0:
            t += f"  🎯 WR: <b>{self.stats.daily_win_rate:.0f}%</b>\n"

        if self.stats.total_trades > 0:
            t += f"\n{'─' * 26}\n📈 <b>Ogółem</b>\n"
            t += f"  Trades: {self.stats.total_trades} | WR: <b>{self.stats.win_rate:.1f}%</b>\n"
            t += f"  PF: {self.stats.profit_factor:.2f} | Exp: ${self.stats.expectancy:.2f}\n"
            t += f"  Best: ${self.stats.biggest_win:.2f} | Worst: ${self.stats.biggest_loss:.2f}\n"
            t += f"  🏆 Streaks: {self.stats.max_consecutive_wins}W / {self.stats.max_consecutive_losses}L\n"

        skips = sum([self.stats.signals_skipped_spread, self.stats.signals_skipped_atr,
                     self.stats.signals_skipped_session, self.stats.signals_skipped_weak])
        if skips > 0:
            t += f"\n{'─' * 26}\n🔍 <b>Filtry</b>\n"
            t += f"  📐 Spread: {self.stats.signals_skipped_spread} | ATR: {self.stats.signals_skipped_atr}\n"
            t += f"  ⏰ Sesja: {self.stats.signals_skipped_session} | Weak: {self.stats.signals_skipped_weak}\n"
            t += f"  🔒 BE: {self.stats.breakeven_moves} | 🔄 Trail: {self.stats.trailing_moves}\n"

        if self._last_spread > 0 or self._last_atr > 0:
            t += f"\n{'─' * 26}\n📡 <b>Rynek</b>\n"
            sp_icon = "🟢" if self._last_spread < 15 else "🟡" if self._last_spread < 25 else "🔴"
            t += f"  {sp_icon} Spread: {self._last_spread:.1f}p | ATR: {self._last_atr:.1f}p\n"

        t += f"\n{'─' * 26}\n⚙️ <b>Config</b>\n"
        t += f"  📦 {self.config.lot_size}lot"
        if self.config.auto_lot:
            t += f" (auto {self.config.risk_per_trade}%)"
        t += f"\n  🎯 TP:{self.config.tp_pips} 🛡 SL:{self.config.sl_pips}\n"
        t += f"  🔒 BE:{'✅' if self.config.breakeven_enabled else '❌'}@{self.config.breakeven_pips}p"
        t += f" 🔄 Trail:{'✅' if self.config.trailing_stop else '❌'}\n"
        t += f"  💸 Max: ${self.config.max_daily_loss}/d ${self.config.max_total_loss} total\n"

        return t

    def get_positions_text(self, positions: List[Position]) -> str:
        xau = [p for p in positions if p.symbol == 'XAUUSD']
        if not xau:
            return "📭 <b>Brak otwartych pozycji XAUUSD</b>"

        total_pnl = sum(p.profit for p in xau)
        total_pips = sum(p.pips for p in xau)
        icon = "🟢" if total_pnl >= 0 else "🔴"

        t = f"📊 <b>POZYCJE</b> ({len(xau)})\n\n"
        for i, p in enumerate(xau, 1):
            d_icon = "🟢" if p.type == 'buy' else "🔴"
            pnl_icon = "✅" if p.profit >= 0 else "❌"
            flags = ""
            if p.id in self._breakeven_applied:
                flags += " 🔒"
            if p.pips >= self.config.trailing_start:
                flags += " 🔄"

            t += f"{d_icon} <b>#{i} {p.type.upper()}</b> {p.volume}lot{flags}\n"
            t += f"  📍 ${p.open_price:.2f} → ${p.current_price:.2f}\n"
            t += f"  {pnl_icon} <b>${p.profit:+.2f}</b> ({p.pips:+.1f}p)\n"
            parts = []
            if p.sl > 0:
                parts.append(f"🛡${p.sl:.2f}")
            if p.tp > 0:
                parts.append(f"🎯${p.tp:.2f}")
            if parts:
                t += f"  {' | '.join(parts)}\n"
            t += "\n"

        t += f"{'─' * 25}\n{icon} <b>Total: ${total_pnl:+.2f}</b> ({total_pips:+.1f}p)"
        return t

    def get_trade_log_text(self) -> str:
        if not self._trade_log:
            return "📭 <b>Brak historii tradów</b>"

        t = f"📋 <b>LOG TRADÓW</b> ({len(self._trade_log)})\n\n"
        for tr in reversed(self._trade_log[-20:]):
            icon = "🟢" if tr['direction'] == 'BUY' else "🔴"
            t += f"{icon} {tr['time']} {tr['direction']} {tr['volume']}l @${tr['price']:.2f}\n"
            t += f"   S:{tr['strength']}% | {tr.get('reason', '')[:35]}\n"
        return t

    def get_equity_text(self) -> str:
        if len(self._equity_curve) < 2:
            return "📉 <b>Equity</b>\n\nZa mało danych"

        pts = list(self._equity_curve)
        eqs = [p.equity for p in pts]
        mn, mx = min(eqs), max(eqs)
        rng = mx - mn if mx > mn else 1

        t = f"📉 <b>EQUITY CURVE</b>\n  Max: ${mx:,.2f} | Min: ${mn:,.2f}\n\n"
        chart = eqs[-20:]
        for row in range(6, -1, -1):
            line = ""
            th = mn + (rng * row / 6)
            for v in chart:
                line += "█" if v >= th else "░"
            t += f"<code>{th:>8.0f}|{line}</code>\n"
        return t

    async def update_closed_stats(self):
        try:
            history = await self._connector.get_trade_history(days=1)
            wins = [h for h in history if h.get('profit', 0) > 0]
            losses = [h for h in history if h.get('profit', 0) < 0]

            self.stats.winning_trades = len(wins)
            self.stats.losing_trades = len(losses)
            self.stats.total_profit = sum(h['profit'] for h in wins)
            self.stats.total_loss = sum(h['profit'] for h in losses)

            if wins:
                self.stats.biggest_win = max(h['profit'] for h in wins)
            if losses:
                self.stats.biggest_loss = min(h['profit'] for h in losses)

            today = datetime.utcnow().strftime('%Y-%m-%d')
            self.stats.daily_wins = len([h for h in wins if str(h.get('time', '')).startswith(today)])
            self.stats.daily_losses = len([h for h in losses if str(h.get('time', '')).startswith(today)])
        except Exception as e:
            logger.error(f"Stats error: {e}")


# ─── Singleton ───
_trader = AutoTrader()


def get_trader() -> AutoTrader:
    return _trader
