/*
 * fast_calc.c — Ultraszybkie obliczenia wskaźników technicznych
 * Kompilacja: gcc -O3 -march=native -ffast-math -shared -fPIC -o fast_calc.so fast_calc.c -lm
 *
 * Zoptymalizowane funkcje C dla:
 * - EMA, SMA, RSI, ATR, ADX, Stochastic, Bollinger Bands
 * - Rozpoznawanie formacji świecowych (11 wzorców)
 * - Obliczanie Fibonacci Retracement
 * - Obliczanie istotnych poziomów S/R
 * - Detekcja dywergencji RSI/MACD
 */

#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <float.h>

/* ═══════════ EMA ═══════════ */
void ema(const double *close, double *out, int n, int period) {
    if (n < period) return;
    double multiplier = 2.0 / (period + 1.0);
    
    /* SMA jako seed */
    double sum = 0.0;
    for (int i = 0; i < period; i++) sum += close[i];
    out[period - 1] = sum / period;
    
    for (int i = period; i < n; i++) {
        out[i] = (close[i] - out[i-1]) * multiplier + out[i-1];
    }
}

/* ═══════════ SMA ═══════════ */
void sma(const double *close, double *out, int n, int period) {
    if (n < period) return;
    double sum = 0.0;
    for (int i = 0; i < period; i++) sum += close[i];
    out[period - 1] = sum / period;
    
    for (int i = period; i < n; i++) {
        sum += close[i] - close[i - period];
        out[i] = sum / period;
    }
}

/* ═══════════ RSI ═══════════ */
void rsi(const double *close, double *out, int n, int period) {
    if (n < period + 1) return;
    
    double avg_gain = 0.0, avg_loss = 0.0;
    for (int i = 1; i <= period; i++) {
        double change = close[i] - close[i-1];
        if (change > 0) avg_gain += change;
        else avg_loss -= change;
    }
    avg_gain /= period;
    avg_loss /= period;
    
    if (avg_loss == 0.0) out[period] = 100.0;
    else out[period] = 100.0 - (100.0 / (1.0 + avg_gain / avg_loss));
    
    for (int i = period + 1; i < n; i++) {
        double change = close[i] - close[i-1];
        double gain = change > 0 ? change : 0.0;
        double loss = change < 0 ? -change : 0.0;
        avg_gain = (avg_gain * (period - 1) + gain) / period;
        avg_loss = (avg_loss * (period - 1) + loss) / period;
        
        if (avg_loss == 0.0) out[i] = 100.0;
        else out[i] = 100.0 - (100.0 / (1.0 + avg_gain / avg_loss));
    }
}

/* ═══════════ ATR (True Range) ═══════════ */
void atr(const double *high, const double *low, const double *close,
         double *out, int n, int period) {
    if (n < period + 1) return;
    
    double *tr = (double *)calloc(n, sizeof(double));
    tr[0] = high[0] - low[0];
    
    for (int i = 1; i < n; i++) {
        double h_l = high[i] - low[i];
        double h_c = fabs(high[i] - close[i-1]);
        double l_c = fabs(low[i] - close[i-1]);
        tr[i] = fmax(h_l, fmax(h_c, l_c));
    }
    
    double sum = 0.0;
    for (int i = 0; i < period; i++) sum += tr[i];
    out[period - 1] = sum / period;
    
    for (int i = period; i < n; i++) {
        out[i] = (out[i-1] * (period - 1) + tr[i]) / period;
    }
    
    free(tr);
}

