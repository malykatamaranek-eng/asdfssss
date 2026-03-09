"""
Backtester v1.0 - Walk-forward backtest na danych historycznych
================================================================
Symuluje strategię analyze() na danych OHLCV.
Raportuję: win rate, profit factor, max drawdown, najlepsze/najgorsze trade'y.
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, field
from typing import List, Optional
from analysis import analyze


@dataclass
class BacktestTrade:
    direction: str  # BUY / SELL
    entry_price: float = 0.0
    sl_price: float = 0.0
    tp1_price: float = 0.0
    tp2_price: float = 0.0
    tp3_price: float = 0.0
    exit_price: float = 0.0
    pnl_pips: float = 0.0
    pnl_usd: float = 0.0
    result: str = ""  # TP1, TP2, TP3, SL, TIMEOUT
    strength: int = 0
    bar_index: int = 0
    hold_bars: int = 0


@dataclass
class BacktestResult:
    timeframe: str = ""
    total_bars: int = 0
    total_signals: int = 0
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    tp1_hits: int = 0
    tp2_hits: int = 0
    tp3_hits: int = 0
    sl_hits: int = 0
    timeouts: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    total_pnl_pips: float = 0.0
    avg_win_pips: float = 0.0
    avg_loss_pips: float = 0.0
    max_drawdown_pips: float = 0.0
    max_consecutive_wins: int = 0
    max_consecutive_losses: int = 0
    best_trade_pips: float = 0.0
    worst_trade_pips: float = 0.0
    avg_hold_bars: float = 0.0
    buy_signals: int = 0
    sell_signals: int = 0
    neutral_signals: int = 0
    trades: List[BacktestTrade] = field(default_factory=list)
    equity_curve: List[float] = field(default_factory=list)


PIP_VALUE = 0.1  # XAUUSD: $0.10 per pip


def run_backtest(df: pd.DataFrame, timeframe: str = "15m",
                 min_strength: int = 35,
                 max_hold_bars: int = 50,
                 lot_size: float = 0.01) -> Optional[BacktestResult]:
    """
    Walk-forward backtest.

    Iteruje po danych, na kazdym barze (po osiagnieciu min 60 barow)
    uruchamia analyze() i jesli jest sygnal, symuluje trade.

    Logika wyjscia:
    - SL trafiony -> strata
    - TP1 trafiony -> zysk (TP1)
    - TP2/TP3 trafione -> wiekszy zysk
    - max_hold_bars -> timeout (zamykaj po current price)

    Nie otwiera nowego trade'a gdy jest otwarty.
    """
    if df is None or len(df) < 80:
        return None

    result = BacktestResult(timeframe=timeframe, total_bars=len(df))

    close = df["Close"].values
    high = df["High"].values
    low = df["Low"].values

    in_trade = False
    current_trade: Optional[BacktestTrade] = None
    equity = 0.0
    peak_equity = 0.0
    max_dd = 0.0
    equity_curve = [0.0]

    consec_wins = 0
    consec_losses = 0
    max_cw = 0
    max_cl = 0

    # Start scanning after enough bars for indicators
    scan_start = 60
    scan_step = 3  # Don't signal every bar — minimum 3 bars between scans

    i = scan_start
    while i < len(df):
        if not in_trade:
            # Run analysis on data up to bar i
            window = df.iloc[:i+1].copy()
            if len(window) < 60:
                i += 1
                continue

            sig = analyze(window)
            if sig is None:
                i += scan_step
                continue

            result.total_signals += 1
            if sig.direction == "BUY":
                result.buy_signals += 1
            elif sig.direction == "SELL":
                result.sell_signals += 1
            else:
                result.neutral_signals += 1

            # Only trade if signal is strong enough and directional
            if sig.direction in ("BUY", "SELL") and sig.strength >= min_strength:
                current_trade = BacktestTrade(
                    direction=sig.direction,
                    entry_price=close[i],
                    sl_price=sig.stop_loss,
                    tp1_price=sig.take_profit_1,
                    tp2_price=sig.take_profit_2,
                    tp3_price=sig.take_profit_3,
                    strength=sig.strength,
                    bar_index=i,
                )
                in_trade = True
                result.total_trades += 1

            i += scan_step
            continue

        # In trade — check exit on each bar
        bars_held = i - current_trade.bar_index

        h = high[i]
        l = low[i]
        c = close[i]

        hit_sl = False
        hit_tp1 = False
        hit_tp2 = False
        hit_tp3 = False

        if current_trade.direction == "BUY":
            if l <= current_trade.sl_price:
                hit_sl = True
            if h >= current_trade.tp3_price:
                hit_tp3 = True
            elif h >= current_trade.tp2_price:
                hit_tp2 = True
            elif h >= current_trade.tp1_price:
                hit_tp1 = True
        else:  # SELL
            if h >= current_trade.sl_price:
                hit_sl = True
            if l <= current_trade.tp3_price:
                hit_tp3 = True
            elif l <= current_trade.tp2_price:
                hit_tp2 = True
            elif l <= current_trade.tp1_price:
                hit_tp1 = True

        # Resolve: if SL and TP hit on same bar, assume SL first (conservative)
        exit_price = 0.0
        exit_reason = ""

        if hit_sl:
            exit_price = current_trade.sl_price
            exit_reason = "SL"
        elif hit_tp3:
            exit_price = current_trade.tp3_price
            exit_reason = "TP3"
        elif hit_tp2:
            exit_price = current_trade.tp2_price
            exit_reason = "TP2"
        elif hit_tp1:
            exit_price = current_trade.tp1_price
            exit_reason = "TP1"
        elif bars_held >= max_hold_bars:
            exit_price = c
            exit_reason = "TIMEOUT"

        if exit_reason:
            # Calculate P&L
            if current_trade.direction == "BUY":
                pnl_pips = (exit_price - current_trade.entry_price) / PIP_VALUE
            else:
                pnl_pips = (current_trade.entry_price - exit_price) / PIP_VALUE

            pnl_usd = pnl_pips * PIP_VALUE * lot_size * 100

            current_trade.exit_price = exit_price
            current_trade.pnl_pips = round(pnl_pips, 1)
            current_trade.pnl_usd = round(pnl_usd, 2)
            current_trade.result = exit_reason
            current_trade.hold_bars = bars_held

            result.trades.append(current_trade)

            # Stats
            if exit_reason == "SL":
                result.sl_hits += 1
                result.losses += 1
                consec_wins = 0
                consec_losses += 1
            elif exit_reason == "TIMEOUT":
                result.timeouts += 1
                if pnl_pips >= 0:
                    result.wins += 1
                    consec_wins += 1
                    consec_losses = 0
                else:
                    result.losses += 1
                    consec_wins = 0
                    consec_losses += 1
            else:  # TP1/2/3
                if exit_reason == "TP1":
                    result.tp1_hits += 1
                elif exit_reason == "TP2":
                    result.tp2_hits += 1
                elif exit_reason == "TP3":
                    result.tp3_hits += 1
                result.wins += 1
                consec_wins += 1
                consec_losses = 0

            max_cw = max(max_cw, consec_wins)
            max_cl = max(max_cl, consec_losses)

            # Equity tracking
            equity += pnl_pips
            equity_curve.append(round(equity, 1))
            peak_equity = max(peak_equity, equity)
            dd = peak_equity - equity
            max_dd = max(max_dd, dd)

            in_trade = False
            current_trade = None
            i += scan_step  # Skip some bars after exit
            continue

        i += 1

    # Close any open trade at end
    if in_trade and current_trade:
        c = close[-1]
        if current_trade.direction == "BUY":
            pnl_pips = (c - current_trade.entry_price) / PIP_VALUE
        else:
            pnl_pips = (current_trade.entry_price - c) / PIP_VALUE

        current_trade.exit_price = c
        current_trade.pnl_pips = round(pnl_pips, 1)
        current_trade.result = "OPEN"
        current_trade.hold_bars = len(df) - 1 - current_trade.bar_index
        result.trades.append(current_trade)
        equity += pnl_pips
        equity_curve.append(round(equity, 1))

    # Final calculations
    result.equity_curve = equity_curve
    result.total_pnl_pips = round(equity, 1)
    result.max_drawdown_pips = round(max_dd, 1)
    result.max_consecutive_wins = max_cw
    result.max_consecutive_losses = max_cl

    if result.total_trades > 0:
        result.win_rate = round((result.wins / result.total_trades) * 100, 1)

    win_pips = [t.pnl_pips for t in result.trades if t.pnl_pips > 0]
    loss_pips = [t.pnl_pips for t in result.trades if t.pnl_pips < 0]

    if win_pips:
        result.avg_win_pips = round(sum(win_pips) / len(win_pips), 1)
        result.best_trade_pips = round(max(win_pips), 1)
    if loss_pips:
        result.avg_loss_pips = round(sum(loss_pips) / len(loss_pips), 1)
        result.worst_trade_pips = round(min(loss_pips), 1)

    total_win_pips = sum(win_pips) if win_pips else 0
    total_loss_pips = abs(sum(loss_pips)) if loss_pips else 0
    if total_loss_pips > 0:
        result.profit_factor = round(total_win_pips / total_loss_pips, 2)
    elif total_win_pips > 0:
        result.profit_factor = 99.0

    hold_bars = [t.hold_bars for t in result.trades if t.hold_bars > 0]
    if hold_bars:
        result.avg_hold_bars = round(sum(hold_bars) / len(hold_bars), 1)

    return result


def format_backtest(res: BacktestResult, lot_size: float = 0.01) -> str:
    """Format backtest result for Telegram display."""
    if res is None:
        return "Brak wynikow"

    # Equity curve mini-chart (last 20 points)
    curve = res.equity_curve
    if len(curve) > 20:
        step = max(1, len(curve) // 20)
        curve = curve[::step]
    if curve:
        mn, mx = min(curve), max(curve)
        rng = mx - mn if mx != mn else 1
        blocks = " ".join(["_" if rng == 0 else
                           ("▁▂▃▄▅▆▇█"[min(7, int((v - mn) / rng * 7))])
                           for v in curve])
    else:
        blocks = ""

    # P&L color
    pnl_icon = "+" if res.total_pnl_pips >= 0 else ""
    pnl_usd = res.total_pnl_pips * PIP_VALUE * lot_size * 100

    # Win rate color
    if res.win_rate >= 60:
        wr_icon = "🟢"
    elif res.win_rate >= 45:
        wr_icon = "🟡"
    else:
        wr_icon = "🔴"

    # Profit factor
    if res.profit_factor >= 2.0:
        pf_icon = "🟢"
    elif res.profit_factor >= 1.2:
        pf_icon = "🟡"
    else:
        pf_icon = "🔴"

    # Grade
    if res.win_rate >= 55 and res.profit_factor >= 1.5 and res.max_drawdown_pips < 200:
        grade = "A"
    elif res.win_rate >= 50 and res.profit_factor >= 1.2:
        grade = "B"
    elif res.win_rate >= 40 and res.profit_factor >= 1.0:
        grade = "C"
    else:
        grade = "D"

    grade_icons = {"A": "🏆", "B": "✅", "C": "⚠️", "D": "❌"}

    # Trade breakdown
    tp_detail = ""
    if res.tp1_hits or res.tp2_hits or res.tp3_hits:
        tp_detail = f"     TP1:{res.tp1_hits}  TP2:{res.tp2_hits}  TP3:{res.tp3_hits}\n"

    # Last 5 trades
    last_trades = ""
    if res.trades:
        recent = res.trades[-5:]
        for t in recent:
            icon = "🟢" if t.pnl_pips >= 0 else "🔴"
            d = "L" if t.direction == "BUY" else "S"
            last_trades += f"{icon} {d} {t.pnl_pips:+.1f}p ({t.result}) s:{t.strength}%\n"

    tf_label = {"5m": "5 MIN", "15m": "15 MIN", "1h": "1 HOUR"}.get(res.timeframe, res.timeframe)

    lines = (
        f"🔬 BACKTEST · {tf_label}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{grade_icons[grade]} Ocena: {grade}\n"
        f"\n"
        f"📊 Dane: {res.total_bars} barow\n"
        f"📡 Sygnaly: {res.total_signals}"
        f" (B:{res.buy_signals} S:{res.sell_signals} N:{res.neutral_signals})\n"
        f"🔄 Trades: {res.total_trades}\n"
        f"\n"
        f"── WYNIKI ──\n"
        f"{wr_icon} Win Rate: {res.win_rate}%"
        f" ({res.wins}W / {res.losses}L)\n"
        f"{tp_detail}"
        f"⏰ Timeout: {res.timeouts}\n"
        f"{pf_icon} Profit Factor: {res.profit_factor}\n"
        f"\n"
        f"💰 P&L: {pnl_icon}{res.total_pnl_pips:.1f} pips"
        f" (~${pnl_usd:+.2f})\n"
        f"📉 Max DD: {res.max_drawdown_pips:.1f} pips\n"
        f"\n"
        f"── DETALE ──\n"
        f"✅ Avg win: {res.avg_win_pips:+.1f}p\n"
        f"❌ Avg loss: {res.avg_loss_pips:.1f}p\n"
        f"🏆 Best: {res.best_trade_pips:+.1f}p\n"
        f"💀 Worst: {res.worst_trade_pips:.1f}p\n"
        f"⏱ Avg hold: {res.avg_hold_bars:.0f} bars\n"
        f"🔥 Streak W: {res.max_consecutive_wins}\n"
        f"💀 Streak L: {res.max_consecutive_losses}\n"
        f"\n"
        f"── EQUITY ──\n"
        f"{blocks}\n"
        f"\n"
        f"── OSTATNIE TRADES ──\n"
        f"{last_trades}"
    )

    return lines
