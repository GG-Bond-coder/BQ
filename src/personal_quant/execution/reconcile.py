"""Read-only reconciliation of complete, normalized account snapshots."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


MONEY_FIELDS = {"cash", "cash_available", "cash_frozen", "fees"}


def _money(value):
    try:
        value = Decimal(str(value))
        if not value.is_finite():
            raise ValueError("non-finite money")
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("invalid money") from exc


def compare_snapshots(expected: dict, actual: dict) -> dict:
    """Compare each supplied expected field; absent actual fields never match.

    Money uses the CNY smallest unit; position quantities and business identifiers
    remain exact. Order/fill list ordering is irrelevant, list contents are not.
    No broker values are written into the local ledger by this function.
    """
    differences = []

    def compare(left, right, path):
        if isinstance(left, dict):
            if not isinstance(right, dict):
                differences.append({"field": path, "expected": left, "actual": right})
                return
            for key in sorted(set(left) | set(right)):
                p = f"{path}.{key}" if path else key
                if key not in left or key not in right:
                    differences.append({"field": p, "expected": left.get(key),
                                        "actual": right.get(key), "reason": "MISSING_FIELD"})
                else:
                    compare(left[key], right[key], p)
        elif isinstance(left, list) and isinstance(right, list):
            import json
            canonical = lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False)
            if sorted(map(canonical, left)) != sorted(map(canonical, right)):
                differences.append({"field": path, "expected": left, "actual": right})
        else:
            field = path.rsplit(".", 1)[-1]
            try:
                same = _money(left) == _money(right) if field in MONEY_FIELDS else left == right
            except (ValueError, InvalidOperation):
                same = False
            if not same:
                differences.append({"field": path, "expected": left, "actual": right})

    if expected.get("complete") is not True or actual.get("complete") is not True:
        differences.append({"field": "complete", "expected": True,
                            "actual": actual.get("complete"), "reason": "INCOMPLETE_SNAPSHOT"})
    compare(expected, actual, "")
    return {"matched": not differences, "differences": differences}
