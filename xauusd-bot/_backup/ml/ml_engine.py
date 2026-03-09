"""
ml_engine.py — Zaawansowany silnik uczenia maszynowego XAUUSD
Ensemble: Random Forest + Gradient Boosting + Extra Trees + Ridge
Walk-forward training, feature engineering, confidence scoring
"""

import os
import json
import pickle
import logging
import ctypes
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime
from typing import Optional, Tuple, Dict, List

from sklearn.ensemble import (
    RandomForestClassifier,
    GradientBoostingClassifier,
    ExtraTreesClassifier,
    VotingClassifier,
)
from sklearn.linear_model import RidgeClassifier
from sklearn.preprocessing import StandardScaler, RobustScaler
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import accuracy_score, classification_report
import warnings
warnings.filterwarnings("ignore")

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent
NATIVE_DIR = BASE_DIR / "native"
ML_DIR = BASE_DIR / "ml"
MODEL_DIR = ML_DIR / "models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

# ═══════════════ NATIVE LIBRARY LOADING ═══════════════

class NativeEngine:
    """Wrapper around C/C++ shared libraries for fast feature generation"""

    def __init__(self):
        self.c_lib = None
        self.cpp_lib = None
        self._load_libraries()

    def _load_libraries(self):
        try:
            c_path = NATIVE_DIR / "fast_calc.so"
            if c_path.exists():
                self.c_lib = ctypes.CDLL(str(c_path))
                self._setup_c_functions()
                logger.info("C library loaded: fast_calc.so")
        except Exception as e:
            logger.warning(f"Could not load C library: {e}")

        try:
            cpp_path = NATIVE_DIR / "ml_features.so"
            if cpp_path.exists():
                self.cpp_lib = ctypes.CDLL(str(cpp_path))
                self._setup_cpp_functions()
                logger.info("C++ library loaded: ml_features.so")
        except Exception as e:
            logger.warning(f"Could not load C++ library: {e}")

    def _setup_c_functions(self):
        lib = self.c_lib
        double_p = ctypes.POINTER(ctypes.c_double)
        int_p = ctypes.POINTER(ctypes.c_int)

        # generate_features
        lib.generate_features.restype = ctypes.c_int
        lib.generate_features.argtypes = [
            double_p, double_p, double_p, double_p, double_p,
            ctypes.c_int, double_p
        ]

        # detect_patterns
        lib.detect_patterns.restype = None
        lib.detect_patterns.argtypes = [
            double_p, double_p, double_p, double_p, int_p, ctypes.c_int
        ]

        # detect_divergence
        lib.detect_divergence.restype = ctypes.c_int
        lib.detect_divergence.argtypes = [double_p, double_p, ctypes.c_int, ctypes.c_int]

    def _setup_cpp_functions(self):
        lib = self.cpp_lib
        double_p = ctypes.POINTER(ctypes.c_double)

        lib.generate_advanced_features.restype = ctypes.c_int
        lib.generate_advanced_features.argtypes = [
            double_p, double_p, double_p, double_p, double_p,
            ctypes.c_int, double_p
        ]

        lib.hurst_exponent.restype = ctypes.c_double
        lib.hurst_exponent.argtypes = [double_p, ctypes.c_int, ctypes.c_int]

        lib.detect_regime.restype = ctypes.c_int
        lib.detect_regime.argtypes = [double_p, ctypes.c_int, ctypes.c_int]

    def get_c_features(self, df: pd.DataFrame) -> Optional[np.ndarray]:
        """Generate features using C library"""
        if self.c_lib is None:
            return None
        try:
            n = len(df)
            o = df["Open"].values.astype(np.float64)
            h = df["High"].values.astype(np.float64)
            l = df["Low"].values.astype(np.float64)
            c = df["Close"].values.astype(np.float64)
            v = df["Volume"].values.astype(np.float64) if "Volume" in df.columns else np.ones(n)

            features = np.zeros(64, dtype=np.float64)
            num_f = self.c_lib.generate_features(
                o.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                h.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                l.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                c.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                v.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                ctypes.c_int(n),
                features.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
            )
            return features[:num_f]
        except Exception as e:
            logger.warning(f"C feature generation failed: {e}")
            return None

    def get_cpp_features(self, df: pd.DataFrame) -> Optional[np.ndarray]:
        """Generate advanced features using C++ library"""
        if self.cpp_lib is None:
            return None
        try:
            n = len(df)
            o = df["Open"].values.astype(np.float64)
            h = df["High"].values.astype(np.float64)
            l = df["Low"].values.astype(np.float64)
            c = df["Close"].values.astype(np.float64)
            v = df["Volume"].values.astype(np.float64) if "Volume" in df.columns else np.ones(n)

            features = np.zeros(64, dtype=np.float64)
            num_f = self.cpp_lib.generate_advanced_features(
                o.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                h.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                l.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                c.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                v.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                ctypes.c_int(n),
                features.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
            )
            return features[:num_f]
        except Exception as e:
            logger.warning(f"C++ feature generation failed: {e}")
            return None

    def get_patterns(self, df: pd.DataFrame) -> Optional[np.ndarray]:
        """Detect candlestick patterns using C library"""
        if self.c_lib is None:
            return None
        try:
            n = len(df)
            o = df["Open"].values.astype(np.float64)
            h = df["High"].values.astype(np.float64)
            l = df["Low"].values.astype(np.float64)
            c = df["Close"].values.astype(np.float64)
            patterns = np.zeros(n, dtype=np.int32)

            self.c_lib.detect_patterns(
                o.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                h.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                l.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                c.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                patterns.ctypes.data_as(ctypes.POINTER(ctypes.c_int)),
                ctypes.c_int(n),
            )
            return patterns
        except Exception as e:
            logger.warning(f"Pattern detection failed: {e}")
            return None


