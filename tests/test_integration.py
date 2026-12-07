import copy
import json
from pathlib import Path
import subprocess
import sys

import pyarrow.parquet as pq
import pytest

from personal_quant.config import load_config
from personal_quant.data.store import import_csv, create_snapshot, load_snapshot
from personal_quant.backtest.engine import run_backtest
from personal_quant.research.report import metrics, write_run

ROOT = Path(__file__).resolve().parents[1]


def test_full_offline_contract(tmp_path):
    config,_ = load_config(ROOT/'configs/demo.toml')
    catalog = tmp_path/'catalog'
    import_csv(ROOT/'tests/fixtures/bars.csv',catalog,config)
    snap=create_snapshot(catalog,config)
    rows,manifest=load_snapshot(catalog,'demo')
    actions=json.loads((ROOT/'tests/fixtures/corporate_actions.json').read_text())
    first=run_backtest(rows,config,'hand_calculated',actions)
    assert first == run_backtest(list(reversed(rows)),config,'hand_calculated',actions)
    result=write_run(first,config,manifest,tmp_path,'hand_calculated',actions)
    output=Path(result['directory'])
    assert result['summary']['final_equity'] == '10198.00'
    assert result['summary']['cagr'] is None
    for file in ('orders','fills','positions','equity'):
        assert pq.read_table(output/f'{file}.parquet').num_rows > 0
    html=(output/'report.html').read_text(encoding='utf-8')
    assert '组合回测报告' in html and '10198' in html and '<svg' in html
    assert write_run(first,config,manifest,tmp_path,'hand_calculated',actions)['run_id']==result['run_id']


def test_report_marks_authorized_source_not_synthetic(tmp_path):
    config,_ = load_config(ROOT/'configs/demo.toml')
    config = copy.deepcopy(config)
    config['data']['license'] = 'authorized_csv'
    result = {'orders': [], 'fills': [], 'positions': [], 'signals': [], 'events': [],
              'equity': [{'trade_date': '2026-01-05', 'equity': '10000', 'cash': '10000',
                          'market_value': '0', 'receivable': '0'}],
              'summary': {'strategy': 'equal_weight'}, 'assumptions': []}
    manifest = {'sources': ['authorized_csv'], 'quality': {}, 'snapshot_id': 'test',
                'identity': {}, 'partitions': [], 'row_count': 1,
                'date_start': '2026-01-05', 'date_end': '2026-01-05'}
    output = write_run(result, config, manifest, tmp_path, 'equal_weight', [])
    html = Path(output['report']).read_text(encoding='utf-8')
    assert '数据来源：authorized_csv' in html
    assert '授权：authorized_csv' in html
    assert '合成样本用于会计验收' not in html


def test_default_cli_no_network_and_live_rejected(tmp_path):
    proc=subprocess.run([sys.executable,'-m','personal_quant','--version'],capture_output=True,text=True)
    assert proc.returncode==0 and proc.stdout.strip()=='personal-quant 0.1.0'
    invalid=tmp_path/'live.toml'
    invalid.write_text((ROOT/'configs/demo.toml').read_text().replace('mode = "replay"','mode = "live"'))
    with pytest.raises(ValueError,match='MODE_NOT_SUPPORTED'): load_config(invalid)


def test_metrics_small_sample_and_drawdown():
    result=metrics([{'trade_date':'2026-01-05','equity':'100'},{'trade_date':'2026-01-06','equity':'90'},{'trade_date':'2026-01-07','equity':'100'}],'100')
    assert result['max_drawdown']==pytest.approx(.1)
    assert result['drawdown_recovery']=='2026-01-07'
    assert result['annual_volatility'] is None


def test_order_limit_must_itself_be_valid():
    import csv
    config,_ = load_config(ROOT/'configs/demo.toml')
    with (ROOT/'tests/fixtures/bars.csv').open(encoding='utf-8',newline='') as f:
        bars=list(csv.DictReader(f))
    for row in bars:
        if row['instrument_id']=='XSHG.600000' and row['trade_date']=='2026-01-06':
            row['upper_limit']='11'
    result=run_backtest(bars,config,'hand_calculated')
    assert not result['fills']
    assert result['orders'][0]['reason']=='LIMIT_PRICE_OUT_OF_RANGE'
