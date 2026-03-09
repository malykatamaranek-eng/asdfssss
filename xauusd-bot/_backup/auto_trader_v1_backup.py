"""
XAUUSD Auto-Trader — Ultra-fast scalping engine.
Uses analysis signals + momentum for entry, fixed pips for TP/SL.
Full risk management with max loss protection.
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Callable
from threading import Lock

from mt_connector import get_connector, MTConnector, TradeResult, Position, AccountInfo
from data_fetcher import fetch_xauusd, get_live_price
from analysis import analyze

logger = logging.getLogger(__name__)


@dataclass
class TraderConfig:
    """Trading configuration — adjustable from Telegram."""
    tp_pips: float = 50        # Take Profit in pips (1 pip = $0.10 for XAUUSD)
    sl_pips: float = 30        # Stop Loss in pips
    lot_size: float = 0.01     # Position size
    max_daily_loss: float = 50.0    # Max daily loss in USD — hard stop
    max_total_loss: float = 200.0   # Max total loss in USD — kill switch
    max_concurrent: int = 3         # Max open positions at once
    min_signal_strength: int = 45   # Minimum signal % to enter
    scalp_interval: int = 10        # Seconds between analysis cycles
    trailing_stop: bool = True      # Enable trailing stop
    trailing_pips: float = 20       # Trailing distance in pips
    only_xauusd: bool = True        # Only trade XAUUSD


@dataclass
class TraderStats:
    """Real-time trading statistics."""
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    total_profit: float = 0
    total_loss: float = 0
    biggest_win: float = 0
    biggest_loss: float = 0
    daily_profit: float = 0
    daily_trades: int = 0
    session_start: float = 0
    last_trade_time: float = 0
    current_drawdown: float = 0
    peak_equity: float = 0
    start_balance: float = 0

    @property
    def net_profit(self) -> float:
        return self.total_profit + self.total_loss  # loss is negative

    @property
    def win_rate(self) -> float:
        if self.total_trades == 0:
            return 0
        return (self.winning_trades / self.total_trades) * 100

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

    def reset_daily(self):
        self.daily_profit = 0
        self.daily_trades = 0


class AutoTrader:
    """
    Automated XAUUSD scalping engine.
    Runs analysis → opens/manages trades → tracks stats.
    """

    def __init__(self):
        self._connector: MTConnector = get_connector()
        self.config = TraderConfig()
        self.stats = TraderStats()
        self._running = False
        self._paused = False
        self._task: Optional[asyncio.Task] = None
        self._lock = Lock()
        self._last_signal_dir = ""
        self._last_signal_time = 0
        self._daily_reset_date = ""
        self._trade_log: List[Dict] = []  # Last 50 trades
        self._alert_callback: Optional[Callable] = None
        self._position_cache: List[Position] = []
        self._kill_switch = False

    @property
    def is_running(self) -> bool:
        return self._running and not self._kill_switch

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def is_killed(self) -> bool:
        return self._kill_switch

    def set_alert_callback(self, cb: Callable):
        """Set callback for trade alerts (sent to Telegram)."""
        self._alert_callback = cb

    async def start(self) -> str:
        """Start the auto-trading engine."""
        if not self._connector.is_connected:
            return "❌ Nie połączono z MT. Zaloguj się najpierw!"

        if self._kill_switch:
            return "🛑 Kill switch aktywny! Max loss przekroczony. Zresetuj aby kontynuować."

        if self._running:
            return "⚠️ Trading już działa!"

        # Reset daily stats if new day
        self._check_daily_reset()

        # Get initial balance
        ai = await self._connector.get_account_info()
        if ai.balance > 0:
            self.stats.start_balance = ai.balance
            self.stats.peak_equity = ai.equity
            self.stats.session_start = time.time()

        self._running = True
        self._paused = False
        self._task = asyncio.ensure_future(self._trading_loop())
        logger.info("🚀 Auto-trader started!")
        return "🚀 <b>Auto-Trading URUCHOMIONY!</b>\nBot analizuje rynek i handluje automatycznie."

    async def pause(self) -> str:
        """Pause trading (keep positions, stop new trades)."""
        if not self._running:
            return "⚠️ Trading nie jest uruchomiony."
        self._paused = True
        logger.info("⏸ Auto-trader paused")
        return "⏸ <b>Trading WSTRZYMANY.</b>\nOtwarte pozycje pozostają aktywne."

    async def resume(self) -> str:
        """Resume trading after pause."""
        if not self._running:
            return "⚠️ Trading nie jest uruchomiony."
        if not self._paused:
            return "⚠️ Trading nie jest wstrzymany."
        self._paused = False
        logger.info("▶️ Auto-trader resumed")
        return "▶️ <b>Trading WZNOWIONY!</b>"

    async def stop(self, close_positions: bool = False) -> str:
        """Stop trading engine. Optionally close all positions."""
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

        logger.info("⏹ Auto-trader stopped")
        return msg

    def reset_kill_switch(self):
        """Reset kill switch after max loss."""
        self._kill_switch = False
        self.stats.current_drawdown = 0
        logger.info("🔄 Kill switch reset")

    def update_config(self, **kwargs):
        """Update trading configuration."""
        for key, value in kwargs.items():
            if hasattr(self.config, key):
                setattr(self.config, key, value)

    # ═══════════════════════════
    #  MAIN TRADING LOOP
    # ═══════════════════════════

    async def _trading_loop(self):
        """Main scalping loop — runs until stopped."""
        logger.info("Trading loop started")

        while self._running and not self._kill_switch:
            try:
                # Check daily reset
                self._check_daily_reset()

                # Skip if paused
                if self._paused:
                    await asyncio.sleep(2)
                    continue

                # 1. Risk check
                risk_ok = await self._check_risk()
                if not risk_ok:
                    await asyncio.sleep(5)
                    continue

                # 2. Update position cache
                self._position_cache = await self._connector.get_positions()
                xau_positions = [p for p in self._position_cache if p.symbol == 'XAUUSD']

                # 3. Manage existing positions (trailing stop)
                if self.config.trailing_stop and xau_positions:
                    await self._manage_trailing_stops(xau_positions)

                # 4. Check if we can open new positions
                if len(xau_positions) < self.config.max_concurrent:
                    signal = await self._get_trading_signal()
                    if signal:
                        direction, strength = signal
                        await self._execute_trade(direction, strength)

                # 5. Wait for next cycle
                await asyncio.sleep(self.config.scalp_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Trading loop error: {e}")
                await asyncio.sleep(5)

        logger.info("Trading loop ended")

    async def _get_trading_signal(self) -> Optional[tuple]:
        """
        Analyze market and return (direction, strength) or None.
        Uses multiple timeframes for confluence.
        """
        try:
            signals = {}
            # Analyze multiple TFs for confluence
            for tf in ['1m', '5m', '15m']:
                df = fetch_xauusd(tf)
                if df is not None and len(df) > 50:
                    result = analyze(df)
                    if result:
                        signals[tf] = (result.direction, result.strength)

            if not signals:
                return None

            # Confluence scoring
            buy_count = sum(1 for d, s in signals.values() if d == 'BUY')
            sell_count = sum(1 for d, s in signals.values() if d == 'SELL')
            avg_strength = sum(s for d, s in signals.values()) / len(signals)

            # Need majority agreement
            if buy_count >= 2 and avg_strength >= self.config.min_signal_strength:
                # Prevent same-direction spam
                if self._last_signal_dir == 'BUY' and time.time() - self._last_signal_time < 30:
                    return None
                return ('buy', avg_strength)

            elif sell_count >= 2 and avg_strength >= self.config.min_signal_strength:
                if self._last_signal_dir == 'SELL' and time.time() - self._last_signal_time < 30:
                    return None
                return ('sell', avg_strength)

            return None

        except Exception as e:
            logger.error(f"Signal analysis error: {e}")
            return None

    async def _execute_trade(self, direction: str, strength: int):
        """Execute a trade based on signal."""
        try:
            result = await self._connector.open_trade(
                direction=direction,
                volume=self.config.lot_size,
                sl_pips=self.config.sl_pips,
                tp_pips=self.config.tp_pips,
                comment=f"Bot-{direction.upper()}-S{strength}"
            )

            if result.success:
                self._last_signal_dir = direction.upper()
                self._last_signal_time = time.time()
                self.stats.total_trades += 1
                self.stats.daily_trades += 1
                self.stats.last_trade_time = time.time()

                trade_info = {
                    'time': datetime.utcnow().strftime('%H:%M:%S'),
                    'direction': direction.upper(),
                    'volume': self.config.lot_size,
                    'price': result.price,
                    'strength': strength,
                    'sl_pips': self.config.sl_pips,
                    'tp_pips': self.config.tp_pips,
                    'position_id': result.position_id,
                }
                self._trade_log.append(trade_info)
                if len(self._trade_log) > 50:
                    self._trade_log.pop(0)

                logger.info(f"🎯 Trade executed: {direction.upper()} {self.config.lot_size} @ {result.price} (S:{strength}%)")

                # Send alert
                if self._alert_callback:
                    icon = "🟢" if direction == 'buy' else "🔴"
                    alert = (
                        f"{icon} <b>NOWY TRADE</b>\n\n"
                        f"  {direction.upper()} {self.config.lot_size} lot XAUUSD\n"
                        f"  📍 Entry: <code>${result.price:.2f}</code>\n"
                        f"  🛡 SL: {self.config.sl_pips} pips\n"
                        f"  🎯 TP: {self.config.tp_pips} pips\n"
                        f"  📊 Siła: {strength}%\n"
                        f"  ⏱ {trade_info['time']} UTC"
                    )
                    await self._alert_callback(alert)
            else:
                logger.warning(f"Trade failed: {result.error}")

        except Exception as e:
            logger.error(f"Execute trade error: {e}")

    async def _manage_trailing_stops(self, positions: List[Position]):
        """Manage trailing stops for open positions."""
        pip_value = 0.1
        for pos in positions:
            try:
                if pos.pips >= self.config.trailing_pips:
                    # Calculate new SL
                    trail_distance = self.config.trailing_pips * pip_value
                    if pos.type == 'buy':
                        new_sl = round(pos.current_price - trail_distance, 2)
                        if pos.sl == 0 or new_sl > pos.sl:
                            await self._connector.modify_position(pos.id, sl=new_sl)
                            logger.debug(f"Trailing SL updated for {pos.id}: {new_sl}")
                    else:
                        new_sl = round(pos.current_price + trail_distance, 2)
                        if pos.sl == 0 or new_sl < pos.sl:
                            await self._connector.modify_position(pos.id, sl=new_sl)
                            logger.debug(f"Trailing SL updated for {pos.id}: {new_sl}")
            except Exception as e:
                logger.error(f"Trailing stop error for {pos.id}: {e}")

    async def _check_risk(self) -> bool:
        """
        Risk management checks.
        Returns False if trading should be paused.
        """
        try:
            ai = await self._connector.get_account_info()
            if not ai.connected:
                return False

            # Track peak equity
            if ai.equity > self.stats.peak_equity:
                self.stats.peak_equity = ai.equity

            # Current drawdown
            self.stats.current_drawdown = self.stats.peak_equity - ai.equity

            # Update daily P&L
            self.stats.daily_profit = ai.equity - self.stats.start_balance

            # Check daily loss limit
            if self.stats.daily_profit < -self.config.max_daily_loss:
                logger.warning(f"⚠️ Daily loss limit reached: ${self.stats.daily_profit:.2f}")
                self._paused = True
                if self._alert_callback:
                    await self._alert_callback(
                        f"⚠️ <b>DAILY LOSS LIMIT</b>\n"
                        f"Strata: ${abs(self.stats.daily_profit):.2f}\n"
                        f"Limit: ${self.config.max_daily_loss:.2f}\n"
                        f"Trading wstrzymany do jutra!"
                    )
                return False

            # Check total loss kill switch
            total_pnl = ai.equity - self.stats.start_balance
            if total_pnl < -self.config.max_total_loss:
                logger.critical(f"🛑 KILL SWITCH: Total loss ${total_pnl:.2f}")
                self._kill_switch = True
                self._running = False
                # Close all positions
                await self._connector.close_all_positions()
                if self._alert_callback:
                    await self._alert_callback(
                        f"🛑 <b>KILL SWITCH AKTYWOWANY!</b>\n"
                        f"Strata: ${abs(total_pnl):.2f}\n"
                        f"Limit: ${self.config.max_total_loss:.2f}\n"
                        f"WSZYSTKIE pozycje zamknięte!\n"
                        f"Trading WYŁĄCZONY!"
                    )
                return False

            return True

        except Exception as e:
            logger.error(f"Risk check error: {e}")
            return True  # Don't block on error

    def _check_daily_reset(self):
        """Reset daily stats at midnight UTC."""
        today = datetime.utcnow().strftime('%Y-%m-%d')
        if self._daily_reset_date != today:
            self._daily_reset_date = today
            self.stats.reset_daily()
            logger.info("📅 Daily stats reset")

    # ═══════════════════════════
    #  STATUS & STATS
    # ═══════════════════════════

    def get_status_text(self) -> str:
        """Formatted status for Telegram display."""
        if self._kill_switch:
            status = "🛑 KILL SWITCH"
        elif self._running and not self._paused:
            status = "🟢 AKTYWNY"
        elif self._running and self._paused:
            status = "⏸ WSTRZYMANY"
        else:
            status = "⏹ WYŁĄCZONY"

        t = f"🤖 <b>AUTO-TRADER — STATUS</b>\n\n"
        t += f"  Stan: <b>{status}</b>\n"

        if self.stats.session_start > 0:
            uptime = int(time.time() - self.stats.session_start)
            h, m = uptime // 3600, (uptime % 3600) // 60
            t += f"  ⏱ Uptime: {h}h {m}m\n"

        t += f"\n💰 <b>P&L</b>\n"
        pnl_icon = "🟢" if self.stats.daily_profit >= 0 else "🔴"
        t += f"  {pnl_icon} Dziś: <b>${self.stats.daily_profit:+.2f}</b>\n"
        t += f"  📊 Trades dziś: {self.stats.daily_trades}\n"

        if self.stats.total_trades > 0:
            t += f"\n📈 <b>Statystyki sesji</b>\n"
            t += f"  Trades: {self.stats.total_trades}\n"
            t += f"  Win Rate: <b>{self.stats.win_rate:.1f}%</b>\n"
            t += f"  Avg Win: ${self.stats.avg_win:.2f}\n"
            t += f"  Avg Loss: ${self.stats.avg_loss:.2f}\n"
            pf = self.stats.profit_factor
            t += f"  Profit Factor: {pf:.2f}\n"

        t += f"\n⚙️ <b>Konfiguracja</b>\n"
        t += f"  Lot: {self.config.lot_size}\n"
        t += f"  TP: {self.config.tp_pips} pips | SL: {self.config.sl_pips} pips\n"
        t += f"  Max Loss/dzień: ${self.config.max_daily_loss}\n"
        t += f"  Max Loss total: ${self.config.max_total_loss}\n"
        t += f"  Max pozycji: {self.config.max_concurrent}\n"
        t += f"  Trailing: {'✅' if self.config.trailing_stop else '❌'}\n"
        t += f"  Min siła: {self.config.min_signal_strength}%\n"

        return t

    def get_positions_text(self, positions: List[Position]) -> str:
        """Format open positions for Telegram."""
        xau = [p for p in positions if p.symbol == 'XAUUSD']
        if not xau:
            return "📭 <b>Brak otwartych pozycji XAUUSD</b>"

        total_profit = sum(p.profit for p in xau)
        total_icon = "🟢" if total_profit >= 0 else "🔴"

        t = f"📊 <b>OTWARTE POZYCJE</b> ({len(xau)})\n\n"

        for i, p in enumerate(xau, 1):
            icon = "🟢" if p.type == 'buy' else "🔴"
            pnl_icon = "✅" if p.profit >= 0 else "❌"
            dir_txt = "BUY" if p.type == 'buy' else "SELL"
            t += f"{icon} <b>#{i} {dir_txt}</b> {p.volume} lot\n"
            t += f"  📍 Open: <code>${p.open_price:.2f}</code>\n"
            t += f"  💹 Now:  <code>${p.current_price:.2f}</code>\n"
            t += f"  {pnl_icon} P&L: <b>${p.profit:+.2f}</b> ({p.pips:+.1f} pips)\n"
            if p.sl > 0:
                t += f"  🛡 SL: ${p.sl:.2f}"
            if p.tp > 0:
                t += f"  🎯 TP: ${p.tp:.2f}"
            if p.sl > 0 or p.tp > 0:
                t += "\n"
            t += "\n"

        t += f"─────────────\n"
        t += f"{total_icon} <b>Total: ${total_profit:+.2f}</b>"
        return t

    def get_trade_log_text(self) -> str:
        """Format last trades log."""
        if not self._trade_log:
            return "📭 <b>Brak historii tradów</b>"

        t = f"📋 <b>OSTATNIE TRADES</b> (max 50)\n\n"
        for tr in reversed(self._trade_log[-15:]):
            icon = "🟢" if tr['direction'] == 'BUY' else "🔴"
            t += f"{icon} {tr['time']} | {tr['direction']} {tr['volume']}l @ ${tr['price']:.2f} | S:{tr['strength']}%\n"
        return t

    async def update_closed_stats(self):
        """Update stats from closed positions (called periodically)."""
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

        except Exception as e:
            logger.error(f"Update stats error: {e}")


# ─── Singleton ───
_trader = AutoTrader()


def get_trader() -> AutoTrader:
    return _trader
