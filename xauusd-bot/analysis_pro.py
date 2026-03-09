"""
analysis_pro.py — Zaawansowana analiza XAUUSD PRO v3.0
=======================================================
Łączy:
  - Klasyczną analizę techniczną (analysis.py)
  - ML Ensemble (ml_engine.py)
  - Rozpoznawanie wzorców (patterns.py)
  - Natywne biblioteki C/C++ (fast_calc.so / ml_features.so)
  - Smart Money Concepts (Order Blocks, FVG, BOS)
  - Dywergencje, Fibonacci, strukturę rynku
  - Node.js real-time alerts (ws://localhost:8765)

Generuje kompleksowy raport analizy z konfidencją ML.
"""

import pandas as pd
import numpy as np
import json
import asyncio
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any

from analysis import (
    Signal, analyze, compute_rsi, compute_macd, compute_bollinger_bands,
    compute_stochastic, compute_atr, compute_adx, compute_ema, compute_sma,
    compute_ichimoku, compute_pivot_points
)
from patterns import (
    detect_candlestick_patterns, calculate_fibonacci, detect_order_blocks,
    detect_fvg, detect_divergences, analyze_market_structure,
    Pattern, FibLevel, OrderBlock, FVG, Divergence
)

# Próba importu ML
try:
    from ml.ml_engine import predict as ml_predict, train_model as ml_train, get_ml_engine
    ML_AVAILABLE = True
except Exception:
    ML_AVAILABLE = False

# Próba połączenia z Node.js real-time
try:
    import websockets
    WS_AVAILABLE = True
except ImportError:
    WS_AVAILABLE = False


@dataclass
class ProSignal:
    """Zaawansowany sygnał z ML i Smart Money"""
    # Core signal
    direction: str          # BUY, SELL, NEUTRAL
    strength: int           # 0-100
    confidence: float       # 0.0-1.0 (ML confidence)
    entry: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    take_profit_3: float

    # Scores
    technical_score: int    # 0-100 from classic analysis
    ml_score: int           # 0-100 from ML ensemble
    pattern_score: int      # 0-100 from patterns
    smc_score: int          # 0-100 from Smart Money

    # Details
    indicators: dict = field(default_factory=dict)
    patterns: List[str] = field(default_factory=list)
    divergences: List[str] = field(default_factory=list)
    fibonacci: List[str] = field(default_factory=list)
    order_blocks: List[str] = field(default_factory=list)
    fair_value_gaps: List[str] = field(default_factory=list)
    market_structure: dict = field(default_factory=dict)
    ml_details: dict = field(default_factory=dict)
    realtime_alerts: List[str] = field(default_factory=list)
    summary: str = ""
    risk_reward: float = 0.0


