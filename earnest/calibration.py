"""Read-only, chronologically held-out calibration of purchase forecasts."""
from collections import defaultdict
from datetime import datetime
from math import isfinite
from statistics import mean
from .models import ValidationError


def _instant(value):
    try:
        d = datetime.fromisoformat(value)
        if d.tzinfo is None:
            raise ValueError
        return d
    except (ValueError, TypeError) as exc:
        raise ValidationError("calibration bounds must be ISO 8601 timestamps with offsets") from exc


def _score(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and isfinite(value) and 1 <= value <= 10)


def value_calibration(rows, cutoff, as_of, min_cohort=10):
    """Fit a category's mean bias on reviews known before cutoff; score later purchases."""
    cutoff, as_of = _instant(cutoff), _instant(as_of)
    if cutoff >= as_of or isinstance(min_cohort, bool) or not isinstance(min_cohort, int) or min_cohort < 2:
        raise ValidationError("cutoff must precede as-of and min_cohort must be at least 2")
    train, test, seen = defaultdict(list), defaultdict(list), defaultdict(int)
    for row in rows:
        bought = _instant(row["purchased_at"])
        if bought >= as_of:
            continue
        category = row["category"] if isinstance(row["category"], str) and row["category"] else "unknown"
        if bought >= cutoff:
            seen[category] += 1
        forecast, actual = row["forecast"], row["review"]
        if not _score(forecast) or not _score(actual) or not row["reviewed_at"] or not row["forecast_at"]:
            continue
        reviewed, estimated = _instant(row["reviewed_at"]), _instant(row["forecast_at"])
        if not bought <= estimated < reviewed < as_of:
            continue
        if reviewed < cutoff:
            train[category].append(forecast - actual)
        elif bought >= cutoff:
            test[category].append((forecast, actual))

    cohorts = []
    for category, total in sorted(seen.items()):
        prior, held_out = train[category], test[category]
        row = {"category": category, "train_pairs": len(prior), "test_purchases": total,
               "test_pairs": len(held_out), "review_coverage": round(len(held_out) / total, 4)}
        if len(prior) < min_cohort or len(held_out) < min_cohort:
            row["status"] = "thin_cohort"
        else:
            bias = mean(prior)
            row.update(status="scored", fitted_bias=round(bias, 3),
                       held_out_bias=round(mean(f - a for f, a in held_out), 3),
                       held_out_mae=round(mean(abs(f - a) for f, a in held_out), 3),
                       adjusted_held_out_mae=round(mean(abs(max(1, min(10, f - bias)) - a)
                                                         for f, a in held_out), 3))
        cohorts.append(row)
    return {"cutoff": cutoff.isoformat(), "as_of": as_of.isoformat(), "min_cohort": min_cohort,
            "cohorts": cohorts, "not_applied": True,
            "caveat": "Only observed reviews are scored; missing reviews can bias the comparison."}
