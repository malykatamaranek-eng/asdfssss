/**
 * XAUUSD Real-Time Monitoring Server (Node.js)
 * =============================================
 * WebSocket server for real-time price monitoring, tick aggregation,
 * momentum detection, and alert broadcasting.
 *
 * Features:
 * - Real-time tick processing & OHLC aggregation
 * - Momentum/velocity detection
 * - Volume spike detection
 * - Price alert system
 * - Moving average crossover detection
 * - WebSocket broadcast to Python bot
 */

const WebSocket = require("ws");
const http = require("http");

// ═══════════════ CONFIGURATION ═══════════════
const PORT = 8765;
const TICK_BUFFER_SIZE = 1000;
const MOMENTUM_WINDOW = 20;
const VELOCITY_WINDOW = 10;
const VOL_SPIKE_MULTIPLIER = 2.0;
const ALERT_COOLDOWN_MS = 60000; // 1 min between same alerts

// ═══════════════ DATA STRUCTURES ═══════════════

class TickBuffer {
    constructor(maxSize) {
        this.buffer = [];
        this.maxSize = maxSize;
    }

    push(tick) {
        this.buffer.push(tick);
        if (this.buffer.length > this.maxSize) {
            this.buffer.shift();
        }
    }

    get length() { return this.buffer.length; }
    get last() { return this.buffer[this.buffer.length - 1]; }
    get all() { return this.buffer; }

    slice(n) {
        return this.buffer.slice(-n);
    }
}

class OHLCBuilder {
    constructor(intervalMs = 60000) {
        this.intervalMs = intervalMs;
        this.current = null;
        this.completed = [];
    }

    addTick(price, timestamp) {
        const barStart = Math.floor(timestamp / this.intervalMs) * this.intervalMs;

        if (!this.current || this.current.time !== barStart) {
            if (this.current) {
                this.completed.push({ ...this.current });
                if (this.completed.length > 500) {
                    this.completed.shift();
                }
            }
            this.current = {
                time: barStart,
                open: price,
                high: price,
                low: price,
                close: price,
                volume: 1,
                ticks: 1
            };
        } else {
            this.current.high = Math.max(this.current.high, price);
            this.current.low = Math.min(this.current.low, price);
            this.current.close = price;
            this.current.volume++;
            this.current.ticks++;
        }

        return this.current;
    }

    getCompleted(n = 50) {
        return this.completed.slice(-n);
    }
}

// ═══════════════ ANALYSIS ENGINE ═══════════════

class RealTimeAnalyzer {
    constructor() {
        this.ticks = new TickBuffer(TICK_BUFFER_SIZE);
        this.ohlc1m = new OHLCBuilder(60000);    // 1-minute bars
        this.ohlc5m = new OHLCBuilder(300000);   // 5-minute bars
        this.alerts = [];
        this.lastAlertTime = {};
        this.emaFast = null;
        this.emaSlow = null;
        this.prevEmaCross = null;
    }

    processTick(price, timestamp = Date.now()) {
        this.ticks.push({ price, time: timestamp });
        this.ohlc1m.addTick(price, timestamp);
        this.ohlc5m.addTick(price, timestamp);

        const signals = [];

        // Momentum detection
        const momentum = this.calculateMomentum();
        if (momentum) signals.push(momentum);

        // Velocity spike
        const velocity = this.detectVelocitySpike();
        if (velocity) signals.push(velocity);

        // EMA crossover on ticks
        const cross = this.detectEmaCross(price);
        if (cross) signals.push(cross);

        // Volume spike on 1m bars
        const volSpike = this.detectVolumeSpike();
        if (volSpike) signals.push(volSpike);

        // Support/Resistance touch
        const srTouch = this.detectSRTouch(price);
        if (srTouch) signals.push(srTouch);

        return signals;
    }

