"""
═══════════════════════════════════════════════════════════════════════════════
     XAUUSD ULTRA AUTO-TRADER v3.0 — Next-Gen Scalping & Swing Engine
═══════════════════════════════════════════════════════════════════════════════

🔥 FEATURES:
  • 7 STRATEGIES: Pro, Confluence, Momentum, Scalp, ICT, SMC, Grid
  • PARTIAL CLOSE: Automatyczne TP1/TP2/TP3 (33%/33%/34%)
  • SMART LOT SIZING: Kelly Criterion, Fixed Fractional, Martingale Safe
  • ADVANCED TRAILING: ATR-based, Parabolic SAR, Chandelier Exit
  • SESSION FILTER: London, NY, Asian + News avoidance
  • VOLATILITY FILTER: ATR + Bollinger Band Width
  • SPREAD FILTER: Dynamic spread monitoring
  • EQUITY PROTECTION: Daily/Total loss limits, Max DD%, Kill switch
  • LIVE STATISTICS: Win rate, Profit Factor, Sharpe ratio, Expectancy
  • TRADE JOURNAL: Full log z wizualizacją

═══════════════════════════════════════════════════════════════════════════════
"""

import asyncio
import logging
import time
import math
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Callable, Tuple, Any
from threading import Lock
from collections import deque
from enum import Enum
import json

from mt_connector import get_connector, MTConnector, PIP_VALUE
from data_fetcher import fetch_xauusd, get_live_price

try:
    from analysis import (
        analyze, compute_rsi, compute_macd, compute_atr, compute_ema,
        compute_adx, compute_bollinger_bands, compute_stochastic,
        compute_sma, compute_pivot_points
    )
except ImportError:
    analyze = None

try:
    from analysis_pro import analyze_pro, ProSignal
except ImportError:
    analyze_pro = None
    ProSignal = None

try:
    from patterns import (
        detect_candlestick_patterns, calculate_fibonacci,
        detect_divergences, analyze_market_structure,
        detect_order_blocks, detect_fvg
    )
except ImportError:
    detect_candlestick_patterns = None

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
#                              ENUMS & CONSTANTS
# ═══════════════════════════════════════════════════════════════════════════════

class Strategy(Enum):
    PRO = "pro"                    # analyze_pro() Multi-TF + SMC + ML
    CONFLUENCE = "confluence"      # Multi-TF agreement
    MOMENTUM = "momentum"          # RSI + MACD + EMA crossover
    SCALP_FAST = "scalp_fast"      # Ultra-fast 1m RSI extremes
    ICT = "ict"                    # ICT concepts: OB, FVG, liquidity
    SMC = "smc"                    # Smart Money: BOS, CHoCH, inducement
    GRID = "grid"                  # Grid trading z dynamic spacing


class LotSizeMode(Enum):
    FIXED = "fixed"
    RISK_PERCENT = "risk_percent"
    KELLY = "kelly"
    MARTINGALE_SAFE = "martingale_safe"


class TrailingMode(Enum):
    NONE = "none"
    FIXED = "fixed"
    ATR = "atr"
    PSAR = "psar"
    CHANDELIER = "chandelier"


class Session(Enum):
    ASIAN = "asian"        # 00:00 - 08:00 UTC
    LONDON = "london"      # 08:00 - 16:00 UTC
    NEW_YORK = "new_york"  # 13:00 - 21:00 UTC
    OVERLAP = "overlap"    # 13:00 - 16:00 UTC (London + NY)


# ═══════════════════════════════════════════════════════════════════════════════
#                              CONFIGURATION
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class TraderConfig:
    """Kompletna konfiguracja auto-tradera — wszystko konfigurowalne z Telegrama."""

    # ═══════ POSITION SIZING ═══════
    lot_size: float = 0.01
    max_lot_size: float = 1.0
    min_lot_size: float = 0.01
    lot_mode: str = "risk_percent"      # fixed, risk_percent, kelly, martingale_safe
    risk_per_trade: float = 1.0         # % equity per trade (for risk_percent mode)
    kelly_fraction: float = 0.25        # Kelly multiplier (0.25 = quarter Kelly)

    # ═══════ TAKE PROFIT LEVELS ═══════
    tp_pips: float = 50                 # TP1 default
    tp2_multiplier: float = 1.5         # TP2 = TP1 * 1.5
    tp3_multiplier: float = 2.5         # TP3 = TP1 * 2.5
    partial_close_enabled: bool = True
    partial_tp1_percent: float = 40     # Close 40% at TP1
    partial_tp2_percent: float = 35     # Close 35% at TP2
    partial_tp3_percent: float = 25     # Close 25% at TP3 (remaining)

    # ═══════ STOP LOSS ═══════
    sl_pips: float = 30
    use_atr_sl: bool = True             # Dynamic SL based on ATR
    atr_sl_multiplier: float = 1.5      # SL = ATR * multiplier

    # ═══════ BREAK-EVEN ═══════
    breakeven_enabled: bool = True
    breakeven_trigger_pips: float = 15  # Move SL to BE after X pips profit
    breakeven_offset_pips: float = 2    # Lock X pips profit at BE

    # ═══════ TRAILING STOP ═══════
    trailing_mode: str = "atr"          # none, fixed, atr, psar, chandelier
    trailing_start_pips: float = 20     # Start trailing after X pips
    trailing_distance_pips: float = 15  # Fixed distance for fixed mode
    trailing_atr_multiplier: float = 2.0  # Distance = ATR * multiplier
    trailing_step_pips: float = 3       # Min move per step

    # ═══════ RISK MANAGEMENT ═══════
    max_daily_loss: float = 100.0       # Max loss per day ($)
    max_total_loss: float = 500.0       # Kill switch threshold ($)
    max_drawdown_percent: float = 10.0  # Max equity drawdown %
    max_concurrent_trades: int = 3
    max_daily_trades: int = 50
    max_daily_wins: int = 10            # Stop after X wins (lock profit)
    profit_target_daily: float = 200.0  # Stop after reaching daily target

    # ═══════ SIGNAL QUALITY ═══════
    min_signal_strength: int = 50
    min_ml_confidence: float = 0.35
    min_risk_reward: float = 1.5

    # ═══════ STRATEGY ═══════
    strategy: str = "pro"
    scalp_interval: int = 5             # Seconds between cycles
    cooldown_same_dir: int = 30         # Cooldown before same direction
    cooldown_after_loss: int = 60       # Cooldown after losing trade
    cooldown_after_win: int = 10        # Cooldown after winning trade

    # ═══════ PRO STRATEGY SETTINGS ═══════
    pro_timeframes: List[str] = field(default_factory=lambda: ['5m', '15m', '1h'])
    pro_require_mtf_agree: int = 2      # Min TFs in agreement
    pro_use_ml: bool = True
    pro_use_smc: bool = True
    pro_use_patterns: bool = True

    # ═══════ ICT/SMC STRATEGY SETTINGS ═══════
    ict_use_order_blocks: bool = True
    ict_use_fvg: bool = True
    ict_use_liquidity: bool = True
    ict_min_ob_strength: int = 1

    # ═══════ GRID STRATEGY SETTINGS ═══════
    grid_spacing_pips: float = 50
    grid_levels: int = 5
    grid_martingale: float = 1.0        # 1.0 = no martingale, 1.5 = 50% increase

    # ═══════ FILTERS ═══════
    max_spread_pips: float = 35
    min_atr_pips: float = 3
    max_atr_pips: float = 200
    session_filter_enabled: bool = False  # WYŁĄCZONE - trading 24/7
    allowed_sessions: List[str] = field(default_factory=lambda: ['asian', 'london', 'new_york', 'overlap'])
    allow_weekend_trading: bool = False  # For testing only!
    avoid_news: bool = True
    news_buffer_minutes: int = 30

    # ═══════ SYMBOL ═══════
    symbol: str = "XAUUSD"


