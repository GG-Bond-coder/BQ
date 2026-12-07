"""Capture real command results, diff, hashes, and rollback on a separate copy."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/'evidence'


def execute(command, expected=0):
    proc=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,encoding='utf-8',errors='replace')
    record={'command':subprocess.list2cmdline([str(x) for x in command]),'input':'command-line arguments; no stdin',
            'stdout':proc.stdout,'stderr':proc.stderr,'exit_status':proc.returncode}
    if proc.returncode != expected:
        print(json.dumps(record,ensure_ascii=True,indent=2))
        raise RuntimeError('verification command failed')
    return record


def main():
    baseline=EVIDENCE/'cli.baseline.py'
    modified=ROOT/'src/personal_quant/cli.py'
    diff=EVIDENCE/'DIFF_FILE.patch'
    rollback=EVIDENCE/'ROLLBACK.sh'
    verify=EVIDENCE/'VERIFICATION.txt'
    original_hash=hashlib.sha256(baseline.read_bytes()).hexdigest()
    current_hash=hashlib.sha256(modified.read_bytes()).hexdigest()
    diff.write_text(''.join(difflib.unified_diff(baseline.read_text(encoding='utf-8').splitlines(True),modified.read_text(encoding='utf-8').splitlines(True),fromfile='baseline/cli.py',tofile='src/personal_quant/cli.py')),encoding='utf-8')
    records={
        'BASELINE':execute([sys.executable,str(baseline),'--version'],2),
        'MODIFIED':execute([sys.executable,'-m','personal_quant','--version']),
        'TESTS':execute([sys.executable,'-m','pytest','-q']),
        'SMOKE':execute([sys.executable,'scripts/smoke.py']),
        'DEPENDENCIES':execute([sys.executable,'-m','pip','check']),
    }
    copy=EVIDENCE/'rollback-copy/cli.py'
    copy.parent.mkdir(exist_ok=True)
    shutil.copy2(modified,copy)
    bash=Path('C:/Program Files/Git/bin/bash.exe')
    execute([str(bash),'-c','chmod +x evidence/ROLLBACK.sh && test -x evidence/ROLLBACK.sh'])
    records['ROLLBACK']=execute([str(bash),'evidence/ROLLBACK.sh','evidence/rollback-copy/cli.py'])
    records['RESTORED']=execute([sys.executable,str(copy),'--version'],2)
    assert copy.read_bytes()==baseline.read_bytes()
    assert hashlib.sha256(modified.read_bytes()).hexdigest()==current_hash
    source=ROOT.parent/'VeighNa_个人量化平台_Codex开发任务书.md'
    assert hashlib.sha256(source.read_bytes()).hexdigest()=='6186e8ab1f73d1926e49648800c850362f0418624e2785e2113458598952aba8'
    paths={'MODIFIED_FILE':str(modified),'DIFF_FILE':str(diff),'VERIFICATION':str(verify),'ROLLBACK':str(rollback)}
    details={
        'changed_branch':'cli.main: bootstrap exit=2 -> argparse doctor/data/backtest/replay/reconcile dispatch; --version=0.1.0',
        'paths':paths,'baseline_sha256':original_hash,'modified_sha256':current_hash,
        'baseline_note':'No code existed initially; baseline is the preserved bootstrap created in this task, not a prior user implementation.',
        'original_taskbook_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
        'records':records,'restored_behavior':'rollback copy prints BOOTSTRAP_NOT_IMPLEMENTED and exits 2; MODIFIED_FILE remains implemented',
        'html_visual_review':'not completed: file:// preview rejected by browser URL policy; artifact structure and values checked by tests',
        'pending_acceptance':'docs/milestones.md lists remaining P0-P6 items; this delivery is an offline-first increment',
    }
    verify.write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf-8')
    # Inventory and reopen all shipped source/docs/fixtures plus the four transaction artifacts.
    files=[p for p in ROOT.rglob('*') if p.is_file() and not any(x in p.parts for x in ('.venv','local','__pycache__','.pytest_cache')) and '.egg-info' not in str(p)]
    inventory={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.name!='inventory.json'}
    (EVIDENCE/'inventory.json').write_text(json.dumps(inventory,ensure_ascii=False,indent=2),encoding='utf-8')
    for p in (modified,diff,verify,rollback,EVIDENCE/'inventory.json'):
        assert p.read_bytes()
    print(records['TESTS']['stdout'].strip())
    print(records['SMOKE']['stdout'].strip())
    print('ROLLBACK_PASS original_hash_preserved=true modified_file_kept=true')
    print(str(verify))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    main()