/* ═══════════ MACD ═══════════ */
void macd(const double *close, double *macd_line, double *signal_line,
          double *histogram, int n, int fast, int slow, int signal_p) {
    if (n < slow) return;
    
    double *ema_fast = (double *)calloc(n, sizeof(double));
    double *ema_slow = (double *)calloc(n, sizeof(double));
    
    ema(close, ema_fast, n, fast);
    ema(close, ema_slow, n, slow);
    
    for (int i = slow - 1; i < n; i++) {
        macd_line[i] = ema_fast[i] - ema_slow[i];
    }
    
    /* Signal line = EMA of MACD line */
    double mult = 2.0 / (signal_p + 1.0);
    int start = slow - 1 + signal_p - 1;
    if (start < n) {
        double sum = 0.0;
        for (int i = slow - 1; i < slow - 1 + signal_p; i++) sum += macd_line[i];
        signal_line[start] = sum / signal_p;
        
        for (int i = start + 1; i < n; i++) {
            signal_line[i] = (macd_line[i] - signal_line[i-1]) * mult + signal_line[i-1];
        }
    }
    
    for (int i = start; i < n; i++) {
        histogram[i] = macd_line[i] - signal_line[i];
    }
    
    free(ema_fast);
    free(ema_slow);
}

/* ═══════════ Bollinger Bands ═══════════ */
void bollinger(const double *close, double *upper, double *mid, double *lower,
               int n, int period, double std_mult) {
    if (n < period) return;
    
    sma(close, mid, n, period);
    
    for (int i = period - 1; i < n; i++) {
        double sum_sq = 0.0;
        for (int j = i - period + 1; j <= i; j++) {
            double diff = close[j] - mid[i];
            sum_sq += diff * diff;
        }
        double std = sqrt(sum_sq / period);
        upper[i] = mid[i] + std_mult * std;
        lower[i] = mid[i] - std_mult * std;
    }
}

/* ═══════════ Stochastic ═══════════ */
void stochastic(const double *high, const double *low, const double *close,
                double *k_out, double *d_out, int n, int k_period, int d_period) {
    if (n < k_period) return;
    
    for (int i = k_period - 1; i < n; i++) {
        double highest = -DBL_MAX, lowest = DBL_MAX;
        for (int j = i - k_period + 1; j <= i; j++) {
            if (high[j] > highest) highest = high[j];
            if (low[j] < lowest) lowest = low[j];
        }
        double range = highest - lowest;
        k_out[i] = range > 0 ? 100.0 * (close[i] - lowest) / range : 50.0;
    }
    
    /* %D = SMA of %K */
    for (int i = k_period - 1 + d_period - 1; i < n; i++) {
        double sum = 0.0;
        for (int j = i - d_period + 1; j <= i; j++) sum += k_out[j];
        d_out[i] = sum / d_period;
    }
}

/* ═══════════ ADX ═══════════ */
void adx(const double *high, const double *low, const double *close,
         double *adx_out, double *pdi_out, double *mdi_out,
         int n, int period) {
    if (n < 2 * period + 1) return;
    
    double *atr_arr = (double *)calloc(n, sizeof(double));
    atr(high, low, close, atr_arr, n, period);
    
    double *plus_dm = (double *)calloc(n, sizeof(double));
    double *minus_dm = (double *)calloc(n, sizeof(double));
    
    for (int i = 1; i < n; i++) {
        double up = high[i] - high[i-1];
        double down = low[i-1] - low[i];
        plus_dm[i] = (up > down && up > 0) ? up : 0.0;
        minus_dm[i] = (down > up && down > 0) ? down : 0.0;
    }
    
    /* Smoothed DM */
    double sm_pdm = 0, sm_mdm = 0;
    for (int i = 1; i <= period; i++) { sm_pdm += plus_dm[i]; sm_mdm += minus_dm[i]; }
    
    for (int i = period; i < n; i++) {
        if (i == period) {
            /* initial */
        } else {
            sm_pdm = sm_pdm - sm_pdm / period + plus_dm[i];
            sm_mdm = sm_mdm - sm_mdm / period + minus_dm[i];
        }
        double a = atr_arr[i];
        pdi_out[i] = a > 0 ? 100.0 * (sm_pdm / period) / a : 0;
        mdi_out[i] = a > 0 ? 100.0 * (sm_mdm / period) / a : 0;
        
        double di_sum = pdi_out[i] + mdi_out[i];
        double dx = di_sum > 0 ? 100.0 * fabs(pdi_out[i] - mdi_out[i]) / di_sum : 0;
        
        if (i == 2 * period - 1) {
            /* Seed ADX */
            double sum = 0;
            /* Approximate: use current DX */
            adx_out[i] = dx;
        } else if (i > 2 * period - 1) {
            adx_out[i] = (adx_out[i-1] * (period - 1) + dx) / period;
        }
    }
    
    free(atr_arr);
    free(plus_dm);
    free(minus_dm);
}