    calculateMomentum() {
        if (this.ticks.length < MOMENTUM_WINDOW) return null;

        const recent = this.ticks.slice(MOMENTUM_WINDOW);
        const prices = recent.map(t => t.price);
        const first = prices[0];
        const last = prices[prices.length - 1];
        const change = last - first;
        const changePct = (change / first) * 100;

        // Strong momentum threshold: 0.15% in MOMENTUM_WINDOW ticks
        if (Math.abs(changePct) > 0.15) {
            const direction = change > 0 ? "BULL" : "BEAR";
            return this.emitAlert("MOMENTUM", {
                direction,
                change: change.toFixed(2),
                changePct: changePct.toFixed(4),
                price: last.toFixed(2),
                msg: `${direction === "BULL" ? "🚀" : "💥"} Silny momentum ${direction}: ${change > 0 ? "+" : ""}${change.toFixed(2)} (${changePct.toFixed(3)}%)`
            });
        }
        return null;
    }

    detectVelocitySpike() {
        if (this.ticks.length < VELOCITY_WINDOW * 2) return null;

        const recent = this.ticks.slice(VELOCITY_WINDOW);
        const older = this.ticks.slice(VELOCITY_WINDOW * 2).slice(0, VELOCITY_WINDOW);

        const recentVelocity = this.calcVelocity(recent);
        const olderVelocity = this.calcVelocity(older);

        if (olderVelocity > 0 && recentVelocity / olderVelocity > 3.0) {
            return this.emitAlert("VELOCITY_SPIKE", {
                velocity: recentVelocity.toFixed(4),
                ratio: (recentVelocity / olderVelocity).toFixed(2),
                price: recent[recent.length - 1].price.toFixed(2),
                msg: `⚡ Nagłe przyspieszenie ceny! Velocity x${(recentVelocity / olderVelocity).toFixed(1)}`
            });
        }
        return null;
    }

    calcVelocity(ticks) {
        if (ticks.length < 2) return 0;
        let totalAbsChange = 0;
        for (let i = 1; i < ticks.length; i++) {
            totalAbsChange += Math.abs(ticks[i].price - ticks[i - 1].price);
        }
        return totalAbsChange / ticks.length;
    }

    detectEmaCross(price) {
        const alpha9 = 2 / (9 + 1);
        const alpha21 = 2 / (21 + 1);

        if (this.emaFast === null) {
            this.emaFast = price;
            this.emaSlow = price;
            return null;
        }

        this.emaFast = price * alpha9 + this.emaFast * (1 - alpha9);
        this.emaSlow = price * alpha21 + this.emaSlow * (1 - alpha21);

        const cross = this.emaFast > this.emaSlow ? "BULL" : "BEAR";

        if (this.prevEmaCross && cross !== this.prevEmaCross) {
            this.prevEmaCross = cross;
            return this.emitAlert("EMA_CROSS", {
                direction: cross,
                emaFast: this.emaFast.toFixed(2),
                emaSlow: this.emaSlow.toFixed(2),
                price: price.toFixed(2),
                msg: `${cross === "BULL" ? "🟢" : "🔴"} EMA 9/21 Crossover: ${cross === "BULL" ? "Golden Cross ↑" : "Death Cross ↓"}`
            });
        }
        this.prevEmaCross = cross;
        return null;
    }

    detectVolumeSpike() {
        const bars = this.ohlc1m.getCompleted(20);
        if (bars.length < 10) return null;

        const volumes = bars.map(b => b.ticks);
        const avgVol = volumes.reduce((a, b) => a + b, 0) / volumes.length;
        const current = this.ohlc1m.current;

        if (current && current.ticks > avgVol * VOL_SPIKE_MULTIPLIER && avgVol > 0) {
            return this.emitAlert("VOLUME_SPIKE", {
                currentVol: current.ticks,
                avgVol: avgVol.toFixed(0),
                ratio: (current.ticks / avgVol).toFixed(2),
                msg: `📊 Volume spike! ${current.ticks} ticks vs avg ${avgVol.toFixed(0)} (x${(current.ticks / avgVol).toFixed(1)})`
            });
        }
        return null;
    }