def analyze_pro(df: pd.DataFrame, timeframe: str = "15m") -> Optional[ProSignal]:
    """
    Pełna zaawansowana analiza PRO z ML, wzorcami i Smart Money.
    """
    if df is None or len(df) < 30:
        return None

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    current_price = float(close.iloc[-1])

    # ═══════════════ 1. CLASSIC TECHNICAL ANALYSIS ═══════════════
    classic_signal = analyze(df)
    if classic_signal is None:
        return None

    technical_score = classic_signal.strength
    indicators = classic_signal.indicators.copy()

    # Additional indicators
    atr_val = float(compute_atr(high, low, close, 14).iloc[-1])

    # Williams %R
    period = 14
    highest = high.rolling(period).max()
    lowest = low.rolling(period).min()
    williams_r = -100 * (highest.iloc[-1] - close.iloc[-1]) / (highest.iloc[-1] - lowest.iloc[-1]) if (highest.iloc[-1] - lowest.iloc[-1]) > 0 else -50
    indicators["Williams %R"] = round(williams_r, 2)

    # CCI (Commodity Channel Index)
    tp = (high + low + close) / 3
    cci_mean = tp.rolling(20).mean()
    cci_dev = tp.rolling(20).apply(lambda x: np.mean(np.abs(x - np.mean(x))))
    cci_val = float((tp.iloc[-1] - cci_mean.iloc[-1]) / (0.015 * cci_dev.iloc[-1])) if cci_dev.iloc[-1] > 0 else 0
    indicators["CCI(20)"] = round(cci_val, 2)

    # MFI proxy (using volume)
    if "Volume" in df.columns:
        vol = df["Volume"].astype(float)
        typical = (high + low + close) / 3
        raw_money_flow = typical * vol
        positive_flow = raw_money_flow.where(typical > typical.shift(1), 0.0).rolling(14).sum()
        negative_flow = raw_money_flow.where(typical < typical.shift(1), 0.0).rolling(14).sum()
        mfi = 100 - (100 / (1 + positive_flow.iloc[-1] / max(negative_flow.iloc[-1], 0.001)))
        indicators["MFI(14)"] = round(mfi, 2)

    # OBV trend
    if "Volume" in df.columns:
        vol = df["Volume"].astype(float)
        obv = (np.sign(close.diff()) * vol).cumsum()
        obv_ema = obv.ewm(span=20).mean()
        obv_trend = "UP" if float(obv.iloc[-1]) > float(obv_ema.iloc[-1]) else "DOWN"
        indicators["OBV Trend"] = obv_trend

    # ═══════════════ 2. CANDLESTICK PATTERNS ═══════════════
    detected_patterns = detect_candlestick_patterns(df)
    pattern_strings = []
    pattern_buy = 0
    pattern_sell = 0
    pattern_total = 0

    for p in detected_patterns:
        emoji = "🟢" if p.direction == "BULL" else ("🔴" if p.direction == "BEAR" else "⚪")
        stars = "★" * p.strength + "☆" * (5 - p.strength)
        pattern_strings.append(f"{emoji} {p.name} [{stars}] — {p.description}")
        if p.direction == "BULL":
            pattern_buy += p.strength
        elif p.direction == "BEAR":
            pattern_sell += p.strength
        pattern_total += p.strength

    pattern_score = 50  # neutral base
    if pattern_total > 0:
        buy_ratio = pattern_buy / max(pattern_total, 1)
        if buy_ratio > 0.6:
            pattern_score = min(int(50 + buy_ratio * 50), 100)
        elif buy_ratio < 0.4:
            pattern_score = max(int(50 - (1 - buy_ratio) * 50), 0)

    # ═══════════════ 3. DIVERGENCES ═══════════════
    divergences_detected = detect_divergences(df)
    divergence_strings = []
    div_buy = 0
    div_sell = 0

    for d in divergences_detected:
        if "BULL" in d.type:
            emoji = "🟢"
            div_buy += 2 if "HIDDEN" not in d.type else 1
        else:
            emoji = "🔴"
            div_sell += 2 if "HIDDEN" not in d.type else 1
        divergence_strings.append(f"{emoji} {d.type} ({d.indicator}): {d.description}")

    # ═══════════════ 4. FIBONACCI ═══════════════
    fib_levels, fib_trend = calculate_fibonacci(df)
    fib_strings = []
    fib_support = None
    fib_resistance = None

    for fl in fib_levels:
        distance = abs(current_price - fl.price)
        pct_dist = (distance / current_price) * 100
        marker = ""
        if pct_dist < 0.15:
            marker = " ◀ BLISKO"
            if fl.price < current_price:
                fib_support = fl.price
            else:
                fib_resistance = fl.price
        fib_strings.append(f"  {fl.label}: ${fl.price:.2f} ({pct_dist:.2f}%){marker}")

    # ═══════════════ 5. SMART MONEY CONCEPTS ═══════════════
    order_blocks = detect_order_blocks(df)
    fvgs = detect_fvg(df)
    structure = analyze_market_structure(df)

    ob_strings = []
    smc_buy = 0
    smc_sell = 0

    for ob in order_blocks[-5:]:  # Last 5
        if ob.type == "BULLISH_OB":
            emoji = "🟢"
            if current_price <= ob.high * 1.002:
                smc_buy += ob.strength
        else:
            emoji = "🔴"
            if current_price >= ob.low * 0.998:
                smc_sell += ob.strength
        ob_strings.append(f"{emoji} {ob.type}: ${ob.low:.2f} - ${ob.high:.2f} (siła: {ob.strength})")

    fvg_strings = []
    for gap in fvgs[-5:]:
        emoji = "🟢" if gap.type == "BULLISH_FVG" else "🔴"
        fvg_strings.append(f"{emoji} {gap.type}: ${gap.low:.2f} - ${gap.high:.2f} (gap: ${gap.size})")
        if gap.type == "BULLISH_FVG" and gap.low <= current_price <= gap.high:
            smc_buy += 1
        elif gap.type == "BEARISH_FVG" and gap.low <= current_price <= gap.high:
            smc_sell += 1

    # Market structure score
    if structure["structure"] == "UPTREND":
        smc_buy += 2
    elif structure["structure"] == "DOWNTREND":
        smc_sell += 2

    if structure.get("bos") == "BULLISH_BOS":
        smc_buy += 3
    elif structure.get("bos") == "BEARISH_BOS":
        smc_sell += 3

    smc_total = max(smc_buy + smc_sell, 1)
    smc_score = 50
    if smc_buy > smc_sell:
        smc_score = min(int(50 + (smc_buy / smc_total) * 50), 100)
    elif smc_sell > smc_buy:
        smc_score = max(int(50 - (smc_sell / smc_total) * 50), 0)

    # ═══════════════ 6. ML PREDICTION ═══════════════
    ml_score = 50
    ml_confidence = 0.0
    ml_direction = "NEUTRAL"
    ml_details = {"available": ML_AVAILABLE, "trained": False}

    if ML_AVAILABLE:
        try:
            engine = get_ml_engine()
            if engine.is_trained:
                result = ml_predict(df)
                if result:
                    ml_direction = result["direction"]
                    ml_confidence = result["confidence"]
                    ml_details = {
                        "available": True,
                        "trained": True,
                        "direction": ml_direction,
                        "confidence": f"{ml_confidence:.1%}",
                        "votes": result.get("votes", {}),
                        "features_used": result.get("features_used", 0),
                    }

                    if ml_direction == "BUY":
                        ml_score = int(50 + ml_confidence * 50)
                    elif ml_direction == "SELL":
                        ml_score = int(50 - ml_confidence * 50)
            else:
                ml_details["note"] = "Model wymaga treningu"
        except Exception as e:
            ml_details["error"] = str(e)

    # ═══════════════ 7. REAL-TIME ALERTS ═══════════════
    rt_alerts = []
    try:
        import urllib.request
        resp = urllib.request.urlopen("http://localhost:8765/alerts", timeout=1)
        data = json.loads(resp.read().decode())
        for alert in data[-5:]:
            rt_alerts.append(alert.get("msg", str(alert.get("type", ""))))
    except Exception:
        pass

    # ═══════════════ 8. COMPOSITE SCORING (v2.0) ═══════════════
    # Weighted combination: Technical 40%, ML 25%, Patterns 15%, SMC 20%
    weights = {
        "technical": 0.40,
        "ml": 0.25,
        "pattern": 0.15,
        "smc": 0.20,
    }

    composite = (
        technical_score * weights["technical"] +
        ml_score * weights["ml"] +
        pattern_score * weights["pattern"] +
        smc_score * weights["smc"]
    )

    # Divergence bonus/penalty
    if div_buy > div_sell:
        composite += 5
    elif div_sell > div_buy:
        composite -= 5

    composite = max(0, min(100, composite))

    # Determine final direction
    tech_dir = classic_signal.direction
    pattern_dir = "BUY" if pattern_buy > pattern_sell else ("SELL" if pattern_sell > pattern_buy else "NEUTRAL")
    smc_dir = "BUY" if smc_buy > smc_sell else ("SELL" if smc_sell > smc_buy else "NEUTRAL")

    # Vote system — NEUTRAL nie głosuje, ML tylko jeśli wytrenowany
    votes = {"BUY": 0, "SELL": 0}
    # Technical — najważniejszy (waga 3)
    if tech_dir in ("BUY", "SELL"):
        votes[tech_dir] += 3
    # ML — waga 2 tylko jeśli pewność > 30%
    if ML_AVAILABLE and ml_confidence > 0.3 and ml_direction in ("BUY", "SELL"):
        votes[ml_direction] += 2
    # Patterns — waga 1
    if pattern_dir in ("BUY", "SELL"):
        votes[pattern_dir] += 1
    # SMC — waga 1
    if smc_dir in ("BUY", "SELL"):
        votes[smc_dir] += 1

    total_votes = votes["BUY"] + votes["SELL"]
    # Kierunek: bezwzględna większość głosów lub tech+1
    if total_votes == 0:
        direction = "NEUTRAL"
        strength = 30
    elif votes["BUY"] > votes["SELL"]:
        direction = "BUY"
        strength = max(int(composite), 40)
    elif votes["SELL"] > votes["BUY"]:
        direction = "SELL"
        strength = max(int(100 - composite), 40)
    else:
        # Remis — tech decyduje
        if tech_dir in ("BUY", "SELL"):
            direction = tech_dir
            strength = max(int(composite if tech_dir == "BUY" else 100 - composite), 35)
        else:
            direction = "NEUTRAL"
            strength = 30

    # Confidence from ML + composite certainty
    confidence = ml_confidence * 0.6 + (abs(composite - 50) / 50) * 0.4

    # ═══════════════ 9. ENTRY / SL / TP (R:R min 1:2) ═══════════════
    risk = atr_val * 1.5

    # Adjust SL with S/R levels and Fibonacci
    if direction == "BUY":
        entry = current_price
        sl_base = entry - risk
        if fib_support and fib_support > sl_base and fib_support < entry:
            stop_loss = round(fib_support - atr_val * 0.3, 2)
        else:
            stop_loss = round(sl_base, 2)

        actual_risk = entry - stop_loss
        tp1 = round(entry + actual_risk * 2.0, 2)
        tp2 = round(entry + actual_risk * 3.0, 2)
        tp3 = round(entry + actual_risk * 4.5, 2)

        # Fibonacci resistance jako alternatywny TP (tylko jeśli lepszy)
        if fib_resistance and fib_resistance > tp1:
            tp2 = round(max(tp2, fib_resistance), 2)

    elif direction == "SELL":
        entry = current_price
        sl_base = entry + risk
        if fib_resistance and fib_resistance < sl_base and fib_resistance > entry:
            stop_loss = round(fib_resistance + atr_val * 0.3, 2)
        else:
            stop_loss = round(sl_base, 2)

        actual_risk = stop_loss - entry
        tp1 = round(entry - actual_risk * 2.0, 2)
        tp2 = round(entry - actual_risk * 3.0, 2)
        tp3 = round(entry - actual_risk * 4.5, 2)

        if fib_support and fib_support < tp1:
            tp2 = round(min(tp2, fib_support), 2)
    else:
        entry = current_price
        stop_loss = round(entry - risk, 2)
        tp1 = round(entry + risk * 2.0, 2)
        tp2 = round(entry + risk * 3.0, 2)
        tp3 = round(entry + risk * 4.5, 2)

    # Risk/Reward ratio
    actual_risk_amt = abs(entry - stop_loss)
    actual_reward = abs(tp2 - entry)
    risk_reward = round(actual_reward / max(actual_risk_amt, 0.01), 2)

    # ═══════════════ 10. SUMMARY ═══════════════
    summary_parts = []

    # Direction summary
    dir_map = {"BUY": "📈 KUPUJ", "SELL": "📉 SPRZEDAJ", "NEUTRAL": "⚖️ NEUTRALNIE"}
    summary_parts.append(f"{dir_map[direction]} | Siła: {strength}% | Pewność ML: {confidence:.0%}")

    # Scoring breakdown
    summary_parts.append(f"Tech: {technical_score}% | ML: {ml_score}% | Wzorce: {pattern_score}% | SMC: {smc_score}%")

    # Pattern summary
    if detected_patterns:
        top_pattern = max(detected_patterns, key=lambda p: p.strength)
        summary_parts.append(f"Wzorzec: {top_pattern.name} ({top_pattern.direction})")

    # Divergence summary
    if divergences_detected:
        summary_parts.append(f"Dywergencja: {divergences_detected[0].type} ({divergences_detected[0].indicator})")

    # Structure
    summary_parts.append(f"Struktura: {structure['structure']}")

    if structure.get("bos"):
        summary_parts.append(f"Break of Structure: {structure['bos']}")

    summary = " | ".join(summary_parts)

    return ProSignal(
        direction=direction,
        strength=strength,
        confidence=confidence,
        entry=round(entry, 2),
        stop_loss=stop_loss,
        take_profit_1=tp1,
        take_profit_2=tp2,
        take_profit_3=tp3,
        technical_score=technical_score,
        ml_score=ml_score,
        pattern_score=pattern_score,
        smc_score=smc_score,
        indicators=indicators,
        patterns=pattern_strings,
        divergences=divergence_strings,
        fibonacci=fib_strings,
        order_blocks=ob_strings,
        fair_value_gaps=fvg_strings,
        market_structure={"structure": structure["structure"], "details": structure["details"],
                          "bos": structure.get("bos"), "hh": structure.get("hh"),
                          "hl": structure.get("hl"), "lh": structure.get("lh"),
                          "ll": structure.get("ll")},
        ml_details=ml_details,
        realtime_alerts=rt_alerts,
        summary=summary,
        risk_reward=risk_reward,
    )


