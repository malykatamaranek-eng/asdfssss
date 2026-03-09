"""
MetaTrader 4/5 Connector v3.0 — Custom Bridge
═══════════════════════════════════════════════
Direct connection via EA Bridge. No third-party APIs.

Architecture:
  EA (user's MT4/MT5) ←HTTP→ Bridge Server ←Python→ This Connector

Features:
 • Real-time account data from EA heartbeats
 • Trade execution via command queue
 • Position management (open/close/modify/close_all)
 • Connection health monitoring
 • Zero external dependencies
"""

import asyncio
import logging
import time
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field

from bridge_server import (
    get_bridge_state, TradeCommand, BridgeState,
    get_server_url, start_bridge_server, make_port_public,
)

logger = logging.getLogger(__name__)

PIP_VALUE = 0.1  # XAUUSD: 1 pip = $0.10 price move


# ═══════════════════════════════════
#  DATA CLASSES
# ═══════════════════════════════════

@dataclass
class TradeResult:
    success: bool = False
    order_id: str = ""
    position_id: str = ""
    price: float = 0
    error: str = ""


@dataclass
class Position:
    id: str = ""
    symbol: str = ""
    type: str = ""         # buy / sell
    volume: float = 0
    open_price: float = 0
    current_price: float = 0
    profit: float = 0
    sl: float = 0
    tp: float = 0
    open_time: str = ""
    pips: float = 0
    swap: float = 0
    commission: float = 0
    magic: int = 0
    comment: str = ""


@dataclass
class AccountInfo:
    balance: float = 0
    equity: float = 0
    margin: float = 0
    free_margin: float = 0
    margin_level: float = 0
    profit: float = 0
    currency: str = "USD"
    leverage: int = 0
    name: str = ""
    server: str = ""
    platform: str = ""
    connected: bool = False


@dataclass
class SymbolSpec:
    """Symbol specification (defaults for XAUUSD)."""
    symbol: str = "XAUUSD"
    min_lot: float = 0.01
    max_lot: float = 100.0
    lot_step: float = 0.01
    tick_size: float = 0.01
    tick_value: float = 0.01
    pip_size: float = 0.1
    digits: int = 2
    spread: float = 0
    swap_long: float = 0
    swap_short: float = 0


@dataclass
class TickData:
    bid: float = 0
    ask: float = 0
    spread_pips: float = 0
    time: str = ""


# ═══════════════════════════════════
#  CONNECTOR
# ═══════════════════════════════════