    detectSRTouch(price) {
        const bars = this.ohlc1m.getCompleted(100);
        if (bars.length < 30) return null;

        // Find key levels from recent bars
        const highs = bars.map(b => b.high);
        const lows = bars.map(b => b.low);

        // Simple level clustering
        const levels = this.clusterLevels([...highs, ...lows], price * 0.001);

        for (const level of levels.slice(0, 5)) {
            const distance = Math.abs(price - level.price);
            const threshold = price * 0.0003; // 0.03%

            if (distance < threshold) {
                return this.emitAlert(`SR_TOUCH_${level.price.toFixed(0)}`, {
                    level: level.price.toFixed(2),
                    touches: level.count,
                    distance: distance.toFixed(2),
                    msg: `🎯 Cena blisko kluczowego poziomu ${level.price.toFixed(2)} (${level.count}x testowany)`
                });
            }
        }
        return null;
    }

    clusterLevels(prices, tolerance) {
        const clusters = [];
        const sorted = [...prices].sort((a, b) => a - b);

        let cluster = [sorted[0]];
        for (let i = 1; i < sorted.length; i++) {
            if (sorted[i] - sorted[i - 1] < tolerance) {
                cluster.push(sorted[i]);
            } else {
                if (cluster.length >= 3) {
                    const avg = cluster.reduce((a, b) => a + b, 0) / cluster.length;
                    clusters.push({ price: avg, count: cluster.length });
                }
                cluster = [sorted[i]];
            }
        }
        if (cluster.length >= 3) {
            const avg = cluster.reduce((a, b) => a + b, 0) / cluster.length;
            clusters.push({ price: avg, count: cluster.length });
        }

        return clusters.sort((a, b) => b.count - a.count);
    }

    emitAlert(type, data) {
        const now = Date.now();
        const key = `${type}_${data.direction || ""}`;

        if (this.lastAlertTime[key] && (now - this.lastAlertTime[key]) < ALERT_COOLDOWN_MS) {
            return null;
        }
        this.lastAlertTime[key] = now;

        const alert = { type, timestamp: now, ...data };
        this.alerts.push(alert);
        if (this.alerts.length > 100) this.alerts.shift();
        return alert;
    }

    getStatus() {
        const prices = this.ticks.slice(50).map(t => t.price);
        if (prices.length === 0) return { status: "waiting" };

        const last = prices[prices.length - 1];
        const mean = prices.reduce((a, b) => a + b, 0) / prices.length;
        const std = Math.sqrt(prices.reduce((s, p) => s + (p - mean) ** 2, 0) / prices.length);

        return {
            status: "active",
            lastPrice: last,
            mean50: mean.toFixed(2),
            std50: std.toFixed(4),
            tickCount: this.ticks.length,
            bars1m: this.ohlc1m.getCompleted().length,
            bars5m: this.ohlc5m.getCompleted().length,
            recentAlerts: this.alerts.slice(-10),
            emaFast: this.emaFast ? this.emaFast.toFixed(2) : null,
            emaSlow: this.emaSlow ? this.emaSlow.toFixed(2) : null,
        };
    }
}

// ═══════════════ WEBSOCKET SERVER ═══════════════

const analyzer = new RealTimeAnalyzer();

const server = http.createServer((req, res) => {
    if (req.url === "/status") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(analyzer.getStatus(), null, 2));
    } else if (req.url === "/alerts") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(analyzer.alerts.slice(-20), null, 2));
    } else if (req.url === "/bars/1m") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(analyzer.ohlc1m.getCompleted(50), null, 2));
    } else if (req.url === "/bars/5m") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify(analyzer.ohlc5m.getCompleted(50), null, 2));
    } else {
        res.writeHead(200, { "Content-Type": "text/plain" });
        res.end("XAUUSD Real-Time Monitor v1.0\nEndpoints: /status, /alerts, /bars/1m, /bars/5m");
    }
});

