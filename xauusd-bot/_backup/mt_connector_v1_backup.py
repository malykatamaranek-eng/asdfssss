"""
MetaTrader 4/5 Connector via MetaApi Cloud
Enables login, trading, and account management from Linux/any platform.
"""

import asyncio
import logging
import time
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# ─── MetaApi import ───
try:
    from metaapi_cloud_sdk import MetaApi
    METAAPI_AVAILABLE = True
except ImportError:
    METAAPI_AVAILABLE = False
    logger.warning("metaapi-cloud-sdk not installed. Run: pip install metaapi-cloud-sdk")


@dataclass
class MTAccount:
    login: str = ""
    password: str = ""
    server: str = ""
    platform: str = "mt5"  # mt4 or mt5
    meta_api_token: str = ""
    account_id: str = ""  # MetaApi provisioned account ID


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
    type: str = ""  # buy / sell
    volume: float = 0
    open_price: float = 0
    current_price: float = 0
    profit: float = 0
    sl: float = 0
    tp: float = 0
    open_time: str = ""
    pips: float = 0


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


class MTConnector:
    """
    MetaTrader 4/5 connector using MetaApi Cloud.
    Handles connection, trading, position management.
    """

    def __init__(self):
        self._api: Optional[Any] = None
        self._account: Optional[Any] = None
        self._connection: Optional[Any] = None
        self._mt_account = MTAccount()
        self._connected = False
        self._connecting = False
        self._last_error = ""
        self._connection_time = 0

    @property
    def is_connected(self) -> bool:
        return self._connected and self._connection is not None

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def account_info_cached(self) -> MTAccount:
        return self._mt_account

    async def connect(self, meta_api_token: str, login: str, password: str,
                      server: str, platform: str = "mt5") -> bool:
        """
        Connect to MT4/MT5 account via MetaApi Cloud.
        Returns True on success.
        """
        if not METAAPI_AVAILABLE:
            self._last_error = "MetaApi SDK not installed"
            return False

        if self._connecting:
            self._last_error = "Already connecting..."
            return False

        self._connecting = True
        self._last_error = ""

        try:
            # Store credentials
            self._mt_account = MTAccount(
                login=login, password=password, server=server,
                platform=platform.lower(), meta_api_token=meta_api_token
            )

            # Initialize MetaApi
            self._api = MetaApi(meta_api_token)

            # Check if we already have a provisioned account
            accounts = await self._api.metatrader_account_api.get_accounts()
            existing = None
            for acc in accounts:
                if (str(getattr(acc, 'login', '')) == str(login) and
                        getattr(acc, 'server', '') == server):
                    existing = acc
                    break

            if existing:
                self._account = existing
                logger.info(f"Found existing MetaApi account: {existing.id}")
            else:
                # Provision new account
                self._account = await self._api.metatrader_account_api.create_account({
                    'name': f'XAUUSD-Bot-{login}',
                    'type': 'cloud',
                    'login': str(login),
                    'password': password,
                    'server': server,
                    'platform': platform.lower(),
                    'magic': 123456,
                    'application': 'MetaApi',
                })
                logger.info(f"Created new MetaApi account: {self._account.id}")

            self._mt_account.account_id = self._account.id

            # Deploy and wait for connection
            if self._account.state != 'DEPLOYED':
                await self._account.deploy()
            await self._account.wait_connected()

            # Create RPC connection for trading
            self._connection = self._account.get_rpc_connection()
            await self._connection.connect()
            await self._connection.wait_synchronized()

            self._connected = True
            self._connection_time = time.time()
            logger.info(f"✅ Connected to {platform.upper()} account {login}@{server}")
            return True

        except Exception as e:
            self._last_error = str(e)[:200]
            self._connected = False
            logger.error(f"MT connection error: {e}")
            return False
        finally:
            self._connecting = False

    async def disconnect(self):
        """Disconnect from MetaTrader account."""
        try:
            if self._connection:
                await self._connection.close()
            if self._account:
                await self._account.undeploy()
            self._connected = False
            self._connection = None
            self._account = None
            logger.info("Disconnected from MetaTrader")
        except Exception as e:
            logger.error(f"Disconnect error: {e}")

    async def get_account_info(self) -> AccountInfo:
        """Get account balance, equity, margin info."""
        info = AccountInfo()
        if not self.is_connected:
            return info

        try:
            ai = await self._connection.get_account_information()
            info.balance = ai.get('balance', 0)
            info.equity = ai.get('equity', 0)
            info.margin = ai.get('margin', 0)
            info.free_margin = ai.get('freeMargin', 0)
            info.margin_level = ai.get('marginLevel', 0)
            info.profit = ai.get('profit', 0) if 'profit' in ai else info.equity - info.balance
            info.currency = ai.get('currency', 'USD')
            info.leverage = ai.get('leverage', 0)
            info.name = ai.get('name', '')
            info.server = ai.get('server', self._mt_account.server)
            info.platform = self._mt_account.platform
            info.connected = True
            return info
        except Exception as e:
            logger.error(f"Get account info error: {e}")
            self._last_error = str(e)[:200]
            return info

    async def get_positions(self) -> List[Position]:
        """Get all open positions."""
        if not self.is_connected:
            return []

        try:
            positions = await self._connection.get_positions()
            result = []
            for p in positions:
                pos = Position(
                    id=p.get('id', ''),
                    symbol=p.get('symbol', ''),
                    type=p.get('type', '').replace('POSITION_TYPE_', '').lower(),
                    volume=p.get('volume', 0),
                    open_price=p.get('openPrice', 0),
                    current_price=p.get('currentPrice', 0),
                    profit=p.get('profit', 0) + p.get('swap', 0) + p.get('commission', 0),
                    sl=p.get('stopLoss', 0),
                    tp=p.get('takeProfit', 0),
                    open_time=p.get('time', ''),
                )
                # Calculate pips for XAUUSD (1 pip = $0.10)
                if pos.current_price > 0 and pos.open_price > 0:
                    if pos.type == 'buy':
                        pos.pips = (pos.current_price - pos.open_price) * 10
                    else:
                        pos.pips = (pos.open_price - pos.current_price) * 10
                result.append(pos)
            return result
        except Exception as e:
            logger.error(f"Get positions error: {e}")
            return []

    async def get_xauusd_price(self) -> Dict:
        """Get current XAUUSD bid/ask from MT."""
        if not self.is_connected:
            return {}
        try:
            tick = await self._connection.get_symbol_price('XAUUSD')
            return {
                'bid': tick.get('bid', 0),
                'ask': tick.get('ask', 0),
                'spread': round((tick.get('ask', 0) - tick.get('bid', 0)) * 10, 1),
                'time': tick.get('time', ''),
            }
        except Exception as e:
            logger.error(f"Get price error: {e}")
            return {}

    async def open_trade(self, direction: str, volume: float,
                         sl_pips: float = 0, tp_pips: float = 0,
                         comment: str = "XAUUSD-Bot") -> TradeResult:
        """
        Open a XAUUSD trade.
        direction: 'buy' or 'sell'
        volume: lot size (e.g., 0.01)
        sl_pips, tp_pips: in pips (1 pip = $0.10 for gold)
        """
        result = TradeResult()
        if not self.is_connected:
            result.error = "Not connected"
            return result

        try:
            # Get current price for SL/TP calculation
            tick = await self._connection.get_symbol_price('XAUUSD')
            bid = tick.get('bid', 0)
            ask = tick.get('ask', 0)

            # Calculate SL/TP prices
            sl_price = 0
            tp_price = 0
            pip_value = 0.1  # XAUUSD 1 pip = $0.10

            if direction.lower() == 'buy':
                entry = ask
                if sl_pips > 0:
                    sl_price = round(entry - (sl_pips * pip_value), 2)
                if tp_pips > 0:
                    tp_price = round(entry + (tp_pips * pip_value), 2)

                trade = await self._connection.create_market_buy_order(
                    'XAUUSD', volume,
                    sl_price if sl_price > 0 else None,
                    tp_price if tp_price > 0 else None,
                    {'comment': comment}
                )
            else:
                entry = bid
                if sl_pips > 0:
                    sl_price = round(entry + (sl_pips * pip_value), 2)
                if tp_pips > 0:
                    tp_price = round(entry - (tp_pips * pip_value), 2)

                trade = await self._connection.create_market_sell_order(
                    'XAUUSD', volume,
                    sl_price if sl_price > 0 else None,
                    tp_price if tp_price > 0 else None,
                    {'comment': comment}
                )

            result.success = True
            result.order_id = trade.get('orderId', '')
            result.position_id = trade.get('positionId', '')
            result.price = entry
            logger.info(f"✅ Opened {direction.upper()} {volume} lot XAUUSD @ {entry} SL={sl_price} TP={tp_price}")
            return result

        except Exception as e:
            result.error = str(e)[:200]
            logger.error(f"Open trade error: {e}")
            return result

    async def close_position(self, position_id: str) -> bool:
        """Close a specific position."""
        if not self.is_connected:
            return False
        try:
            await self._connection.close_position(position_id)
            logger.info(f"Closed position {position_id}")
            return True
        except Exception as e:
            logger.error(f"Close position error: {e}")
            return False

    async def close_all_positions(self, symbol: str = "XAUUSD") -> int:
        """Close all positions for symbol. Returns count closed."""
        if not self.is_connected:
            return 0
        try:
            positions = await self.get_positions()
            closed = 0
            for p in positions:
                if p.symbol == symbol or symbol == "":
                    ok = await self.close_position(p.id)
                    if ok:
                        closed += 1
            return closed
        except Exception as e:
            logger.error(f"Close all error: {e}")
            return 0

    async def modify_position(self, position_id: str,
                               sl: float = None, tp: float = None) -> bool:
        """Modify SL/TP of an existing position."""
        if not self.is_connected:
            return False
        try:
            await self._connection.modify_position(position_id, sl, tp)
            return True
        except Exception as e:
            logger.error(f"Modify position error: {e}")
            return False

    async def get_trade_history(self, days: int = 7) -> List[Dict]:
        """Get closed trades history."""
        if not self.is_connected:
            return []
        try:
            from datetime import datetime, timedelta
            start = datetime.utcnow() - timedelta(days=days)
            end = datetime.utcnow()
            deals = await self._connection.get_deals_by_time_range(start, end)
            history = []
            for d in deals:
                if d.get('symbol') == 'XAUUSD' and d.get('entryType') in ['DEAL_ENTRY_OUT', 'DEAL_ENTRY_INOUT']:
                    history.append({
                        'id': d.get('id', ''),
                        'type': d.get('type', '').replace('DEAL_TYPE_', '').lower(),
                        'volume': d.get('volume', 0),
                        'price': d.get('price', 0),
                        'profit': d.get('profit', 0),
                        'commission': d.get('commission', 0),
                        'swap': d.get('swap', 0),
                        'time': d.get('time', ''),
                        'comment': d.get('comment', ''),
                    })
            return history
        except Exception as e:
            logger.error(f"Get history error: {e}")
            return []


# ─── Singleton ───
_connector = MTConnector()


def get_connector() -> MTConnector:
    return _connector
