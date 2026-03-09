"""
Bridge Server v2.0 — HTTP bridge between Bot and Copier
═══════════════════════════════════════════════════════
Bot queues signals → Bridge serves them → Copier executes on MT5

Endpoints:
  GET  /api/status         — Health check
  GET  /api/signals        — Copier polls for pending signals
  POST /api/ack            — Copier acknowledges signal execution
  POST /api/copier-status  — Copier reports account/positions
  GET  /download/copier    — Download copier script
"""

import json
import time
import os
import re
import logging
import threading
import subprocess
import uuid
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, List, Optional, Any
from collections import deque

logger = logging.getLogger(__name__)

BRIDGE_PORT = 5555


# ═══════════════════════════════════
#  SIGNAL STORE
# ═══════════════════════════════════

class SignalStore:
    """Thread-safe store for trade signals and copier status."""

    def __init__(self):
        self._signals: List[Dict] = []
        self._acked: Dict[str, Dict] = {}
        self._copier_status: Dict[str, Any] = {}
        self._copier_positions: List[Dict] = []
        self._last_status_time: float = 0
        self._connected: bool = False
        self._lock = threading.Lock()

    def add_signal(self, signal: Dict) -> str:
        sig_id = signal.get('id', uuid.uuid4().hex[:10])
        signal['id'] = sig_id
        signal['timestamp'] = time.time()
        with self._lock:
            self._signals.append(signal)
            if len(self._signals) > 50:
                self._signals = self._signals[-50:]
        logger.info(f"📤 Signal queued: {signal.get('action')} {sig_id}")
        return sig_id

    def get_pending_signals(self) -> List[Dict]:
        with self._lock:
            acked_ids = set(self._acked.keys())
            now = time.time()
            return [s for s in self._signals
                    if s['id'] not in acked_ids and now - s.get('timestamp', 0) < 60]

    def ack_signal(self, sig_id: str, result: Dict):
        with self._lock:
            self._acked[sig_id] = {**result, 'acked_at': time.time()}
        logger.info(f"✅ Signal acked: {sig_id}")

    def get_ack(self, sig_id: str, timeout: float = 15) -> Optional[Dict]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if sig_id in self._acked:
                    return self._acked[sig_id]
            time.sleep(0.5)
        return None

    def update_status(self, status: Dict):
        with self._lock:
            self._copier_status = status
            self._copier_positions = status.get('positions', [])
            self._last_status_time = time.time()
            self._connected = status.get('connected', False)

    @property
    def is_alive(self) -> bool:
        return self._connected and (time.time() - self._last_status_time) < 30

    @property
    def copier_status(self) -> Dict:
        with self._lock:
            return dict(self._copier_status)

    @property
    def copier_positions(self) -> List[Dict]:
        with self._lock:
            return list(self._copier_positions)

    def clear_old(self):
        cutoff = time.time() - 300
        with self._lock:
            self._signals = [s for s in self._signals if s.get('timestamp', 0) > cutoff]
            old = [k for k, v in self._acked.items() if v.get('acked_at', 0) < cutoff]
            for k in old:
                del self._acked[k]


_store = SignalStore()

def get_signal_store() -> SignalStore:
    return _store


# ═══════════════════════════════════
#  HTTP HANDLER
# ═══════════════════════════════════

class BridgeHandler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        pass  # suppress default logging

    def _send_json(self, data: dict, status: int = 200):
        body = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get('Content-Length', 0))
        return self.rfile.read(length) if length > 0 else b''

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        path = self.path.split('?')[0]

        if path == '/api/status':
            store = get_signal_store()
            self._send_json({
                'ok': True,
                'copier_connected': store.is_alive,
                'uptime': int(time.time() - store._last_status_time) if store.is_alive else 0,
            })
            return

        if path == '/api/signals':
            store = get_signal_store()
            self._send_json({
                'ok': True,
                'signals': store.get_pending_signals(),
            })
            return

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
                self._send_json({'error': 'File not found'}, 404)
            return

        if path == '/':
            body = b'XAUUSD Bridge v2.0 OK'
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self._send_json({'error': 'Not found'}, 404)

    def do_POST(self):
        path = self.path.split('?')[0]
        body = b''
        length = int(self.headers.get('Content-Length', 0))
        if length > 0:
            body = self.rfile.read(length)

        if path == '/api/ack':
            try:
                data = json.loads(body) if body else {}
            except Exception:
                self._send_json({'error': 'Bad JSON'}, 400)
                return
            sig_id = data.get('id', '')
            if not sig_id:
                self._send_json({'error': 'Missing id'}, 400)
                return
            get_signal_store().ack_signal(sig_id, data)
            self._send_json({'ok': True})
            return

        if path == '/api/copier-status':
            try:
                data = json.loads(body) if body else {}
            except Exception:
                self._send_json({'error': 'Bad JSON'}, 400)
                return
            get_signal_store().update_status(data)
            self._send_json({'ok': True})
            return

        self._send_json({'error': 'Not found'}, 404)


