"""Date-aware, paired forecast monitoring and a fixed bias challenger.
Research only; no scoring integration. The caller must certify forecast stage,
policy, and outcome provenance. A warning is descriptive, not a significance test.
"""
import csv
import json
import argparse
from collections import defaultdict
from datetime import date
from math import isfinite, sqrt
from statistics import mean

KEYS = ("sport", "scope", "policy", "stage")
FIELDS = ("actual", "baseline", "reviewed")


def _number(v):
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        x = float(v)
    except (ValueError, TypeError, OverflowError):
        return None
    return x if isfinite(x) else None


def _metrics(rows):
    a = [r["reviewed"] - r["actual"] for r in rows]
    b = [r["baseline"] - r["actual"] for r in rows]
    return dict(n=len(a), reviewed_bias=mean(a), reviewed_mae=mean(map(abs, a)),
                reviewed_rmse=sqrt(mean(x*x for x in a)),
                baseline_bias=mean(b), baseline_mae=mean(map(abs, b)),
                paired_excess_mae=mean(abs(x)-abs(y) for x,y in zip(a,b)))


def monitor(rows, *, as_of, lookback=5, min_dates=3, min_rows=20, threshold=1.0,
            bias_min_dates=2, shrink=30.0):
    """One complete-case pool, independent streams and strictly earlier days.

    Dates are equal-weighted in rolling reference and bias estimates. Same-day
    contests are pooled, never used for training one another. Use scope/policy/
    stage labels to prevent comparing different contest types or forecast stages.
    No zero imputation, no adjustment of actuals, no automatic model promotion.
    """
    cutoff = date.fromisoformat(as_of)
    if (lookback < min_dates or min_dates < 2 or min_rows < 1
            or not 2 <= bias_min_dates <= lookback
            or not isfinite(threshold) or threshold <= 0
            or not isfinite(shrink) or shrink < 0):
        raise ValueError("Invalid fixed monitoring parameters")
    groups, seen = defaultdict(lambda: defaultdict(list)), set()
    excluded, future = 0, 0
    for row in rows:
        day = date.fromisoformat(row["date"])
        stream = tuple(row[k] for k in KEYS)
        contest, pid = row["contest"], row["id"]
        if not all(isinstance(x,str) and x.strip() for x in (*stream,contest,pid)):
            raise ValueError("Missing stream or contest identity")
        if not pid.startswith(contest+"-"):
            raise ValueError("ID must belong to exact contest")
        key = (*stream, day, pid)
        if key in seen:
            raise ValueError("Duplicate stream/date/contest-player identity")
        seen.add(key)
        if day >= cutoff:
            future += 1
            continue
        values = {k:_number(row.get(k)) for k in FIELDS}
        if any(v is None for v in values.values()) or row.get("outcome_status") != "played":
            excluded += 1
            continue
        groups[stream][day].append(values)
    output = []
    for stream, days in sorted(groups.items()):
        dates = sorted(days)
        for i, day in enumerate(dates):
            current = days[day]
            past = [days[d] for d in dates[max(0,i-lookback):i] if len(days[d]) >= min_rows]
            summary = _metrics(current)
            historical = [_metrics(p) for p in past]
            reference = mean(x["paired_excess_mae"] for x in historical) if historical else None
            delta = summary["paired_excess_mae"] - reference if reference is not None else None
            eligible = len(past) >= min_dates and len(current) >= min_rows
            # Shrink a date-balanced prior mean bias toward zero. The challenger
            # is evaluated on every matched row, including negative FD scores.
            shadow = None
            if len(past) >= bias_min_dates and len(current) >= min_rows:
                n = sum(len(p) for p in past)
                offset = mean(x["reviewed_bias"] for x in historical)*n/(n+shrink)
                corrected = [dict(r, reviewed=r["reviewed"]-offset) for r in current]
                shadow = dict(offset=offset, training_rows=n,
                              mae=_metrics(corrected)["reviewed_mae"])
            output.append(dict(zip(KEYS,stream)) | dict(
                date=day.isoformat(), **summary, prior_dates=len(past),
                reference_excess_mae=reference, deterioration_delta=delta,
                warning=("review" if delta >= threshold else "no_warning") if eligible else "insufficient",
                bias_shadow=shadow))
    return dict(as_of=as_of, excluded=excluded, at_or_after_cutoff=future, rows=output,
                parameters=dict(lookback=lookback,min_dates=min_dates,min_rows=min_rows,
                                threshold=threshold,bias_min_dates=bias_min_dates,shrink=shrink),
                certified=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("csv")
    p.add_argument("--as-of", required=True)
    p.add_argument("--output", required=True)
    a = p.parse_args()
    with open(a.csv, newline="", encoding="utf-8-sig") as f:
        result = monitor(csv.DictReader(f), as_of=a.as_of)
    with open(a.output,"w",encoding="utf-8") as f:
        json.dump(result,f,indent=2,allow_nan=False)


if __name__ == "__main__":
    main()