# ═══════════════ PYTHON FEATURE ENGINEERING ═══════════════

def compute_python_features(df: pd.DataFrame) -> np.ndarray:
    """
    Pure-Python feature engineering (fallback when native libs not available,
    or as supplementary features)
    """
    c = df["Close"].astype(float).values
    h = df["High"].astype(float).values
    l = df["Low"].astype(float).values
    o = df["Open"].astype(float).values
    n = len(c)
    features = []

    # Returns at different horizons
    for period in [1, 2, 3, 5, 10, 20]:
        if n > period:
            features.append((c[-1] - c[-1 - period]) / c[-1 - period])
        else:
            features.append(0.0)

    # RSI
    deltas = np.diff(c)
    gains = np.where(deltas > 0, deltas, 0)
    losses = np.where(deltas < 0, -deltas, 0)
    for period in [6, 14, 21]:
        if len(gains) >= period:
            avg_g = np.mean(gains[-period:])
            avg_l = np.mean(losses[-period:])
            rsi = 100 - (100 / (1 + avg_g / (avg_l + 1e-10)))
            features.append(rsi)
        else:
            features.append(50.0)

    # EMA distances
    for period in [9, 21, 50]:
        if n >= period:
            mult = 2 / (period + 1)
            ema_val = np.mean(c[:period])
            for i in range(period, n):
                ema_val = (c[i] - ema_val) * mult + ema_val
            features.append((c[-1] - ema_val) / c[-1])
        else:
            features.append(0.0)

    # Bollinger Band position
    if n >= 20:
        sma20 = np.mean(c[-20:])
        std20 = np.std(c[-20:])
        bb_upper = sma20 + 2 * std20
        bb_lower = sma20 - 2 * std20
        bb_width = bb_upper - bb_lower
        features.append((c[-1] - bb_lower) / (bb_width + 1e-10))
        features.append(bb_width / c[-1])
    else:
        features.extend([0.5, 0.0])

    # Stochastic
    if n >= 14:
        low14 = np.min(l[-14:])
        high14 = np.max(h[-14:])
        k = 100 * (c[-1] - low14) / (high14 - low14 + 1e-10)
        features.append(k)
    else:
        features.append(50.0)

    # ATR normalized
    if n >= 15:
        tr = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))
        atr_val = np.mean(tr[-14:])
        features.append(atr_val / c[-1])
    else:
        features.append(0.0)

    # Volatility
    if n >= 21:
        rets = np.diff(c[-21:]) / c[-21:-1]
        features.append(np.std(rets))
        features.append(np.mean(rets))
    else:
        features.extend([0.0, 0.0])

    # Higher-order stats
    if n >= 30:
        rets = np.diff(c[-30:]) / c[-30:-1]
        from scipy import stats as sp_stats
        try:
            features.append(sp_stats.skew(rets))
            features.append(sp_stats.kurtosis(rets))
        except:
            features.extend([0.0, 0.0])
    else:
        features.extend([0.0, 0.0])

    # Candle body ratios
    body = abs(c[-1] - o[-1])
    total_range = h[-1] - l[-1] + 1e-10
    features.append(body / total_range)
    features.append((h[-1] - max(o[-1], c[-1])) / total_range)
    features.append((min(o[-1], c[-1]) - l[-1]) / total_range)

    # Price position in range (20)
    if n >= 20:
        range_high = np.max(h[-20:])
        range_low = np.min(l[-20:])
        features.append((c[-1] - range_low) / (range_high - range_low + 1e-10))
    else:
        features.append(0.5)

    # Trend direction (sign of linear regression slope)
    if n >= 20:
        x = np.arange(20)
        y = c[-20:]
        slope = np.polyfit(x, y, 1)[0]
        features.append(slope / c[-1])
    else:
        features.append(0.0)

    return np.array(features, dtype=np.float64)


