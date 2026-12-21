"""Statistical analysis (Wilson CIs, exact McNemar, paired bootstrap) and failure taxonomy."""

from __future__ import annotations

import math
import random

from evals.schemas import CaseResult, FailureCategory


def wilson_ci(
    successes: int, total: int, *, z: float = 1.959963984540054
) -> tuple[float, float, float]:
    """Return (proportion, lower, upper) using the Wilson score interval."""
    if total <= 0:
        return 0.0, 0.0, 0.0
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return p, max(0.0, center - half), min(1.0, center + half)


def exact_mcnemar_p(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from discordant pair counts (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    # Sum binomial tail P(X <= k) for X ~ Binomial(n, 0.5)
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5**n)
    return min(1.0, 2.0 * tail)


def paired_bootstrap_ci(
    deltas: list[float],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Return (mean_delta, ci_low_95, ci_high_95) via paired bootstrap resampling."""
    if not deltas:
        return 0.0, 0.0, 0.0
    n = len(deltas)
    mean_d = sum(deltas) / n
    rng = random.Random(seed)  # noqa: S311
    samples: list[float] = []
    for _ in range(n_boot):
        s = sum(deltas[rng.randrange(n)] for _ in range(n)) / n
        samples.append(s)
    samples.sort()
    lo = samples[int(0.025 * n_boot)]
    hi = samples[min(n_boot - 1, int(0.975 * n_boot))]
    return mean_d, lo, hi


def classify_failure(
    res: CaseResult, *, gold_files: set[str] | None = None, touched_files: set[str] | None = None
) -> FailureCategory | None:
    """Rule-based failure taxonomy classifier (gold_files used post-hoc only)."""
    if res.resolved:
        return None
    if res.error:
        err_l = res.error.lower()
        if "timeout" in err_l or "budget" in err_l:
            return "timeout_or_budget"
        if "format" in err_l or "schema" in err_l:
            return "format_error"
        if "harness" in err_l:
            return "harness_error"
        if "env" in err_l or "docker" in err_l:
            return "env_failure"
        return "agent_crash"
    if res.empty_patch:
        return "no_patch"
    if not res.patch_applies:
        return "patch_not_applicable"
    if res.p2p_total > 0 and res.p2p_passed < res.p2p_total:
        return "regression"
    if gold_files and touched_files is not None and not (gold_files & touched_files):
        return "wrong_localization"
    return "incomplete_fix"