# ═══════════════ QUICK ML TRAINING ═══════════════

def train_ml_for_timeframe(df: pd.DataFrame) -> dict:
    """Train ML model for given timeframe data"""
    if not ML_AVAILABLE:
        return {"success": False, "error": "ML engine niedostępny"}

    try:
        result = ml_train(df)
        return {"success": True, **result}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ═══════════════ FORMAT HELPERS FOR BOT ═══════════════

def format_pro_signal(sig: ProSignal, timeframe: str) -> str:
    """Format ProSignal as rich Telegram message"""
    if sig is None:
        return "❌ Brak danych do analizy"

    dir_icon = {"BUY": "🟢", "SELL": "🔴", "NEUTRAL": "⚪"}.get(sig.direction, "⚪")
    dir_label = {"BUY": "KUPUJ", "SELL": "SPRZEDAJ", "NEUTRAL": "NEUTRALNIE"}.get(sig.direction, "?")

    conf_blocks = int(sig.confidence * 10)
    conf_bar = "█" * conf_blocks + "░" * (10 - conf_blocks)

    def score_bar(val):
        blocks = val // 10
        return "█" * blocks + "░" * (10 - blocks)

    lines = [
        f"🤖 <b>ANALIZA PRO — {timeframe.upper()}</b>",
        f"",
        f"{dir_icon}  <b>{dir_label}</b>  ·  Siła: <b>{sig.strength}%</b>",
        f"  🎯 Pewność ML: [{conf_bar}] {sig.confidence:.0%}",
        f"",
        f"📊 <b>Scoring</b>",
        f"  Tech:    [{score_bar(sig.technical_score)}] {sig.technical_score}%",
        f"  ML:      [{score_bar(sig.ml_score)}] {sig.ml_score}%",
        f"  Wzorce:  [{score_bar(sig.pattern_score)}] {sig.pattern_score}%",
        f"  SMC:     [{score_bar(sig.smc_score)}] {sig.smc_score}%",
        f"",
        f"🎯 <b>Poziomy wejścia</b>",
        f"  ▶️ Entry:  <b>${sig.entry:.2f}</b>",
        f"  🛑 SL:     <b>${sig.stop_loss:.2f}</b>",
        f"  ✅ TP1:    <b>${sig.take_profit_1:.2f}</b>",
        f"  ✅ TP2:    <b>${sig.take_profit_2:.2f}</b>",
        f"  ✅ TP3:    <b>${sig.take_profit_3:.2f}</b>",
        f"  R:R  {sig.risk_reward}",
    ]

    if sig.patterns:
        lines.append(f"")
        lines.append(f"🕯 <b>Wzorce świecowe</b>")
        for p in sig.patterns[:4]:
            lines.append(f"  {p}")

    if sig.divergences:
        lines.append(f"")
        lines.append(f"📐 <b>Dywergencje</b>")
        for d in sig.divergences[:3]:
            lines.append(f"  {d}")

    if sig.market_structure.get("details"):
        lines.append(f"")
        lines.append(f"🏗 <b>Struktura rynku</b>")
        for detail in sig.market_structure["details"]:
            lines.append(f"  {detail}")

    if sig.order_blocks:
        lines.append(f"")
        lines.append(f"🏦 <b>Order Blocks</b>")
        for ob in sig.order_blocks[:3]:
            lines.append(f"  {ob}")

    if sig.fair_value_gaps:
        lines.append(f"")
        lines.append(f"📏 <b>Fair Value Gaps</b>")
        for fvg in sig.fair_value_gaps[:3]:
            lines.append(f"  {fvg}")

    if sig.ml_details.get("trained"):
        lines.append(f"")
        lines.append(f"🤖 <b>ML Ensemble</b>")
        lines.append(f"  Kierunek: {sig.ml_details.get('direction', 'N/A')}")
        lines.append(f"  Pewność: {sig.ml_details.get('confidence', 'N/A')}")
        if sig.ml_details.get("votes"):
            votes_str = " · ".join(f"{k}: {v}" for k, v in sig.ml_details["votes"].items())
            lines.append(f"  Głosy: {votes_str}")

    if sig.realtime_alerts:
        lines.append(f"")
        lines.append(f"⚡ <b>Alerty real-time</b>")
        for alert in sig.realtime_alerts[:3]:
            lines.append(f"  {alert}")

    if sig.fibonacci:
        lines.append(f"")
        lines.append(f"📐 <b>Fibonacci</b>")
        for fl in sig.fibonacci:
            if "BLISKO" in fl:
                lines.append(f"  {fl}")

    lines.append(f"")
    lines.append(f"<i>⚠️ To nie jest porada inwestycyjna</i>")

    return "\n".join(lines)


