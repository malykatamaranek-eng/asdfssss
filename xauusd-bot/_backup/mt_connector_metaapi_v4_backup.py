"""
MetaTrader 4/5 Connector v4.0 — MetaApi REST API (Direct)
══════════════════════════════════════════════════════════
Zero SDK — pure HTTP calls to MetaApi Cloud.

Flow:
  1. User provides MetaApi token + MT credentials in Telegram
  2. Bot provisions account via REST API
  3. Bot deploys & waits for connection
  4. Trading via REST RPC calls

Supports:
 • MT4 and MT5 (any broker)
 • Full trading: market orders, SL/TP, modify, close
 • Real-time positions & account info
 • Auto-reconnect
 • FTMO / prop firms compatible
"""

import asyncio
import aiohttp
import json
import logging
import time
import os
from typing import Optional, Dict, List, Any
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

PIP_VALUE = 0.1  # XAUUSD: 1 pip = $0.10 price move

# MetaApi REST endpoints
PROVISIONING_API = "https://mt-provisioning-api-v1.agiliumtrade.agiliumtrade.ai"
CLIENT_API_TPL = "https://mt-client-api-v1.{region}.agiliumtrade.agiliumtrade.ai"

# Persistent credentials file
CREDS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.mt_credentials.json')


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
    type: str = ""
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
#  META API HTTP CLIENT
# ═══════════════════════════════════

