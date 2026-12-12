"""Statistics: mean/sd/median, 95% t-CI, paired t-test or Wilcoxon (chosen by Shapiro-Wilk on differences), Cohen's dz, Holm."""
from __future__ import annotations
import math
import numpy as np
from scipy import stats


def finite(a): a = np.asarray(a, float); return a[np.isfinite(a)]


def summarize(vals) -> dict:
    a = finite(vals); n = len(a)
    if n == 0: return {"n": 0, "mean": math.nan, "sd": math.nan, "median": math.nan, "ci95_lo": math.nan, "ci95_hi": math.nan}
    m = float(a.mean()); sd = float(a.std(ddof=1)) if n > 1 else 0.0
    h = float(stats.t.ppf(0.975, n - 1) * sd / math.sqrt(n)) if n > 1 else math.nan
    return {"n": n, "mean": m, "sd": sd, "median": float(np.median(a)), "ci95_lo": m - h if n > 1 else math.nan, "ci95_hi": m + h if n > 1 else math.nan}


def paired(a, b) -> dict:
    """Compare a vs b on matched seeds (a - b)."""
    a, b = np.asarray(a, float), np.asarray(b, float); ok = np.isfinite(a) & np.isfinite(b); d = (a - b)[ok]; n = len(d)
    out = {"n_pairs": n, "mean_diff": float(d.mean()) if n else math.nan, "test": "none", "p": math.nan, "dz": math.nan}
    if n < 3: return out
    sd = d.std(ddof=1)
    out["dz"] = float(d.mean() / sd) if sd > 0 else (0.0 if d.mean() == 0 else math.inf)
    if np.allclose(d, 0): out.update(test="identical", p=1.0, dz=0.0); return out
    normal = sd > 0 and n >= 8 and stats.shapiro(d).pvalue > 0.05
    if normal: out.update(test="paired t-test", p=float(stats.ttest_rel(a[ok], b[ok]).pvalue))
    else:
        try: out.update(test="Wilcoxon signed-rank", p=float(stats.wilcoxon(d, zero_method="wilcox").pvalue))
        except ValueError: out.update(test="Wilcoxon (degenerate)", p=1.0)
    return out


def holm(pvals: list[float]) -> list[float]:
    idx = [i for i, p in enumerate(pvals) if p == p]; m = len(idx); adj = [math.nan] * len(pvals)
    order = sorted(idx, key=lambda i: pvals[i]); run = 0.0
    for r, i in enumerate(order):
        run = max(run, min(1.0, (m - r) * pvals[i])); adj[i] = run
    return adj
