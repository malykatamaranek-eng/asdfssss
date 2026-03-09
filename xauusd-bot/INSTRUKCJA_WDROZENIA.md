# 🤖 XAUUSD Bot — Instrukcja Wdrożenia

## 📋 Wymagania

### Na serwerze (bot + bridge):
- Python 3.10+
- Linux/Windows VPS (np. DigitalOcean, Hetzner, OVH)
- Token bota Telegram

### Na PC użytkownika (copier):
- Windows 10/11
- Python 3.10+
- MetaTrader 5

---

## 🚀 SZYBKI START (5 minut)

### 1. Utwórz bota Telegram

1. Otwórz [@BotFather](https://t.me/BotFather) na Telegramie
2. Wyślij `/newbot`
3. Podaj nazwę bota (np. "XAUUSD Signal Bot")
4. Podaj username (np. "xauusd_signal_bot")
5. **Zapisz TOKEN** — będzie wyglądał tak: `1234567890:ABCdefGHIjklMNOpqrsTUVwxyz`

### 2. Sklonuj repozytorium

```bash
git clone <twoje-repo> xauusd-bot
cd xauusd-bot
```

### 3. Zainstaluj biblioteki

```bash
pip install -r requirements.txt
```

### 4. Skonfiguruj token

Otwórz `bot.py` i znajdź linię:
```python
BOT_TOKEN = "TWOJ_TOKEN_TUTAJ"
```

Lub ustaw zmienną środowiskową:
```bash
export BOT_TOKEN="1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
```

### 5. Uruchom bota

```bash
python bot.py
```

---

## 🖥️ HOSTING NA VPS (produkcja)

### Opcja A: Screen (proste)

```bash
# Zainstaluj screen
sudo apt install screen

# Uruchom bridge w screen
screen -S bridge
python bridge_server.py
# Ctrl+A, D (odłącz)

# Uruchom bota w screen
screen -S bot
python bot.py
# Ctrl+A, D (odłącz)

# Powrót do sesji
screen -r bot
screen -r bridge
```

### Opcja B: Systemd (zalecane)

1. Utwórz service dla bridge:
```bash
sudo nano /etc/systemd/system/xauusd-bridge.service
```

```ini
[Unit]
Description=XAUUSD Bridge Server
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/xauusd-bot
ExecStart=/usr/bin/python3 bridge_server.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

2. Utwórz service dla bota:
```bash
sudo nano /etc/systemd/system/xauusd-bot.service
```

```ini
[Unit]
Description=XAUUSD Telegram Bot
After=network.target xauusd-bridge.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/xauusd-bot
Environment="BOT_TOKEN=TWOJ_TOKEN_TUTAJ"
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

3. Włącz i uruchom:
```bash
sudo systemctl daemon-reload
sudo systemctl enable xauusd-bridge xauusd-bot
sudo systemctl start xauusd-bridge
sudo systemctl start xauusd-bot

# Sprawdź status
sudo systemctl status xauusd-bot
sudo journalctl -u xauusd-bot -f  # logi
```

---

## 🌐 STAŁY URL (bez Cloudflare Tunnel)

Cloudflare Tunnel zmienia URL po każdym restarcie. Rozwiązania:

### Opcja 1: Własna domena + Cloudflare (darmowe)

1. Kup domenę (np. na Namecheap, ~$10/rok)
2. Dodaj do Cloudflare (darmowe)
3. Utwórz Named Tunnel:
```bash
cloudflared tunnel create xauusd-bot
cloudflared tunnel route dns xauusd-bot bot.twoja-domena.com
cloudflared tunnel run xauusd-bot
```

### Opcja 2: VPS z publicznym IP

Jeśli masz VPS z publicznym IP, użyj go bezpośrednio:
```python
# W bridge_server.py zmień:
BRIDGE_URL = "http://TWOJ_IP:5555"
```

I otwórz port 5555 w firewall:
```bash
sudo ufw allow 5555
```

---

## 📱 JAK UŻYTKOWNICY KORZYSTAJĄ Z BOTA

1. **Wyszukaj bota** na Telegramie po username
2. Kliknij **Start**
3. Kliknij **📊 SYGNAŁ** → wybierz interwał → dostaniesz sygnał
4. Opcjonalnie: **🔗 Połącz** → **📥 Pobierz Copier** → uruchom na PC z MT5

---

## 🔧 STRUKTURA PLIKÓW

```
xauusd-bot/
├── bot.py              # Główny bot Telegram
├── bridge_server.py    # Bridge dla copiera
├── auto_trader.py      # Logika auto-tradingu
├── analysis_pro.py     # Analiza PRO z ML
├── analysis.py         # Klasyczna analiza techniczna
├── data_fetcher.py     # Pobieranie danych (Binance, Yahoo)
├── patterns.py         # Wzorce świecowe, SMC
├── mt_connector.py     # Connector do MT5
├── xauusd_copier.py    # Copier dla użytkowników (Windows)
├── requirements.txt    # Biblioteki Python
└── INSTRUKCJA_WDROZENIA.md  # Ten plik
```

---

## ❓ CZĘSTE PROBLEMY

### Bot nie odpowiada
```bash
# Sprawdź czy działa
ps aux | grep python

# Sprawdź logi
tail -100 bot.log
journalctl -u xauusd-bot -f
```

### 409 Conflict
Tylko jedna instancja bota może działać z tym samym tokenem:
```bash
pkill -f "python bot.py"
python bot.py
```

### Bridge niedostępny (502/530)
```bash
# Sprawdź bridge
curl http://localhost:5555/api/status

# Jeśli nie działa, uruchom
python bridge_server.py
```

### Brak danych rynkowych
Rynek złota jest zamknięty w weekendy (piątek 22:00 - niedziela 22:00 UTC).

---

## 📞 WSPARCIE

Problemy? Sprawdź logi i błędy — większość problemów to:
1. Zły token
2. Brak bibliotek (`pip install -r requirements.txt`)
3. Port 5555 zajęty
4. Duplikat bota (409 Conflict)