class MetaApiClient:
    """Low-level async HTTP client for MetaApi REST endpoints."""

    def __init__(self, token: str = ""):
        self.token = token
        self._session: Optional[aiohttp.ClientSession] = None

    def _headers(self) -> dict:
        return {
            "Content-Type": "application/json",
            "auth-token": self.token,
        }

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=30)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    # ── Provisioning API ──

    async def create_account(self, login: str, password: str, server: str,
                              platform: str, name: str = "XAUUSD-Bot") -> Optional[dict]:
        """Create a MetaTrader account in MetaApi."""
        session = await self._get_session()
        url = f"{PROVISIONING_API}/users/current/accounts"
        body = {
            "name": name,
            "type": "cloud",
            "login": login,
            "password": password,
            "server": server,
            "platform": platform.lower(),
            "magic": 0,
            "quoteStreamingIntervalInSeconds": 2.5,
            "reliability": "regular",
        }
        try:
            async with session.post(url, json=body, headers=self._headers()) as resp:
                data = await resp.json()
                if resp.status in (200, 201):
                    logger.info(f"✅ Account created: {data.get('id')}")
                    return data
                else:
                    logger.error(f"❌ Create account failed ({resp.status}): {data}")
                    return {"error": data.get("message", str(data)), "status": resp.status}
        except Exception as e:
            logger.error(f"❌ Create account exception: {e}")
            return {"error": str(e)}

    async def deploy_account(self, account_id: str) -> bool:
        """Deploy (start) a MetaApi account."""
        session = await self._get_session()
        url = f"{PROVISIONING_API}/users/current/accounts/{account_id}/deploy"
        try:
            async with session.post(url, headers=self._headers()) as resp:
                if resp.status in (200, 204):
                    logger.info(f"✅ Account {account_id} deployed")
                    return True
                else:
                    data = await resp.text()
                    logger.error(f"❌ Deploy failed ({resp.status}): {data}")
                    return False
        except Exception as e:
            logger.error(f"❌ Deploy exception: {e}")
            return False

    async def get_account(self, account_id: str) -> Optional[dict]:
        """Get account status/details."""
        session = await self._get_session()
        url = f"{PROVISIONING_API}/users/current/accounts/{account_id}"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                return None
        except Exception:
            return None

    async def wait_connected(self, account_id: str, timeout: int = 120) -> bool:
        """Wait for account to reach CONNECTED state."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            acct = await self.get_account(account_id)
            if acct:
                state = acct.get("state", "")
                conn_status = acct.get("connectionStatus", "")
                logger.debug(f"Account state: {state}, connection: {conn_status}")
                if state == "DEPLOYED" and conn_status == "CONNECTED":
                    return True
                if state == "DEPLOY_FAILED":
                    logger.error("Account deploy failed")
                    return False
            await asyncio.sleep(3)
        return False

    async def undeploy_account(self, account_id: str) -> bool:
        """Undeploy (stop) a MetaApi account."""
        session = await self._get_session()
        url = f"{PROVISIONING_API}/users/current/accounts/{account_id}/undeploy"
        try:
            async with session.post(url, headers=self._headers()) as resp:
                return resp.status in (200, 204)
        except Exception:
            return False

    async def remove_account(self, account_id: str) -> bool:
        """Remove a MetaApi account entirely."""
        session = await self._get_session()
        url = f"{PROVISIONING_API}/users/current/accounts/{account_id}"
        try:
            async with session.delete(url, headers=self._headers()) as resp:
                return resp.status in (200, 204)
        except Exception:
            return False

    async def list_accounts(self) -> List[dict]:
        """List all MetaApi accounts."""
        session = await self._get_session()
        url = f"{PROVISIONING_API}/users/current/accounts"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                return []
        except Exception:
            return []

    # ── Client/RPC API ──

    def _client_url(self, account_id: str, region: str = "vint-hill") -> str:
        base = CLIENT_API_TPL.format(region=region)
        return f"{base}/users/current/accounts/{account_id}"

    async def get_account_information(self, account_id: str, region: str = "vint-hill") -> Optional[dict]:
        """Get real-time account info (balance, equity, etc.)."""
        session = await self._get_session()
        url = f"{self._client_url(account_id, region)}/account-information"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                logger.warning(f"Account info failed ({resp.status})")
                return None
        except Exception as e:
            logger.warning(f"Account info exception: {e}")
            return None

    async def get_positions(self, account_id: str, region: str = "vint-hill") -> List[dict]:
        """Get open positions."""
        session = await self._get_session()
        url = f"{self._client_url(account_id, region)}/positions"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                return []
        except Exception:
            return []

    async def get_symbol_price(self, account_id: str, symbol: str = "XAUUSD",
                                region: str = "vint-hill") -> Optional[dict]:
        """Get current symbol price (bid/ask/spread)."""
        session = await self._get_session()
        url = f"{self._client_url(account_id, region)}/symbols/{symbol}/current-price"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                return None
        except Exception:
            return None

    async def trade(self, account_id: str, trade_data: dict,
                    region: str = "vint-hill") -> Optional[dict]:
        """Execute a trade command."""
        session = await self._get_session()
        url = f"{self._client_url(account_id, region)}/trade"
        try:
            async with session.post(url, json=trade_data, headers=self._headers()) as resp:
                data = await resp.json()
                if resp.status == 200:
                    return data
                else:
                    logger.error(f"Trade failed ({resp.status}): {data}")
                    return {"error": data.get("message", str(data))}
        except Exception as e:
            logger.error(f"Trade exception: {e}")
            return {"error": str(e)}

    async def get_symbol_specification(self, account_id: str, symbol: str = "XAUUSD",
                                        region: str = "vint-hill") -> Optional[dict]:
        """Get symbol specification."""
        session = await self._get_session()
        url = f"{self._client_url(account_id, region)}/symbols/{symbol}/specification"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                return None
        except Exception:
            return None

    async def get_history_orders(self, account_id: str, start_time: str,
                                  region: str = "vint-hill") -> List[dict]:
        """Get history orders."""
        session = await self._get_session()
        end_time = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime())
        url = f"{self._client_url(account_id, region)}/history-orders/time/{start_time}/{end_time}"
        try:
            async with session.get(url, headers=self._headers()) as resp:
                if resp.status == 200:
                    return await resp.json()
                return []
        except Exception:
            return []


# ═══════════════════════════════════
#  MT CONNECTOR (high-level)
# ═══════════════════════════════════

class MTConnector:
    """
    MetaTrader 4/5 connector via MetaApi Cloud REST API.
    User provides credentials → bot auto-connects → full trading.
    """

    def __init__(self):
        self._api = MetaApiClient()
        self._account_id: str = ""
        self._region: str = "vint-hill"
        self._connected: bool = False
        self._last_error: str = ""
        self._connect_time: float = 0
        self._symbol_spec: Optional[SymbolSpec] = None
        self._cached_account_info: Optional[dict] = None
        self._cached_positions: List[dict] = []
        self._cache_time: float = 0

        # Credentials (saved)
        self._token: str = ""
        self._login: str = ""
        self._server: str = ""
        self._platform: str = ""

        # Try to load saved credentials
        self._load_credentials()

    # ─── Credential Management ───

    def _load_credentials(self):
        """Load saved credentials if available."""
        try:
            if os.path.exists(CREDS_FILE):
                with open(CREDS_FILE, 'r') as f:
                    data = json.load(f)
                self._token = data.get('token', '')
                self._account_id = data.get('account_id', '')
                self._region = data.get('region', 'vint-hill')
                self._login = data.get('login', '')
                self._server = data.get('server', '')
                self._platform = data.get('platform', '')
                if self._token:
                    self._api.token = self._token
                    logger.info(f"📂 Loaded saved credentials (login: {self._login})")
        except Exception as e:
            logger.warning(f"Could not load credentials: {e}")

    def _save_credentials(self):
        """Save credentials for auto-reconnect."""
        try:
            data = {
                'token': self._token,
                'account_id': self._account_id,
                'region': self._region,
                'login': self._login,
                'server': self._server,
                'platform': self._platform,
            }
            with open(CREDS_FILE, 'w') as f:
                json.dump(data, f)
            logger.info("💾 Credentials saved")
        except Exception as e:
            logger.warning(f"Could not save credentials: {e}")

    # ─── Properties ───

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def connection_uptime(self) -> int:
        if not self._connected or self._connect_time == 0:
            return 0
        return int(time.time() - self._connect_time)

    @property
    def last_tick(self) -> Optional[TickData]:
        return None

    @property
    def has_credentials(self) -> bool:
        return bool(self._token and self._account_id)

    # ─── Connection ───

    async def connect(self, token: str, login: str, password: str,
                      server: str, platform: str = "mt5") -> str:
        """
        Connect to MetaTrader account via MetaApi.
        Returns status message (HTML).
        """
        self._last_error = ""
        self._token = token
        self._login = login
        self._server = server
        self._platform = platform.lower()
        self._api.token = token

        logger.info(f"🔌 Connecting to {platform.upper()} {server} (login: {login})...")

        # Check if we already have an account for this login
        existing = await self._find_existing_account(login, server)
        if existing:
            self._account_id = existing['id']
            self._region = existing.get('region', 'vint-hill')
            logger.info(f"♻️ Found existing account: {self._account_id}")

            state = existing.get('state', '')
            if state != 'DEPLOYED':
                deployed = await self._api.deploy_account(self._account_id)
                if not deployed:
                    self._last_error = "Nie udało się uruchomić konta"
                    return f"❌ {self._last_error}"
        else:
            # Create new account
            result = await self._api.create_account(
                login=login,
                password=password,
                server=server,
                platform=self._platform,
                name=f"XAUUSD-Bot-{login}",
            )

            if not result or 'error' in result:
                err = result.get('error', 'Unknown error') if result else 'No response'
                self._last_error = str(err)
                return f"❌ {self._last_error}"

            self._account_id = result['id']
            self._region = result.get('region', 'vint-hill')
            logger.info(f"📝 Account created: {self._account_id}")

            # Deploy
            deployed = await self._api.deploy_account(self._account_id)
            if not deployed:
                self._last_error = "Deploy failed"
                return f"❌ Nie udało się uruchomić konta"

        # Wait for connection
        logger.info("⏳ Waiting for MT connection...")
        connected = await self._api.wait_connected(self._account_id, timeout=120)

        if connected:
            self._connected = True
            self._connect_time = time.time()
            self._save_credentials()

            info = await self._api.get_account_information(self._account_id, self._region)
            name = info.get('name', login) if info else login

            msg = (
                f"✅ <b>POŁĄCZONO Z METATRADER!</b>\n\n"
                f"  👤 {name}\n"
                f"  🏦 {server}\n"
                f"  📋 {platform.upper()} | Login: {login}\n"
            )
            if info:
                msg += (
                    f"  💰 Balans: <b>${info.get('balance', 0):,.2f}</b>\n"
                    f"  📊 Equity: <b>${info.get('equity', 0):,.2f}</b>\n"
                    f"  ⚙️ Leverage: 1:{info.get('leverage', 0)}\n"
                )
            msg += "\n  🎉 Możesz włączyć auto-trading!"
            return msg
        else:
            self._last_error = "Timeout — MT nie połączył się w 120s"
            return (
                "❌ <b>Nie udało się połączyć</b>\n\n"
                "Sprawdź:\n"
                "  • Login i hasło poprawne?\n"
                "  • Nazwa serwera brokerska poprawna?\n"
                "  • Konto aktywne u brokera?\n"
                "  • Hasło inwestora, nie główne?"
            )

    async def auto_reconnect(self) -> bool:
        """Try to reconnect using saved credentials."""
        if not self._token or not self._account_id:
            return False

        self._api.token = self._token
        logger.info(f"🔄 Auto-reconnecting (account: {self._account_id})...")

        acct = await self._api.get_account(self._account_id)
        if not acct:
            return False

        state = acct.get('state', '')
        conn = acct.get('connectionStatus', '')

        if state == 'DEPLOYED' and conn == 'CONNECTED':
            self._connected = True
            self._connect_time = time.time()
            self._region = acct.get('region', self._region)
            logger.info("✅ Auto-reconnected!")
            return True

        if state != 'DEPLOYED':
            await self._api.deploy_account(self._account_id)

        connected = await self._api.wait_connected(self._account_id, timeout=60)
        if connected:
            self._connected = True
            self._connect_time = time.time()
            logger.info("✅ Auto-reconnected!")
            return True

        return False

    async def disconnect(self):
        """Disconnect from MetaTrader account."""
        self._connected = False
        self._connect_time = 0
        if self._account_id:
            await self._api.undeploy_account(self._account_id)
        logger.info("🔌 Disconnected")

    async def health_check(self) -> bool:
        """Check if connection is still alive."""
        if not self._connected or not self._account_id:
            return False

        acct = await self._api.get_account(self._account_id)
        if acct and acct.get('connectionStatus') == 'CONNECTED':
            return True

        self._connected = False
        return await self.auto_reconnect()

    async def _find_existing_account(self, login: str, server: str) -> Optional[dict]:
        """Find existing MetaApi account for this login/server."""
        accounts = await self._api.list_accounts()
        for acct in accounts:
            if str(acct.get('login', '')) == str(login) and acct.get('server', '') == server:
                return acct
        return None

    # ─── Setup (compatibility) ───

    def setup_connection(self) -> tuple:
        return ("metaapi", "")

    # ─── Cache ───

    async def _refresh_cache(self, force: bool = False):
        """Refresh cached account info and positions."""
        if not self._connected:
            return
        now = time.time()
        if not force and (now - self._cache_time) < 3:
            return

        try:
            info, positions = await asyncio.gather(
                self._api.get_account_information(self._account_id, self._region),
                self._api.get_positions(self._account_id, self._region),
                return_exceptions=True,
            )
            if isinstance(info, dict):
                self._cached_account_info = info
            if isinstance(positions, list):
                self._cached_positions = positions
            self._cache_time = now
        except Exception as e:
            logger.warning(f"Cache refresh error: {e}")

    # ─── Symbol Spec ───

    def get_symbol_spec(self) -> SymbolSpec:
        if self._symbol_spec:
            return self._symbol_spec
        return SymbolSpec()

    async def fetch_symbol_spec(self) -> SymbolSpec:
        """Fetch real symbol specification from broker."""
        if not self._connected:
            return SymbolSpec()

        data = await self._api.get_symbol_specification(self._account_id, "XAUUSD", self._region)
        if data:
            self._symbol_spec = SymbolSpec(
                symbol=data.get('symbol', 'XAUUSD'),
                min_lot=data.get('minVolume', 0.01),
                max_lot=data.get('maxVolume', 100.0),
                lot_step=data.get('volumeStep', 0.01),
                tick_size=data.get('tickSize', 0.01),
                digits=data.get('digits', 2),
                spread=0,
            )
        return self.get_symbol_spec()

    # ─── Account Info ───

    async def get_account_info(self) -> AccountInfo:
        info = AccountInfo()
        if not self._connected:
            return info

        await self._refresh_cache()
        data = self._cached_account_info
        if not data:
            return info

        info.balance = data.get('balance', 0)
        info.equity = data.get('equity', 0)
        info.margin = data.get('margin', 0)
        info.free_margin = data.get('freeMargin', data.get('free_margin', 0))
        info.profit = data.get('profit', 0)
        info.currency = data.get('currency', 'USD')
        info.leverage = data.get('leverage', 0)
        info.name = data.get('name', self._login)
        info.server = self._server
        info.platform = self._platform
        info.connected = True

        if info.margin > 0:
            info.margin_level = (info.equity / info.margin) * 100

        return info

    # ─── Positions ───

    async def get_positions(self) -> List[Position]:
        if not self._connected:
            return []

        await self._refresh_cache()
        result = []

        for p in self._cached_positions:
            pos_type = 'buy' if p.get('type') in ('POSITION_TYPE_BUY', 'buy', 'BUY') else 'sell'

            pos = Position(
                id=str(p.get('id', p.get('ticket', ''))),
                symbol=p.get('symbol', ''),
                type=pos_type,
                volume=p.get('volume', 0),
                open_price=p.get('openPrice', p.get('open_price', 0)),
                current_price=p.get('currentPrice', p.get('current_price', 0)),
                profit=p.get('profit', 0),
                sl=p.get('stopLoss', p.get('sl', 0)),
                tp=p.get('takeProfit', p.get('tp', 0)),
                open_time=p.get('time', ''),
                swap=p.get('swap', 0),
                commission=p.get('commission', 0),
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
        """Get current XAUUSD bid/ask/spread."""
        if not self._connected:
            return {}

        data = await self._api.get_symbol_price(self._account_id, "XAUUSD", self._region)
        if data:
            bid = data.get('bid', 0)
            ask = data.get('ask', 0)
            spread = (ask - bid) / PIP_VALUE if bid and ask else 0
            return {'bid': bid, 'ask': ask, 'spread': round(spread, 1)}
        return {}

    # ─── Trading ───

    async def open_trade(self, direction: str, volume: float,
                         sl_pips: float = 0, tp_pips: float = 0,
                         comment: str = "XAUUSD-Bot") -> TradeResult:
        """Open market order with SL/TP in pips."""
        result = TradeResult()

        if not self._connected:
            result.error = "Nie połączono z MT"
            return result

        price_data = await self.get_xauusd_price()
        if not price_data:
            result.error = "Nie mogę pobrać ceny"
            return result

        action_type = "ORDER_TYPE_BUY" if direction.lower() == "buy" else "ORDER_TYPE_SELL"

        trade_data = {
            "actionType": action_type,
            "symbol": "XAUUSD",
            "volume": volume,
            "comment": comment,
        }

        if direction.lower() == "buy":
            if sl_pips > 0:
                trade_data["stopLoss"] = round(price_data['bid'] - sl_pips * PIP_VALUE, 2)
            if tp_pips > 0:
                trade_data["takeProfit"] = round(price_data['ask'] + tp_pips * PIP_VALUE, 2)
        else:
            if sl_pips > 0:
                trade_data["stopLoss"] = round(price_data['ask'] + sl_pips * PIP_VALUE, 2)
            if tp_pips > 0:
                trade_data["takeProfit"] = round(price_data['bid'] - tp_pips * PIP_VALUE, 2)

        logger.info(f"📤 {direction.upper()} {volume}lot XAUUSD")

        response = await self._api.trade(self._account_id, trade_data, self._region)

        if response and 'error' not in response:
            result.success = True
            result.order_id = str(response.get('orderId', response.get('positionId', '')))
            result.position_id = str(response.get('positionId', result.order_id))
            result.price = response.get('openPrice', 0)
            if not result.price:
                result.price = price_data.get('ask' if direction.lower() == 'buy' else 'bid', 0)
            logger.info(f"✅ {direction.upper()} #{result.order_id} @ {result.price}")
        else:
            result.error = response.get('error', 'Unknown error') if response else 'No response'
            logger.error(f"❌ {direction.upper()} failed: {result.error}")

        return result

    async def open_trade_with_prices(self, direction: str, volume: float,
                                      sl_price: float = 0, tp_price: float = 0,
                                      comment: str = "XAUUSD-Bot") -> TradeResult:
        """Open market order with absolute SL/TP prices."""
        result = TradeResult()

        if not self._connected:
            result.error = "Nie połączono z MT"
            return result

        action_type = "ORDER_TYPE_BUY" if direction.lower() == "buy" else "ORDER_TYPE_SELL"

        trade_data = {
            "actionType": action_type,
            "symbol": "XAUUSD",
            "volume": volume,
            "comment": comment,
        }
        if sl_price > 0:
            trade_data["stopLoss"] = round(sl_price, 2)
        if tp_price > 0:
            trade_data["takeProfit"] = round(tp_price, 2)

        response = await self._api.trade(self._account_id, trade_data, self._region)

        if response and 'error' not in response:
            result.success = True
            result.order_id = str(response.get('orderId', response.get('positionId', '')))
            result.position_id = str(response.get('positionId', result.order_id))
            result.price = response.get('openPrice', 0)
        else:
            result.error = response.get('error', 'Unknown') if response else 'No response'

        return result

    async def close_position(self, position_id: str) -> bool:
        """Close a single position."""
        if not self._connected:
            return False

        trade_data = {
            "actionType": "POSITION_CLOSE_ID",
            "positionId": position_id,
        }

        response = await self._api.trade(self._account_id, trade_data, self._region)
        if response and 'error' not in response:
            logger.info(f"✅ Closed #{position_id}")
            return True
        else:
            err = response.get('error', 'Unknown') if response else 'Timeout'
            logger.error(f"❌ Close #{position_id} failed: {err}")
            return False

    async def close_partial(self, position_id: str, volume: float) -> bool:
        """Partially close a position."""
        if not self._connected:
            return False

        trade_data = {
            "actionType": "POSITION_CLOSE_ID",
            "positionId": position_id,
            "volume": volume,
        }

        response = await self._api.trade(self._account_id, trade_data, self._region)
        return bool(response and 'error' not in response)

    async def close_all_positions(self, symbol: str = "XAUUSD") -> int:
        """Close all positions for symbol."""
        if not self._connected:
            return 0

        positions = await self.get_positions()
        xauusd = [p for p in positions if p.symbol == symbol]
        closed = 0
        for pos in xauusd:
            if await self.close_position(pos.id):
                closed += 1
        return closed

    async def modify_position(self, position_id: str,
                               sl: float = None, tp: float = None) -> bool:
        """Modify SL/TP of a position."""
        if not self._connected:
            return False

        trade_data = {
            "actionType": "POSITION_MODIFY",
            "positionId": position_id,
        }
        if sl is not None and sl > 0:
            trade_data["stopLoss"] = round(sl, 2)
        if tp is not None and tp > 0:
            trade_data["takeProfit"] = round(tp, 2)

        response = await self._api.trade(self._account_id, trade_data, self._region)
        if response and 'error' not in response:
            logger.info(f"✅ Modified #{position_id}")
            return True
        return False

    # ─── History ───

    async def get_trade_history(self, days: int = 7) -> List[Dict]:
        if not self._connected:
            return []
        from datetime import datetime, timedelta
        start = (datetime.utcnow() - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        return await self._api.get_history_orders(self._account_id, start, self._region)

    # ─── Connection Info ───

    def get_connection_info(self) -> str:
        if not self._connected:
            if self._token and self._account_id:
                return "🟡 <b>Konto zapisane — rozłączono</b>\n  Użyj 🔄 Reconnect"
            return "❌ Nie połączono — kliknij 🔑 Podłącz MT4/MT5"

        uptime = self.connection_uptime
        h, m = uptime // 3600, (uptime % 3600) // 60

        return (
            f"🟢 <b>Połączono — MetaApi Cloud</b>\n"
            f"  📋 {self._platform.upper()} | Login: {self._login}\n"
            f"  🏦 {self._server}\n"
            f"  ⏱ Uptime: {h}h {m:02d}m\n"
            f"  ☁️ Region: {self._region}\n"
        )


# ─── Singleton ───
_connector = MTConnector()


def get_connector() -> MTConnector:
    return _connector