const wss = new WebSocket.Server({ server });

wss.on("connection", (ws, req) => {
    console.log(`[WS] Client connected from ${req.socket.remoteAddress}`);

    ws.on("message", (data) => {
        try {
            const msg = JSON.parse(data);

            if (msg.type === "tick") {
                const signals = analyzer.processTick(msg.price, msg.timestamp || Date.now());
                signals.forEach(signal => {
                    if (signal) broadcastSignal(signal);
                });
            } else if (msg.type === "batch_ticks") {
                const allSignals = [];
                (msg.ticks || []).forEach(tick => {
                    const signals = analyzer.processTick(tick.price, tick.timestamp || Date.now());
                    signals.forEach(s => { if (s) allSignals.push(s); });
                });
                allSignals.forEach(s => broadcastSignal(s));
            } else if (msg.type === "get_status") {
                ws.send(JSON.stringify({ type: "status", data: analyzer.getStatus() }));
            } else if (msg.type === "get_alerts") {
                ws.send(JSON.stringify({ type: "alerts", data: analyzer.alerts.slice(-20) }));
            }
        } catch (err) {
            ws.send(JSON.stringify({ type: "error", message: err.message }));
        }
    });

    ws.on("close", () => {
        console.log("[WS] Client disconnected");
    });

    // Send current status on connect
    ws.send(JSON.stringify({ type: "status", data: analyzer.getStatus() }));
});

function broadcastSignal(signal) {
    const msg = JSON.stringify({ type: "signal", data: signal });
    wss.clients.forEach(client => {
        if (client.readyState === WebSocket.OPEN) {
            client.send(msg);
        }
    });
    console.log(`[SIGNAL] ${signal.type}: ${signal.msg}`);
}

// ═══════════════ SIMULATED TICK FEED ═══════════════
// When no external data source, simulate from OHLC polling

let simulatedPrice = null;

async function fetchCurrentPrice() {
    try {
        const https = require("https");
        return new Promise((resolve) => {
            const url = "https://query1.finance.yahoo.com/v8/finance/chart/GC=F?interval=1m&range=1d";
            https.get(url, {
                headers: { "User-Agent": "Mozilla/5.0" }
            }, (res) => {
                let data = "";
                res.on("data", chunk => data += chunk);
                res.on("end", () => {
                    try {
                        const json = JSON.parse(data);
                        const quotes = json.chart.result[0].indicators.quote[0];
                        const closes = quotes.close.filter(c => c !== null);
                        if (closes.length > 0) {
                            resolve(closes[closes.length - 1]);
                        } else {
                            resolve(null);
                        }
                    } catch {
                        resolve(null);
                    }
                });
            }).on("error", () => resolve(null));
        });
    } catch {
        return null;
    }
}

async function simulateTicks() {
    const price = await fetchCurrentPrice();
    if (price) {
        simulatedPrice = price;
        // Generate micro-ticks around the real price
        for (let i = 0; i < 5; i++) {
            const noise = (Math.random() - 0.5) * 0.3;  // ±$0.15 noise
            const tick = simulatedPrice + noise;
            const signals = analyzer.processTick(tick);
            signals.forEach(s => { if (s) broadcastSignal(s); });
        }
    }
}

// ═══════════════ START SERVER ═══════════════

server.listen(PORT, () => {
    console.log(`\n╔══════════════════════════════════════════════╗`);
    console.log(`║  XAUUSD Real-Time Monitor v1.0                ║`);
    console.log(`║  WebSocket: ws://localhost:${PORT}              ║`);
    console.log(`║  HTTP API:  http://localhost:${PORT}              ║`);
    console.log(`╚══════════════════════════════════════════════╝\n`);

    // Start simulated tick feed every 10 seconds
    setInterval(simulateTicks, 10000);
    simulateTicks(); // Initial fetch
});
