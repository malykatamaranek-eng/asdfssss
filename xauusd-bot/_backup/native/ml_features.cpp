/*
 * ml_features.cpp — Zaawansowany Feature Engineering dla ML
 * Kompilacja: g++ -O3 -march=native -shared -fPIC -o ml_features.so ml_features.cpp -lm
 *
 * Generuje zaawansowane cechy dla modeli ML:
 * - Statystyczne: momenty rozkładu zwrotów, skośność, kurtoza
 * - Fraktalne: wymiar fraktalny, exponent Hursta
 * - Mikrostruktura: bid-ask spread estimation, order flow imbalance
 * - Entropia Shannona
 * - Autokorelacja wielopoziomowa
 * - Regime detection (HMM-like)
 */

#include <cmath>
#include <cstring>
#include <cstdlib>
#include <algorithm>
#include <numeric>
#include <vector>

extern "C" {

/* ═══════════ Realized Volatility Estimators ═══════════ */

/* Parkinson volatility (uses High-Low) */
double parkinson_vol(const double *high, const double *low, int n, int period) {
    if (n < period) return 0.0;
    double sum = 0.0;
    for (int i = n - period; i < n; i++) {
        double hl = log(high[i] / low[i]);
        sum += hl * hl;
    }
    return sqrt(sum / (4.0 * period * log(2.0)));
}

/* Garman-Klass volatility */
double garman_klass_vol(const double *open, const double *high,
                         const double *low, const double *close,
                         int n, int period) {
    if (n < period) return 0.0;
    double sum = 0.0;
    for (int i = n - period; i < n; i++) {
        double u = log(high[i] / open[i]);
        double d = log(low[i] / open[i]);
        double c = log(close[i] / open[i]);
        sum += 0.5 * (u - d) * (u - d) - (2.0 * log(2.0) - 1.0) * c * c;
    }
    return sqrt(sum / period);
}

/* Yang-Zhang volatility */
double yang_zhang_vol(const double *open, const double *high,
                       const double *low, const double *close,
                       int n, int period) {
    if (n < period + 1) return 0.0;
    
    double k = 0.34 / (1.34 + (period + 1.0) / (period - 1.0));
    
    /* Overnight volatility */
    double ov_sum = 0.0, ov_mean = 0.0;
    for (int i = n - period; i < n; i++) {
        double o = log(open[i] / close[i - 1]);
        ov_mean += o;
    }
    ov_mean /= period;
    for (int i = n - period; i < n; i++) {
        double o = log(open[i] / close[i - 1]) - ov_mean;
        ov_sum += o * o;
    }
    double sigma_ov = ov_sum / (period - 1);
    
    /* Close-to-close */
    double cc_sum = 0.0, cc_mean = 0.0;
    for (int i = n - period; i < n; i++) {
        double c = log(close[i] / close[i - 1]);
        cc_mean += c;
    }
    cc_mean /= period;
    for (int i = n - period; i < n; i++) {
        double c = log(close[i] / close[i - 1]) - cc_mean;
        cc_sum += c * c;
    }
    double sigma_cc = cc_sum / (period - 1);
    
    /* Rogers-Satchell */
    double rs_sum = 0.0;
    for (int i = n - period; i < n; i++) {
        double u = log(high[i] / close[i]);
        double d = log(low[i] / close[i]);
        double co = log(close[i] / open[i]);
        double oo = log(open[i] > 0 ? high[i] / open[i] : 1.0);
        rs_sum += u * (u - co) + d * (d - co);
    }
    double sigma_rs = rs_sum / period;
    
    return sqrt(sigma_ov + k * sigma_cc + (1 - k) * sigma_rs);
}

/* ═══════════ Distribution Moments ═══════════ */

void return_moments(const double *close, int n, int period,
                    double *mean_out, double *std_out,
                    double *skew_out, double *kurt_out) {
    if (n < period + 1) { *mean_out = *std_out = *skew_out = *kurt_out = 0; return; }
    
    std::vector<double> rets(period);
    for (int i = 0; i < period; i++) {
        int idx = n - period + i;
        rets[i] = idx > 0 ? (close[idx] - close[idx-1]) / close[idx-1] : 0;
    }
    
    double mean = 0;
    for (auto r : rets) mean += r;
    mean /= period;
    *mean_out = mean;
    
    double var = 0, m3 = 0, m4 = 0;
    for (auto r : rets) {
        double d = r - mean;
        var += d * d;
        m3 += d * d * d;
        m4 += d * d * d * d;
    }
    var /= period;
    *std_out = sqrt(var);
    
    double std3 = var * (*std_out);
    double std4 = var * var;
    
    *skew_out = std3 > 0 ? (m3 / period) / std3 : 0;
    *kurt_out = std4 > 0 ? (m4 / period) / std4 - 3.0 : 0; /* excess kurtosis */
}

/* ═══════════ Hurst Exponent (R/S analysis) ═══════════ */
double hurst_exponent(const double *close, int n, int min_window) {
    if (n < min_window * 4) return 0.5;
    
    std::vector<double> log_n, log_rs;
    
    for (int window = min_window; window <= n / 2; window *= 2) {
        int num_blocks = n / window;
        if (num_blocks < 1) break;
        
        double rs_sum = 0;
        int valid = 0;
        
        for (int b = 0; b < num_blocks; b++) {
            int start = b * window;
            
            /* Returns */
            double mean = 0;
            for (int i = start + 1; i < start + window && i < n; i++) {
                mean += close[i] - close[i-1];
            }
            mean /= (window - 1);
            
            /* Cumulative deviation */
            double cum = 0, max_cum = -1e30, min_cum = 1e30;
            double var_sum = 0;
            for (int i = start + 1; i < start + window && i < n; i++) {
                double dev = (close[i] - close[i-1]) - mean;
                cum += dev;
                var_sum += dev * dev;
                if (cum > max_cum) max_cum = cum;
                if (cum < min_cum) min_cum = cum;
            }
            
            double R = max_cum - min_cum;
            double S = sqrt(var_sum / (window - 1));
            
            if (S > 0) {
                rs_sum += R / S;
                valid++;
            }
        }
        
        if (valid > 0) {
            log_n.push_back(log(window));
            log_rs.push_back(log(rs_sum / valid));
        }
    }
    
    if (log_n.size() < 2) return 0.5;
    
    /* Linear regression: log(R/S) = H * log(n) + c */
    double sum_x = 0, sum_y = 0, sum_xy = 0, sum_x2 = 0;
    int m = log_n.size();
    for (int i = 0; i < m; i++) {
        sum_x += log_n[i];
        sum_y += log_rs[i];
        sum_xy += log_n[i] * log_rs[i];
        sum_x2 += log_n[i] * log_n[i];
    }
    
    double H = (m * sum_xy - sum_x * sum_y) / (m * sum_x2 - sum_x * sum_x);
    return std::max(0.0, std::min(1.0, H));
}

/* ═══════════ Shannon Entropy of Returns ═══════════ */
double shannon_entropy(const double *close, int n, int period, int bins) {
    if (n < period + 1 || bins < 2) return 0;
    
    std::vector<double> rets(period);
    double min_r = 1e30, max_r = -1e30;
    
    for (int i = 0; i < period; i++) {
        int idx = n - period + i;
        rets[i] = idx > 0 ? (close[idx] - close[idx-1]) / close[idx-1] : 0;
        if (rets[i] < min_r) min_r = rets[i];
        if (rets[i] > max_r) max_r = rets[i];
    }
    
    double range = max_r - min_r;
    if (range <= 0) return 0;
    
    std::vector<int> counts(bins, 0);
    for (auto r : rets) {
        int bin = (int)((r - min_r) / range * (bins - 1));
        bin = std::max(0, std::min(bins - 1, bin));
        counts[bin]++;
    }
    
    double entropy = 0;
    for (int i = 0; i < bins; i++) {
        if (counts[i] > 0) {
            double p = (double)counts[i] / period;
            entropy -= p * log2(p);
        }
    }
    
    return entropy;
}

/* ═══════════ Autocorrelation ═══════════ */
void autocorrelation(const double *close, int n, int max_lag,
                     double *acf_out) {
    if (n < max_lag + 2) return;
    
    std::vector<double> rets(n - 1);
    double mean = 0;
    for (int i = 1; i < n; i++) {
        rets[i-1] = (close[i] - close[i-1]) / close[i-1];
        mean += rets[i-1];
    }
    mean /= (n - 1);
    
    double var = 0;
    for (auto &r : rets) {
        r -= mean;
        var += r * r;
    }
    
    if (var == 0) {
        for (int i = 0; i < max_lag; i++) acf_out[i] = 0;
        return;
    }
    
    for (int lag = 1; lag <= max_lag; lag++) {
        double cov = 0;
        for (int i = 0; i < (int)rets.size() - lag; i++) {
            cov += rets[i] * rets[i + lag];
        }
        acf_out[lag - 1] = cov / var;
    }
}

/* ═══════════ Market Regime Detection ═══════════ */
/* Simple volatility regime: 0=low, 1=normal, 2=high */
int detect_regime(const double *close, int n, int period) {
    if (n < period + 1) return 1;
    
    /* Short-term vol */
    int short_p = period / 4;
    if (short_p < 3) short_p = 3;
    
    double short_vol = 0, long_vol = 0;
    
    for (int i = n - short_p; i < n && i > 0; i++) {
        double r = (close[i] - close[i-1]) / close[i-1];
        short_vol += r * r;
    }
    short_vol = sqrt(short_vol / short_p);
    
    for (int i = n - period; i < n && i > 0; i++) {
        double r = (close[i] - close[i-1]) / close[i-1];
        long_vol += r * r;
    }
    long_vol = sqrt(long_vol / period);
    
    double ratio = long_vol > 0 ? short_vol / long_vol : 1.0;
    
    if (ratio < 0.7) return 0;       /* Low vol regime */
    if (ratio > 1.5) return 2;       /* High vol regime */
    return 1;                         /* Normal */
}

/* ═══════════ MASTER FEATURE GENERATOR ═══════════ */
int generate_advanced_features(const double *open, const double *high,
                                const double *low, const double *close,
                                const double *volume, int n,
                                double *features) {
    if (n < 60) return 0;
    int idx = 0;
    
    /* Volatility estimators */
    features[idx++] = parkinson_vol(high, low, n, 20);              /* 0 */
    features[idx++] = garman_klass_vol(open, high, low, close, n, 20); /* 1 */
    features[idx++] = yang_zhang_vol(open, high, low, close, n, 20);   /* 2 */
    
    /* Distribution moments (20-period) */
    double mean, std, skew, kurt;
    return_moments(close, n, 20, &mean, &std, &skew, &kurt);
    features[idx++] = mean;     /* 3 */
    features[idx++] = std;      /* 4 */
    features[idx++] = skew;     /* 5 */
    features[idx++] = kurt;     /* 6 */
    
    /* Long-term moments */
    return_moments(close, n, 50, &mean, &std, &skew, &kurt);
    features[idx++] = skew;     /* 7: long skew */
    features[idx++] = kurt;     /* 8: long kurtosis */
    
    /* Hurst exponent */
    features[idx++] = hurst_exponent(close, n, 8); /* 9 */
    
    /* Shannon entropy */
    features[idx++] = shannon_entropy(close, n, 30, 10); /* 10 */
    features[idx++] = shannon_entropy(close, n, 10, 8);  /* 11: short entropy */
    
    /* Autocorrelation (lags 1-5) */
    double acf[5] = {0};
    autocorrelation(close, n, 5, acf);
    for (int i = 0; i < 5; i++) {
        features[idx++] = acf[i]; /* 12-16 */
    }
    
    /* Market regime */
    features[idx++] = (double)detect_regime(close, n, 30); /* 17 */
    
    /* Volatility ratio (short/long) */
    double sv = parkinson_vol(high, low, n, 5);
    double lv = parkinson_vol(high, low, n, 20);
    features[idx++] = lv > 0 ? sv / lv : 1.0; /* 18: vol ratio */
    
    /* Range features */
    double max_high = -1e30, min_low = 1e30;
    for (int i = n - 20; i < n; i++) {
        if (high[i] > max_high) max_high = high[i];
        if (low[i] < min_low) min_low = low[i];
    }
    double total_range = max_high - min_low;
    features[idx++] = total_range > 0 ? (close[n-1] - min_low) / total_range : 0.5; /* 19: position in range */
    
    /* Average body size (recent 10) */
    double avg_body = 0;
    for (int i = n - 10; i < n; i++) {
        avg_body += fabs(close[i] - open[i]);
    }
    features[idx++] = avg_body / 10.0; /* 20 */
    
    /* Trend consistency (% up candles in last 20) */
    double up_count = 0;
    for (int i = n - 20; i < n; i++) {
        if (close[i] > open[i]) up_count++;
    }
    features[idx++] = up_count / 20.0; /* 21 */
    
    /* Gap ratio */
    double gap_sum = 0;
    for (int i = n - 10; i < n && i > 0; i++) {
        gap_sum += fabs(open[i] - close[i-1]);
    }
    features[idx++] = gap_sum / 10.0; /* 22: avg gap */
    
    return idx;
}

} /* extern "C" */