class MTConnector:
    """
    MetaTrader 4/5 connector via custom EA Bridge.
    EA runs on user's terminal, communicates via HTTP.
    """

    def __init__(self):
        self._bridge: BridgeState = get_bridge_state()
        self._last_error = ""
        self._symbol_spec: Optional[SymbolSpec] = None

    # ─── Properties ───

    @property
    def is_connected(self) -> bool:
        return self._bridge.is_alive()

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def connection_uptime(self) -> int:
        """Connection uptime in seconds."""
        return self._bridge.uptime

    @property
    def last_tick(self) -> Optional[TickData]:
        tick = self._bridge.tick
        if not tick:
            return None
        return TickData(
            bid=tick.get('bid', 0),
            ask=tick.get('ask', 0),
            spread_pips=tick.get('spread', 0),
        )

    # ─── Connection Setup ───

    def setup_connection(self) -> tuple:
        """
        Generate API key and prepare for EA connection.
        Returns (api_key, server_url).
        """
        key = self._bridge.generate_key()
        url = get_server_url()
        logger.info(f"Connection key generated: {key}")
        return key, url

    async def disconnect(self):
        """Mark as disconnected. EA will fail auth on next sync."""
        self._bridge.api_key = ""
        self._bridge.connected = False
        self._bridge.last_heartbeat = 0
        self._bridge.account = {}
        self._bridge.positions = []
        self._bridge.tick = {}
        logger.info("Disconnected (key revoked)")

    async def health_check(self) -> bool:
        """Check if EA is alive (recent heartbeat)."""
        return self._bridge.is_alive()

    # ─── Internal: wait for command result ───

    async def _wait_for_result(self, cmd_id: str, timeout: float = 12) -> Optional[dict]:
        """Wait for EA to execute command and return result."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self._bridge.pop_result(cmd_id)
            if result is not None:
                return result
            await asyncio.sleep(0.3)
        return None

    # ─── Symbol Spec ───

    def get_symbol_spec(self) -> SymbolSpec:
        if self._symbol_spec:
            return self._symbol_spec
        # Update spread from tick data
        spec = SymbolSpec()
        tick = self._bridge.tick
        if tick:
            spec.spread = tick.get('spread', 0)
        return spec

    # ─── Account Info ───

    async def get_account_info(self) -> AccountInfo:
        info = AccountInfo()
        if not self.is_connected:
            return info

        acct = self._bridge.account
        if not acct:
            return info

        info.balance = acct.get('balance', 0)
        info.equity = acct.get('equity', 0)
        info.margin = acct.get('margin', 0)
        info.free_margin = acct.get('free_margin', 0)
        info.profit = acct.get('profit', 0)
        info.currency = acct.get('currency', 'USD')
        info.leverage = acct.get('leverage', 0)
        info.name = self._bridge.account_name
        info.server = self._bridge.server_name
        info.platform = self._bridge.platform
        info.connected = True

        if info.margin > 0:
            info.margin_level = (info.equity / info.margin) * 100

        return info

    # ─── Positions ───

    async def get_positions(self) -> List[Position]:
        if not self.is_connected:
            return []

        result = []
        for p in self._bridge.positions:
            swap = p.get('swap', 0)
            commission = p.get('commission', 0)

            pos = Position(
                id=str(p.get('ticket', '')),
                symbol=p.get('symbol', ''),
                type=p.get('type', '').lower(),
                volume=p.get('volume', 0),
                open_price=p.get('open_price', 0),
                current_price=p.get('current_price', 0),
                profit=p.get('profit', 0),
                sl=p.get('sl', 0),
                tp=p.get('tp', 0),
                swap=swap,
                commission=commission,
                magic=p.get('magic', 0),
                comment=p.get('comment', ''),
            )

            if pos.current_price > 0 and pos.open_price > 0:
                if pos.type == 'buy':
                    pos.pips = (pos.current_price - pos.open_price) / PIP_VALUE
                else:
                    pos.pips = (pos.open_price - pos.current_price) / PIP_VALUE

            result.append(pos)

        return result

    # ─── Price Data ───

    async def get_xauusd_price(self) -> Dict:
        """Get current bid/ask/spread from EA tick data."""
        tick = self._bridge.tick
        if not tick:
            return {}

        return {
            'bid': tick.get('bid', 0),
            'ask': tick.get('ask', 0),
            'spread': tick.get('spread', 0),
        }

    # ─── Trading ───

    async def open_trade(self, direction: str, volume: float,
                         sl_pips: float = 0, tp_pips: float = 0,
                         comment: str = "XAUUSD-Bot") -> TradeResult:
        """Open market order. Command sent to EA, waits for result."""
        result = TradeResult()

        if not self.is_connected:
            result.error = "Not connected — EA not running"
            return result

        cmd = TradeCommand(
            action=direction.upper(),
            symbol="XAUUSD",
            volume=volume,
            sl_pips=sl_pips,
            tp_pips=tp_pips,
            comment=comment,
        )

        cmd_id = self._bridge.queue_command(cmd)
        logger.info(f"📤 {direction.upper()} {volume}lot queued (cmd:{cmd_id})")

        # Wait for EA to execute (2-6 seconds typical)
        ea_result = await self._wait_for_result(cmd_id, timeout=12)

        if ea_result is None:
            result.error = "Timeout — EA did not respond in 12s"
            logger.warning(f"Command {cmd_id} timed out")
            return result

        if ea_result.get('success'):
            result.success = True
            result.order_id = str(ea_result.get('order_id', ''))
            result.position_id = result.order_id
            result.price = ea_result.get('price', 0)
            logger.info(f"✅ {direction.upper()} executed: #{result.order_id} @ {result.price}")
        else:
            result.error = ea_result.get('error', 'Unknown error')[:200]
            logger.error(f"❌ {direction.upper()} failed: {result.error}")

        return result

    async def open_trade_with_prices(self, direction: str, volume: float,
                                      sl_price: float = 0, tp_price: float = 0,
                                      comment: str = "XAUUSD-Bot") -> TradeResult:
        """Open market order with absolute SL/TP prices."""
        result = TradeResult()

        if not self.is_connected:
            result.error = "Not connected"
            return result

        cmd = TradeCommand(
            action=direction.upper(),
            symbol="XAUUSD",
            volume=volume,
            sl_price=sl_price,
            tp_price=tp_price,
            comment=comment,
        )

        cmd_id = self._bridge.queue_command(cmd)
        ea_result = await self._wait_for_result(cmd_id, timeout=12)

        if ea_result is None:
            result.error = "Timeout"
            return result

        if ea_result.get('success'):
            result.success = True
            result.order_id = str(ea_result.get('order_id', ''))
            result.position_id = result.order_id
            result.price = ea_result.get('price', 0)
        else:
            result.error = ea_result.get('error', 'Unknown')[:200]

        return result

    async def close_position(self, position_id: str) -> bool:
        """Close a single position by ticket ID."""
        if not self.is_connected:
            return False

        cmd = TradeCommand(
            action="CLOSE",
            position_id=int(position_id) if position_id.isdigit() else 0,
        )

        cmd_id = self._bridge.queue_command(cmd)
        ea_result = await self._wait_for_result(cmd_id, timeout=12)

        if ea_result and ea_result.get('success'):
            logger.info(f"✅ Closed position #{position_id}")
            return True
        else:
            err = ea_result.get('error', 'Timeout') if ea_result else 'Timeout'
            logger.error(f"❌ Close #{position_id} failed: {err}")
            return False

    async def close_partial(self, position_id: str, volume: float) -> bool:
        """Partially close — not supported via simple bridge, close full."""
        # EA bridge doesn't support partial close, close full position
        return await self.close_position(position_id)

    async def close_all_positions(self, symbol: str = "XAUUSD") -> int:
        """Close all positions for symbol."""
        if not self.is_connected:
            return 0

        cmd = TradeCommand(
            action="CLOSE_ALL",
            symbol=symbol,
        )

        cmd_id = self._bridge.queue_command(cmd)
        ea_result = await self._wait_for_result(cmd_id, timeout=15)

        if ea_result and ea_result.get('success'):
            count = ea_result.get('order_id', 0)  # repurposed: holds count
            logger.info(f"✅ Closed {count} positions")
            return int(count)
        return 0

    async def modify_position(self, position_id: str,
                               sl: float = None, tp: float = None) -> bool:
        """Modify SL/TP of a position."""
        if not self.is_connected:
            return False

        cmd = TradeCommand(
            action="MODIFY",
            position_id=int(position_id) if position_id.isdigit() else 0,
            sl_price=sl or 0,
            tp_price=tp or 0,
        )

        cmd_id = self._bridge.queue_command(cmd)
        ea_result = await self._wait_for_result(cmd_id, timeout=12)

        if ea_result and ea_result.get('success'):
            logger.info(f"✅ Modified #{position_id}")
            return True
        return False

    # ─── History ───

    async def get_trade_history(self, days: int = 7) -> List[Dict]:
        """Trade history — not available via bridge (EA doesn't send history)."""
        return []

    # ─── Connection Info ───

    def get_connection_info(self) -> str:
        """Get formatted connection info for display."""
        if not self.is_connected:
            return "❌ Nie połączono — EA nie jest uruchomione"

        state = self._bridge
        uptime = state.uptime
        h, m = uptime // 3600, (uptime % 3600) // 60

        health = "🟢" if state.is_alive() else "🔴"
        tick = state.tick or {}

        t = (
            f"{health} <b>Połączono przez EA Bridge</b>\n"
            f"  📋 {state.platform.upper()} | Login: {state.login}\n"
            f"  🏦 {state.server_name}\n"
            f"  👤 {state.account_name}\n"
            f"  ⏱ Uptime: {h}h {m:02d}m\n"
            f"  🔄 Syncs: {state.total_syncs}\n"
            f"  📤 Komendy: {state.commands_sent} sent / {state.commands_completed} done\n"
        )

        if tick:
            t += (
                f"  💰 Bid: ${tick.get('bid', 0):.2f} | Ask: ${tick.get('ask', 0):.2f}\n"
                f"  📐 Spread: {tick.get('spread', 0):.1f} pips\n"
            )

        return t


# ─── Singleton ───
_connector = MTConnector()


def get_connector() -> MTConnector:
    return _connector
