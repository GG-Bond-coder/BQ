"""Explicit, local-only configuration and reproducibility helpers."""
import hashlib
import json
from pathlib import Path
import tomllib
from decimal import Decimal


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def load_config(path):
    path = Path(path).resolve()
    with path.open("rb") as f:
        config = tomllib.load(f)
    if config.get("mode") not in {"paper", "replay"}:
        raise ValueError("MODE_NOT_SUPPORTED: use paper or replay")
    broker = config.get("broker", {})
    if broker.get("allow_live") is not False or broker.get("adapter") not in {"local_paper", "replay"}:
        raise ValueError("BROKER_NOT_SUPPORTED: explicit allow_live=false required")
    if config.get("base_currency") != "CNY" or config.get("bar_interval") != "1d":
        raise ValueError("Only CNY daily fixtures are supported by this version")
    if not config.get("instruments") or not config.get("calendar", {}).get("sessions"):
        raise ValueError("Explicit instrument rules and trading sessions required")
    cash = Decimal(str(config.get('initial_cash', '10000')))
    if not cash.is_finite() or cash <= 0:
        raise ValueError('INITIAL_CASH_MUST_BE_POSITIVE')
    root = path.parent.parent if path.parent.name == "configs" else path.parent
    return config, root


def resolve_path(root, value):
    p = Path(value)
    return p.resolve() if p.is_absolute() else (Path(root) / p).resolve()


def code_fingerprint():
    base = Path(__file__).parent
    return digest({p.relative_to(base).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(base.rglob("*.py"))})