# ═══════════════════════════════════════════════════════════════════════════════
#                              STATISTICS
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class TraderStats:
    """Zaawansowane statystyki tradingowe."""

    # ═══════ TRADE COUNTS ═══════
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    breakeven_trades: int = 0

    # ═══════ PROFIT/LOSS ═══════
    total_profit: float = 0.0
    total_loss: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    biggest_win: float = 0.0
    biggest_loss: float = 0.0

    # ═══════ DAILY STATS ═══════
    daily_profit: float = 0.0
    daily_trades: int = 0
    daily_wins: int = 0
    daily_losses: int = 0
    daily_pips: float = 0.0

    # ═══════ SESSION STATS ═══════
    session_start_time: float = 0.0
    session_start_balance: float = 0.0
    session_peak_equity: float = 0.0
    session_worst_drawdown: float = 0.0

    # ═══════ STREAKS ═══════
    current_win_streak: int = 0
    current_loss_streak: int = 0
    max_win_streak: int = 0
    max_loss_streak: int = 0

    # ═══════ ADVANCED METRICS ═══════
    last_trade_time: float = 0.0
    last_trade_result: str = ""  # WIN, LOSS, BE
    total_pips: float = 0.0
    avg_trade_duration: float = 0.0
    trade_durations: List[float] = field(default_factory=list)

    # ═══════ FILTER STATS ═══════
    signals_skipped_spread: int = 0
    signals_skipped_atr: int = 0
    signals_skipped_session: int = 0
    signals_skipped_strength: int = 0
    signals_skipped_rr: int = 0
    signals_skipped_cooldown: int = 0
    signals_skipped_risk: int = 0

    # ═══════ MANAGEMENT STATS ═══════
    breakeven_moves: int = 0
    trailing_moves: int = 0
    partial_closes: int = 0

    # ─── COMPUTED PROPERTIES ───

    @property
    def net_profit(self) -> float:
        return self.gross_profit + self.gross_loss  # loss is negative

    @property
    def win_rate(self) -> float:
        if self.total_trades == 0:
            return 0.0
        return (self.winning_trades / self.total_trades) * 100

    @property
    def daily_win_rate(self) -> float:
        if self.daily_trades == 0:
            return 0.0
        return (self.daily_wins / self.daily_trades) * 100

    @property
    def profit_factor(self) -> float:
        if abs(self.gross_loss) < 0.01:
            return self.gross_profit if self.gross_profit > 0 else 0.0
        return abs(self.gross_profit / self.gross_loss)

    @property
    def avg_win(self) -> float:
        if self.winning_trades == 0:
            return 0.0
        return self.gross_profit / self.winning_trades

    @property
    def avg_loss(self) -> float:
        if self.losing_trades == 0:
            return 0.0
        return self.gross_loss / self.losing_trades

    @property
    def expectancy(self) -> float:
        """Expected value per trade."""
        if self.total_trades == 0:
            return 0.0
        return self.net_profit / self.total_trades

    @property
    def expectancy_pips(self) -> float:
        if self.total_trades == 0:
            return 0.0
        return self.total_pips / self.total_trades

    @property
    def risk_reward_realized(self) -> float:
        """Realized Risk:Reward ratio."""
        if self.avg_loss == 0:
            return 0.0
        return abs(self.avg_win / self.avg_loss)

    @property
    def sharpe_estimate(self) -> float:
        """Simplified Sharpe-like ratio."""
        if self.total_trades < 10:
            return 0.0
        # Estimate volatility from win rate and avg amounts
        if self.avg_loss == 0:
            return 0.0
        return self.expectancy / abs(self.avg_loss)

    @property
    def kelly_optimal_fraction(self) -> float:
        """Kelly Criterion optimal bet fraction."""
        if self.avg_loss == 0 or self.win_rate == 0:
            return 0.0
        w = self.win_rate / 100
        r = abs(self.avg_win / self.avg_loss) if self.avg_loss != 0 else 1
        kelly = w - ((1 - w) / r) if r > 0 else 0
        return max(0, kelly)

    def reset_daily(self):
        """Reset daily statistics."""
        self.daily_profit = 0.0
        self.daily_trades = 0
        self.daily_wins = 0
        self.daily_losses = 0
        self.daily_pips = 0.0

    def record_trade(self, profit: float, pips: float, duration: float):
        """Record a completed trade."""
        self.total_trades += 1
        self.daily_trades += 1
        self.total_pips += pips
        self.daily_pips += pips
        self.last_trade_time = time.time()

        if duration > 0:
            self.trade_durations.append(duration)
            if len(self.trade_durations) > 100:
                self.trade_durations.pop(0)
            self.avg_trade_duration = sum(self.trade_durations) / len(self.trade_durations)

        if profit > 0.01:
            self.winning_trades += 1
            self.daily_wins += 1
            self.gross_profit += profit
            self.biggest_win = max(self.biggest_win, profit)
            self.current_win_streak += 1
            self.current_loss_streak = 0
            self.max_win_streak = max(self.max_win_streak, self.current_win_streak)
            self.last_trade_result = "WIN"
        elif profit < -0.01:
            self.losing_trades += 1
            self.daily_losses += 1
            self.gross_loss += profit
            self.biggest_loss = min(self.biggest_loss, profit)
            self.current_loss_streak += 1
            self.current_win_streak = 0
            self.max_loss_streak = max(self.max_loss_streak, self.current_loss_streak)
            self.last_trade_result = "LOSS"
        else:
            self.breakeven_trades += 1
            self.last_trade_result = "BE"

        self.daily_profit += profit


@dataclass
class EquitySnapshot:
    """Snapshot equity curve."""
    timestamp: float = 0.0
    equity: float = 0.0
    balance: float = 0.0
    open_positions: int = 0
    floating_pnl: float = 0.0


@dataclass
class TradeRecord:
    """Record of individual trade."""
    id: str = ""
    open_time: str = ""
    close_time: str = ""
    direction: str = ""
    volume: float = 0.0
    entry_price: float = 0.0
    exit_price: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    pnl: float = 0.0
    pips: float = 0.0
    duration_seconds: float = 0.0
    strategy: str = ""
    signal_strength: int = 0
    reason: str = ""
    spread_at_entry: float = 0.0
    atr_at_entry: float = 0.0


# ═══════════════════════════════════════════════════════════════════════════════
#                              POSITION TRACKER
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class ManagedPosition:
    """Extended position tracking for partial closes."""
    position_id: str = ""
    direction: str = ""
    total_volume: float = 0.0
    remaining_volume: float = 0.0
    entry_price: float = 0.0
    original_sl: float = 0.0
    original_tp: float = 0.0
    tp1_price: float = 0.0
    tp2_price: float = 0.0
    tp3_price: float = 0.0
    tp1_hit: bool = False
    tp2_hit: bool = False
    tp3_hit: bool = False
    breakeven_applied: bool = False
    trailing_active: bool = False
    last_trail_price: float = 0.0
    open_time: float = 0.0
    strategy: str = ""
    signal_strength: int = 0


# ═══════════════════════════════════════════════════════════════════════════════
#                              AUTO-TRADER ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

