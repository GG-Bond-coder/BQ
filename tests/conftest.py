"""Keep test databases inside a fresh project-local directory on Windows.

Desktop sandboxes and non-sandboxed processes may have incompatible ACLs on
the shared system pytest temp root. Never reuse or delete that shared root.
An explicit --basetemp remains respected.
"""
from pathlib import Path
import uuid


def pytest_configure(config):
    if config.option.basetemp is None:
        root = Path(__file__).resolve().parents[1]
        target = root / 'local' / 'pytest-runs' / uuid.uuid4().hex[:12]
        assert target.resolve().is_relative_to(root.resolve())
        target.parent.mkdir(parents=True, exist_ok=True)
        config.option.basetemp = str(target)
