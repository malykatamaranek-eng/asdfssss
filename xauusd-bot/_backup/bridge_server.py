"""
MT4/MT5 Bridge Server v1.0
═══════════════════════════
Custom HTTP bridge — EA on user's MetaTrader communicates
with this server. No third-party APIs needed.

Flow:
  EA (MT4/MT5) --HTTP POST--> Bridge Server <--Python--> Telegram Bot

Endpoints:
  POST /api/sync    — EA sends account+positions, gets commands back
  GET  /api/status  — Health check
"""

import json
import time
import os
import logging
import threading
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
from collections import deque

logger = logging.getLogger(__name__)

BRIDGE_PORT = 5555


# ═══════════════════════════════════
#  TRADE COMMAND
# ═══════════════════════════════════

@dataclass
class TradeCommand:
    """A command queued for the EA to execute."""
    cmd_id: str = ""
    action: str = ""          # BUY, SELL, CLOSE, CLOSE_ALL, MODIFY
    symbol: str = "XAUUSD"
    volume: float = 0.01
    sl_pips: float = 0
    tp_pips: float = 0
    sl_price: float = 0
    tp_price: float = 0
    position_id: int = 0      # ticket for CLOSE/MODIFY
    comment: str = ""
    timestamp: float = 0

    def to_dict(self) -> dict:
        return {
            'id': self.cmd_id,
            'action': self.action,
            'symbol': self.symbol,
            'volume': self.volume,
            'sl_pips': self.sl_pips,
            'tp_pips': self.tp_pips,
            'sl_price': self.sl_price,
            'tp_price': self.tp_price,
            'position_id': self.position_id,
            'comment': self.comment,
        }


# ═══════════════════════════════════
#  BRIDGE STATE
# ═══════════════════════════════════

class BridgeState:
    """Shared state between HTTP server and bot connector."""

    def __init__(self):
        self.api_key: str = ""
        self.connected: bool = False
        self.last_heartbeat: float = 0
        self.connection_time: float = 0

        # Account data from EA
        self.account: Dict[str, Any] = {}
        self.positions: List[Dict] = []
        self.tick: Dict[str, Any] = {}
        self.server_name: str = ""
        self.account_name: str = ""
        self.platform: str = ""
        self.login: str = ""

        # Commands
        self.pending_commands: deque = deque(maxlen=50)
        self.command_results: Dict[str, Dict] = {}

        # Threading
        self.lock = threading.Lock()

        # Stats
        self.total_syncs: int = 0
        self.commands_sent: int = 0
        self.commands_completed: int = 0

        # Callbacks
        self._on_connect_callback = None

    def is_alive(self) -> bool:
        """EA connected and sent heartbeat within last 15s."""
        return self.connected and (time.time() - self.last_heartbeat) < 15

    def generate_key(self) -> str:
        """Generate new API key for EA authentication."""
        self.api_key = uuid.uuid4().hex[:12].upper()
        self.connected = False
        self.last_heartbeat = 0
        self.connection_time = 0
        self.total_syncs = 0
        return self.api_key

    def set_on_connect(self, callback):
        self._on_connect_callback = callback

    def queue_command(self, cmd: TradeCommand) -> str:
        """Queue a command for EA. Returns command ID."""
        cmd.cmd_id = uuid.uuid4().hex[:8]
        cmd.timestamp = time.time()
        with self.lock:
            self.pending_commands.append(cmd)
            self.commands_sent += 1
        return cmd.cmd_id

    def get_pending_commands(self) -> List[dict]:
        """Get and clear pending commands."""
        with self.lock:
            cmds = [c.to_dict() for c in self.pending_commands]
            self.pending_commands.clear()
        return cmds

    def store_result(self, cmd_id: str, result: dict):
        """Store command execution result from EA."""
        with self.lock:
            self.command_results[cmd_id] = result
            self.commands_completed += 1

    def get_result(self, cmd_id: str) -> Optional[dict]:
        """Get command result (non-destructive)."""
        with self.lock:
            return self.command_results.get(cmd_id)

    def pop_result(self, cmd_id: str) -> Optional[dict]:
        """Get and remove command result."""
        with self.lock:
            return self.command_results.pop(cmd_id, None)

    def process_heartbeat(self, data: dict):
        """Process EA heartbeat/sync data."""
        was_connected = self.connected

        with self.lock:
            if not self.connected:
                self.connection_time = time.time()
            self.connected = True
            self.last_heartbeat = time.time()
            self.total_syncs += 1

            self.account = data.get('account', {})
            self.positions = data.get('positions', [])
            self.tick = data.get('tick', {})
            self.server_name = data.get('server', '')
            self.account_name = data.get('account_name', '')
            self.platform = data.get('platform', '')
            self.login = str(data.get('login', ''))

            # Process command results from EA
            results = data.get('results', [])
            for r in results:
                cmd_id = r.get('id', '')
                if cmd_id:
                    self.command_results[cmd_id] = r
                    self.commands_completed += 1

        # Fire connect callback (first connection)
        if not was_connected and self.connected and self._on_connect_callback:
            try:
                self._on_connect_callback(self)
            except Exception as e:
                logger.error(f"Connect callback error: {e}")

    @property
    def uptime(self) -> int:
        if not self.connected or self.connection_time == 0:
            return 0
        return int(time.time() - self.connection_time)