# ═══════════════ LABEL GENERATION ═══════════════

def generate_labels(close: np.ndarray, lookahead: int = 5, threshold: float = 0.001) -> np.ndarray:
    """
    Generate labels for supervised learning:
    1 = BUY (price goes up by threshold)
    0 = SELL (price goes down by threshold)
    -1 = NEUTRAL (insufficient move) — filtered out during training
    """
    n = len(close)
    labels = np.full(n, -1, dtype=np.int32)

    for i in range(n - lookahead):
        future_max = np.max(close[i + 1:i + 1 + lookahead])
        future_min = np.min(close[i + 1:i + 1 + lookahead])
        future_close = close[i + lookahead]

        up_pct = (future_max - close[i]) / close[i]
        down_pct = (close[i] - future_min) / close[i]

        if up_pct > threshold and up_pct > down_pct:
            labels[i] = 1  # BUY
        elif down_pct > threshold and down_pct > up_pct:
            labels[i] = 0  # SELL
        # else: NEUTRAL (-1), skipped

    return labels


# ═══════════════ ML ENSEMBLE ═══════════════

class MLEnsemble:
    """
    Zaawansowany ensemble uczenia maszynowego:
    - Random Forest
    - Gradient Boosting
    - Extra Trees
    - Ridge Classifier
    + Walk-forward validation
    + Confidence scoring
    + Adaptive feature selection
    """

    def __init__(self, timeframe: str = "15m"):
        self.timeframe = timeframe
        self.native = NativeEngine()
        self.scaler = RobustScaler()
        self.model = None
        self.is_trained = False
        self.feature_names: List[str] = []
        self.training_metrics: Dict = {}
        self.model_path = MODEL_DIR / f"ensemble_{timeframe}.pkl"
        self.scaler_path = MODEL_DIR / f"scaler_{timeframe}.pkl"
        self.meta_path = MODEL_DIR / f"meta_{timeframe}.json"

        self._build_ensemble()
        self._try_load_model()

    def _build_ensemble(self):
        """Build the ensemble of classifiers"""
        rf = RandomForestClassifier(
            n_estimators=200,
            max_depth=12,
            min_samples_split=10,
            min_samples_leaf=5,
            max_features="sqrt",
            random_state=42,
            n_jobs=-1,
            class_weight="balanced",
        )

        gb = GradientBoostingClassifier(
            n_estimators=150,
            max_depth=6,
            learning_rate=0.05,
            subsample=0.8,
            min_samples_split=10,
            min_samples_leaf=5,
            random_state=42,
        )

        et = ExtraTreesClassifier(
            n_estimators=200,
            max_depth=15,
            min_samples_split=8,
            min_samples_leaf=4,
            max_features="sqrt",
            random_state=42,
            n_jobs=-1,
            class_weight="balanced",
        )

        ridge = RidgeClassifier(alpha=1.0, class_weight="balanced")

        self.model = VotingClassifier(
            estimators=[
                ("rf", rf),
                ("gb", gb),
                ("et", et),
                ("ridge", ridge),
            ],
            voting="hard",
        )

        # Store individual models for confidence scoring
        self.individual_models = {
            "Random Forest": rf,
            "Gradient Boosting": gb,
            "Extra Trees": et,
            "Ridge": ridge,
        }

    def extract_features(self, df: pd.DataFrame) -> np.ndarray:
        """Extract all features (native C/C++ + Python)"""
        features_parts = []

        # Python features (always available)
        py_features = compute_python_features(df)
        features_parts.append(py_features)

        # C features
        c_features = self.native.get_c_features(df)
        if c_features is not None:
            features_parts.append(c_features)

        # C++ advanced features
        cpp_features = self.native.get_cpp_features(df)
        if cpp_features is not None:
            features_parts.append(cpp_features)

        return np.concatenate(features_parts)

    def prepare_training_data(self, df: pd.DataFrame, lookahead: int = 5) -> Tuple[np.ndarray, np.ndarray]:
        """Prepare feature matrix X and label vector y"""
        close = df["Close"].astype(float).values
        labels = generate_labels(close, lookahead=lookahead, threshold=0.001)

        X_list = []
        y_list = []

        min_window = 60

        for i in range(min_window, len(df)):
            if labels[i] == -1:
                continue  # skip neutral

            sub_df = df.iloc[:i + 1].copy()
            try:
                features = self.extract_features(sub_df)
                if not np.any(np.isnan(features)) and not np.any(np.isinf(features)):
                    X_list.append(features)
                    y_list.append(labels[i])
            except Exception:
                continue

        if not X_list:
            return np.array([]), np.array([])

        return np.array(X_list), np.array(y_list)

    def train(self, df: pd.DataFrame, lookahead: int = 5) -> Dict:
        """Walk-forward training with time-series cross-validation"""
        logger.info(f"[ML] Training ensemble for {self.timeframe}...")

        X, y = self.prepare_training_data(df, lookahead)

        if len(X) < 50:
            return {"error": "Za mało danych treningowych", "samples": len(X)}

        # Scale features
        X_scaled = self.scaler.fit_transform(X)

        # Replace any remaining NaN/Inf
        X_scaled = np.nan_to_num(X_scaled, nan=0.0, posinf=0.0, neginf=0.0)

        # Time-series cross-validation
        tscv = TimeSeriesSplit(n_splits=min(5, max(2, len(X) // 30)))

        cv_scores = []
        for train_idx, test_idx in tscv.split(X_scaled):
            X_train, X_test = X_scaled[train_idx], X_scaled[test_idx]
            y_train, y_test = y[train_idx], y[test_idx]

            # Train individual models for confidence
            for name, model in self.individual_models.items():
                try:
                    model.fit(X_train, y_train)
                except Exception:
                    pass

            try:
                self.model.fit(X_train, y_train)
                y_pred = self.model.predict(X_test)
                score = accuracy_score(y_test, y_pred)
                cv_scores.append(score)
            except Exception as e:
                logger.warning(f"CV fold failed: {e}")

        # Final training on all data
        self.model.fit(X_scaled, y)
        for name, m in self.individual_models.items():
            try:
                m.fit(X_scaled, y)
            except:
                pass

        self.is_trained = True

        # Calc metrics
        self.training_metrics = {
            "samples": len(X),
            "buy_samples": int(np.sum(y == 1)),
            "sell_samples": int(np.sum(y == 0)),
            "features": X.shape[1],
            "cv_scores": [round(s, 4) for s in cv_scores],
            "mean_accuracy": round(np.mean(cv_scores), 4) if cv_scores else 0,
            "std_accuracy": round(np.std(cv_scores), 4) if cv_scores else 0,
            "trained_at": datetime.utcnow().isoformat(),
            "timeframe": self.timeframe,
        }

        # Save model
        self._save_model()

        logger.info(f"[ML] Training complete. Accuracy: {self.training_metrics['mean_accuracy']:.2%}")
        return self.training_metrics

    def predict(self, df: pd.DataFrame) -> Dict:
        """
        Make prediction with confidence scoring.
        Returns: dict with direction, confidence, individual_votes, etc.
        """
        if not self.is_trained:
            return {"error": "Model nie jest wytrenowany", "direction": "NEUTRAL", "confidence": 0}

        try:
            features = self.extract_features(df)
            features = np.nan_to_num(features, nan=0.0, posinf=0.0, neginf=0.0)
            features_scaled = self.scaler.transform(features.reshape(1, -1))
            features_scaled = np.nan_to_num(features_scaled, nan=0.0, posinf=0.0, neginf=0.0)

            # Ensemble prediction
            prediction = self.model.predict(features_scaled)[0]

            # Individual model votes for confidence
            votes = {}
            buy_votes = 0
            sell_votes = 0

            for name, model in self.individual_models.items():
                try:
                    pred = model.predict(features_scaled)[0]
                    votes[name] = "BUY" if pred == 1 else "SELL"
                    if pred == 1:
                        buy_votes += 1
                    else:
                        sell_votes += 1
                except Exception:
                    votes[name] = "N/A"

            total_votes = buy_votes + sell_votes
            if total_votes > 0:
                confidence = max(buy_votes, sell_votes) / total_votes * 100
            else:
                confidence = 50

            # Get probability estimates from models that support it
            probabilities = []
            for name, model in self.individual_models.items():
                if hasattr(model, "predict_proba"):
                    try:
                        prob = model.predict_proba(features_scaled)[0]
                        probabilities.append(prob)
                    except:
                        pass

            avg_prob = None
            if probabilities:
                avg_prob = np.mean(probabilities, axis=0)

            direction = "BUY" if prediction == 1 else "SELL"

            # Confidence adjustment based on agreement
            if buy_votes == total_votes or sell_votes == total_votes:
                confidence = min(confidence * 1.2, 100)  # unanimous
            elif abs(buy_votes - sell_votes) <= 1:
                confidence *= 0.7  # near-tie

            return {
                "direction": direction,
                "confidence": round(confidence, 1),
                "votes": votes,
                "buy_votes": buy_votes,
                "sell_votes": sell_votes,
                "probabilities": avg_prob.tolist() if avg_prob is not None else None,
                "metrics": self.training_metrics,
            }

        except Exception as e:
            logger.error(f"[ML] Prediction failed: {e}")
            return {"error": str(e), "direction": "NEUTRAL", "confidence": 0}

    def _save_model(self):
        try:
            with open(self.model_path, "wb") as f:
                pickle.dump(self.model, f)
            for name, m in self.individual_models.items():
                path = MODEL_DIR / f"{name.lower().replace(' ', '_')}_{self.timeframe}.pkl"
                with open(path, "wb") as f:
                    pickle.dump(m, f)
            with open(self.scaler_path, "wb") as f:
                pickle.dump(self.scaler, f)
            with open(self.meta_path, "w") as f:
                json.dump(self.training_metrics, f, indent=2)
            logger.info(f"[ML] Model saved for {self.timeframe}")
        except Exception as e:
            logger.error(f"[ML] Save failed: {e}")

    def _try_load_model(self):
        try:
            if self.model_path.exists() and self.scaler_path.exists():
                with open(self.model_path, "rb") as f:
                    self.model = pickle.load(f)
                with open(self.scaler_path, "rb") as f:
                    self.scaler = pickle.load(f)
                for name in self.individual_models:
                    path = MODEL_DIR / f"{name.lower().replace(' ', '_')}_{self.timeframe}.pkl"
                    if path.exists():
                        with open(path, "rb") as f:
                            self.individual_models[name] = pickle.load(f)
                if self.meta_path.exists():
                    with open(self.meta_path) as f:
                        self.training_metrics = json.load(f)
                self.is_trained = True
                logger.info(f"[ML] Model loaded for {self.timeframe}")
        except Exception as e:
            logger.warning(f"[ML] Could not load model: {e}")
            self.is_trained = False


# ═══════════════ GLOBAL ENGINE CACHE ═══════════════

_engines: Dict[str, MLEnsemble] = {}


def get_ml_engine(timeframe: str) -> MLEnsemble:
    global _engines
    if timeframe not in _engines:
        _engines[timeframe] = MLEnsemble(timeframe)
    return _engines[timeframe]


def train_model(timeframe: str, df: pd.DataFrame) -> Dict:
    engine = get_ml_engine(timeframe)
    return engine.train(df, lookahead=5)


def predict(timeframe: str, df: pd.DataFrame) -> Dict:
    engine = get_ml_engine(timeframe)
    return engine.predict(df)