/* ═══════════════════════════════════════════
 *  ROZPOZNAWANIE FORMACJI ŚWIECOWYCH
 *  Zwraca tablicę int: >0 = bycza, <0 = niedźwiedzia
 *  Wartość = siła formacji (1-3)
 * ═══════════════════════════════════════════ */

typedef struct {
    double open, high, low, close;
} Candle;

static inline double body(Candle c) { return fabs(c.close - c.open); }
static inline double upper_wick(Candle c) { return c.high - fmax(c.open, c.close); }
static inline double lower_wick(Candle c) { return fmin(c.open, c.close) - c.low; }
static inline double range_c(Candle c) { return c.high - c.low; }
static inline int is_bull(Candle c) { return c.close > c.open; }
static inline int is_bear(Candle c) { return c.close < c.open; }

void detect_patterns(const double *open, const double *high,
                     const double *low, const double *close,
                     int *patterns, int n) {
    /* patterns[i] encodes bitfield:
     * bit 0: Doji
     * bit 1: Hammer / Hanging Man
     * bit 2: Engulfing
     * bit 3: Morning/Evening Star
     * bit 4: Three White Soldiers / Black Crows
     * bit 5: Piercing / Dark Cloud
     * bit 6: Harami
     * bit 7: Shooting Star / Inverted Hammer
     * bit 8: Tweezer Top/Bottom
     * bit 9: Marubozu
     * bit 10: Three Inside Up/Down
     * Sign: + bullish, - bearish
     */
    memset(patterns, 0, n * sizeof(int));
    
    for (int i = 0; i < n; i++) {
        Candle c = {open[i], high[i], low[i], close[i]};
        double b = body(c);
        double r = range_c(c);
        if (r == 0) continue;
        double body_ratio = b / r;
        
        /* --- Doji --- */
        if (body_ratio < 0.1 && r > 0) {
            patterns[i] |= (1 << 0); /* neutral */
        }
        
        /* --- Marubozu --- */
        if (body_ratio > 0.9) {
            patterns[i] |= is_bull(c) ? (1 << 9) : -(1 << 9);
        }
        
        /* --- Hammer / Shooting Star --- */
        double lw = lower_wick(c);
        double uw = upper_wick(c);
        if (lw > 2.0 * b && uw < b * 0.3 && b > 0) {
            patterns[i] |= (1 << 1); /* bullish hammer */
        }
        if (uw > 2.0 * b && lw < b * 0.3 && b > 0) {
            patterns[i] |= -(1 << 7); /* bearish shooting star */
        }
        
        if (i < 1) continue;
        Candle p = {open[i-1], high[i-1], low[i-1], close[i-1]};
        
        /* --- Engulfing --- */
        if (is_bear(p) && is_bull(c) && c.open <= p.close && c.close >= p.open) {
            patterns[i] |= (1 << 2); /* bullish engulfing */
        }
        if (is_bull(p) && is_bear(c) && c.open >= p.close && c.close <= p.open) {
            patterns[i] |= -(1 << 2); /* bearish engulfing */
        }
        
        /* --- Harami --- */
        if (is_bear(p) && is_bull(c) && c.open >= p.close && c.close <= p.open && body(c) < body(p) * 0.5) {
            patterns[i] |= (1 << 6); /* bullish harami */
        }
        if (is_bull(p) && is_bear(c) && c.open <= p.close && c.close >= p.open && body(c) < body(p) * 0.5) {
            patterns[i] |= -(1 << 6); /* bearish harami */
        }
        
        /* --- Piercing / Dark Cloud --- */
        double p_mid = (p.open + p.close) / 2.0;
        if (is_bear(p) && is_bull(c) && c.open < p.close && c.close > p_mid && c.close < p.open) {
            patterns[i] |= (1 << 5); /* piercing */
        }
        if (is_bull(p) && is_bear(c) && c.open > p.close && c.close < p_mid && c.close > p.open) {
            patterns[i] |= -(1 << 5); /* dark cloud */
        }
        
        /* --- Tweezer --- */
        if (fabs(low[i] - low[i-1]) < r * 0.02 && is_bear(p) && is_bull(c)) {
            patterns[i] |= (1 << 8); /* tweezer bottom */
        }
        if (fabs(high[i] - high[i-1]) < r * 0.02 && is_bull(p) && is_bear(c)) {
            patterns[i] |= -(1 << 8); /* tweezer top */
        }
        
        if (i < 2) continue;
        Candle pp = {open[i-2], high[i-2], low[i-2], close[i-2]};
        
        /* --- Morning / Evening Star --- */
        double mid_body = body(p);
        if (is_bear(pp) && mid_body < body(pp) * 0.3 && is_bull(c) && c.close > (pp.open + pp.close) / 2.0) {
            patterns[i] |= (1 << 3); /* morning star */
        }
        if (is_bull(pp) && mid_body < body(pp) * 0.3 && is_bear(c) && c.close < (pp.open + pp.close) / 2.0) {
            patterns[i] |= -(1 << 3); /* evening star */
        }
        
        /* --- Three White Soldiers / Three Black Crows --- */
        if (is_bull(pp) && is_bull(p) && is_bull(c) &&
            p.close > pp.close && c.close > p.close &&
            body(pp) > range_c(pp) * 0.5 && body(p) > range_c(p) * 0.5 && body(c) > range_c(c) * 0.5) {
            patterns[i] |= (1 << 4); /* three white soldiers */
        }
        if (is_bear(pp) && is_bear(p) && is_bear(c) &&
            p.close < pp.close && c.close < p.close &&
            body(pp) > range_c(pp) * 0.5 && body(p) > range_c(p) * 0.5 && body(c) > range_c(c) * 0.5) {
            patterns[i] |= -(1 << 4); /* three black crows */
        }
        
        /* --- Three Inside Up/Down --- */
        if (is_bear(pp) && is_bull(p) && p.open >= pp.close && p.close <= pp.open &&
            body(p) < body(pp) * 0.5 && is_bull(c) && c.close > pp.open) {
            patterns[i] |= (1 << 10); /* three inside up */
        }
        if (is_bull(pp) && is_bear(p) && p.open <= pp.close && p.close >= pp.open &&
            body(p) < body(pp) * 0.5 && is_bear(c) && c.close < pp.open) {
            patterns[i] |= -(1 << 10); /* three inside down */
        }
    }
}