# ═══════════════════════════════════
#  SERVER + TUNNEL
# ═══════════════════════════════════

_server: Optional[HTTPServer] = None
_server_thread: Optional[threading.Thread] = None
_tunnel_url: str = ""
_tunnel_process = None


def is_port_in_use(port: int) -> bool:
    """Check if port is already in use."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('localhost', port)) == 0


def start_bridge_server(port: int = BRIDGE_PORT) -> str:
    global _server, _server_thread, _tunnel_url
    
    # Już uruchomiony w tym procesie
    if _server is not None:
        return get_server_url(port)
    
    # Port zajęty przez inny proces - użyj istniejącego
    if is_port_in_use(port):
        logger.info(f"🌐 Bridge already running on port {port}")
        # Pobierz URL z istniejącego bridge'a
        try:
            import requests
            resp = requests.get(f'http://localhost:{port}/api/status', timeout=2)
            if resp.ok:
                # Bridge działa, pobierz tunnel URL z logów cloudflare
                try:
                    with open('/tmp/cf_bridge.log', 'r') as f:
                        content = f.read()
                    match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', content)
                    if match:
                        _tunnel_url = match.group(0)
                except Exception:
                    pass
                return get_server_url(port)
        except Exception:
            pass
        return get_server_url(port)

    _server = HTTPServer(('0.0.0.0', port), BridgeHandler)
    _server_thread = threading.Thread(target=_server.serve_forever, daemon=True)
    _server_thread.start()
    logger.info(f"🌐 Bridge HTTP server on port {port}")

    _start_cloudflare_tunnel(port)

    url = get_server_url(port)
    logger.info(f"🌐 Bridge URL: {url}")
    return url


def stop_bridge_server():
    global _server, _server_thread, _tunnel_process
    if _server:
        _server.shutdown()
        _server = None
        _server_thread = None
    if _tunnel_process:
        _tunnel_process.terminate()
        _tunnel_process = None


def _start_cloudflare_tunnel(port: int = BRIDGE_PORT):
    global _tunnel_url, _tunnel_process

    cloudflared_path = '/tmp/cloudflared'
    if not os.path.isfile(cloudflared_path):
        try:
            logger.info("Downloading cloudflared...")
            subprocess.run(
                ['curl', '-sL',
                 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64',
                 '-o', cloudflared_path],
                timeout=60, capture_output=True
            )
            os.chmod(cloudflared_path, 0o755)
        except Exception as e:
            logger.warning(f"Could not download cloudflared: {e}")
            return

    subprocess.run(['pkill', '-f', 'cloudflared'], capture_output=True)
    time.sleep(1)

    log_file = '/tmp/cf_bridge.log'
    with open(log_file, 'w') as f:
        _tunnel_process = subprocess.Popen(
            [cloudflared_path, 'tunnel', '--url', f'http://localhost:{port}', '--no-autoupdate'],
            stdout=f, stderr=subprocess.STDOUT
        )

    for _ in range(20):
        time.sleep(1)
        try:
            with open(log_file, 'r') as f:
                content = f.read()
            match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com', content)
            if match:
                _tunnel_url = match.group(0)
                logger.info(f"🚇 Tunnel: {_tunnel_url}")
                return
        except Exception:
            pass
    logger.warning("Cloudflare tunnel did not start in time")


def get_server_url(port: int = BRIDGE_PORT) -> str:
    global _tunnel_url
    if _tunnel_url:
        return _tunnel_url
    codespace_name = os.environ.get('CODESPACE_NAME', '')
    github_domain = os.environ.get('GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN', 'app.github.dev')
    if codespace_name:
        return f"https://{codespace_name}-{port}.{github_domain}"
    return f"http://localhost:{port}"


# ═══════════════════════════════════
#  MAIN
# ═══════════════════════════════════

if __name__ == "__main__":
    import sys
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    
    url = start_bridge_server()
    print(f"\n{'='*60}")
    print(f"🌐 BRIDGE SERVER RUNNING")
    print(f"{'='*60}")
    print(f"Local:  http://localhost:{BRIDGE_PORT}")
    print(f"Public: {url}")
    print(f"{'='*60}")
    print(f"Copier URL: {url}/download/copier")
    print(f"{'='*60}\n")
    
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        print("\n🛑 Bridge stopped")
        stop_bridge_server()
        sys.exit(0)
