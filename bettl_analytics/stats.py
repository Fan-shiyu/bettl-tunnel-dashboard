"""Small, dependency-light statistics used by the topics (numpy and math only; checked against scipy in tests).

The app avoids importing scipy, whose first import takes several seconds.
"""
from __future__ import annotations

import math

import numpy as np


# ---------------------------------------------------------------- density valleys (data-driven cut-offs)

def kde_valley(values, split_s, fallback_s, readable=None, clear_ratio=0.5, grid_points=1200, which="first"):
    """Valley of a Gaussian KDE (Scott bandwidth) of log10(values) between the peak below and the main peak above `split_s`.

    which="first" takes the first valley after the lower peak; which="last" the last valley before the main peak.
    Returns a dict with the proposal (rounded to the nearest readable value in log space), its basis and the curve.
    """
    values = np.asarray([v for v in values if v is not None], dtype=float)
    out = {"n": int(len(values)), "fallback_s": fallback_s, "split_s": split_s, "curve": []}
    if len(values) < 20:
        out.update(proposal_s=fallback_s, clear=False, basis=f"Too few values (n = {len(values)}); the fallback is used.")
        return out
    x = np.log10(np.clip(values, 0.1, None))
    bandwidth = float(np.std(x, ddof=1) * len(x) ** (-1 / 5)) or 0.1
    grid = np.linspace(x.min() - 0.5, x.max() + 0.5, grid_points)
    density = np.zeros_like(grid)
    for chunk in np.array_split(x, max(1, len(x) // 5000 + 1)):
        density += np.exp(-0.5 * ((grid[:, None] - chunk[None, :]) / bandwidth) ** 2).sum(axis=1)
    density /= len(x) * bandwidth * math.sqrt(2 * math.pi)
    maxima = [i for i in range(1, len(grid) - 1) if density[i - 1] < density[i] >= density[i + 1]]
    minima = [i for i in range(1, len(grid) - 1) if density[i - 1] > density[i] <= density[i + 1]]
    split = math.log10(split_s)
    low = [i for i in maxima if grid[i] < split]
    high = [i for i in maxima if grid[i] >= split]
    out.update(bandwidth=bandwidth, curve=[{"value_s": float(10 ** g), "density": float(d)} for g, d in zip(grid[::8], density[::8])])
    if low and high:
        peak_low = max(low, key=lambda i: density[i])
        peak_high = max(high, key=lambda i: density[i])
        valleys = [i for i in minima if peak_low < i < peak_high]
        if valleys:
            valley = valleys[0] if which == "first" else valleys[-1]
            ratio = float(density[valley] / min(density[peak_low], density[peak_high]))
            out.update(valley_s=float(10 ** grid[valley]), lower_peak_s=float(10 ** grid[peak_low]),
                       upper_peak_s=float(10 ** grid[peak_high]), valley_ratio=ratio)
            if ratio < clear_ratio:
                proposal = float(10 ** grid[valley])
                if readable:
                    proposal = float(min(readable, key=lambda c: abs(math.log10(c) - grid[valley])))
                out.update(proposal_s=proposal, clear=True)
                return out
    out.update(proposal_s=fallback_s, clear=False)
    return out


# ---------------------------------------------------------------- tests

def poisson_sf(k, mu):
    """P(X >= k) for X ~ Poisson(mu), exact (log-space summation of the lower tail)."""
    if k <= 0:
        return 1.0
    if mu <= 0:
        return 0.0
    if k > mu * 20 + 200:   # far in the upper tail: sum the upper terms directly
        terms = [math.exp(-mu + i * math.log(mu) - math.lgamma(i + 1)) for i in range(int(k), int(k) + 400)]
        return float(min(1.0, sum(terms)))
    log_terms = [-mu + i * math.log(mu) - math.lgamma(i + 1) for i in range(int(k))]
    top = max(log_terms)
    lower = math.exp(top) * sum(math.exp(t - top) for t in log_terms)
    return float(min(1.0, max(0.0, 1.0 - lower)))


def benjamini_hochberg(pvalues):
    """Benjamini-Hochberg adjusted q-values (same order as the input)."""
    p = np.asarray(pvalues, dtype=float)
    n = len(p)
    if n == 0:
        return []
    order = np.argsort(p)
    ranked = p[order] * n / np.arange(1, n + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.clip(q, 0, 1)
    return out.tolist()


def gammaincc(a, x):
    """Regularised upper incomplete gamma Q(a, x) (series or continued fraction, Numerical Recipes)."""
    if x <= 0:
        return 1.0
    if x < a + 1:
        term = total = 1.0 / a
        n = a
        for _ in range(1000):
            n += 1
            term *= x / n
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return float(max(0.0, 1.0 - total * math.exp(-x + a * math.log(x) - math.lgamma(a))))
    b = x + 1 - a
    c = 1 / 1e-300
    d = 1 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return float(math.exp(-x + a * math.log(x) - math.lgamma(a)) * h)


def chi2_sf(statistic, df):
    return gammaincc(df / 2, statistic / 2)


def chi2_uniform(counts):
    """Chi-square goodness-of-fit test of an even spread; returns (statistic, df, p)."""
    counts = np.asarray(counts, dtype=float)
    expected = counts.sum() / len(counts)
    statistic = float(((counts - expected) ** 2 / expected).sum()) if expected > 0 else 0.0
    df = len(counts) - 1
    return statistic, df, chi2_sf(statistic, df)


def binom_sf(k, n, p):
    """P(X >= k) for X ~ Binomial(n, p), exact."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    logs = [math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p)
            for i in range(int(k), int(n) + 1)]
    top = max(logs)
    return float(min(1.0, math.exp(top) * sum(math.exp(t - top) for t in logs)))


def _beta_ppf(q, a, b):
    """Quantile of Beta(a, b) by bisection on the regularised incomplete beta (via binomial identity for integers)."""
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if _beta_cdf(mid, a, b) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _beta_cdf(x, a, b):
    # I_x(a, b) for integer a, b equals P(Binomial(a + b - 1, x) >= a)
    return binom_sf(int(a), int(a + b - 1), x)


def rate_ratio_test(k_recent, t_recent, k_before, t_before, alpha=0.05):
    """Exact conditional test of a higher rate in the recent period.

    Given n = k_recent + k_before, k_recent ~ Binomial(n, t_recent / (t_recent + t_before)) under equal rates.
    Returns (ratio, one-sided p, lower CI, upper CI) with a Clopper-Pearson interval transformed to the rate ratio.
    """
    n = k_recent + k_before
    share = t_recent / (t_recent + t_before)
    ratio = (k_recent / t_recent) / (k_before / t_before) if k_before > 0 else (math.inf if k_recent > 0 else None)
    p = binom_sf(k_recent, n, share) if n else 1.0
    if n == 0:
        return ratio, p, None, None
    lower = _beta_ppf(alpha / 2, k_recent, n - k_recent + 1) if k_recent > 0 else 0.0
    upper = _beta_ppf(1 - alpha / 2, k_recent + 1, n - k_recent) if k_recent < n else 1.0
    to_ratio = lambda pi: (pi / (1 - pi)) * (t_before / t_recent) if pi < 1 else math.inf
    return ratio, p, to_ratio(lower), to_ratio(upper)


def poisson_trend(counts, months, exposure_days):
    """Poisson regression log(mu) = a + b * month + log(exposure), by iteratively reweighted least squares.

    Returns (slope b, standard error, two-sided Wald p, rate ratio per month).
    """
    y = np.asarray(counts, dtype=float)
    x = np.column_stack([np.ones(len(y)), np.asarray(months, dtype=float)])
    offset = np.log(np.asarray(exposure_days, dtype=float))
    beta = np.array([math.log(max(y.sum(), 0.5) / np.exp(offset).sum()), 0.0])
    try:
        for _ in range(100):
            eta = np.clip(x @ beta + offset, -30, 30)
            mu = np.exp(eta)
            z = eta - offset + (y - mu) / mu
            xtw = x.T * mu
            new = np.linalg.solve(xtw @ x, xtw @ z)
            if not np.all(np.isfinite(new)):
                return None, None, None, None
            if np.max(np.abs(new - beta)) < 1e-10:
                beta = new
                break
            beta = new
        else:
            return None, None, None, None   # no convergence (counts too sparse, for example zeros in most months)
        mu = np.exp(np.clip(x @ beta + offset, -30, 30))
        cov = np.linalg.inv((x.T * mu) @ x)
    except np.linalg.LinAlgError:
        return None, None, None, None
    if not np.isfinite(cov[1, 1]) or cov[1, 1] <= 0:
        return None, None, None, None
    se = math.sqrt(cov[1, 1])
    z = beta[1] / se if se > 0 else 0.0
    p = math.erfc(abs(z) / math.sqrt(2))
    return float(beta[1]), float(se), float(p), float(math.exp(beta[1]))


def rankdata(values):
    values = np.asarray(values, dtype=float)
    order = values.argsort(kind="mergesort")
    ranks = np.empty(len(values))
    sorted_values = values[order]
    _, first, counts = np.unique(sorted_values, return_index=True, return_counts=True)
    ranks[order] = np.repeat(first + (counts + 1) / 2, counts)
    return ranks


def spearman(a, b):
    """Spearman rank correlation (Pearson correlation of average ranks)."""
    if len(a) < 2:
        return None
    ra, rb = rankdata(a), rankdata(b)
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def percentile_rank(values):
    """Percentile rank in [0, 1] (average ranks; the largest value gets 1)."""
    if len(values) == 0:
        return []
    if len(values) == 1:
        return [1.0]
    ranks = rankdata(values)
    return ((ranks - 1) / (len(values) - 1)).tolist()


# ---------------------------------------------------------------- round 4: trends, change points, robust bands

def _normal_sf(z):
    return 0.5 * math.erfc(z / math.sqrt(2))


def mann_kendall(values):
    """Mann-Kendall trend test (does a series move steadily up or down?). Returns S, z and the two-sided p-value,
    with the tie correction of the variance. Matches the usual textbook formula."""
    y = np.asarray([v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))], dtype=float)
    n = len(y)
    if n < 3:
        return {"n": n, "s": None, "z": None, "p": None}
    s = 0.0
    for i in range(n - 1):
        s += np.sign(y[i + 1:] - y[i]).sum()
    _, counts = np.unique(y, return_counts=True)
    var = (n * (n - 1) * (2 * n + 5) - (counts * (counts - 1) * (2 * counts + 5)).sum()) / 18
    if var <= 0:
        return {"n": n, "s": float(s), "z": 0.0, "p": 1.0}
    z = (s - 1) / math.sqrt(var) if s > 0 else (s + 1) / math.sqrt(var) if s < 0 else 0.0
    return {"n": n, "s": float(s), "z": float(z), "p": float(min(1.0, 2 * _normal_sf(abs(z))))}


def theil_sen(x, y, alpha=0.95):
    """Theil-Sen slope (median of all pairwise slopes, a robust straight-line fit) with its confidence interval
    (Sen's method, as in scipy.stats.theilslopes). Returns slope, intercept, low, high."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    n = len(x)
    if n < 3:
        return None, None, None, None
    i, j = np.triu_indices(n, 1)
    dx = x[j] - x[i]
    keep = dx != 0
    slopes = np.sort((y[j][keep] - y[i][keep]) / dx[keep])
    slope = float(np.median(slopes))
    intercept = float(np.median(y) - slope * np.median(x))
    # Variance of Kendall's S with ties in x and y (scipy.stats.theilslopes).
    _, xc = np.unique(x, return_counts=True)
    _, yc = np.unique(y, return_counts=True)
    sigsq = (n * (n - 1) * (2 * n + 5) - (xc * (xc - 1) * (2 * xc + 5)).sum() - (yc * (yc - 1) * (2 * yc + 5)).sum()) / 18
    z = _normal_ppf(0.5 * (1 + alpha))
    sigma = math.sqrt(sigsq) if sigsq > 0 else 0.0
    nt = len(slopes)
    ru = min(int(np.round((nt + z * sigma) / 2)), nt - 1)
    rl = max(int(np.round((nt - z * sigma) / 2)) - 1, 0)
    return slope, intercept, float(slopes[rl]), float(slopes[ru])


def _normal_ppf(p):
    """Inverse standard normal CDF (Acklam's rational approximation, accurate to about 1e-9)."""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    if p < 0.02425:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > 1 - 0.02425:
        return -_normal_ppf(1 - p)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def single_change_point(values, min_segment=7):
    """The one split of a series that most reduces the squared error around the segment means.
    Returns the index of the first value after the change, the two levels and the reduction share."""
    y = np.asarray(values, dtype=float)
    n = len(y)
    if n < 2 * min_segment:
        return None
    total = float(((y - y.mean()) ** 2).sum())
    best = None
    csum, csq = np.cumsum(y), np.cumsum(y ** 2)
    for k in range(min_segment, n - min_segment + 1):
        left_sse = csq[k - 1] - csum[k - 1] ** 2 / k
        right_n = n - k
        right_sum, right_sq = csum[-1] - csum[k - 1], csq[-1] - csq[k - 1]
        right_sse = right_sq - right_sum ** 2 / right_n
        sse = left_sse + right_sse
        if best is None or sse < best[1]:
            best = (k, float(sse))
    k, sse = best
    return {"index": k, "before": float(y[:k].mean()), "after": float(y[k:].mean()), "sse": sse, "total_sse": total,
            "reduction": 1 - sse / total if total > 0 else 0.0}


def mad_band(values, k=3.5, min_deviation=0.0):
    """Median plus or minus k robust deviations; the robust deviation is 1.4826 times the median absolute deviation."""
    y = np.asarray(values, dtype=float)
    if len(y) == 0:
        return None, None, None
    med = float(np.median(y))
    mad = float(np.median(np.abs(y - med))) * 1.4826
    if mad == 0:
        # Quantised values (for example run lengths in whole seconds) can give a median absolute deviation of 0;
        # then the mean absolute deviation (scaled by 1.2533, consistent for a normal distribution) is used.
        mad = float(np.mean(np.abs(y - med))) * 1.2533
    mad = max(mad, min_deviation)
    return med, med - k * mad, med + k * mad