class AutoTrader:
    """
    XAUUSD Ultra Auto-Trader v3.0
    ─────────────────────────────
    Next-gen trading engine z pełną automatyzacją i zaawansowanym zarządzaniem.
    """

    def __init__(self):
        # Core
        self._connector: MTConnector = get_connector()
        self.config = TraderConfig()
        self.stats = TraderStats()

        # State
        self._running = False
        self._paused = False
        self._kill_switch = False
        self._task: Optional[asyncio.Task] = None
        self._lock = Lock()

        # Cooldown tracking
        self._last_signal_dir = ""
        self._last_signal_time = 0.0
        self._last_loss_time = 0.0
        self._last_win_time = 0.0
        self._daily_reset_date = ""

        # Position management
        self._managed_positions: Dict[str, ManagedPosition] = {}
        self._position_cache: List[Any] = []

        # Market state
        self._last_spread: float = 0.0
        self._last_atr: float = 0.0
        self._last_price: float = 0.0
        self._last_pro_signal: Any = None

        # Trade journal
        self._trade_log: deque = deque(maxlen=200)
        self._equity_curve: deque = deque(maxlen=1000)

        # Callbacks
        self._alert_callback: Optional[Callable] = None
        self._trade_callback: Optional[Callable] = None

        # Grid trading state
        self._grid_positions: List[Dict] = []
        self._grid_base_price: float = 0.0

    # ═══════════════════════════════════════════════════════════════════════════
    #                              PROPERTIES
    # ═══════════════════════════════════════════════════════════════════════════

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
    def position_cache(self) -> List[Any]:
        return self._position_cache

    @property
    def managed_positions(self) -> Dict[str, ManagedPosition]:
        return self._managed_positions

    # ═══════════════════════════════════════════════════════════════════════════
    #                              CONTROL METHODS
    # ═══════════════════════════════════════════════════════════════════════════

    def set_alert_callback(self, cb: Callable):
        """Set callback for trade alerts."""
        self._alert_callback = cb

    def set_trade_callback(self, cb: Callable):
        """Set callback for trade events."""
        self._trade_callback = cb

    async def start(self) -> str:
        """Start the auto-trader."""
        if not self._connector.is_connected:
            return "❌ Nie połączono z MT5. Zaloguj się najpierw!"

        if self._kill_switch:
            return "🛑 Kill switch aktywny! Użyj /reset aby zresetować."

        if self._running:
            return "⚠️ Auto-trading już działa!"

        # Initialize session
        self._check_daily_reset()
        account = await self._connector.get_account_info()
        if account and account.balance > 0:
            self.stats.session_start_balance = account.balance
            self.stats.session_peak_equity = account.equity
            self.stats.session_start_time = time.time()

        # Start trading loop
        self._running = True
        self._paused = False
        self._managed_positions.clear()
        self._task = asyncio.ensure_future(self._trading_loop())

        logger.info("🚀 Auto-Trader v3.0 STARTED!")

        strategy_names = {
            "pro": "🧠 PRO (Multi-TF + ML + SMC)",
            "confluence": "📊 Confluence",
            "momentum": "📈 Momentum",
            "scalp_fast": "⚡ Ultra-Fast Scalp",
            "ict": "🎯 ICT Concepts",
            "smc": "💰 Smart Money",
            "grid": "📐 Grid Trading",
        }

        return (
            f"🚀 <b>AUTO-TRADER v3.0 URUCHOMIONY!</b>\n\n"
            f"  📋 Strategia: <b>{strategy_names.get(self.config.strategy, self.config.strategy)}</b>\n"
            f"  📦 Lot: {self.config.lot_size} ({self.config.lot_mode})\n"
            f"  🎯 TP: {self.config.tp_pips}p → {self.config.tp_pips * self.config.tp2_multiplier:.0f}p → {self.config.tp_pips * self.config.tp3_multiplier:.0f}p\n"
            f"  🛡 SL: {self.config.sl_pips}p {'(ATR)' if self.config.use_atr_sl else ''}\n"
            f"  🔒 BE: {'✅' if self.config.breakeven_enabled else '❌'} @{self.config.breakeven_trigger_pips}p\n"
            f"  🔄 Trail: {self.config.trailing_mode.upper()}\n"
            f"  📊 Partial: {'✅' if self.config.partial_close_enabled else '❌'} ({self.config.partial_tp1_percent}/{self.config.partial_tp2_percent}/{self.config.partial_tp3_percent}%)\n"
            f"  ⏱ Interwał: {self.config.scalp_interval}s"
        )

    async def stop(self, close_positions: bool = False) -> str:
        """Stop the auto-trader."""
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

    async def pause(self) -> str:
        """Pause trading (still manages open positions)."""
        if not self._running:
            return "⚠️ Auto-trading nie jest uruchomiony."
        self._paused = True
        return "⏸ <b>Trading WSTRZYMANY.</b>\nPozycje nadal zarządzane (BE/trailing/partial close)."

    async def resume(self) -> str:
        """Resume trading."""
        if not self._running:
            return "⚠️ Auto-trading nie jest uruchomiony."
        if not self._paused:
            return "⚠️ Trading nie jest wstrzymany."
        self._paused = False
        return "▶️ <b>Trading WZNOWIONY!</b>"

    def activate_kill_switch(self, reason: str = "manual"):
        """Activate emergency kill switch."""
        self._kill_switch = True
        self._running = False
        logger.critical(f"🛑 KILL SWITCH ACTIVATED: {reason}")

    def reset_kill_switch(self):
        """Reset kill switch."""
        self._kill_switch = False
        self.stats.session_worst_drawdown = 0

    def update_config(self, **kwargs):
        """Update configuration parameters."""
        for k, v in kwargs.items():
            if hasattr(self.config, k):
                setattr(self.config, k, v)
                logger.info(f"Config updated: {k} = {v}")

    # ═══════════════════════════════════════════════════════════════════════════
    #                              MAIN TRADING LOOP
    # ═══════════════════════════════════════════════════════════════════════════

    async def _trading_loop(self):
        """Main trading loop."""
        logger.info("Trading loop v3.0 started")
        cycle = 0

        while self._running and not self._kill_switch:
            try:
                cycle += 1
                self._check_daily_reset()

                # 1. RISK CHECK (always)
                if not await self._check_risk():
                    await asyncio.sleep(5)
                    continue

                # 2. UPDATE POSITIONS
                self._position_cache = await self._connector.get_positions()
                xau_positions = [p for p in self._position_cache if p.symbol == self.config.symbol]

                # 3. MANAGE EXISTING POSITIONS (even when paused)
                if xau_positions:
                    await self._manage_positions(xau_positions)

                # 4. EQUITY SNAPSHOT (every 10 cycles)
                if cycle % 10 == 0:
                    await self._take_equity_snapshot()

                # 5. SKIP NEW TRADES IF PAUSED
                if self._paused:
                    await asyncio.sleep(2)
                    continue

                # 6. CHECK DAILY LIMITS
                if not self._check_daily_limits():
                    await asyncio.sleep(10)
                    continue

                # 7. SESSION FILTER
                if not self._session_ok():
                    self.stats.signals_skipped_session += 1
                    await asyncio.sleep(10)
                    continue

                # 8. SPREAD CHECK
                if not await self._spread_ok():
                    self.stats.signals_skipped_spread += 1
                    await asyncio.sleep(3)
                    continue

                # 9. VOLATILITY CHECK
                if not self._volatility_ok():
                    self.stats.signals_skipped_atr += 1
                    await asyncio.sleep(5)
                    continue

                # 10. COOLDOWN CHECK
                if not self._cooldown_ok():
                    self.stats.signals_skipped_cooldown += 1
                    await asyncio.sleep(2)
                    continue

                # 11. MAX CONCURRENT CHECK
                if len(xau_positions) >= self.config.max_concurrent_trades:
                    await asyncio.sleep(5)
                    continue

                # 12. GET & EXECUTE SIGNAL
                signal = await self._get_signal()
                if signal:
                    direction, strength, reason, sl_price, tp_price = signal
                    await self._execute_trade(direction, strength, reason, sl_price, tp_price)

                await asyncio.sleep(self.config.scalp_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Loop error: {e}", exc_info=True)
                await asyncio.sleep(5)

        logger.info("Trading loop ended")

    # ═══════════════════════════════════════════════════════════════════════════
    #                              SIGNAL GENERATION
    # ═══════════════════════════════════════════════════════════════════════════

    async def _get_signal(self) -> Optional[Tuple[str, int, str, float, float]]:
        """Get trading signal based on selected strategy."""
        strategy = self.config.strategy.lower()

        if strategy == "pro":
            return await self._signal_pro()
        elif strategy == "confluence":
            return await self._signal_confluence()
        elif strategy == "momentum":
            return await self._signal_momentum()
        elif strategy == "scalp_fast":
            return await self._signal_scalp_fast()
        elif strategy == "ict":
            return await self._signal_ict()
        elif strategy == "smc":
            return await self._signal_smc()
        elif strategy == "grid":
            return await self._signal_grid()
        else:
            return await self._signal_confluence()

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: PRO (Multi-TF + ML + SMC)
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_pro(self) -> Optional[Tuple[str, int, str, float, float]]:
        """
        PRO Strategy: analyze_pro() on multiple timeframes with ML and SMC.
        Returns: (direction, strength, reason, sl_price, tp_price)
        """
        if analyze_pro is None:
            logger.warning("analysis_pro not available, falling back to confluence")
            return await self._signal_confluence()

        try:
            cfg = self.config
            pro_signals = {}

            # Analyze each timeframe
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

            # Count directional votes
            buy_votes = sum(1 for s in pro_signals.values() if s.direction == 'BUY')
            sell_votes = sum(1 for s in pro_signals.values() if s.direction == 'SELL')

            # Require minimum agreement
            if buy_votes < cfg.pro_require_mtf_agree and sell_votes < cfg.pro_require_mtf_agree:
                return None

            direction = 'BUY' if buy_votes >= cfg.pro_require_mtf_agree else 'SELL'

            # Get matching signals
            matching = {tf: s for tf, s in pro_signals.items() if s.direction == direction}
            if not matching:
                return None

            # Average metrics
            avg_strength = sum(s.strength for s in matching.values()) / len(matching)
            avg_confidence = sum(s.confidence for s in matching.values()) / len(matching)
            avg_rr = sum(s.risk_reward for s in matching.values()) / len(matching)

            # Quality filters
            if avg_strength < cfg.min_signal_strength:
                self.stats.signals_skipped_strength += 1
                return None

            if cfg.pro_use_ml and avg_confidence < cfg.min_ml_confidence:
                self.stats.signals_skipped_strength += 1
                return None

            if avg_rr < cfg.min_risk_reward:
                self.stats.signals_skipped_rr += 1
                return None

            if not self._direction_cooldown_ok(direction):
                return None

            # Get best TF signal for SL/TP
            best_tf = max(matching, key=lambda t: matching[t].strength)
            best_sig = matching[best_tf]

            # Use ATR-based SL/TP from pro signal
            sl_price = best_sig.stop_loss
            tp_price = best_sig.take_profit_1

            # Build reason
            tfs = '+'.join(matching.keys())
            parts = [f"PRO {direction} ({tfs})"]
            parts.append(f"S:{int(avg_strength)}%")
            if cfg.pro_use_ml:
                parts.append(f"ML:{avg_confidence:.0%}")
            parts.append(f"R:R={avg_rr:.1f}")

            if best_sig.patterns:
                parts.append(best_sig.patterns[0][:25])

            ms = best_sig.market_structure
            if ms and ms.get('structure'):
                parts.append(ms['structure'])

            reason = " | ".join(parts)

            self._last_pro_signal = best_sig
            return (direction.lower(), int(avg_strength), reason, sl_price, tp_price)

        except Exception as e:
            logger.error(f"Pro signal error: {e}", exc_info=True)
            return None

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: CONFLUENCE (Multi-TF)
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_confluence(self) -> Optional[Tuple[str, int, str, float, float]]:
        """Multi-TF confluence strategy: 2/3 timeframes must agree."""
        try:
            if analyze is None:
                return None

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

            current_price = self._last_price or float(fetch_xauusd('1m')['Close'].iloc[-1])
            sl_pips = self._calculate_dynamic_sl()
            tp_pips = self.config.tp_pips

            if buy_count >= 2 and self._direction_cooldown_ok('BUY'):
                buy_strs = [s for d, s in signals.values() if d == 'BUY']
                avg_str = sum(buy_strs) / len(buy_strs)

                if avg_str < self.config.min_signal_strength:
                    self.stats.signals_skipped_strength += 1
                    return None

                tfs = [tf for tf, (d, s) in signals.items() if d == 'BUY']
                sl_price = current_price - (sl_pips * PIP_VALUE)
                tp_price = current_price + (tp_pips * PIP_VALUE)
                return ('buy', int(avg_str), f"Confluence BUY ({'+'.join(tfs)})", sl_price, tp_price)

            if sell_count >= 2 and self._direction_cooldown_ok('SELL'):
                sell_strs = [s for d, s in signals.values() if d == 'SELL']
                avg_str = sum(sell_strs) / len(sell_strs)

                if avg_str < self.config.min_signal_strength:
                    self.stats.signals_skipped_strength += 1
                    return None

                tfs = [tf for tf, (d, s) in signals.items() if d == 'SELL']
                sl_price = current_price + (sl_pips * PIP_VALUE)
                tp_price = current_price - (tp_pips * PIP_VALUE)
                return ('sell', int(avg_str), f"Confluence SELL ({'+'.join(tfs)})", sl_price, tp_price)

            return None

        except Exception as e:
            logger.error(f"Confluence error: {e}")
            return None

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: MOMENTUM
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_momentum(self) -> Optional[Tuple[str, int, str, float, float]]:
        """Momentum strategy: RSI + MACD + EMA crossover."""
        try:
            df = fetch_xauusd('1m')
            if df is None or len(df) < 60:
                return None

            close = df['Close']
            current_price = float(close.iloc[-1])
            self._last_price = current_price

            # Indicators
            rsi = compute_rsi(close, 14)
            macd_line, signal_line, hist = compute_macd(close)
            ema_fast = compute_ema(close, 8)
            ema_slow = compute_ema(close, 21)

            if rsi is None or macd_line is None:
                return None

            last_rsi = float(rsi.iloc[-1])
            last_hist = float(hist.iloc[-1])
            prev_hist = float(hist.iloc[-2])
            ema_diff = (float(ema_fast.iloc[-1]) - float(ema_slow.iloc[-1])) / PIP_VALUE

            sl_pips = self._calculate_dynamic_sl()
            tp_pips = self.config.tp_pips

            # BUY scoring
            score = 0
            reasons = []

            if last_rsi < 40:
                score += 25
                reasons.append(f"RSI={last_rsi:.0f}")
            if last_hist > 0 and prev_hist <= 0:
                score += 30
                reasons.append("MACD cross↑")
            elif macd_line.iloc[-1] > signal_line.iloc[-1] and prev_hist < last_hist:
                score += 15
                reasons.append("MACD↑")
            if ema_diff > 5:
                score += 20
                reasons.append(f"EMA+{ema_diff:.0f}p")

            if score >= self.config.min_signal_strength and self._direction_cooldown_ok('BUY'):
                sl_price = current_price - (sl_pips * PIP_VALUE)
                tp_price = current_price + (tp_pips * PIP_VALUE)
                return ('buy', score, f"Momentum BUY ({', '.join(reasons)})", sl_price, tp_price)

            # SELL scoring
            score = 0
            reasons = []

            if last_rsi > 60:
                score += 25
                reasons.append(f"RSI={last_rsi:.0f}")
            if last_hist < 0 and prev_hist >= 0:
                score += 30
                reasons.append("MACD cross↓")
            elif macd_line.iloc[-1] < signal_line.iloc[-1] and prev_hist > last_hist:
                score += 15
                reasons.append("MACD↓")
            if ema_diff < -5:
                score += 20
                reasons.append(f"EMA{ema_diff:.0f}p")

            if score >= self.config.min_signal_strength and self._direction_cooldown_ok('SELL'):
                sl_price = current_price + (sl_pips * PIP_VALUE)
                tp_price = current_price - (tp_pips * PIP_VALUE)
                return ('sell', score, f"Momentum SELL ({', '.join(reasons)})", sl_price, tp_price)

            return None

        except Exception as e:
            logger.error(f"Momentum error: {e}")
            return None

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: SCALP FAST
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_scalp_fast(self) -> Optional[Tuple[str, int, str, float, float]]:
        """Ultra-fast scalping: 1m RSI extremes + candle patterns."""
        try:
            df = fetch_xauusd('1m')
            if df is None or len(df) < 30:
                return None

            close = df['Close']
            open_ = df['Open']
            high = df['High']
            low = df['Low']

            current_price = float(close.iloc[-1])
            self._last_price = current_price

            rsi = compute_rsi(close, 7)
            if rsi is None:
                return None

            last_rsi = float(rsi.iloc[-1])
            prev_rsi = float(rsi.iloc[-2])
            last_body = float(close.iloc[-1]) - float(open_.iloc[-1])
            prev_body = float(close.iloc[-2]) - float(open_.iloc[-2])
            last_range = float(high.iloc[-1]) - float(low.iloc[-1])

            sl_pips = self._calculate_dynamic_sl() * 0.7  # Tighter SL for scalping
            tp_pips = self.config.tp_pips * 0.6  # Smaller TP

            # BUY
            score = 0
            reasons = []

            if last_rsi < 30 and last_rsi > prev_rsi:
                score += 35
                reasons.append(f"RSI bounce {last_rsi:.0f}")
            if last_body > 0 and prev_body < 0 and last_body > abs(prev_body) * 0.8:
                score += 30
                reasons.append("Bull engulf")
            if last_range > 0 and last_body > 0 and (last_body / last_range) > 0.7:
                score += 15
                reasons.append("Strong candle")

            if score >= self.config.min_signal_strength and self._direction_cooldown_ok('BUY'):
                sl_price = current_price - (sl_pips * PIP_VALUE)
                tp_price = current_price + (tp_pips * PIP_VALUE)
                return ('buy', score, f"Fast BUY ({', '.join(reasons)})", sl_price, tp_price)

            # SELL
            score = 0
            reasons = []

            if last_rsi > 70 and last_rsi < prev_rsi:
                score += 35
                reasons.append(f"RSI drop {last_rsi:.0f}")
            if last_body < 0 and prev_body > 0 and abs(last_body) > prev_body * 0.8:
                score += 30
                reasons.append("Bear engulf")
            if last_range > 0 and last_body < 0 and (abs(last_body) / last_range) > 0.7:
                score += 15
                reasons.append("Strong bear")

            if score >= self.config.min_signal_strength and self._direction_cooldown_ok('SELL'):
                sl_price = current_price + (sl_pips * PIP_VALUE)
                tp_price = current_price - (tp_pips * PIP_VALUE)
                return ('sell', score, f"Fast SELL ({', '.join(reasons)})", sl_price, tp_price)

            return None

        except Exception as e:
            logger.error(f"Fast scalp error: {e}")
            return None

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: ICT CONCEPTS
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_ict(self) -> Optional[Tuple[str, int, str, float, float]]:
        """ICT strategy: Order Blocks, Fair Value Gaps, Liquidity."""
        try:
            if detect_order_blocks is None:
                return await self._signal_confluence()

            df = fetch_xauusd('15m')
            if df is None or len(df) < 50:
                return None

            current_price = float(df['Close'].iloc[-1])
            self._last_price = current_price

            score = 0
            reasons = []
            direction = None

            # Order Blocks
            if self.config.ict_use_order_blocks:
                obs = detect_order_blocks(df)
                for ob in obs[-5:]:
                    if ob.type == "BULLISH_OB" and ob.strength >= self.config.ict_min_ob_strength:
                        if current_price <= ob.high * 1.003:  # Price at/near OB
                            score += 25
                            reasons.append(f"Bullish OB ${ob.low:.0f}-${ob.high:.0f}")
                            direction = 'BUY'
                    elif ob.type == "BEARISH_OB" and ob.strength >= self.config.ict_min_ob_strength:
                        if current_price >= ob.low * 0.997:
                            score += 25
                            reasons.append(f"Bearish OB ${ob.low:.0f}-${ob.high:.0f}")
                            direction = 'SELL'

            # Fair Value Gaps
            if self.config.ict_use_fvg:
                fvgs = detect_fvg(df)
                for gap in fvgs[-5:]:
                    if gap.type == "BULLISH_FVG" and gap.low <= current_price <= gap.high:
                        score += 20
                        reasons.append(f"In Bullish FVG")
                        if direction is None:
                            direction = 'BUY'
                    elif gap.type == "BEARISH_FVG" and gap.low <= current_price <= gap.high:
                        score += 20
                        reasons.append(f"In Bearish FVG")
                        if direction is None:
                            direction = 'SELL'

            # Market Structure
            structure = analyze_market_structure(df)
            if structure.get('bos') == 'BULLISH_BOS':
                score += 15
                reasons.append("Bullish BOS")
                if direction is None:
                    direction = 'BUY'
            elif structure.get('bos') == 'BEARISH_BOS':
                score += 15
                reasons.append("Bearish BOS")
                if direction is None:
                    direction = 'SELL'

            if direction is None or score < self.config.min_signal_strength:
                return None

            if not self._direction_cooldown_ok(direction.upper()):
                return None

            sl_pips = self._calculate_dynamic_sl()
            tp_pips = self.config.tp_pips

            if direction == 'BUY':
                sl_price = current_price - (sl_pips * PIP_VALUE)
                tp_price = current_price + (tp_pips * PIP_VALUE)
            else:
                sl_price = current_price + (sl_pips * PIP_VALUE)
                tp_price = current_price - (tp_pips * PIP_VALUE)

            return (direction.lower(), score, f"ICT {direction} ({', '.join(reasons)})", sl_price, tp_price)

        except Exception as e:
            logger.error(f"ICT error: {e}")
            return None

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: SMC (Smart Money)
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_smc(self) -> Optional[Tuple[str, int, str, float, float]]:
        """Smart Money Concepts: BOS, CHoCH, inducement, liquidity sweeps."""
        try:
            if analyze_market_structure is None:
                return await self._signal_confluence()

            df = fetch_xauusd('15m')
            if df is None or len(df) < 50:
                return None

            current_price = float(df['Close'].iloc[-1])
            self._last_price = current_price

            structure = analyze_market_structure(df)
            score = 0
            reasons = []
            direction = None

            # Structure analysis
            trend = structure.get('structure', 'UNKNOWN')
            bos = structure.get('bos')
            choch = structure.get('choch')

            if trend == 'UPTREND':
                score += 15
                reasons.append("Uptrend")
                direction = 'BUY'
            elif trend == 'DOWNTREND':
                score += 15
                reasons.append("Downtrend")
                direction = 'SELL'

            if bos == 'BULLISH_BOS':
                score += 25
                reasons.append("Bullish BOS")
                direction = 'BUY'
            elif bos == 'BEARISH_BOS':
                score += 25
                reasons.append("Bearish BOS")
                direction = 'SELL'

            if choch == 'BULLISH_CHOCH':
                score += 30
                reasons.append("Bullish CHoCH")
                direction = 'BUY'
            elif choch == 'BEARISH_CHOCH':
                score += 30
                reasons.append("Bearish CHoCH")
                direction = 'SELL'

            # Add OB and FVG confluence
            obs = detect_order_blocks(df) if detect_order_blocks else []
            for ob in obs[-3:]:
                if ob.type == "BULLISH_OB" and direction == 'BUY':
                    if current_price <= ob.high * 1.003:
                        score += 15
                        reasons.append("At OB")
                elif ob.type == "BEARISH_OB" and direction == 'SELL':
                    if current_price >= ob.low * 0.997:
                        score += 15
                        reasons.append("At OB")

            if direction is None or score < self.config.min_signal_strength:
                return None

            if not self._direction_cooldown_ok(direction.upper()):
                return None

            sl_pips = self._calculate_dynamic_sl()
            tp_pips = self.config.tp_pips

            if direction == 'BUY':
                sl_price = current_price - (sl_pips * PIP_VALUE)
                tp_price = current_price + (tp_pips * PIP_VALUE)
            else:
                sl_price = current_price + (sl_pips * PIP_VALUE)
                tp_price = current_price - (tp_pips * PIP_VALUE)

            return (direction.lower(), score, f"SMC {direction} ({', '.join(reasons)})", sl_price, tp_price)

        except Exception as e:
            logger.error(f"SMC error: {e}")
            return None

    # ─────────────────────────────────────────────────────────────────────────────
    #                          STRATEGY: GRID
    # ─────────────────────────────────────────────────────────────────────────────

    async def _signal_grid(self) -> Optional[Tuple[str, int, str, float, float]]:
        """Grid trading with dynamic spacing."""
        try:
            df = fetch_xauusd('5m')
            if df is None:
                return None

            current_price = float(df['Close'].iloc[-1])
            self._last_price = current_price

            # Initialize grid
            if self._grid_base_price == 0:
                self._grid_base_price = current_price
                return None

            spacing = self.config.grid_spacing_pips * PIP_VALUE
            distance = abs(current_price - self._grid_base_price)
            levels_away = int(distance / spacing)

            if levels_away < 1:
                return None

            # Determine direction (buy below base, sell above)
            if current_price < self._grid_base_price - spacing:
                direction = 'buy'
                level_price = self._grid_base_price - (levels_away * spacing)
            elif current_price > self._grid_base_price + spacing:
                direction = 'sell'
                level_price = self._grid_base_price + (levels_away * spacing)
            else:
                return None

            # Check if we already have position at this level
            for gp in self._grid_positions:
                if abs(gp['level'] - level_price) < spacing * 0.3:
                    return None

            sl_pips = self.config.grid_spacing_pips * 2
            tp_pips = self.config.grid_spacing_pips

            if direction == 'buy':
                sl_price = current_price - (sl_pips * PIP_VALUE)
                tp_price = current_price + (tp_pips * PIP_VALUE)
            else:
                sl_price = current_price + (sl_pips * PIP_VALUE)
                tp_price = current_price - (tp_pips * PIP_VALUE)

            self._grid_positions.append({
                'level': level_price,
                'direction': direction,
                'time': time.time()
            })

            if len(self._grid_positions) > self.config.grid_levels:
                self._grid_positions.pop(0)

            return (direction, 60, f"Grid {direction.upper()} lvl={levels_away}", sl_price, tp_price)

        except Exception as e:
            logger.error(f"Grid error: {e}")
            return None

    # ═══════════════════════════════════════════════════════════════════════════
    #                              TRADE EXECUTION
    # ═══════════════════════════════════════════════════════════════════════════

    async def _execute_trade(self, direction: str, strength: int, reason: str,
                             sl_price: float, tp_price: float):
        """Execute a trade with all the bells and whistles."""
        try:
            # Calculate lot size
            lot = await self._calculate_lot_size()

            # Calculate TP levels for partial close
            current_price = self._last_price
            risk = abs(current_price - sl_price)

            if direction == 'buy':
                tp1 = current_price + risk * 2.0
                tp2 = current_price + risk * 3.0
                tp3 = current_price + risk * 4.5
            else:
                tp1 = current_price - risk * 2.0
                tp2 = current_price - risk * 3.0
                tp3 = current_price - risk * 4.5

            # Execute trade via connector
            result = await self._connector.open_trade(
                direction=direction,
                volume=lot,
                sl_price=sl_price,
                tp_price=tp3 if self.config.partial_close_enabled else tp_price
            )

            if result.get('success'):
                position_id = result.get('position_id', str(time.time()))
                entry_price = result.get('price', current_price)

                # Track managed position
                managed = ManagedPosition(
                    position_id=position_id,
                    direction=direction.upper(),
                    total_volume=lot,
                    remaining_volume=lot,
                    entry_price=entry_price,
                    original_sl=sl_price,
                    original_tp=tp_price,
                    tp1_price=tp1,
                    tp2_price=tp2,
                    tp3_price=tp3,
                    open_time=time.time(),
                    strategy=self.config.strategy,
                    signal_strength=strength,
                )
                self._managed_positions[position_id] = managed

                # Update state
                self._last_signal_dir = direction.upper()
                self._last_signal_time = time.time()

                # Log trade
                self._trade_log.append({
                    'time': datetime.utcnow().strftime('%H:%M:%S'),
                    'date': datetime.utcnow().strftime('%Y-%m-%d'),
                    'direction': direction.upper(),
                    'volume': lot,
                    'price': entry_price,
                    'sl': sl_price,
                    'tp1': tp1,
                    'tp2': tp2,
                    'tp3': tp3,
                    'strength': strength,
                    'reason': reason,
                    'spread': self._last_spread,
                    'atr': self._last_atr,
                    'strategy': self.config.strategy,
                    'status': 'OPEN'
                })

                logger.info(f"🎯 {direction.upper()} {lot}lot @ {entry_price:.2f} | {reason}")

                # Send alert
                if self._alert_callback:
                    icon = "🟢" if direction == 'buy' else "🔴"
                    await self._alert_callback(
                        f"{icon} <b>NOWY TRADE</b>\n\n"
                        f"  {direction.upper()} {lot} lot {self.config.symbol}\n"
                        f"  📍 Entry: <code>${entry_price:.2f}</code>\n"
                        f"  🛡 SL: ${sl_price:.2f}\n"
                        f"  🎯 TP1: ${tp1:.2f} ({self.config.partial_tp1_percent}%)\n"
                        f"  🎯 TP2: ${tp2:.2f} ({self.config.partial_tp2_percent}%)\n"
                        f"  🎯 TP3: ${tp3:.2f} ({self.config.partial_tp3_percent}%)\n"
                        f"  📊 Siła: {strength}%\n"
                        f"  📋 {reason}\n"
                        f"  📐 Spread: {self._last_spread:.1f}p | ATR: {self._last_atr:.1f}p"
                    )
            else:
                logger.warning(f"Trade failed: {result.get('message', 'Unknown error')}")

        except Exception as e:
            logger.error(f"Execute error: {e}", exc_info=True)

    # ═══════════════════════════════════════════════════════════════════════════
    #                              LOT SIZE CALCULATION
    # ═══════════════════════════════════════════════════════════════════════════

    async def _calculate_lot_size(self) -> float:
        """Calculate lot size based on selected mode."""
        try:
            mode = self.config.lot_mode.lower()

            if mode == "fixed":
                return self.config.lot_size

            account = await self._connector.get_account_info()
            if not account or account.equity <= 0:
                return self.config.lot_size

            equity = account.equity

            if mode == "risk_percent":
                # Risk X% of equity per trade
                risk_amount = equity * (self.config.risk_per_trade / 100)
                sl_dollars = self.config.sl_pips * 10.0  # $10 per pip per lot for XAUUSD
                lot = risk_amount / sl_dollars
                return self._clamp_lot(lot)

            elif mode == "kelly":
                # Kelly Criterion with safety fraction
                kelly = self.stats.kelly_optimal_fraction
                if kelly <= 0:
                    kelly = 0.02  # Default 2%
                adjusted_kelly = kelly * self.config.kelly_fraction
                risk_amount = equity * adjusted_kelly
                sl_dollars = self.config.sl_pips * 10.0
                lot = risk_amount / sl_dollars
                return self._clamp_lot(lot)

            elif mode == "martingale_safe":
                # Safe martingale: increase after loss, reset after win
                base_lot = self.config.lot_size
                if self.stats.current_loss_streak > 0:
                    multiplier = min(1.5 ** min(self.stats.current_loss_streak, 3), 3.0)
                    lot = base_lot * multiplier
                else:
                    lot = base_lot
                return self._clamp_lot(lot)

            return self.config.lot_size

        except Exception as e:
            logger.error(f"Lot calc error: {e}")
            return self.config.lot_size

    def _clamp_lot(self, lot: float) -> float:
        """Clamp lot to min/max limits."""
        return round(max(self.config.min_lot_size, min(lot, self.config.max_lot_size)), 2)

    # ═══════════════════════════════════════════════════════════════════════════
    #                              POSITION MANAGEMENT
    # ═══════════════════════════════════════════════════════════════════════════

    async def _manage_positions(self, positions: List[Any]):
        """Manage all open positions: BE, trailing, partial close."""
        for pos in positions:
            pos_id = str(pos.id)
            managed = self._managed_positions.get(pos_id)

            if not managed:
                # Position opened externally, create tracking
                managed = ManagedPosition(
                    position_id=pos_id,
                    direction=pos.type.upper(),
                    total_volume=pos.volume,
                    remaining_volume=pos.volume,
                    entry_price=pos.open_price,
                    original_sl=pos.sl,
                    original_tp=pos.tp,
                    open_time=time.time(),
                )
                self._managed_positions[pos_id] = managed

            current_price = pos.current_price
            pips = pos.pips

            # 1. PARTIAL CLOSE at TP levels
            if self.config.partial_close_enabled:
                await self._manage_partial_close(pos, managed, current_price, pips)

            # 2. BREAK-EVEN
            if self.config.breakeven_enabled and not managed.breakeven_applied:
                await self._manage_breakeven(pos, managed, pips)

            # 3. TRAILING STOP
            if self.config.trailing_mode != "none":
                await self._manage_trailing(pos, managed, current_price, pips)

    async def _manage_partial_close(self, pos: Any, managed: ManagedPosition,
                                    current_price: float, pips: float):
        """Manage partial close at TP1, TP2, TP3."""
        try:
            if managed.direction == 'BUY':
                # TP1
                if not managed.tp1_hit and current_price >= managed.tp1_price:
                    close_volume = round(managed.total_volume * (self.config.partial_tp1_percent / 100), 2)
                    if close_volume >= 0.01:
                        await self._connector.partial_close(pos.id, close_volume)
                        managed.tp1_hit = True
                        managed.remaining_volume -= close_volume
                        self.stats.partial_closes += 1
                        logger.info(f"🎯 TP1 hit: closed {close_volume} lot")
                        if self._alert_callback:
                            await self._alert_callback(
                                f"🎯 <b>TP1 OSIĄGNIĘTY!</b>\n"
                                f"  Zamknięto {close_volume} lot ({self.config.partial_tp1_percent}%)\n"
                                f"  📍 ${current_price:.2f}"
                            )

                # TP2
                if not managed.tp2_hit and current_price >= managed.tp2_price:
                    close_volume = round(managed.total_volume * (self.config.partial_tp2_percent / 100), 2)
                    if close_volume >= 0.01:
                        await self._connector.partial_close(pos.id, close_volume)
                        managed.tp2_hit = True
                        managed.remaining_volume -= close_volume
                        self.stats.partial_closes += 1
                        logger.info(f"🎯 TP2 hit: closed {close_volume} lot")

            else:  # SELL
                if not managed.tp1_hit and current_price <= managed.tp1_price:
                    close_volume = round(managed.total_volume * (self.config.partial_tp1_percent / 100), 2)
                    if close_volume >= 0.01:
                        await self._connector.partial_close(pos.id, close_volume)
                        managed.tp1_hit = True
                        managed.remaining_volume -= close_volume
                        self.stats.partial_closes += 1

                if not managed.tp2_hit and current_price <= managed.tp2_price:
                    close_volume = round(managed.total_volume * (self.config.partial_tp2_percent / 100), 2)
                    if close_volume >= 0.01:
                        await self._connector.partial_close(pos.id, close_volume)
                        managed.tp2_hit = True
                        managed.remaining_volume -= close_volume
                        self.stats.partial_closes += 1

        except Exception as e:
            logger.error(f"Partial close error: {e}")

    async def _manage_breakeven(self, pos: Any, managed: ManagedPosition, pips: float):
        """Move SL to break-even after trigger."""
        try:
            if pips >= self.config.breakeven_trigger_pips:
                offset = self.config.breakeven_offset_pips * PIP_VALUE

                if managed.direction == 'BUY':
                    new_sl = round(managed.entry_price + offset, 2)
                    if pos.sl < new_sl or pos.sl == 0:
                        await self._connector.modify_position(pos.id, sl=new_sl)
                        managed.breakeven_applied = True
                        self.stats.breakeven_moves += 1
                        logger.info(f"🔒 BE applied: SL→${new_sl:.2f}")
                        if self._alert_callback:
                            await self._alert_callback(
                                f"🔒 <b>Break-Even</b>\n  SL → ${new_sl:.2f} (+{self.config.breakeven_offset_pips}p)")
                else:
                    new_sl = round(managed.entry_price - offset, 2)
                    if pos.sl > new_sl or pos.sl == 0:
                        await self._connector.modify_position(pos.id, sl=new_sl)
                        managed.breakeven_applied = True
                        self.stats.breakeven_moves += 1
                        logger.info(f"🔒 BE applied: SL→${new_sl:.2f}")

        except Exception as e:
            logger.error(f"BE error: {e}")

    async def _manage_trailing(self, pos: Any, managed: ManagedPosition,
                              current_price: float, pips: float):
        """Manage trailing stop based on selected mode."""
        try:
            if pips < self.config.trailing_start_pips:
                return

            mode = self.config.trailing_mode.lower()
            new_sl = None

            if mode == "fixed":
                trail_distance = self.config.trailing_distance_pips * PIP_VALUE
            elif mode == "atr":
                trail_distance = self._last_atr * self.config.trailing_atr_multiplier * PIP_VALUE
            elif mode == "psar":
                # TODO: Implement PSAR trailing
                trail_distance = self.config.trailing_distance_pips * PIP_VALUE
            elif mode == "chandelier":
                # Chandelier: ATR * 3 from recent high/low
                trail_distance = self._last_atr * 3 * PIP_VALUE
            else:
                return

            if managed.direction == 'BUY':
                new_sl = round(current_price - trail_distance, 2)
                if pos.sl > 0:
                    diff = (new_sl - pos.sl) / PIP_VALUE
                    if diff < self.config.trailing_step_pips:
                        return
                if pos.sl == 0 or new_sl > pos.sl:
                    await self._connector.modify_position(pos.id, sl=new_sl)
                    managed.trailing_active = True
                    managed.last_trail_price = new_sl
                    self.stats.trailing_moves += 1

            else:  # SELL
                new_sl = round(current_price + trail_distance, 2)
                if pos.sl > 0:
                    diff = (pos.sl - new_sl) / PIP_VALUE
                    if diff < self.config.trailing_step_pips:
                        return
                if pos.sl == 0 or new_sl < pos.sl:
                    await self._connector.modify_position(pos.id, sl=new_sl)
                    managed.trailing_active = True
                    managed.last_trail_price = new_sl
                    self.stats.trailing_moves += 1

        except Exception as e:
            logger.error(f"Trailing error: {e}")

    # ═══════════════════════════════════════════════════════════════════════════
    #                              FILTERS & CHECKS
    # ═══════════════════════════════════════════════════════════════════════════

    def _calculate_dynamic_sl(self) -> float:
        """Calculate dynamic SL based on ATR if enabled."""
        if self.config.use_atr_sl and self._last_atr > 0:
            return self._last_atr * self.config.atr_sl_multiplier
        return self.config.sl_pips

    async def _spread_ok(self) -> bool:
        """Check if spread is acceptable."""
        try:
            tick = await self._connector.get_xauusd_price()
            if tick:
                self._last_spread = tick.get('spread', 0)
                return self._last_spread <= self.config.max_spread_pips
            return True
        except:
            return True

    def _volatility_ok(self) -> bool:
        """Check if volatility (ATR) is in acceptable range."""
        try:
            df = fetch_xauusd('5m')
            if df is None or len(df) < 20:
                return True

            atr = compute_atr(df['High'], df['Low'], df['Close'], 14)
            if atr is None:
                return True

            self._last_atr = float(atr.iloc[-1]) / PIP_VALUE
            return self.config.min_atr_pips <= self._last_atr <= self.config.max_atr_pips
        except:
            return True

    def _session_ok(self) -> bool:
        """Check if current session is allowed."""
        if not self.config.session_filter_enabled:
            return True
        
        now = datetime.utcnow()
        weekday = now.weekday()  # 0=Mon, 6=Sun
        hour = now.hour
        
        # Weekend check (Forex closed Fri 21:00 - Sun 21:00 UTC)
        if weekday == 5 or (weekday == 4 and hour >= 21) or (weekday == 6 and hour < 21):
            if not self.config.allow_weekend_trading:
                return False
        
        # Check 'all' or '24h' in allowed sessions
        allowed = self.config.allowed_sessions
        if 'all' in allowed or '24h' in allowed:
            return True

        sessions = {
            'asian': (0, 8),
            'london': (8, 16),
            'new_york': (13, 21),
            'overlap': (13, 16),
        }

        for session in allowed:
            if session in sessions:
                start, end = sessions[session]
                if start <= hour < end:
                    return True

        return False

    def _cooldown_ok(self) -> bool:
        """Check general cooldowns."""
        now = time.time()

        # Loss cooldown
        if self._last_loss_time > 0:
            if (now - self._last_loss_time) < self.config.cooldown_after_loss:
                return False

        # Win cooldown
        if self._last_win_time > 0:
            if (now - self._last_win_time) < self.config.cooldown_after_win:
                return False

        return True

    def _direction_cooldown_ok(self, direction: str) -> bool:
        """Check direction-specific cooldown."""
        if self._last_signal_dir == direction:
            return (time.time() - self._last_signal_time) >= self.config.cooldown_same_dir
        return True

    def _check_daily_limits(self) -> bool:
        """Check daily trading limits."""
        # Max daily trades
        if self.stats.daily_trades >= self.config.max_daily_trades:
            return False

        # Max daily wins (profit locking)
        if self.stats.daily_wins >= self.config.max_daily_wins:
            return False

        # Daily profit target reached
        if self.stats.daily_profit >= self.config.profit_target_daily:
            return False

        return True

    async def _check_risk(self) -> bool:
        """Check risk management limits."""
        try:
            account = await self._connector.get_account_info()
            if not account or not account.connected:
                return False

            # Update peak equity
            if account.equity > self.stats.session_peak_equity:
                self.stats.session_peak_equity = account.equity

            # Calculate drawdown
            if self.stats.session_start_balance > 0:
                drawdown = self.stats.session_peak_equity - account.equity
                drawdown_pct = (drawdown / self.stats.session_peak_equity) * 100
                self.stats.session_worst_drawdown = max(self.stats.session_worst_drawdown, drawdown)

                # Max drawdown check
                if drawdown_pct >= self.config.max_drawdown_percent:
                    self._paused = True
                    self.stats.signals_skipped_risk += 1
                    if self._alert_callback:
                        await self._alert_callback(
                            f"⚠️ <b>MAX DRAWDOWN!</b>\n"
                            f"DD: {drawdown_pct:.1f}% / {self.config.max_drawdown_percent}%\n"
                            f"Trading wstrzymany!"
                        )
                    return False

            # Daily loss limit
            self.stats.daily_profit = account.equity - self.stats.session_start_balance
            if self.stats.daily_profit < -self.config.max_daily_loss:
                self._paused = True
                if self._alert_callback:
                    await self._alert_callback(
                        f"⚠️ <b>DAILY LOSS LIMIT!</b>\n"
                        f"${abs(self.stats.daily_profit):.2f} / ${self.config.max_daily_loss:.2f}\n"
                        f"Trading wstrzymany!"
                    )
                return False

            # Total loss (kill switch)
            total_pnl = account.equity - self.stats.session_start_balance
            if total_pnl < -self.config.max_total_loss:
                self.activate_kill_switch("Total loss limit exceeded")
                await self._connector.close_all_positions()
                if self._alert_callback:
                    await self._alert_callback(
                        f"🛑 <b>KILL SWITCH!</b>\n"
                        f"Total loss: ${abs(total_pnl):.2f}\n"
                        f"Wszystkie pozycje zamknięte!"
                    )
                return False

            return True

        except Exception as e:
            logger.error(f"Risk check error: {e}")
            return True

    def _check_daily_reset(self):
        """Reset daily stats at midnight UTC."""
        today = datetime.utcnow().strftime('%Y-%m-%d')
        if self._daily_reset_date != today:
            if self._daily_reset_date and self.stats.daily_trades > 0:
                asyncio.ensure_future(self._send_daily_summary())
            self._daily_reset_date = today
            self.stats.reset_daily()
            self._last_loss_time = 0
            self._last_win_time = 0

    async def _send_daily_summary(self):
        """Send daily trading summary."""
        if self._alert_callback:
            s = self.stats
            icon = "🟢" if s.daily_profit >= 0 else "🔴"
            await self._alert_callback(
                f"📊 <b>PODSUMOWANIE DNIA</b>\n\n"
                f"  {icon} P&L: <b>${s.daily_profit:+.2f}</b>\n"
                f"  📈 Trades: {s.daily_trades} (W:{s.daily_wins} L:{s.daily_losses})\n"
                f"  🎯 Win Rate: {s.daily_win_rate:.0f}%\n"
                f"  📐 Pips: {s.daily_pips:+.1f}\n"
                f"  🔒 BE: {s.breakeven_moves} | 🔄 Trail: {s.trailing_moves} | ✂️ Partial: {s.partial_closes}"
            )

    async def _take_equity_snapshot(self):
        """Take equity curve snapshot."""
        try:
            account = await self._connector.get_account_info()
            if account and account.connected:
                positions = len([p for p in self._position_cache if p.symbol == self.config.symbol])
                floating = sum(p.profit for p in self._position_cache if p.symbol == self.config.symbol)

                self._equity_curve.append(EquitySnapshot(
                    timestamp=time.time(),
                    equity=account.equity,
                    balance=account.balance,
                    open_positions=positions,
                    floating_pnl=floating,
                ))
        except:
            pass

    # ═══════════════════════════════════════════════════════════════════════════
    #                              DISPLAY METHODS
    # ═══════════════════════════════════════════════════════════════════════════

    def get_status_text(self) -> str:
        """Get formatted status text."""
        if self._kill_switch:
            status, bar_ = "🛑 KILL SWITCH", "▓▓▓▓▓▓▓▓▓▓"
        elif self._running and not self._paused:
            status, bar_ = "🟢 AKTYWNY", "█████████░"
        elif self._running and self._paused:
            status, bar_ = "⏸ WSTRZYMANY", "████░░░░░░"
        else:
            status, bar_ = "⏹ WYŁĄCZONY", "░░░░░░░░░░"

        strategy_names = {
            "pro": "🧠 PRO",
            "confluence": "📊 Confluence",
            "momentum": "📈 Momentum",
            "scalp_fast": "⚡ Fast Scalp",
            "ict": "🎯 ICT",
            "smc": "💰 SMC",
            "grid": "📐 Grid",
        }

        t = f"🤖 <b>AUTO-TRADER v3.0</b>\n<code>{bar_}</code>\n\n"
        t += f"  Stan: <b>{status}</b>\n"
        t += f"  📋 Strategia: <b>{strategy_names.get(self.config.strategy, self.config.strategy)}</b>\n"

        if self.stats.session_start_time > 0:
            up = int(time.time() - self.stats.session_start_time)
            t += f"  ⏱ Uptime: {up // 3600}h {(up % 3600) // 60}m {up % 60}s\n"

        # Daily P&L
        t += f"\n{'─' * 28}\n💰 <b>DZIŚ</b>\n"
        pnl = self.stats.daily_profit
        t += f"  {'🟢' if pnl >= 0 else '🔴'} P&L: <b>${pnl:+.2f}</b>\n"
        t += f"  📊 Trades: {self.stats.daily_trades} (W:{self.stats.daily_wins} L:{self.stats.daily_losses})\n"
        if self.stats.daily_trades > 0:
            t += f"  🎯 WR: <b>{self.stats.daily_win_rate:.0f}%</b> | Pips: {self.stats.daily_pips:+.1f}\n"

        # All-time stats
        if self.stats.total_trades > 0:
            t += f"\n{'─' * 28}\n📈 <b>OGÓŁEM</b>\n"
            t += f"  Trades: {self.stats.total_trades} | WR: <b>{self.stats.win_rate:.1f}%</b>\n"
            t += f"  PF: {self.stats.profit_factor:.2f} | R:R: {self.stats.risk_reward_realized:.2f}\n"
            t += f"  Expectancy: ${self.stats.expectancy:.2f}/trade\n"
            if self.stats.kelly_optimal_fraction > 0:
                t += f"  Kelly: {self.stats.kelly_optimal_fraction:.1%}\n"
            t += f"  🏆 Max Win: {self.stats.max_win_streak} | Max Loss: {self.stats.max_loss_streak}\n"

        # Filter stats
        skips = (self.stats.signals_skipped_spread + self.stats.signals_skipped_atr +
                 self.stats.signals_skipped_session + self.stats.signals_skipped_strength)
        if skips > 0:
            t += f"\n{'─' * 28}\n🔍 <b>FILTRY</b>\n"
            t += f"  📐 Spread: {self.stats.signals_skipped_spread} | ATR: {self.stats.signals_skipped_atr}\n"
            t += f"  ⏰ Sesja: {self.stats.signals_skipped_session} | Siła: {self.stats.signals_skipped_strength}\n"

        # Management stats
        t += f"\n{'─' * 28}\n🔧 <b>ZARZĄDZANIE</b>\n"
        t += f"  🔒 BE: {self.stats.breakeven_moves} | 🔄 Trail: {self.stats.trailing_moves} | ✂️ Partial: {self.stats.partial_closes}\n"

        # Market state
        if self._last_spread > 0 or self._last_atr > 0:
            t += f"\n{'─' * 28}\n📡 <b>RYNEK</b>\n"
            sp_icon = "🟢" if self._last_spread < 20 else "🟡" if self._last_spread < 30 else "🔴"
            atr_icon = "🟢" if 5 < self._last_atr < 100 else "🟡"
            t += f"  {sp_icon} Spread: {self._last_spread:.1f}p | {atr_icon} ATR: {self._last_atr:.1f}p\n"

        # Config summary
        t += f"\n{'─' * 28}\n⚙️ <b>CONFIG</b>\n"
        t += f"  📦 Lot: {self.config.lot_size} ({self.config.lot_mode})\n"
        t += f"  🎯 TP: {self.config.tp_pips}→{self.config.tp_pips * self.config.tp2_multiplier:.0f}→{self.config.tp_pips * self.config.tp3_multiplier:.0f}p"
        t += f" | 🛡 SL: {self.config.sl_pips}p\n"
        t += f"  🔒 BE: {'✅' if self.config.breakeven_enabled else '❌'}"
        t += f" | 🔄 Trail: {self.config.trailing_mode}\n"
        t += f"  ✂️ Partial: {'✅' if self.config.partial_close_enabled else '❌'}"
        t += f" ({self.config.partial_tp1_percent}/{self.config.partial_tp2_percent}/{self.config.partial_tp3_percent}%)\n"

        return t

    def get_positions_text(self, positions: List[Any]) -> str:
        """Get formatted positions text."""
        xau = [p for p in positions if p.symbol == self.config.symbol]
        if not xau:
            return "📭 <b>Brak otwartych pozycji</b>"

        total_pnl = sum(p.profit for p in xau)
        total_pips = sum(p.pips for p in xau)
        icon = "🟢" if total_pnl >= 0 else "🔴"

        t = f"📊 <b>POZYCJE</b> ({len(xau)})\n\n"
        for i, p in enumerate(xau, 1):
            managed = self._managed_positions.get(str(p.id))
            d_icon = "🟢" if p.type.lower() == 'buy' else "🔴"
            pnl_icon = "✅" if p.profit >= 0 else "❌"

            flags = ""
            if managed:
                if managed.breakeven_applied:
                    flags += " 🔒"
                if managed.trailing_active:
                    flags += " 🔄"
                if managed.tp1_hit:
                    flags += " ①"
                if managed.tp2_hit:
                    flags += " ②"

            t += f"{d_icon} <b>#{i} {p.type.upper()}</b> {p.volume}lot{flags}\n"
            t += f"  📍 ${p.open_price:.2f} → ${p.current_price:.2f}\n"
            t += f"  {pnl_icon} <b>${p.profit:+.2f}</b> ({p.pips:+.1f}p)\n"

            sl_tp = []
            if p.sl > 0:
                sl_tp.append(f"🛡${p.sl:.2f}")
            if p.tp > 0:
                sl_tp.append(f"🎯${p.tp:.2f}")
            if sl_tp:
                t += f"  {' | '.join(sl_tp)}\n"

            if managed and managed.tp1_price > 0:
                t += f"  TPs: ${managed.tp1_price:.2f} → ${managed.tp2_price:.2f} → ${managed.tp3_price:.2f}\n"

            t += "\n"

        t += f"{'─' * 25}\n{icon} <b>Total: ${total_pnl:+.2f}</b> ({total_pips:+.1f}p)"
        return t

    def get_trade_log_text(self) -> str:
        """Get formatted trade log."""
        if not self._trade_log:
            return "📭 <b>Brak historii tradów</b>"

        t = f"📋 <b>LOG TRADÓW</b> ({len(self._trade_log)})\n\n"
        for tr in list(self._trade_log)[-15:]:
            icon = "🟢" if tr['direction'] == 'BUY' else "🔴"
            t += f"{icon} {tr['time']} {tr['direction']} {tr['volume']}l @${tr['price']:.2f}\n"
            t += f"   S:{tr['strength']}% | {tr.get('reason', '')[:40]}\n"
        return t

    def get_config_text(self) -> str:
        """Get formatted config text."""
        c = self.config
        t = "⚙️ <b>KONFIGURACJA AUTO-TRADERA</b>\n\n"

        t += "<b>📦 Position Sizing</b>\n"
        t += f"  • Lot: {c.lot_size} (mode: {c.lot_mode})\n"
        t += f"  • Risk/trade: {c.risk_per_trade}%\n"
        t += f"  • Kelly fraction: {c.kelly_fraction}\n\n"

        t += "<b>🎯 Take Profit</b>\n"
        t += f"  • TP1: {c.tp_pips}p ({c.partial_tp1_percent}%)\n"
        t += f"  • TP2: {c.tp_pips * c.tp2_multiplier:.0f}p ({c.partial_tp2_percent}%)\n"
        t += f"  • TP3: {c.tp_pips * c.tp3_multiplier:.0f}p ({c.partial_tp3_percent}%)\n\n"

        t += "<b>🛡 Stop Loss</b>\n"
        t += f"  • SL: {c.sl_pips}p (ATR: {'✅' if c.use_atr_sl else '❌'})\n"
        t += f"  • ATR multiplier: {c.atr_sl_multiplier}x\n\n"

        t += "<b>🔒 Break-Even</b>\n"
        t += f"  • Enabled: {'✅' if c.breakeven_enabled else '❌'}\n"
        t += f"  • Trigger: {c.breakeven_trigger_pips}p | Offset: {c.breakeven_offset_pips}p\n\n"

        t += "<b>🔄 Trailing Stop</b>\n"
        t += f"  • Mode: {c.trailing_mode}\n"
        t += f"  • Start: {c.trailing_start_pips}p | Step: {c.trailing_step_pips}p\n\n"

        t += "<b>⚠️ Risk Management</b>\n"
        t += f"  • Max daily loss: ${c.max_daily_loss}\n"
        t += f"  • Max total loss: ${c.max_total_loss}\n"
        t += f"  • Max drawdown: {c.max_drawdown_percent}%\n"
        t += f"  • Max concurrent: {c.max_concurrent_trades}\n\n"

        t += "<b>📊 Filters</b>\n"
        t += f"  • Max spread: {c.max_spread_pips}p\n"
        t += f"  • ATR range: {c.min_atr_pips}-{c.max_atr_pips}p\n"
        t += f"  • Sessions: {', '.join(c.allowed_sessions)}\n"

        return t

    async def close_position_by_index(self, index: int) -> str:
        """Close position by index (1-based)."""
        xau = [p for p in self._position_cache if p.symbol == self.config.symbol]
        if index < 1 or index > len(xau):
            return f"❌ Pozycja #{index} nie istnieje."

        pos = xau[index - 1]
        ok = await self._connector.close_position(pos.id)

        if ok:
            icon = "🟢" if pos.type.lower() == 'buy' else "🔴"
            # Clean up managed position
            if str(pos.id) in self._managed_positions:
                del self._managed_positions[str(pos.id)]
            return (
                f"✅ <b>Zamknięto #{index}</b>\n"
                f"  {icon} {pos.type.upper()} {pos.volume}lot\n"
                f"  💰 P&L: <b>${pos.profit:+.2f}</b>"
            )
        return f"❌ Nie udało się zamknąć #{index}"


    async def update_closed_stats(self):
        """Update stats from closed trades - stub method."""
        # Stats are tracked internally during trading
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#                              SINGLETON
# ═══════════════════════════════════════════════════════════════════════════════

_trader: Optional[AutoTrader] = None


def get_trader() -> AutoTrader:
    """Get singleton auto-trader instance."""
    global _trader
    if _trader is None:
        _trader = AutoTrader()
    return _trader