# ═══════════════════════════════════
#  GLOBAL STATE
# ═══════════════════════════════════

_bridge_state = BridgeState()


def get_bridge_state() -> BridgeState:
    return _bridge_state


# ═══════════════════════════════════
#  HTTP HANDLER
# ═══════════════════════════════════

class BridgeHandler(BaseHTTPRequestHandler):
    """HTTP request handler for EA communication."""

    def log_message(self, format, *args):
        logger.debug(f"Bridge: {format % args}")

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str, content_type: str = 'text/plain', status: int = 200):
        body = text.encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get('Content-Length', 0))
        return self.rfile.read(length) if length > 0 else b''

    def _check_auth(self) -> bool:
        state = get_bridge_state()
        key = self.headers.get('X-API-Key', '')
        if not key:
            # Also check query param (easier for MQL WebRequest)
            path = self.path
            if '?key=' in path:
                key = path.split('?key=')[-1].split('&')[0]
        return key == state.api_key and state.api_key != ""

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-API-Key')
        self.end_headers()

    def do_GET(self):
        path = self.path.split('?')[0]

        if path == '/api/status':
            state = get_bridge_state()
            # Also include copier status
            try:
                from mt_connector import get_signal_store
                store = get_signal_store()
                copier_alive = store.is_alive
            except Exception:
                copier_alive = False

            self._send_json({
                'ok': True,
                'connected': state.is_alive() or copier_alive,
                'ea_connected': state.is_alive(),
                'copier_connected': copier_alive,
                'syncs': state.total_syncs,
                'uptime': state.uptime,
            })
            return

        # ── COPIER: Poll for trade signals ──
        if path == '/api/signals':
            try:
                from mt_connector import get_signal_store
                store = get_signal_store()
                pending = store.get_pending_signals()
                self._send_json({
                    'ok': True,
                    'signals': pending,
                })
            except Exception as e:
                self._send_json({'ok': False, 'signals': [], 'error': str(e)})
            return

        # ── DOWNLOAD: Copier script ──
        if path == '/download/copier':
            copier_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'xauusd_copier.py')
            try:
                with open(copier_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                body = content.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Disposition', 'attachment; filename="xauusd_copier.py"')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except FileNotFoundError:
                self._send_text('Copier file not found', status=404)
            return

        if path == '/':
            self._send_text('XAUUSD Bridge Server v2.0 — Copier Mode — OK')
            return

        self._send_json({'error': 'Not found'}, 404)

    def do_POST(self):
        path = self.path.split('?')[0]

        # ── EA: Sync (backward compat) ──
        if path == '/api/sync':
            if not self._check_auth():
                self._send_json({'error': 'Unauthorized'}, 401)
                return

            try:
                body = self._read_body()
                data = json.loads(body) if body else {}
            except json.JSONDecodeError:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return

            state = get_bridge_state()
            state.process_heartbeat(data)

            # Return pending commands
            commands = state.get_pending_commands()
            self._send_json({
                'ok': True,
                'commands': commands,
            })
            return

        # ── COPIER: Acknowledge signal execution ──
        if path == '/api/ack':
            try:
                body = self._read_body()
                data = json.loads(body) if body else {}
            except json.JSONDecodeError:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return

            sig_id = data.get('id', '')
            if not sig_id:
                self._send_json({'error': 'Missing signal id'}, 400)
                return

            try:
                from mt_connector import get_signal_store
                store = get_signal_store()
                store.ack_signal(sig_id, data)
                self._send_json({'ok': True})
            except Exception as e:
                self._send_json({'ok': False, 'error': str(e)})
            return

        # ── COPIER: Report account status ──
        if path == '/api/copier-status':
            try:
                body = self._read_body()
                data = json.loads(body) if body else {}
            except json.JSONDecodeError:
                self._send_json({'error': 'Invalid JSON'}, 400)
                return

            try:
                from mt_connector import get_signal_store
                store = get_signal_store()
                store.update_status(data)
                self._send_json({'ok': True})
            except Exception as e:
                self._send_json({'ok': False, 'error': str(e)})
            return

        self._send_json({'error': 'Not found'}, 404)


# ═══════════════════════════════════
#  SERVER MANAGEMENT
# ═══════════════════════════════════

_server: Optional[HTTPServer] = None
_server_thread: Optional[threading.Thread] = None
_tunnel_url: str = ""
_tunnel_process = None


def start_bridge_server(port: int = BRIDGE_PORT) -> str:
    """Start the bridge HTTP server. Returns the server URL."""
    global _server, _server_thread

    if _server is not None:
        logger.info("Bridge server already running")
        return get_server_url(port)

    _server = HTTPServer(('0.0.0.0', port), BridgeHandler)
    _server_thread = threading.Thread(target=_server.serve_forever, daemon=True)
    _server_thread.start()

    # Start Cloudflare tunnel for reliable public access
    _start_cloudflare_tunnel(port)

    url = get_server_url(port)
    logger.info(f"🌐 Bridge server started on port {port}: {url}")
    return url


def stop_bridge_server():
    global _server, _server_thread, _tunnel_process
    if _server:
        _server.shutdown()
        _server = None
        _server_thread = None
        logger.info("Bridge server stopped")
    if _tunnel_process:
        _tunnel_process.terminate()
        _tunnel_process = None


def _start_cloudflare_tunnel(port: int = BRIDGE_PORT):
    """Start a Cloudflare quick tunnel for public access (no auth needed)."""
    global _tunnel_url, _tunnel_process
    import subprocess, re, time as _time

    cloudflared_path = '/tmp/cloudflared'
    if not os.path.isfile(cloudflared_path):
        # Try to download cloudflared
        try:
            logger.info("Downloading cloudflared...")
            subprocess.run(
                ['curl', '-sL',
                 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64',
                 '-o', cloudflared_path],
                timeout=30, capture_output=True
            )
            os.chmod(cloudflared_path, 0o755)
        except Exception as e:
            logger.warning(f"Could not download cloudflared: {e}")
            return

    # Kill any existing cloudflared
    subprocess.run(['pkill', '-f', 'cloudflared'], capture_output=True)
    _time.sleep(1)

    # Start tunnel
    log_file = '/tmp/cf_bridge.log'
    with open(log_file, 'w') as f:
        _tunnel_process = subprocess.Popen(
            [cloudflared_path, 'tunnel', '--url', f'http://localhost:{port}', '--no-autoupdate'],
            stdout=f, stderr=subprocess.STDOUT
        )

    # Wait for URL to appear in logs
    for _ in range(20):
        _time.sleep(1)
        try:
            with open(log_file, 'r') as f:
                content = f.read()
            match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', content)
            if match:
                _tunnel_url = match.group(0)
                logger.info(f"🚇 Cloudflare tunnel: {_tunnel_url}")
                return
        except Exception:
            pass

    logger.warning("Cloudflare tunnel did not start in time, using Codespaces URL")


def get_server_url(port: int = BRIDGE_PORT) -> str:
    """Get the public URL for the bridge server."""
    global _tunnel_url

    # Prefer Cloudflare tunnel URL (works with MT5 WebRequest)
    if _tunnel_url:
        return _tunnel_url

    # Codespaces URL (fallback — may not work with MT5)
    codespace_name = os.environ.get('CODESPACE_NAME', '')
    github_domain = os.environ.get(
        'GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN', 'app.github.dev'
    )
    if codespace_name:
        return f"https://{codespace_name}-{port}.{github_domain}"
    # Fallback — local/VPS
    return f"http://localhost:{port}"


def make_port_public(port: int = BRIDGE_PORT):
    """Make the bridge port public (now handled by Cloudflare tunnel)."""
    pass  # Cloudflare tunnel handles this automatically
