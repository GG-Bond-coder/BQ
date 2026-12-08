"""Render the owned Qt component offscreen for visual regression review."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from PySide6 import QtWidgets, QtGui
from personal_quant.gui import MainWindow


def bridge(action):
    p=subprocess.run([str(ROOT/'.venv/Scripts/python.exe'),'-m','personal_quant.gui_bridge',action],cwd=ROOT,capture_output=True,text=True,encoding='utf-8')
    if p.returncode:raise RuntimeError(p.stdout+p.stderr)
    return json.loads(p.stdout)['payload']


app=QtWidgets.QApplication([]);app.setStyle('Fusion');app.setFont(QtGui.QFont('Microsoft YaHei UI',10))
w=MainWindow(ROOT,auto_load=False);w.apply_status(bridge('status'));w.apply_result(bridge('demo'))
folder=ROOT/'evidence/gui';folder.mkdir(parents=True,exist_ok=True)
for width,height,name in [(1450,900,'workbench.png'),(1050,720,'workbench-small.png')]:
    w.resize(width,height);w.show();app.processEvents()
    assert w.grab().save(str(folder/name))
    print('RENDERED '+name)
w.chart_tabs.setCurrentIndex(1);w.resize(1450,900);w.show();app.processEvents()
assert w.grab().save(str(folder/'workbench-market.png'));print('RENDERED workbench-market.png')
w.details.setCurrentIndex(w.details.indexOf(w.sentiment_table.parentWidget()));w.resize(1450,900);w.show();app.processEvents()
assert w.grab().save(str(folder/'workbench-sentiment.png'));print('RENDERED workbench-sentiment.png')
w.details.setCurrentIndex(w.details.indexOf(w.analysis_view.parentWidget()));w.show();app.processEvents()
assert w.grab().save(str(folder/'workbench-analysis.png'));print('RENDERED workbench-analysis.png')
w._paper_loaded=True;w._update_paper(bridge('paper_status'));w.details.setCurrentIndex(w.paper_tab_index);w.show();app.processEvents()
assert w.grab().save(str(folder/'workbench-paper.png'));print('RENDERED workbench-paper.png')
w.close()