/* ═══════════ Fibonacci Levels ═══════════ */
void fibonacci_levels(double swing_high, double swing_low,
                      double *levels, int *n_levels) {
    double fib_ratios[] = {0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0, 1.272, 1.618};
    *n_levels = 9;
    double range = swing_high - swing_low;
    
    for (int i = 0; i < 9; i++) {
        levels[i] = swing_high - fib_ratios[i] * range;
    }
}

/* ═══════════ Swing High/Low Detection ═══════════ */
void find_swings(const double *high, const double *low, int n,
                 int *swing_highs, int *swing_lows,
                 int *n_sh, int *n_sl, int lookback) {
    *n_sh = 0;
    *n_sl = 0;
    
    for (int i = lookback; i < n - lookback; i++) {
        int is_high = 1, is_low = 1;
        for (int j = i - lookback; j <= i + lookback; j++) {
            if (j == i) continue;
            if (high[j] >= high[i]) is_high = 0;
            if (low[j] <= low[i]) is_low = 0;
        }
        if (is_high) { swing_highs[*n_sh] = i; (*n_sh)++; }
        if (is_low)  { swing_lows[*n_sl] = i; (*n_sl)++; }
    }
}

/* ═══════════ Divergence Detection ═══════════ */
/* Returns: 1=bullish divergence, -1=bearish divergence, 0=none */
int detect_divergence(const double *price, const double *indicator,
                      int n, int lookback) {
    if (n < lookback * 2) return 0;
    
    /* Find two recent lows/highs in price */
    int last = n - 1;
    double price_now = price[last];
    double ind_now = indicator[last];
    
    /* Look for previous swing low */
    double prev_low_price = DBL_MAX;
    double prev_low_ind = 0;
    int found_low = 0;
    
    double prev_high_price = -DBL_MAX;
    double prev_high_ind = 0;
    int found_high = 0;
    
    for (int i = last - 3; i >= last - lookback && i >= 2; i--) {
        /* Local minimum */
        if (price[i] < price[i-1] && price[i] < price[i+1] && price[i] < price[i-2]) {
            if (!found_low) {
                prev_low_price = price[i];
                prev_low_ind = indicator[i];
                found_low = 1;
            }
        }
        /* Local maximum */
        if (price[i] > price[i-1] && price[i] > price[i+1] && price[i] > price[i-2]) {
            if (!found_high) {
                prev_high_price = price[i];
                prev_high_ind = indicator[i];
                found_high = 1;
            }
        }
    }
    
    /* Bullish divergence: price lower low, indicator higher low */
    if (found_low && price_now < prev_low_price && ind_now > prev_low_ind) {
        return 1;
    }
    
    /* Bearish divergence: price higher high, indicator lower high */
    if (found_high && price_now > prev_high_price && ind_now < prev_high_ind) {
        return -1;
    }
    
    return 0;
}