def format_patterns_panel(df: pd.DataFrame) -> str:
    """Format patterns analysis for Telegram"""
    patterns = detect_candlestick_patterns(df)
    fibs, fib_trend = calculate_fibonacci(df)
    divergences = detect_divergences(df)
    structure = analyze_market_structure(df)
    obs = detect_order_blocks(df)
    fvgs = detect_fvg(df)

    lines = [
        f"🔍 <b>ANALIZA WZORCÓW</b>",
    ]

    lines.append(f"\n🕯 <b>Wzorce świecowe</b>")
    if patterns:
        for p in patterns:
            emoji = "🟢" if p.direction == "BULL" else ("🔴" if p.direction == "BEAR" else "⚪")
            stars = "★" * p.strength + "☆" * (5 - p.strength)
            lines.append(f"  {emoji} {p.name} [{stars}]")
            lines.append(f"     <i>{p.description}</i>")
    else:
        lines.append(f"  Brak wyraźnych wzorców")

    lines.append(f"\n🏗 <b>Struktura rynku</b>")
    lines.append(f"  Trend: <b>{structure['structure']}</b>")
    for d in structure["details"]:
        lines.append(f"  {d}")

    lines.append(f"\n🏦 <b>Order Blocks (SMC)</b>")
    if obs:
        for ob in obs[-4:]:
            emoji = "🟢" if ob.type == "BULLISH_OB" else "🔴"
            lines.append(f"  {emoji} {ob.type}")
            lines.append(f"     <code>${ob.low:.2f}</code> — <code>${ob.high:.2f}</code>")
    else:
        lines.append(f"  Brak aktywnych OB")

    lines.append(f"\n📏 <b>Fair Value Gaps</b>")
    if fvgs:
        for gap in fvgs[-4:]:
            emoji = "🟢" if gap.type == "BULLISH_FVG" else "🔴"
            lines.append(f"  {emoji} {gap.type}: ${gap.size}")
    else:
        lines.append(f"  Brak FVG")

    lines.append(f"\n📐 <b>Dywergencje</b>")
    if divergences:
        for d in divergences:
            emoji = "🟢" if "BULL" in d.type else "🔴"
            lines.append(f"  {emoji} {d.type} ({d.indicator})")
            lines.append(f"     <i>{d.description}</i>")
    else:
        lines.append(f"  Brak dywergencji")

    lines.append(f"\n📐 <b>Fibonacci ({fib_trend})</b>")
    current = float(df["Close"].iloc[-1])
    for fl in fibs:
        dist = abs(current - fl.price)
        pct = (dist / current) * 100
        marker = " ◀◀" if pct < 0.15 else (" ◀" if pct < 0.5 else "")
        lines.append(f"  {fl.label}: <code>${fl.price:.2f}</code>{marker}")

    lines.append(f"")
    lines.append(f"<i>⚠️ Analiza wzorców — dane pomocnicze</i>")

    return "\n".join(lines)


