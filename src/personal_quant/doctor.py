import importlib.metadata as md
import importlib.util
import json
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys

PACKAGES = ['vnpy','vnpy_sqlite','vnpy_ctastrategy','vnpy_ctabacktester','vnpy_portfoliostrategy','vnpy_datamanager','vnpy_datarecorder','vnpy_paperaccount','vnpy_riskmanager','vnpy_xt','baostock','duckdb','pyarrow','pytest']


def doctor(root, veighna_python=None):
    root = Path(root)
    versions = {}
    for p in PACKAGES:
        try:
            versions[p] = md.version(p)
        except md.PackageNotFoundError:
            versions[p] = None
    output = {"python": sys.executable, "version": platform.python_version(), "bits": struct.calcsize('P')*8,
              "platform": platform.platform(), "packages": versions,
              "network": "not_requested", "live_gateway": "not_loaded",
              "disk_free_gib": round(shutil.disk_usage(root).free / 2**30, 2)}
    if veighna_python:
        probe = root / "local" / "vnpy_probe"
        (probe / ".vntrader").mkdir(parents=True, exist_ok=True)
        script = """import importlib,importlib.metadata as m,json,sys
result={'python':sys.executable,'packages':{},'imports':{}}
for p in %r:
 try: result['packages'][p]=m.version(p)
 except m.PackageNotFoundError: result['packages'][p]=None
for p in ['vnpy','vnpy.trader.object','vnpy_sqlite','vnpy_ctastrategy','vnpy_ctabacktester','vnpy_portfoliostrategy','vnpy_datamanager','vnpy_datarecorder','vnpy_paperaccount','vnpy_riskmanager','vnpy_xt']:
 try: importlib.import_module(p);result['imports'][p]='ok'
 except Exception as e:result['imports'][p]=type(e).__name__+': '+str(e)
print('__PQ_JSON__'+json.dumps(result,ensure_ascii=True))
""" % PACKAGES
        try:
            p = subprocess.run([str(veighna_python), "-c", script], cwd=probe, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            record = next((line[len('__PQ_JSON__'):] for line in p.stdout.splitlines() if line.startswith('__PQ_JSON__')), None)
            output["veighna"] = {"exit_status":p.returncode,"result":json.loads(record) if record else None,"stderr":p.stderr,
                                  "diagnostics":[line for line in p.stdout.splitlines() if not line.startswith('__PQ_JSON__')]}
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            output["veighna"] = {"error":str(e)}
    return output
