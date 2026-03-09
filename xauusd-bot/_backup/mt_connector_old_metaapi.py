"""
MetaTrader 4/5 Connector v2.0 — MetaApi Cloud
═══════════════════════════════════════════════
Features:
 • Login/disconnect to MT4/MT5
 • Full trading: market orders, SL/TP, modify, close
 • Spread monitoring via symbol price
 • Auto-reconnect on connection loss
 • Connection health check
 • Trade history with filtering
 • Symbol specification (min lot, tick size, etc.)
"""

import asyncio
import logging
import time
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# ─── MetaApi import ───
try:
    from metaapi_cloud_sdk import MetaApi
    METAAPI_AVAILABLE = True
except ImportError:
    METAAPI_AVAILABLE = False
    logger.warning("metaapi-cloud-sdk not installed. Run: pip install metaapi-cloud-sdk")


PIP_VALUE = 0.1  # XAUUSD: 1 pip = $0.10 price move


# ═══════════════════════════════════
#  DATA CLASSES
# ═══════════════════════════════════

@dataclass
class MTAccount:
    login: str = ""
    password: str = ""
    server: str = ""
    platform: str = "mt5"
    meta_api_token: str = ""
    account_id: str = ""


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
    """Symbol specification from broker."""
    symbol: str = "XAUUSD"
    min_lot: float = 0.01
    max_lot: float = 100.0
    lot_step: float = 0.01
    tick_size: float = 0.01
    tick_value: float = 0.01
    pip_size: float = 0.1     # XAUUSD pip = 0.10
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
    MetaTrader 4/5 connector via MetaApi Cloud.
    Full trading + monitoring capabilities.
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
        self._last_health_check = 0
        self._health_ok = True
        self._reconnect_attempts = 0
        self._symbol_spec: Optional[SymbolSpec] = None
        self._last_tick: Optional[TickData] = None

    # ─── Properties ───

    @property
    def is_connected(self) -> bool:
        return self._connected and self._connection is not None

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def account_info_cached(self) -> MTAccount:
        return self._mt_account

    @property
    def connection_uptime(self) -> int:
        """Connection uptime in seconds."""
        if not self._connected or self._connection_time == 0:
            return 0
        return int(time.time() - self._connection_time)

    @property
    def last_tick(self) -> Optional[TickData]:
        return self._last_tick

    # ─── Connection ───

    async def connect(self, meta_api_token: str, login: str, password: str,
                      server: str, platform: str = "mt5") -> bool:
        """Connect to MT4/MT5 via MetaApi Cloud."""
        if not METAAPI_AVAILABLE:
            self._last_error = "MetaApi SDK not installed"
            return False

        if self._connecting:
            self._last_error = "Already connecting..."
            return False

        self._connecting = True
        self._last_error = ""

        try:
            self._mt_account = MTAccount(
                login=login, password=password, server=server,
                platform=platform.lower(), meta_api_token=meta_api_token
            )

            self._api = MetaApi(meta_api_token)
            acc_api = self._api.metatrader_account_api

            # SDK v29: search existing accounts by login query
            existing = None
            try:
                from metaapi_cloud_sdk.clients.metaapi.metatrader_account_client import AccountsFilter
                accounts = await acc_api.get_accounts_with_infinite_scroll_pagination(
                    AccountsFilter(query=str(login))
                )
                for acc in accounts:
                    if (str(getattr(acc, 'login', '')) == str(login) and
                            getattr(acc, 'server', '') == server):
                        existing = acc
                        break
            except Exception as e:
                logger.debug(f"Account search skipped: {e}")

            if existing:
                self._account = existing
                logger.info(f"Found existing account: {existing.id}")
                # Update password if changed
                try:
                    await self._account.update({'password': password})
                except Exception:
                    pass
            else:
                from metaapi_cloud_sdk.clients.metaapi.metatrader_account_client import NewMetatraderAccountDto
                self._account = await acc_api.create_account(
                    NewMetatraderAccountDto(
                        name=f'XAUUSD-Bot-{login}',
                        login=str(login),
                        password=password,
                        server=server,
                        platform=platform.lower(),
                        magic=123456,
                        region='london',
                        reliability='regular',
                    )
                )
                logger.info(f"Created account: {self._account.id}")

            self._mt_account.account_id = self._account.id

            # Deploy & connect
            if self._account.state != 'DEPLOYED':
                await self._account.deploy()
            await self._account.wait_connected()

            # RPC connection
            self._connection = self._account.get_rpc_connection()
            await self._connection.connect()
            await self._connection.wait_synchronized()

            self._connected = True
            self._connection_time = time.time()
            self._reconnect_attempts = 0
            self._health_ok = True

            # Fetch symbol spec
            await self._fetch_symbol_spec()

            logger.info(f"✅ Connected: {platform.upper()} {login}@{server}")
            return True

        except Exception as e:
            self._last_error = str(e)[:200]
            self._connected = False
            logger.error(f"MT connection error: {e}")
            return False
        finally:
            self._connecting = False

    async def disconnect(self):
        """Disconnect from MetaTrader."""
        try:
            if self._connection:
                await self._connection.close()
            if self._account:
                await self._account.undeploy()
            self._connected = False
            self._connection = None
            self._account = None
            self._health_ok = False
            logger.info("Disconnected from MetaTrader")
        except Exception as e:
            logger.error(f"Disconnect error: {e}")

    async def health_check(self) -> bool:
        """Check connection health. Auto-reconnect if needed."""
        if not self._connected:
            return False

        try:
            # Don't check more than once per 10 seconds
            if time.time() - self._last_health_check < 10:
                return self._health_ok

            self._last_health_check = time.time()
            ai = await self._connection.get_account_information()
            if ai and ai.get('balance', 0) > 0:
                self._health_ok = True
                return True

            self._health_ok = False
            logger.warning("Health check failed — no account data")
            return False

        except Exception as e:
            self._health_ok = False
            logger.warning(f"Health check error: {e}")

            # Auto-reconnect
            if self._reconnect_attempts < 3:
                self._reconnect_attempts += 1
                logger.info(f"Auto-reconnect attempt {self._reconnect_attempts}/3")
                try:
                    await self._connection.connect()
                    await self._connection.wait_synchronized()
                    self._health_ok = True
                    self._reconnect_attempts = 0
                    logger.info("Auto-reconnect successful!")
                    return True
                except Exception as re:
                    logger.error(f"Reconnect failed: {re}")

            return False

    # ─── Symbol Spec ───

    async def _fetch_symbol_spec(self):
        """Fetch XAUUSD symbol specification from broker."""
        try:
            spec = await self._connection.get_symbol_specification('XAUUSD')
            if spec:
                self._symbol_spec = SymbolSpec(
                    symbol='XAUUSD',
                    min_lot=spec.get('minVolume', 0.01),
                    max_lot=spec.get('maxVolume', 100),
                    lot_step=spec.get('volumeStep', 0.01),
                    tick_size=spec.get('tickSize', 0.01),
                    tick_value=spec.get('tickValue', 0.01),
                    digits=spec.get('digits', 2),
                    swap_long=spec.get('swapLong', 0),
                    swap_short=spec.get('swapShort', 0),
                )
                logger.info(f"Symbol spec: lot {self._symbol_spec.min_lot}-{self._symbol_spec.max_lot}")
        except Exception as e:
            logger.warning(f"Could not fetch symbol spec: {e}")

    def get_symbol_spec(self) -> SymbolSpec:
        return self._symbol_spec or SymbolSpec()

    # ─── Account Info ───

    async def get_account_info(self) -> AccountInfo:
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
            logger.error(f"Account info error: {e}")
            self._last_error = str(e)[:200]
            return info

    # ─── Positions ───

    async def get_positions(self) -> List[Position]:
        if not self.is_connected:
            return []
        try:
            positions = await self._connection.get_positions()
            result = []
            for p in positions:
                swap = p.get('swap', 0)
                commission = p.get('commission', 0)
                pos = Position(
                    id=p.get('id', ''),
                    symbol=p.get('symbol', ''),
                    type=p.get('type', '').replace('POSITION_TYPE_', '').lower(),
                    volume=p.get('volume', 0),
                    open_price=p.get('openPrice', 0),
                    current_price=p.get('currentPrice', 0),
                    profit=p.get('profit', 0) + swap + commission,
                    sl=p.get('stopLoss', 0),
                    tp=p.get('takeProfit', 0),
                    open_time=p.get('time', ''),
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
        except Exception as e:
            logger.error(f"Positions error: {e}")
            return []

    # ─── Price Data ───

    async def get_xauusd_price(self) -> Dict:
        """Get current bid/ask/spread."""
        if not self.is_connected:
            return {}
        try:
            tick = await self._connection.get_symbol_price('XAUUSD')
            bid = tick.get('bid', 0)
            ask = tick.get('ask', 0)
            spread = round((ask - bid) / PIP_VALUE, 1) if bid > 0 else 0

            self._last_tick = TickData(
                bid=bid, ask=ask, spread_pips=spread,
                time=tick.get('time', ''),
            )

            return {
                'bid': bid,
                'ask': ask,
                'spread': spread,
                'time': tick.get('time', ''),
            }
        except Exception as e:
            logger.error(f"Price error: {e}")
            return {}

    async def get_candles(self, timeframe: str = '1m', count: int = 100) -> List[Dict]:
        """Get candle data from MT for backtesting / analysis."""
        if not self.is_connected:
            return []
        try:
            tf_map = {
                '1m': '1m', '5m': '5m', '15m': '15m', '30m': '30m',
                '1h': '1h', '4h': '4h', '1d': '1d',
            }
            mt_tf = tf_map.get(timeframe, '1m')
            candles = await self._connection.get_candle(
                'XAUUSD', mt_tf,
                start_time=datetime.utcnow() - timedelta(minutes=count * 5),
                limit=count
            )
            return candles or []
        except Exception as e:
            logger.error(f"Candles error: {e}")
            return []

    # ─── Trading ───

    async def open_trade(self, direction: str, volume: float,
                         sl_pips: float = 0, tp_pips: float = 0,
                         comment: str = "XAUUSD-Bot") -> TradeResult:
        """Open market order with SL/TP in pips."""
        result = TradeResult()
        if not self.is_connected:
            result.error = "Not connected"
            return result

        try:
            tick = await self._connection.get_symbol_price('XAUUSD')
            bid = tick.get('bid', 0)
            ask = tick.get('ask', 0)

            sl_price = 0
            tp_price = 0

            if direction.lower() == 'buy':
                entry = ask
                if sl_pips > 0:
                    sl_price = round(entry - (sl_pips * PIP_VALUE), 2)
                if tp_pips > 0:
                    tp_price = round(entry + (tp_pips * PIP_VALUE), 2)
                trade = await self._connection.create_market_buy_order(
                    'XAUUSD', volume,
                    sl_price if sl_price > 0 else None,
                    tp_price if tp_price > 0 else None,
                    {'comment': comment}
                )
            else:
                entry = bid
                if sl_pips > 0:
                    sl_price = round(entry + (sl_pips * PIP_VALUE), 2)
                if tp_pips > 0:
                    tp_price = round(entry - (tp_pips * PIP_VALUE), 2)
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
            logger.info(f"✅ {direction.upper()} {volume}lot @ {entry} SL={sl_price} TP={tp_price}")
            return result

        except Exception as e:
            result.error = str(e)[:200]
            logger.error(f"Open trade error: {e}")
            return result

    async def open_trade_with_prices(self, direction: str, volume: float,
                                      sl_price: float = 0, tp_price: float = 0,
                                      comment: str = "XAUUSD-Bot") -> TradeResult:
        """Open market order with absolute SL/TP prices."""
        result = TradeResult()
        if not self.is_connected:
            result.error = "Not connected"
            return result

        try:
            if direction.lower() == 'buy':
                trade = await self._connection.create_market_buy_order(
                    'XAUUSD', volume,
                    sl_price if sl_price > 0 else None,
                    tp_price if tp_price > 0 else None,
                    {'comment': comment}
                )
                tick = await self._connection.get_symbol_price('XAUUSD')
                result.price = tick.get('ask', 0)
            else:
                trade = await self._connection.create_market_sell_order(
                    'XAUUSD', volume,
                    sl_price if sl_price > 0 else None,
                    tp_price if tp_price > 0 else None,
                    {'comment': comment}
                )
                tick = await self._connection.get_symbol_price('XAUUSD')
                result.price = tick.get('bid', 0)

            result.success = True
            result.order_id = trade.get('orderId', '')
            result.position_id = trade.get('positionId', '')
            return result

        except Exception as e:
            result.error = str(e)[:200]
            logger.error(f"Trade error: {e}")
            return result

    async def close_position(self, position_id: str) -> bool:
        if not self.is_connected:
            return False
        try:
            await self._connection.close_position(position_id)
            logger.info(f"Closed position {position_id}")
            return True
        except Exception as e:
            logger.error(f"Close error: {e}")
            return False

    async def close_partial(self, position_id: str, volume: float) -> bool:
        """Partially close a position (close specified volume)."""
        if not self.is_connected:
            return False
        try:
            await self._connection.close_position_partially(position_id, volume)
            logger.info(f"Partial close {position_id}: {volume} lot")
            return True
        except Exception as e:
            logger.error(f"Partial close error: {e}")
            return False

    async def close_all_positions(self, symbol: str = "XAUUSD") -> int:
        if not self.is_connected:
            return 0
        try:
            positions = await self.get_positions()
            closed = 0
            for p in positions:
                if p.symbol == symbol or symbol == "":
                    if await self.close_position(p.id):
                        closed += 1
            return closed
        except Exception as e:
            logger.error(f"Close all error: {e}")
            return 0

    async def modify_position(self, position_id: str,
                               sl: float = None, tp: float = None) -> bool:
        if not self.is_connected:
            return False
        try:
            await self._connection.modify_position(position_id, sl, tp)
            return True
        except Exception as e:
            logger.error(f"Modify error: {e}")
            return False

    # ─── History ───

    async def get_trade_history(self, days: int = 7) -> List[Dict]:
        if not self.is_connected:
            return []
        try:
            start = datetime.utcnow() - timedelta(days=days)
            end = datetime.utcnow()
            deals = await self._connection.get_deals_by_time_range(start, end)
            history = []
            for d in deals:
                if d.get('symbol') == 'XAUUSD' and d.get('entryType') in [
                    'DEAL_ENTRY_OUT', 'DEAL_ENTRY_INOUT'
                ]:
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
            logger.error(f"History error: {e}")
            return []

    def get_connection_info(self) -> str:
        """Get formatted connection info for display."""
        if not self.is_connected:
            return "❌ Nie połączono"

        uptime = self.connection_uptime
        h, m = uptime // 3600, (uptime % 3600) // 60

        health = "🟢" if self._health_ok else "🔴"
        t = (
            f"{health} <b>Połączono</b>\n"
            f"  📋 {self._mt_account.platform.upper()} | {self._mt_account.login}\n"
            f"  🏦 {self._mt_account.server}\n"
            f"  ⏱ Uptime: {h}h {m}m\n"
        )
        if self._last_tick:
            t += (
                f"  💰 Bid: ${self._last_tick.bid:.2f} | Ask: ${self._last_tick.ask:.2f}\n"
                f"  📐 Spread: {self._last_tick.spread_pips:.1f} pips\n"
            )
        if self._symbol_spec:
            s = self._symbol_spec
            t += f"  📦 Lot: {s.min_lot}-{s.max_lot} (step {s.lot_step})\n"
        return t


# ─── Singleton ───
_connector = MTConnector()


def get_connector() -> MTConnector:
    return _connector