def format_ml_panel(df: pd.DataFrame, timeframe: str) -> str:
    """Format ML prediction panel for Telegram"""
    lines = [
        f"🤖 <b>PANEL ML ENSEMBLE — {timeframe.upper()}</b>",
    ]

    if not ML_AVAILABLE:
        lines.append(f"\n⚠️ ML Engine niedostępny")
        lines.append(f"  Zainstaluj: scikit-learn, scipy")
        return "\n".join(lines)

    try:
        engine = get_ml_engine()

        if not engine.is_trained:
            lines.append(f"\n⚠️ Model wymaga treningu!")
            lines.append(f"  Użyj przycisku 🎓 Trenuj ML")
            lines.append(f"\nℹ️ Trening używa danych historycznych")
            lines.append(f"  do nauki wzorców cenowych XAUUSD.")
            return "\n".join(lines)

        result = ml_predict(df)
        if result is None:
            lines.append(f"\n❌ Predykcja nie powiodła się")
            return "\n".join(lines)

        dir_icon = {"BUY": "🟢", "SELL": "🔴", "NEUTRAL": "⚪"}.get(result["direction"], "⚪")
        conf = result["confidence"]
        conf_bar = "█" * int(conf * 10) + "░" * (10 - int(conf * 10))

        lines.append(f"\n{dir_icon}  <b>Predykcja: {result['direction']}</b>")
        lines.append(f"  Pewność: [{conf_bar}] {conf:.0%}")

        if result.get("votes"):
            lines.append(f"\n📊 <b>Głosy modeli</b>")
            for model, vote in result["votes"].items():
                icon = "🟢" if vote == "BUY" else ("🔴" if vote == "SELL" else "⚪")
                lines.append(f"  {icon} {model}: {vote}")

        lines.append(f"\n  📈 Features: <code>{result.get('features_used', '?')}</code>")

        if engine.accuracy:
            lines.append(f"  🎯 Accuracy: <code>{engine.accuracy:.1%}</code>")

    except Exception as e:
        lines.append(f"\n❌ Błąd: {str(e)[:100]}")

    lines.append(f"")
    lines.append(f"<i>⚠️ ML to narzędzie pomocnicze</i>")
    return "\n".join(lines)
