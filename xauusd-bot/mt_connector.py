"""
mt_connector.py — Copier Bridge Connector v7.0
===============================================
Zero MetaApi! Bot queues signals → Copier on user's PC executes on MT5.

Flow:
  1. Bot calls connect() → starts bridge server + Cloudflare tunnel
  2. User runs xauusd_copier.py on Windows PC with MT5
  3. Copier polls bridge for signals, executes on MT5, reports back
  4. Bot sees positions/account via copier status reports
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Optional, List, Dict, Any

logger = logging.getLogger(__name__)

PIP_VALUE = 0.1  # XAUUSD: 1 pip = $0.10


@dataclass
class AccountInfo:
    balance: float = 0.0
    equity: float = 0.0
    margin: float = 0.0
    free_margin: float = 0.0
    margin_level: float = 0.0
    leverage: int = 0
    currency: str = "USD"
    server: str = ""
    name: str = ""
    login: str = ""
    connected: bool = False
    profit: float = 0.0


@dataclass
class Position:
    id: str = ""
    symbol: str = ""
    type: str = ""
    volume: float = 0.0
    open_price: float = 0.0
    current_price: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    profit: float = 0.0
    swap: float = 0.0
    pips: float = 0.0


class MTConnector:
    """MT5 connector via Copier Bridge — zero MetaApi."""

    def __init__(self):
        self._bridge_url: str = ""
        self._started: bool = False

    async def auto_reconnect(self):
        """Auto-start bridge on bot startup."""
        try:
            await self.connect()
        except Exception as e:
            logger.warning(f"Auto-reconnect failed: {e}")

    @property
    def is_connected(self) -> bool:
        if not self._started:
            return False
        try:
            from bridge_server import get_signal_store
            return get_signal_store().is_alive
        except Exception:
            return False

    @property
    def bridge_url(self) -> str:
        """Public accessor for bridge URL."""
        return self._bridge_url

    async def connect(self) -> str:
        """Start bridge server + tunnel. Returns instructions for user."""
        from bridge_server import start_bridge_server
        url = start_bridge_server()
        self._bridge_url = url
        self._started = True

        return (
            f"✅ BRIDGE GOTOWY — COPIER MODE\n\n"
            f"📡 URL:  {url}\n\n"
            f"Na swoim PC (Windows z MT5):\n"
            f"1️⃣  pip install MetaTrader5 requests\n"
            f"2️⃣  Pobierz copier:  {url}/download/copier\n"
            f"3️⃣  Uruchom:  python xauusd_copier.py\n"
            f"4️⃣  Wpisz powyższy URL + dane MT5\n\n"
            f"🛡️ Oficjalne MetaQuotes API\n"
            f"🚫 Zero MetaApi, zero opłat!"
        )

    async def disconnect(self):
        from bridge_server import stop_bridge_server
        stop_bridge_server()
        self._started = False
        self._bridge_url = ""

    def get_connection_info(self) -> str:
        """Status info for MT5 menu."""
        if not self._started:
            return "🔴 Bridge nie uruchomiony"

        from bridge_server import get_signal_store
        store = get_signal_store()

        if store.is_alive:
            status = store.copier_status
            bal = status.get('balance', 0)
            eq = status.get('equity', 0)
            srv = status.get('server', '?')
            login = status.get('login', '?')
            return (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  🟢 MT5 POŁĄCZONY (Copier)\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"  🏦 {srv}\n"
                f"  👤 Login: {login}\n"
                f"  💰 Balance: ${bal:,.2f}\n"
                f"  📊 Equity: ${eq:,.2f}\n\n"
                f"  🌐 {self._bridge_url}"
            )
        else:
            return (
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"  🟡 BRIDGE AKTYWNY\n"
                f"  ⏳ Czeka na Copier...\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"  🌐 {self._bridge_url}\n\n"
                f"  Uruchom copier na PC z MT5!"
            )

    async def get_account_info(self) -> Optional[AccountInfo]:
        if not self.is_connected:
            return None
        from bridge_server import get_signal_store
        status = get_signal_store().copier_status
        if not status:
            return None
        info = AccountInfo(
            balance=status.get('balance', 0),
            equity=status.get('equity', 0),
            margin=status.get('margin', 0),
            free_margin=status.get('free_margin', 0),
            leverage=status.get('leverage', 0),
            currency=status.get('currency', 'USD'),
            server=status.get('server', ''),
            name=status.get('name', ''),
            login=str(status.get('login', '')),
            connected=True,
            profit=status.get('profit', 0),
        )
        if info.margin > 0:
            info.margin_level = (info.equity / info.margin) * 100
        return info

    async def get_positions(self) -> List[Position]:
        if not self.is_connected:
            return []
        from bridge_server import get_signal_store
        result = []
        for p in get_signal_store().copier_positions:
            ptype = p.get('type', 'buy').upper()
            op = p.get('open_price', 0)
            cp = p.get('current_price', 0)
            pips = ((cp - op) / PIP_VALUE) if ptype == "BUY" else ((op - cp) / PIP_VALUE)
            result.append(Position(
                id=str(p.get('ticket', p.get('id', ''))),
                symbol='XAUUSD',
                type=ptype,
                volume=p.get('volume', 0),
                open_price=op,
                current_price=cp,
                sl=p.get('sl', 0),
                tp=p.get('tp', 0),
                profit=p.get('profit', 0),
                swap=p.get('swap', 0),
                pips=round(pips, 1),
            ))
        return result

    async def open_trade(self, direction: str, volume: float,
                         sl_price: float, tp_price: float) -> Dict[str, Any]:
        if not self.is_connected:
            return {'success': False, 'message': '❌ Copier nie jest połączony'}

        from bridge_server import get_signal_store
        store = get_signal_store()

        signal = {
            'action': direction.upper(),
            'volume': volume,
            'comment': 'XAUUSD-Bot',
        }
        if sl_price > 0:
            signal['sl'] = round(sl_price, 2)
        if tp_price > 0:
            signal['tp'] = round(tp_price, 2)

        sig_id = store.add_signal(signal)

        # Wait for copier to execute (max 15s)
        ack = store.get_ack(sig_id, timeout=15)

        if ack and ack.get('status') == 'executed':
            oid = ack.get('order', sig_id)
            price = ack.get('price', 0)
            return {
                'success': True,
                'order_id': str(oid),
                'message': f"✅ {direction.upper()} {volume} lot XAUUSD\n"
                           f"Order #{oid}" + (f" @ ${price:,.2f}" if price else "")
            }
        elif ack and ack.get('error'):
            return {'success': False, 'message': f"❌ {ack['error']}"}
        else:
            return {
                'success': True,
                'order_id': sig_id,
                'message': f"📤 {direction.upper()} {volume} lot XAUUSD\n"
                           f"Sygnał wysłany do copiera (#{sig_id})"
            }

    async def close_position(self, position_id: str) -> Dict[str, Any]:
        if not self.is_connected:
            return {'success': False, 'message': '❌ Copier nie jest połączony'}

        from bridge_server import get_signal_store
        store = get_signal_store()
        sig_id = store.add_signal({'action': 'CLOSE', 'position_id': position_id})
        ack = store.get_ack(sig_id, timeout=15)

        if ack and ack.get('status') == 'executed':
            return {'success': True, 'message': f"✅ Zamknięto #{position_id}"}
        return {'success': True, 'message': f"📤 Zamknięcie #{position_id} wysłane"}

    async def close_all(self) -> str:
        if not self.is_connected:
            return "❌ Copier nie jest połączony"

        from bridge_server import get_signal_store
        store = get_signal_store()
        sig_id = store.add_signal({'action': 'CLOSE_ALL'})
        store.get_ack(sig_id, timeout=15)
        return "📤 Zamykanie wszystkich pozycji..."

    async def modify_position(self, position_id: str,
                               sl: float = None, tp: float = None) -> Dict[str, Any]:
        if not self.is_connected:
            return {'success': False, 'message': '❌ Nie połączono'}

        from bridge_server import get_signal_store
        store = get_signal_store()
        signal = {'action': 'MODIFY', 'position_id': position_id}
        if sl is not None and sl > 0:
            signal['sl'] = round(sl, 2)
        if tp is not None and tp > 0:
            signal['tp'] = round(tp, 2)
        sig_id = store.add_signal(signal)
        store.get_ack(sig_id, timeout=10)
        return {'success': True, 'message': f"📤 Modyfikacja #{position_id} wysłana"}


_connector: Optional[MTConnector] = None

def get_connector() -> MTConnector:
    global _connector
    if _connector is None:
        _connector = MTConnector()
    return _connector
