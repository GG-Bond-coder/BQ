"""Capture GUI acceptance and restore only a separate GUI bootstrap copy."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
E=ROOT/'evidence/gui'
PYTHON='D:/veighna_studio/python.exe'
ENV={**os.environ,'QT_QPA_PLATFORM':'offscreen','PYTHONPATH':str(ROOT/'src'),'PYTHONUTF8':'1'}


def call(args,expected=0):
    p=subprocess.run(args,cwd=ROOT,env=ENV,capture_output=True,text=True,encoding='utf-8',errors='replace')
    result={'command':subprocess.list2cmdline(args),'input':'arguments only; no stdin','stdout':p.stdout,'stderr':p.stderr,'exit_status':p.returncode}
    if p.returncode!=expected:
        print(json.dumps(result,ensure_ascii=True));raise RuntimeError('Acceptance failed')
    return result


def main():
    before=E/'gui.baseline.py';after=ROOT/'src/personal_quant/gui.py'
    before_hash=hashlib.sha256(before.read_bytes()).hexdigest();after_hash=hashlib.sha256(after.read_bytes()).hexdigest()
    diff=E/'DIFF_FILE.patch'
    diff.write_text(''.join(difflib.unified_diff(before.read_text(encoding='utf-8-sig').splitlines(True),after.read_text(encoding='utf-8').splitlines(True),fromfile='baseline/gui.py',tofile='src/personal_quant/gui.py')),encoding='utf-8')
    rollback=E/'ROLLBACK.sh'
    rollback.write_text('#!/usr/bin/env bash\nset -euo pipefail\nbase="$(cd -- "$(dirname -- "$0")" && pwd)"\ntarget="${1:?Pass a gui.py copy path}"\ntest "$(basename -- "$target")" = gui.py\nexpected='+before_hash+'\nactual="$(sha256sum "$base/gui.baseline.py" | cut -d " " -f 1)"\ntest "$actual" = "$expected"\ncp -- "$base/gui.baseline.py" "$target"\ncmp --silent "$base/gui.baseline.py" "$target"\nprintf "GUI_ROLLBACK_RESTORED\\n"\n',encoding='utf-8',newline='\n')
    records={'BASELINE':call([PYTHON,'evidence/gui/gui.baseline.py','--self-check'],2),
             'MODIFIED':call([PYTHON,'-m','personal_quant.gui','--self-check']),
             'GUI_TESTS':call([PYTHON,'scripts/test_gui.py']),
             'REGRESSION':call([str(ROOT/'.venv/Scripts/python.exe'),'-m','pytest','-q']),
             'SENTIMENT_STATUS':call([str(ROOT/'.venv/Scripts/python.exe'),'-m','personal_quant','sentiment','status','--config','configs/sentiment.toml']),
             'PAPER_STATUS':call([str(ROOT/'.venv/Scripts/python.exe'),'-m','personal_quant','paper','status','--config','configs/demo.toml','--snapshot','demo']),
             'LAUNCH_CHECK':call([PYTHON,'scripts/launch_gui.py','--check','--no-dialog']),
             'CMD_LAUNCH_CHECK':call(['cmd.exe','/d','/c','启动量化平台.cmd','--check','--no-dialog']),
             'VBS_LAUNCH_CHECK':call(['cscript.exe','//nologo','启动量化平台.vbs','--check','--no-dialog'])}
    target=E/'rollback-copy/gui.py';target.parent.mkdir(exist_ok=True);shutil.copy2(after,target)
    bash='C:/Program Files/Git/bin/bash.exe'
    records['EXECUTABLE']=call([bash,'-c','chmod +x evidence/gui/ROLLBACK.sh && test -x evidence/gui/ROLLBACK.sh'])
    records['ROLLBACK']=call([bash,'evidence/gui/ROLLBACK.sh','evidence/gui/rollback-copy/gui.py'])
    records['RESTORED']=call([PYTHON,'evidence/gui/rollback-copy/gui.py','--self-check'],2)
    assert target.read_bytes()==before.read_bytes()
    assert hashlib.sha256(after.read_bytes()).hexdigest()==after_hash
    paths={'MODIFIED_FILE':str(after),'DIFF_FILE':str(diff),'VERIFICATION':str(E/'VERIFICATION.txt'),'ROLLBACK':str(rollback)}
    value={'changed_branch':'BILLIONAIRE QUANT gui.main: bootstrap exit2 -> Binance-style dark Qt terminal, 8 actions, 6 detail tables, top navigation, market header with last price/session range, watchlist, equity/K-line charts with right price axis and last-price tags, asynchronous isolated backend; multi-forum public sentiment (Eastmoney/Sina/Taoguba) with lexicon scoring, deterministic cleaning/quality insights, concurrency-safe store, HTML daily/insight reports, GUI badge/detail/insight buttons and cloud workflow; JoinQuant-style return/risk/benchmark metrics with automatic analysis tab; snapshot-driven paper trading ledger with order ticket, T+1 settlement and next-session matching; numeric sorting and explicit snapshot chart switching',
           'paths':paths,'baseline_sha256':before_hash,'modified_sha256':after_hash,'pre_theme_sha256':hashlib.sha256((E/'gui.before-theme.py').read_bytes()).hexdigest(),'records':records,
           'restored_behavior':'Separate copy prints GUI_NOT_IMPLEMENTED, exit2. Main GUI remains implemented; original CLI remains usable.',
           'baseline_note':'GUI did not exist before this task. Preserved bootstrap is test-only, not prior user code.',
           'visual_review':{'method':'owned Qt component rendered offscreen, Chinese fonts explicitly registered, BILLIONAIRE QUANT dark terminal palette','sizes':['1450x900','1050x720'],'previews':['workbench.png','workbench-small.png','workbench-market.png','workbench-sentiment.png','workbench-analysis.png','workbench-paper.png'],'desktop_click_test':'Pending visible desktop confirmation; component actions tested with actual QProcess.'}}
    (E/'VERIFICATION.txt').write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    files=[after,ROOT/'src/personal_quant/gui_theme.py',ROOT/'src/personal_quant/gui_bridge.py',ROOT/'src/personal_quant/cli.py',ROOT/'scripts/launch_gui.py',ROOT/'scripts/test_gui.py',ROOT/'scripts/render_gui.py',ROOT/'README.md',ROOT/'DESIGN.md',ROOT/'PRODUCT.md',ROOT/'启动量化平台.vbs',ROOT/'启动量化平台.cmd',ROOT/'docs/GUI使用说明.md',ROOT/'docs/sentiment.md',ROOT/'configs/sentiment.toml',ROOT/'configs/demo.toml',ROOT/'src/personal_quant/sentiment/lexicon.py',ROOT/'src/personal_quant/sentiment/sources.py',ROOT/'src/personal_quant/sentiment/analysis.py',ROOT/'src/personal_quant/sentiment/cleaning.py',ROOT/'src/personal_quant/sentiment/insights.py',ROOT/'src/personal_quant/sentiment/store.py',ROOT/'src/personal_quant/sentiment/report.py',ROOT/'src/personal_quant/sentiment/service.py',ROOT/'src/personal_quant/sentiment/__init__.py',ROOT/'src/personal_quant/research/metrics.py',ROOT/'src/personal_quant/research/report.py',ROOT/'src/personal_quant/execution/paper.py',ROOT/'src/personal_quant/execution/broker.py',ROOT/'src/personal_quant/market/rules.py',ROOT/'tests/test_sentiment.py',ROOT/'tests/test_insights.py',ROOT/'tests/test_paper.py',ROOT/'tests/test_stress.py',ROOT/'tests/test_gui_bridge.py',ROOT/'.github/workflows/sentiment.yml',ROOT/'deploy/sentiment/crontab.example',ROOT/'deploy/sentiment/nginx.conf.example',diff,rollback,E/'VERIFICATION.txt',E/'workbench.png',E/'workbench-small.png',E/'workbench-market.png',E/'workbench-sentiment.png',E/'workbench-analysis.png',E/'workbench-paper.png']
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    (E/'artifacts.json').write_text(json.dumps(hashes,ensure_ascii=False,indent=2),encoding='utf-8')
    print(records['MODIFIED']['stdout'].strip());print(records['GUI_TESTS']['stdout'].splitlines()[0]);print(records['REGRESSION']['stdout'].strip());print('GUI_DELIVERY_PASS rollback=true modified_kept=true')


if __name__=='__main__':main()