/* ═══════════ Feature Generation for ML ═══════════ */
/* Generates a feature vector for the last candle. Returns number of features */
int generate_features(const double *open, const double *high,
                      const double *low, const double *close,
                      const double *volume, int n,
                      double *features) {
    if (n < 60) return 0;
    int idx = 0;
    int last = n - 1;
    
    /* RSI features */
    double *rsi_arr = (double *)calloc(n, sizeof(double));
    rsi(close, rsi_arr, n, 14);
    features[idx++] = rsi_arr[last];                         /* 0: RSI 14 */
    double *rsi6 = (double *)calloc(n, sizeof(double));
    rsi(close, rsi6, n, 6);
    features[idx++] = rsi6[last];                            /* 1: RSI 6 */
    features[idx++] = rsi_arr[last] - rsi_arr[last - 1];    /* 2: RSI momentum */
    
    /* MACD features */
    double *ml_arr = (double *)calloc(n, sizeof(double));
    double *sl_arr = (double *)calloc(n, sizeof(double));
    double *hist = (double *)calloc(n, sizeof(double));
    macd(close, ml_arr, sl_arr, hist, n, 12, 26, 9);
    features[idx++] = hist[last];                            /* 3: MACD hist */
    features[idx++] = hist[last] - hist[last-1];             /* 4: MACD hist delta */
    features[idx++] = ml_arr[last] - sl_arr[last];           /* 5: MACD - signal */
    
    /* Bollinger features */
    double *bb_u = (double *)calloc(n, sizeof(double));
    double *bb_m = (double *)calloc(n, sizeof(double));
    double *bb_l = (double *)calloc(n, sizeof(double));
    bollinger(close, bb_u, bb_m, bb_l, n, 20, 2.0);
    double bb_width = bb_u[last] - bb_l[last];
    features[idx++] = bb_width > 0 ? (close[last] - bb_l[last]) / bb_width : 0.5; /* 6: BB position */
    features[idx++] = bb_width;                              /* 7: BB width */
    
    /* Stochastic features */
    double *k_arr = (double *)calloc(n, sizeof(double));
    double *d_arr = (double *)calloc(n, sizeof(double));
    stochastic(high, low, close, k_arr, d_arr, n, 14, 3);
    features[idx++] = k_arr[last];                           /* 8: Stoch %K */
    features[idx++] = d_arr[last];                           /* 9: Stoch %D */
    features[idx++] = k_arr[last] - d_arr[last];             /* 10: K-D cross */
    
    /* EMA features */
    double *ema9 = (double *)calloc(n, sizeof(double));
    double *ema21 = (double *)calloc(n, sizeof(double));
    double *ema50 = (double *)calloc(n, sizeof(double));
    ema(close, ema9, n, 9);
    ema(close, ema21, n, 21);
    ema(close, ema50, n, 50);
    features[idx++] = close[last] - ema9[last];              /* 11: price - EMA9 */
    features[idx++] = close[last] - ema21[last];             /* 12: price - EMA21 */
    features[idx++] = close[last] - ema50[last];             /* 13: price - EMA50 */
    features[idx++] = ema9[last] - ema21[last];              /* 14: EMA9 - EMA21 */
    features[idx++] = ema21[last] - ema50[last];             /* 15: EMA21 - EMA50 */
    
    /* ATR features */
    double *atr_arr = (double *)calloc(n, sizeof(double));
    atr(high, low, close, atr_arr, n, 14);
    features[idx++] = atr_arr[last];                         /* 16: ATR */
    features[idx++] = atr_arr[last] > 0 ? (close[last] - close[last-1]) / atr_arr[last] : 0; /* 17: normalized return */
    
    /* ADX features */
    double *adx_arr = (double *)calloc(n, sizeof(double));
    double *pdi_arr = (double *)calloc(n, sizeof(double));
    double *mdi_arr = (double *)calloc(n, sizeof(double));
    adx(high, low, close, adx_arr, pdi_arr, mdi_arr, n, 14);
    features[idx++] = adx_arr[last];                         /* 18: ADX */
    features[idx++] = pdi_arr[last] - mdi_arr[last];         /* 19: +DI - -DI */
    
    /* Price action features */
    features[idx++] = (close[last] - open[last]) / (high[last] - low[last] + 1e-10); /* 20: body/range ratio */
    features[idx++] = (high[last] - fmax(open[last], close[last])) / (high[last] - low[last] + 1e-10); /* 21: upper wick ratio */
    features[idx++] = (fmin(open[last], close[last]) - low[last]) / (high[last] - low[last] + 1e-10);  /* 22: lower wick ratio */
    
    /* Returns at different lookbacks */
    for (int lb = 1; lb <= 5; lb++) {
        if (last >= lb) {
            features[idx++] = (close[last] - close[last - lb]) / close[last - lb]; /* 23-27: returns */
        } else {
            features[idx++] = 0;
        }
    }
    
    /* Volatility features */
    double sum_ret = 0, sum_ret2 = 0;
    int vol_period = 20;
    for (int i = last - vol_period + 1; i <= last && i > 0; i++) {
        double r = (close[i] - close[i-1]) / close[i-1];
        sum_ret += r;
        sum_ret2 += r * r;
    }
    double mean_ret = sum_ret / vol_period;
    features[idx++] = sqrt(sum_ret2 / vol_period - mean_ret * mean_ret); /* 28: realized vol */
    
    /* Volume features (if available) */
    if (volume) {
        double vol_sma = 0;
        for (int i = last - 19; i <= last && i >= 0; i++) vol_sma += volume[i];
        vol_sma /= 20.0;
        features[idx++] = vol_sma > 0 ? volume[last] / vol_sma : 1.0; /* 29: volume ratio */
    } else {
        features[idx++] = 1.0;
    }
    
    /* Divergence signals */
    features[idx++] = (double)detect_divergence(close, rsi_arr, n, 30); /* 30: RSI divergence */
    
    /* Candle pattern */
    int *pat = (int *)calloc(n, sizeof(int));
    detect_patterns(open, high, low, close, pat, n);
    features[idx++] = (double)pat[last]; /* 31: pattern signal */
    
    free(rsi_arr); free(rsi6); free(ml_arr); free(sl_arr); free(hist);
    free(bb_u); free(bb_m); free(bb_l); free(k_arr); free(d_arr);
    free(ema9); free(ema21); free(ema50); free(atr_arr);
    free(adx_arr); free(pdi_arr); free(mdi_arr); free(pat);
    
    return idx; /* number of features generated */
}
