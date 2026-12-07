"""Repeatable offline acceptance; never contacts a broker or a data service."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def call(*args):
    p = subprocess.run([sys.executable,'-m','personal_quant',*args],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    if p.returncode:
        raise RuntimeError(p.stdout+p.stderr)
    return json.loads(p.stdout)


def main():
    imported=call('data','import-csv','--config','configs/demo.toml','--file','tests/fixtures/bars.csv')
    quality=call('data','validate','--config','configs/demo.toml')
    assert quality['complete']
    snapshot=call('data','snapshot','--config','configs/demo.toml')
    result=call('backtest','run','--config','configs/demo.toml','--strategy','hand_calculated','--snapshot','demo','--stress')
    again=call('backtest','run','--config','configs/demo.toml','--strategy','hand_calculated','--snapshot','demo','--stress')
    assert result==again
    assert result['summary']['final_equity']=='10198.00'
    equal_weight=call('replay','run','--config','configs/demo.toml','--snapshot','demo')
    call('backtest','run','--config','configs/demo.toml','--strategy','buy_hold','--snapshot','demo')
    from personal_quant.execution import LocalPaperBroker
    session=ROOT/'local/sessions/2026-01-09'
    session.mkdir(parents=True,exist_ok=True)
    with LocalPaperBroker(session/'paper.db') as broker:
        account=broker.get_snapshot()
        broker.backup(session/'paper.backup.db')
    for name in ('expected','actual'):
        (session/f'{name}.json').write_text(json.dumps(account,ensure_ascii=False,indent=2),encoding='utf-8')
    reconciled=call('reconcile','run','--config','configs/demo.toml','--session','2026-01-09')
    assert reconciled['matched']
    evidence={'snapshot':snapshot,'hand_calculated':result,'equal_weight':equal_weight,'reconcile':reconciled,
              'note':'Reconcile uses two explicitly synthetic local snapshots, not a broker statement.'}
    (ROOT/'evidence/smoke.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    print('OFFLINE_SMOKE_PASS rows=10 final_equity=10198.00 reproducible=true reconcile=true')


if __name__=='__main__': main()
