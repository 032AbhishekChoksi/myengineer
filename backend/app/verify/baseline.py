"""Baseline capture and regression comparison (pure functions + snapshot helpers)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.verify.parsers import Failure


class BaselineComparison(BaseModel):
    """Result of comparing current failures against a pre-edit baseline."""

    fixed: list[Failure] = Field(default_factory=list)
    still_failing: list[Failure] = Field(default_factory=list)
    new_failures: list[Failure] = Field(default_factory=list)
    flaky: list[Failure] = Field(default_factory=list)

    @property
    def has_regressions(self) -> bool:
        return len(self.new_failures) > 0


def compare_baseline(
    baseline_failures: list[Failure],
    current_failures: list[Failure],
    *,
    flaky_ids: set[str] | None = None,
) -> BaselineComparison:
    """Compare baseline failures vs current failures by stable failure id."""
    flaky_set = flaky_ids or set()
    base_by_id = {f.id: f for f in baseline_failures}
    curr_by_id = {f.id: f for f in current_failures}

    fixed: list[Failure] = []
    still_failing: list[Failure] = []
    new_failures: list[Failure] = []
    flaky: list[Failure] = []

    for fid, bf in base_by_id.items():
        if fid in flaky_set:
            flaky.append(bf)
        elif fid in curr_by_id:
            still_failing.append(curr_by_id[fid])
        else:
            fixed.append(bf)

    for fid, cf in curr_by_id.items():
        if fid in flaky_set:
            if not any(x.id == fid for x in flaky):
                flaky.append(cf)
        elif fid not in base_by_id:
            new_failures.append(cf)

    return BaselineComparison(
        fixed=fixed,
        still_failing=still_failing,
        new_failures=new_failures,
        flaky=flaky,
    )
