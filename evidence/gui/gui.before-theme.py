"""Native Qt research workbench. Computation runs in the isolated backend venv."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
import uuid

from PySide6 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
STRATEGIES = {'等权再平衡': 'equal_weight', '买入并持有': 'buy_hold', '五日手算验收': 'hand_calculated'}
LABELS = {'trade_date':'交易日','instrument_id':'证券','order_id':'委托编号','fill_id':'成交编号',
          'side':'方向','quantity':'数量','price':'价格','fee':'费用','status':'状态','reason':'原因',
          'limit_price':'委托限价','filled_quantity':'已成交','remaining_quantity':'未成交',
          'signal_at':'信号时间','submit_at':'提交时间','fill_at':'成交时间','equity':'总权益',
          'cash':'现金','available_cash':'可用现金','frozen_cash':'冻结资金','receivable':'应收分红',
          'sellable':'可卖数量','market_value':'市值','notional':'成交金额','stale':'估值陈旧',
          'pending_settlement':'待结算','withdrawable_cash':'可取现金','signal_id':'信号编号',
          'target_quantity':'目标数量','delta_quantity':'调整数量','data_available_at':'数据可用时间',
          'type':'事件','stale_valuation':'估值陈旧'}
LABELS.update({'signal_date':'信号日','capacity_quantity':'模型容量','capacity_source_end':'容量参考日','cash_frozen':'冻结资金','event_id':'事件编号'})
VALUES = {'BUY':'买入','SELL':'卖出','FILLED':'全部成交','EXPIRED':'到期','REJECTED':'拒绝',
          'CREATED':'已创建','CANCELED':'已撤销','END_OF_DATA':'数据结束',
          'INSUFFICIENT_CASH':'资金不足','MISSING_PRICE_LIMITS':'缺限制价',
          'UPPER_LIMIT_NO_LIQUIDITY':'涨停方向无可证流动性','LOWER_LIMIT_NO_LIQUIDITY':'跌停方向无可证流动性',
          'PARTIAL_DAY_EXPIRED':'部分成交，余量到期','NO_PAST_LIQUIDITY':'历史可见容量不足',
          'LIMIT_PRICE_OUT_OF_RANGE':'申报价格越界','LIMIT_NOT_MARKETABLE':'限价未满足','SUSPENDED':'停牌'}
STYLE = '''
QMainWindow,QDialog {background:#20252d;color:#e5e9f0}
QWidget {color:#e5e9f0;font-family:"Microsoft YaHei","Segoe UI";font-size:10pt}
QMenuBar,QMenu,QToolBar {background:#282f3a;color:#e5e9f0;border:0}
QMenuBar::item:selected,QMenu::item:selected {background:#3b4e68}
QToolBar {spacing:10px;padding:7px;border-bottom:1px solid #414b59}
QDockWidget::title {background:#303947;padding:8px;font-weight:600}
QGroupBox {border:1px solid #424d5e;margin-top:13px;padding:16px 10px 10px}
QGroupBox::title {subcontrol-origin:margin;left:10px;padding:0 4px;color:#c1ccdb}
QLabel#muted {color:#aebacc}
QLabel#notice {background:#303947;color:#d8dfeb;padding:10px;border:1px solid #4b596d}
QLabel#summary {font-size:11pt;padding:9px 12px;background:#293240}
QPushButton {background:#374353;border:1px solid #556477;border-radius:4px;padding:7px 12px}
QPushButton:hover {background:#45566b;border-color:#8ca7c9}
QPushButton:pressed {background:#27364a}
QPushButton:disabled {background:#2b323d;color:#768294;border-color:#3d4654}
QPushButton#primary {background:#2664a7;border:1px solid #5d97d4;font-weight:600;padding:11px}
QPushButton#primary:hover {background:#3276bd}
QPushButton:focus,QComboBox:focus,QAbstractSpinBox:focus {border:2px solid #91b9e8}
QLineEdit,QComboBox,QAbstractSpinBox {background:#1c232d;border:1px solid #556477;border-radius:3px;padding:6px;selection-background-color:#326491}
QComboBox QAbstractItemView {background:#293240;selection-background-color:#326491}
QTabWidget::pane {border:1px solid #414d5e;background:#222a35}
QTabBar::tab {background:#2c3542;padding:8px 14px;border-bottom:2px solid transparent;color:#bdc9da}
QTabBar::tab:selected {background:#354359;color:#fff;border-bottom:2px solid #79a9dd}
QTableView,QTreeWidget,QPlainTextEdit {background:#202833;alternate-background-color:#27313e;color:#dde5ef;gridline-color:#3b4757;border:0;selection-background-color:#345e8a;selection-color:#fff}
QHeaderView::section {background:#343f4f;color:#d6e0ee;border:0;border-right:1px solid #485569;padding:7px}
QStatusBar {background:#293240;color:#bfcbdc}
QSplitter::handle {background:#414d5e}
QScrollBar:vertical {background:#252e3b;width:12px}
QScrollBar::handle:vertical {background:#596a81;min-height:26px}
QToolTip {background:#e6edf6;color:#182535;border:1px solid #7f9cbd;padding:6px}
'''


class RecordTable(QtWidgets.QTableWidget):
    def __init__(self):
        super().__init__()
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(False)
        self.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.horizontalHeader().setStretchLastSection(True)
        self.rows = []

    def display(self, rows):
        self.rows = rows
        keys = list(dict.fromkeys(k for row in rows for k in row))
        preferred=['trade_date','instrument_id','side','quantity','price','limit_price','filled_quantity','status','reason','fee','cash','equity','sellable','market_value']
        keys=[k for k in preferred if k in keys]+[k for k in keys if k not in preferred]
        self.setSortingEnabled(False)
        self.clear()
        self.setColumnCount(len(keys)); self.setRowCount(min(len(rows), 2000))
        self.setHorizontalHeaderLabels([LABELS.get(k,k) for k in keys])
        for y,row in enumerate(rows[:2000]):
            for x,key in enumerate(keys):
                value = row.get(key)
                raw = '—' if value is None else str(value)
                item = QtWidgets.QTableWidgetItem(VALUES.get(raw,raw))
                item.setToolTip(raw)
                if key in {'quantity','price','cash','equity','fee','sellable','notional','market_value'}:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
                if key=='side':
                    item.setForeground(QtGui.QColor('#f0aaaa' if raw=='BUY' else '#8ed5ba'))
                self.setItem(y,x,item)
        self.resizeColumnsToContents()
        for x in range(len(keys)):
            self.setColumnWidth(x,min(230,max(90,self.columnWidth(x))))
        self.setSortingEnabled(True)


class Chart(QtWidgets.QWidget):
    """Painter-based chart with an explicit data/axis contract, no external assets."""
    def __init__(self, candle=False):
        super().__init__()
        self.candle=candle; self.rows=[]; self.hover=-1
        self.setMinimumHeight(210); self.setMouseTracking(True)
        self.setAccessibleName('原价日线图' if candle else '总权益曲线')

    def set_rows(self,rows):
        self.rows=rows; self.hover=-1; self.update()

    def mouseMoveEvent(self,event):
        if self.rows:
            self.hover=max(0,min(len(self.rows)-1,round((event.position().x()-75)/max(self.width()-100,1)*(len(self.rows)-1))))
            row=self.rows[self.hover]
            value=f"开 {row.get('open')} / 高 {row.get('high')} / 低 {row.get('low')} / 收 {row.get('close')} / 量 {row.get('volume')}" if self.candle else f"总权益 {float(row['equity']):,.2f} 元"
            self.setToolTip(f"{row.get('trade_date','')}  {value}")
            self.update()

    def leaveEvent(self,event):
        self.hover=-1; self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self); p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(),QtGui.QColor('#1e2631'))
        p.setFont(QtGui.QFont('Microsoft YaHei',9))
        if not self.rows:
            p.setPen(QtGui.QColor('#acbbcf'))
            p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,'点击「载入演示」或运行回测后，在这里查看图表')
            return
        width,height=self.width(),self.height(); left,right,top,bottom=75,width-25,32,height-36
        values=[float(r['close'] if self.candle else r['equity']) for r in self.rows]
        lo=min(float(r['low']) for r in self.rows) if self.candle else min(values)
        hi=max(float(r['high']) for r in self.rows) if self.candle else max(values)
        span=max(hi-lo,abs(hi)*.002,0.01); lo-=span*.12; hi+=span*.12
        xx=lambda i:left+(right-left)*i/max(len(values)-1,1)
        yy=lambda v:bottom-(v-lo)/(hi-lo)*max(bottom-top,1)
        for j in range(5):
            y=top+(bottom-top)*j/4
            p.setPen(QtGui.QColor('#354151')); p.drawLine(QtCore.QPointF(left,y),QtCore.QPointF(right,y))
            p.setPen(QtGui.QColor('#afbdd0'))
            p.drawText(QtCore.QRectF(2,y-10,left-10,22),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,f'{hi-(hi-lo)*j/4:,.2f}')
        p.drawText(QtCore.QPointF(left,19),'价格 / 元 · 原价' if self.candle else '总权益 / 元')
        if self.candle:
            bw=min(24,max(4,(right-left)/max(len(values),1)*.5))
            for i,row in enumerate(self.rows):
                o,c,h,l=map(float,[row['open'],row['close'],row['high'],row['low']])
                color=QtGui.QColor('#df9196' if c>=o else '#76c5ac')
                p.setPen(QtGui.QPen(color,1.5));p.setBrush(color)
                p.drawLine(QtCore.QPointF(xx(i),yy(h)),QtCore.QPointF(xx(i),yy(l)))
                p.drawRect(QtCore.QRectF(xx(i)-bw/2,min(yy(o),yy(c)),bw,max(2,abs(yy(o)-yy(c)))))
        else:
            path=QtGui.QPainterPath();path.moveTo(xx(0),yy(values[0]))
            for i,value in enumerate(values[1:],1):path.lineTo(xx(i),yy(value))
            p.setPen(QtGui.QPen(QtGui.QColor('#80b3e6'),2.5));p.drawPath(path)
            p.setBrush(QtGui.QColor('#80b3e6'))
            if len(values)<30:
                for i,v in enumerate(values):p.drawEllipse(QtCore.QPointF(xx(i),yy(v)),3,3)
        p.setPen(QtGui.QColor('#afbdd0'))
        p.drawText(QtCore.QRectF(left,bottom+10,150,22),str(self.rows[0]['trade_date']))
        p.drawText(QtCore.QRectF(right-150,bottom+10,150,22),Qt.AlignmentFlag.AlignRight,str(self.rows[-1]['trade_date']))
        if self.hover>=0:
            p.setPen(QtGui.QPen(QtGui.QColor('#a7b8cc'),1,Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(xx(self.hover),top),QtCore.QPointF(xx(self.hover),bottom))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, root=None, auto_load=True):
        super().__init__()
        # Explicit font registration also makes the offscreen Qt renderer usable
        # on Windows, where that plugin does not enumerate the system font store.
        if not getattr(MainWindow,'_fonts_loaded',False):
            for font in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/msyhbd.ttc','C:/Windows/Fonts/segoeui.ttf'):
                if Path(font).exists():QtGui.QFontDatabase.addApplicationFont(font)
            MainWindow._fonts_loaded=True
        QtWidgets.QApplication.instance().setFont(QtGui.QFont('Microsoft YaHei',10))
        self.root=Path(root or Path(__file__).resolve().parents[2])
        self.process=None; self.current_run=None; self.bars=[]; self.buttons={};self.table_map={}
        self.setWindowTitle('Personal Quant 量化工作台 · 离线研究 / 本地模拟')
        self.resize(1450,900); self.setMinimumSize(1050,720)
        self.setStyleSheet(STYLE)
        self._build()
        if auto_load:QtCore.QTimer.singleShot(100,lambda:self.task('status'))

    def button(self,name,text,callback,primary=False):
        b=QtWidgets.QPushButton(text);b.setAccessibleName(text); b.setObjectName('primary' if primary else name)
        b.clicked.connect(callback);self.buttons[name]=b;return b

    def _build(self):
        toolbar=self.addToolBar('常用操作');toolbar.setMovable(False)
        for name,text,fn in [('demo','载入演示',lambda:self.task('demo')),('import','导入 CSV',self.import_csv),('validate','校验数据',lambda:self.task('validate')),('refresh','刷新',lambda:self.task('status'))]:
            toolbar.addWidget(self.button(name,text,fn))
        spacer=QtWidgets.QWidget();spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,QtWidgets.QSizePolicy.Policy.Preferred);toolbar.addWidget(spacer)
        mode=QtWidgets.QLabel('运行模式：REPLAY  /  不连接交易账户');mode.setObjectName('muted');toolbar.addWidget(mode)
        toolbar.addSeparator();toolbar.addWidget(self.button('report','打开报告',self.open_report));self.buttons['report'].setEnabled(False)
        menu=self.menuBar().addMenu('文件');menu.addAction('打开项目目录',lambda:QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.root))))
        menu.addAction('退出',self.close)
        menu=self.menuBar().addMenu('帮助');menu.addAction('使用说明',self.help_dialog)
        self.status=self.statusBar();self.status.showMessage('就绪。首次使用请点击「载入演示」。')
        self.progress=QtWidgets.QProgressBar();self.progress.setFixedWidth(170);self.progress.setRange(0,0);self.progress.hide();self.status.addPermanentWidget(self.progress)
        left=QtWidgets.QWidget();form=QtWidgets.QVBoxLayout(left);form.setContentsMargins(12,10,12,12)
        self.notice=QtWidgets.QLabel('演示使用合成数据。研究结果不会发送到证券账户。');self.notice.setWordWrap(True);self.notice.setObjectName('notice');form.addWidget(self.notice)
        group=QtWidgets.QGroupBox('数据与快照');g=QtWidgets.QVBoxLayout(group)
        self.config_path=QtWidgets.QLineEdit(str(self.root/'configs/demo.toml'));self.config_path.setReadOnly(True);self.config_path.setAccessibleName('配置文件')
        g.addWidget(QtWidgets.QLabel('配置文件'));g.addWidget(self.config_path);g.addWidget(self.button('config','选择配置…',self.select_config))
        self.snapshot=QtWidgets.QComboBox();self.snapshot.setAccessibleName('数据快照');g.addWidget(QtWidgets.QLabel('已发布快照'));g.addWidget(self.snapshot)
        self.snapshot.activated.connect(lambda:self.task('status'))
        self.range_label=QtWidgets.QLabel('尚未载入数据');self.range_label.setWordWrap(True);self.range_label.setObjectName('muted');g.addWidget(self.range_label);form.addWidget(group)
        group=QtWidgets.QGroupBox('策略参数');g=QtWidgets.QFormLayout(group);g.setVerticalSpacing(12)
        self.strategy=QtWidgets.QComboBox();self.strategy.setAccessibleName('策略选择')
        for title,key in STRATEGIES.items():self.strategy.addItem(title,key)
        self.cash=QtWidgets.QDoubleSpinBox();self.cash.setRange(100,1e9);self.cash.setValue(10000);self.cash.setDecimals(2);self.cash.setGroupSeparatorShown(True);self.cash.setSuffix(' 元');self.cash.setAccessibleName('初始资金')
        self.fraction=QtWidgets.QSpinBox();self.fraction.setRange(1,100);self.fraction.setValue(80);self.fraction.setSuffix(' %');self.fraction.setAccessibleName('投入比例')
        self.rebalance=QtWidgets.QSpinBox();self.rebalance.setRange(1,250);self.rebalance.setValue(1);self.rebalance.setSuffix(' 会话');self.rebalance.setAccessibleName('再平衡间隔')
        for label,w in [('策略',self.strategy),('初始资金',self.cash),('投入比例',self.fraction),('再平衡间隔',self.rebalance)]:g.addRow(label,w)
        form.addWidget(group);form.addWidget(self.button('run','运行回测',self.run_backtest,True))
        self.buttons['run'].setToolTip('根据当前选择的快照和参数运行现有回测引擎')
        form.addWidget(self.button('fetch','下载 BaoStock 数据…',self.fetch_dialog))
        hint=QtWidgets.QLabel('操作顺序\n载入 / 导入数据 → 选择策略 → 运行回测\n\n参数仅用于本次运行，不覆盖原配置。');hint.setObjectName('muted');hint.setWordWrap(True);form.addWidget(hint);form.addStretch()
        scroll=QtWidgets.QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame);scroll.setWidget(left)
        dock=QtWidgets.QDockWidget('研究控制台',self);dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures);dock.setWidget(scroll);dock.setMinimumWidth(285);dock.setMaximumWidth(350);self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,dock)
        center=QtWidgets.QWidget();layout=QtWidgets.QVBoxLayout(center);layout.setContentsMargins(10,10,10,8)
        self.result_title=QtWidgets.QLabel('工作台');self.result_title.setStyleSheet('font-size:15pt;font-weight:600;padding:2px 0 6px');layout.addWidget(self.result_title)
        self.summary=QtWidgets.QLabel('总权益  —       收益率  —       最大回撤  —       费用  —');self.summary.setObjectName('summary');self.summary.setWordWrap(True);layout.addWidget(self.summary)
        self.context_label=QtWidgets.QLabel('尚无选中结果。你可以载入演示，或双击右侧历史记录。');self.context_label.setObjectName('muted');self.context_label.setWordWrap(True);layout.addWidget(self.context_label)
        splitter=QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.chart_tabs=QtWidgets.QTabWidget();self.equity_chart=Chart();self.chart_tabs.addTab(self.equity_chart,'净值与权益')
        market=QtWidgets.QWidget();ml=QtWidgets.QVBoxLayout(market);self.symbol=QtWidgets.QComboBox();self.symbol.setAccessibleName('行情证券');self.symbol.currentTextChanged.connect(self.update_market);ml.addWidget(self.symbol);self.market_chart=Chart(True);ml.addWidget(self.market_chart);self.chart_tabs.addTab(market,'历史行情 · 原价')
        splitter.addWidget(self.chart_tabs)
        self.details=QtWidgets.QTabWidget()
        for key,title in [('orders','委托'),('fills','成交'),('positions','持仓'),('equity','资金'),('signals','信号'),('events','事件')]:
            table=RecordTable();table.setAccessibleName(title+'明细');self.table_map[key]=table;self.details.addTab(table,title)
        self.log=QtWidgets.QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(600);self.details.addTab(self.log,'日志')
        splitter.addWidget(self.details);splitter.setSizes([390,260]);layout.addWidget(splitter);self.setCentralWidget(center)
        right=QtWidgets.QWidget();rl=QtWidgets.QVBoxLayout(right);rl.setContentsMargins(8,10,8,8)
        rl.addWidget(QtWidgets.QLabel('运行记录（双击查看）'))
        self.history=QtWidgets.QTreeWidget();self.history.setHeaderLabels(['策略 / 运行','期末权益']);self.history.setRootIsDecorated(False);self.history.setAlternatingRowColors(True);self.history.itemDoubleClicked.connect(self.load_history);rl.addWidget(self.history)
        self.health=QtWidgets.QLabel('正在读取本地状态…');self.health.setWordWrap(True);self.health.setObjectName('muted');rl.addWidget(self.health)
        self.row_note=QtWidgets.QLabel('明细表最多显示 2,000 行。完整数据保存在运行目录。');self.row_note.setObjectName('muted');self.row_note.setWordWrap(True);rl.addWidget(self.row_note)
        dock=QtWidgets.QDockWidget('数据与历史',self);dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures);dock.setWidget(right);dock.setMinimumWidth(230);dock.setMaximumWidth(340);self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,dock)

    def append_log(self,text):
        self.log.appendPlainText(datetime.now().strftime('%H:%M:%S')+'  '+text)

    def request(self):
        return {'root':str(self.root),'config':self.config_path.text(),'snapshot':self.snapshot.currentData() or 'demo'}

    def set_busy(self,busy):
        for key,button in self.buttons.items():button.setEnabled(not busy and (key!='report' or bool(self.current_run)))
        for widget in [self.strategy,self.snapshot,self.cash,self.fraction,self.rebalance,self.history]:widget.setEnabled(not busy)
        self.progress.setVisible(busy)

    def task(self,action,extra=None):
        if self.process is not None:return
        python=self.root/'.venv/Scripts/python.exe'
        if not python.exists():self.show_error('项目计算环境缺失，请检查 .venv/Scripts/python.exe。');return
        request=self.request();request.update(extra or {})
        directory=self.root/'local/gui/requests';directory.mkdir(parents=True,exist_ok=True)
        self.request_file=directory/(uuid.uuid4().hex+'.json');self.request_file.write_text(json.dumps(request,ensure_ascii=False),encoding='utf-8')
        process=QtCore.QProcess(self);self.process=process;self.action=action;self.stdout=bytearray();self.stderr=bytearray()
        env=QtCore.QProcessEnvironment.systemEnvironment();env.insert('PYTHONUTF8','1');env.insert('PYTHONPATH',str(self.root/'src'));process.setProcessEnvironment(env)
        process.setWorkingDirectory(str(self.root));process.setProgram(str(python));process.setArguments(['-m','personal_quant.gui_bridge',action,'--request',str(self.request_file)])
        process.readyReadStandardOutput.connect(lambda:self.stdout.extend(bytes(process.readAllStandardOutput())))
        process.readyReadStandardError.connect(lambda:self.stderr.extend(bytes(process.readAllStandardError())))
        process.finished.connect(self.finished);process.errorOccurred.connect(self.process_error)
        self.timer=QtCore.QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.timeout);self.timer.start(120000)
        self.set_busy(True);self.status.showMessage('正在执行：'+action+' …');self.append_log('开始 '+action);process.start()

    def process_error(self,error):
        if error==QtCore.QProcess.ProcessError.FailedToStart:
            message=self.process.errorString() if self.process else '启动失败'
            self.cleanup();self.show_error(message)

    def timeout(self):
        if self.process:
            self.append_log('操作超过 120 秒，终止当前工作进程。');self.process.kill()

    def cleanup(self):
        if hasattr(self,'timer'):self.timer.stop();self.timer.deleteLater()
        process=self.process;self.process=None
        if process:process.deleteLater()
        self.set_busy(False)

    def finished(self,code,status):
        action=self.action
        raw=bytes(self.stdout).decode('utf-8',errors='replace');err=bytes(self.stderr).decode('utf-8',errors='replace')
        self.cleanup()
        try:
            envelope=json.loads(raw)
            if code or not envelope.get('ok'):raise ValueError(envelope.get('message',envelope.get('error',err or '操作失败')))
            payload=envelope['payload']
            if action in {'status','import'}:self.apply_status(payload)
            elif action in {'demo','run','load_run'}:self.apply_result(payload)
            elif action=='validate':
                self.append_log(json.dumps(payload,ensure_ascii=False));self.show_message('数据校验', '校验结果：'+str(payload.get('status','完成'))+'\n'+json.dumps(payload,ensure_ascii=False,indent=2)[:5000])
            elif action=='fetch':self.show_message('下载完成','数据已归档，尚未自动发布。\n'+json.dumps(payload,ensure_ascii=False,indent=2)[:5000])
            self.status.showMessage('已完成：'+action);self.append_log('完成 '+action)
            if action in {'run','demo','import'}:QtCore.QTimer.singleShot(50,lambda:self.task('status'))
        except (ValueError,KeyError,TypeError) as exc:
            self.show_error(str(exc)+(('\n'+err[:1200]) if err else ''))

    def apply_status(self,payload):
        selected=self.snapshot.currentData();self.snapshot.clear()
        for snap in payload.get('snapshots',[]):
            identifier=snap.get('alias') or snap['id'];self.snapshot.addItem(f"{identifier[:16]} · {snap.get('row_count',0)} 条",identifier)
        index=self.snapshot.findData(selected)
        if index>=0:self.snapshot.setCurrentIndex(index)
        if payload.get('snapshots'):
            snap=next((s for s in payload['snapshots'] if self.snapshot.currentData() in (s['id'],s.get('alias'))),payload['snapshots'][0])
            self.range_label.setText(f"{snap.get('date_start','')} → {snap.get('date_end','')}\n{snap.get('source','')} · {snap.get('row_count',0)} 条行情")
            self.notice.setText('当前快照：合成演示数据。仅用于会计和流程验收。' if snap.get('synthetic') else '当前快照：外部导入数据。来源和规则覆盖请以校验记录为准。')
        cfg=payload.get('config',{})
        if getattr(self,'_applied_config',None)!=self.config_path.text():
            self.cash.setValue(float(cfg.get('initial_cash',10000)));self.fraction.setValue(round(float(cfg.get('invest_fraction',.8))*100));self.rebalance.setValue(int(cfg.get('rebalance_days',1)));self._applied_config=self.config_path.text()
        self.history.clear()
        for run in payload.get('runs',[]):
            strategy=next((k for k,v in STRATEGIES.items() if v==run.get('strategy')),run.get('strategy','未知策略'))
            item=QtWidgets.QTreeWidgetItem([strategy+'\n'+run['id'][:12],str(run.get('final_equity','—'))]);item.setData(0,Qt.ItemDataRole.UserRole,run.get('directory'));item.setToolTip(0,run['id']);self.history.addTopLevelItem(item)
        self.history.resizeColumnToContents(0)
        if not self.current_run:self.set_bars(payload.get('bars',[]))
        health=payload.get('health',{})
        state={'ready':'就绪','degraded':'有待处理问题','empty':'尚无快照'}.get(health.get('status'),'待检查')
        self.health.setText(f"本地状态：{state}\n快照：{health.get('snapshot_count',0)} 份\n历史运行：{health.get('run_count',0)} 次\n数据源：{health.get('source','—')}\n生产交易通道：未加载"+ ('\n新数据发布已阻断；旧快照仅供历史复算。' if health.get('new_signals_blocked') else ''))
        self.buttons['run'].setEnabled(self.snapshot.count()>0)

    def set_bars(self,bars):
        self.bars=bars;old=self.symbol.currentText();self.symbol.clear();self.symbol.addItems(sorted({r['instrument_id'] for r in bars}));idx=self.symbol.findText(old)
        if idx>=0:self.symbol.setCurrentIndex(idx)
        self.update_market()

    def update_market(self):
        self.market_chart.set_rows(sorted([r for r in self.bars if r['instrument_id']==self.symbol.currentText()],key=lambda r:r['trade_date']))

    def apply_result(self,payload):
        self.current_run=payload['run'];summary=self.current_run['summary'];tables=payload['tables']
        idx=self.strategy.findData(summary.get('strategy'))
        if idx>=0:self.strategy.setCurrentIndex(idx)
        cfg=payload.get('config',{});self.cash.setValue(float(summary.get('initial_cash',self.cash.value())))
        if cfg.get('strategy'):
            self.fraction.setValue(round(float(cfg['strategy'].get('invest_fraction',.8))*100));self.rebalance.setValue(int(cfg['strategy'].get('rebalance_days',1)))
        for key,table in self.table_map.items():table.display(tables.get(key,[]))
        self.equity_chart.set_rows(tables.get('equity',[]));self.set_bars(payload.get('bars',[]))
        self.result_title.setText(next((k for k,v in STRATEGIES.items() if v==summary.get('strategy')),summary.get('strategy','回测结果')))
        money=lambda value:f'{float(value):,.2f}' if value is not None else '—'
        percent=lambda value:f'{float(value):.2%}' if value is not None else '—'
        self.summary.setText(f"总权益  {money(summary.get('final_equity'))} 元     收益  {percent(summary.get('total_return'))}     最大回撤  {percent(summary.get('max_drawdown'))}     费用  {money(summary.get('total_fees'))} 元")
        self.context_label.setText('运行 '+self.current_run['run_id']+'   |   '+str(summary.get('trading_days','—'))+' 个会话   |   '+str(summary.get('fill_count',len(tables.get('fills',[]))))+' 笔成交')
        self.buttons['report'].setEnabled(True);self.chart_tabs.setCurrentIndex(0)
        self.append_log('结果已载入：'+self.current_run['run_id'])
        self.status.showMessage('已载入回测结果。可调整左侧参数再次运行，或切换下方明细。')

    def run_backtest(self):
        self.task('run',{'strategy':self.strategy.currentData(),'initial_cash':str(self.cash.value()),'invest_fraction':str(self.fraction.value()/100),'rebalance_days':self.rebalance.value()})

    def import_csv(self):
        file,_=QtWidgets.QFileDialog.getOpenFileName(self,'选择规范行情 CSV',str(self.root/'tests/fixtures'),'CSV (*.csv)')
        if file:self.task('import',{'file':file})

    def select_config(self):
        file,_=QtWidgets.QFileDialog.getOpenFileName(self,'选择研究配置',str(self.root/'configs'),'TOML (*.toml)')
        if file:self.config_path.setText(file);self.task('status')

    def load_history(self,item,column):
        if item.data(0,Qt.ItemDataRole.UserRole):self.task('load_run',{'directory':item.data(0,Qt.ItemDataRole.UserRole)})

    def open_report(self):
        if self.current_run:
            path=Path(self.current_run['report'])
            if path.exists():QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
            else:self.show_error('报告文件已移动，请重新运行回测。')

    def show_error(self,message):
        self.status.showMessage('操作失败，请查看日志');self.append_log('错误：'+message);self.details.setCurrentWidget(self.log)
        self.show_message('操作未完成',message)

    def show_message(self,title,message):
        dialog=QtWidgets.QMessageBox(self);dialog.setWindowTitle(title);dialog.setText(message);dialog.setTextFormat(Qt.TextFormat.PlainText);dialog.exec()

    def help_dialog(self):
        self.show_message('使用说明','1. 点击「载入演示」，自动导入五日合成样本并显示手算结果。\n2. 左侧选择策略、资金和仓位比例，点击「运行回测」。\n3. 中间切换净值 / 行情，下方查看委托、成交、持仓和资金。\n4. 右侧双击历史结果可重新查看；右上角可打开完整报告。\n\n演示合成数据仅用于会计验收。CSV 应匹配所选配置的证券与日历。BaoStock 下载不自动发布为可交易数据。')

    def fetch_dialog(self):
        dialog=QtWidgets.QDialog(self);dialog.setWindowTitle('下载历史数据 · BaoStock');layout=QtWidgets.QFormLayout(dialog)
        kind=QtWidgets.QComboBox()
        for label,key in [('股票历史日线','stock-history'),('股票日批量','stock-daily'),('ETF 日批量','etf-daily'),('交易日历','calendar')]:kind.addItem(label,key)
        code=QtWidgets.QLineEdit('sh.600000');start=QtWidgets.QDateEdit(QtCore.QDate(2026,2,2));end=QtWidgets.QDateEdit(QtCore.QDate(2026,2,6))
        for w in [start,end]:w.setCalendarPopup(True);w.setDisplayFormat('yyyy-MM-dd')
        for label,widget in [('数据类型',kind),('证券代码',code),('开始日期',start),('结束日期',end)]:layout.addRow(label,widget)
        note=QtWidgets.QLabel('此操作会联网。下载结果仅归档；核验限制价、公司行动和交易日历后，再导入发布。');note.setWordWrap(True);layout.addRow(note)
        box=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok|QtWidgets.QDialogButtonBox.StandardButton.Cancel);box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText('开始下载');box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText('取消');box.accepted.connect(dialog.accept);box.rejected.connect(dialog.reject);layout.addRow(box)
        if dialog.exec()==QtWidgets.QDialog.DialogCode.Accepted:self.task('fetch',{'kind':kind.currentData(),'code':code.text().strip(),'start':start.date().toString('yyyy-MM-dd'),'end':end.date().toString('yyyy-MM-dd'),'allow_network':True})

    def closeEvent(self,event):
        if self.process:
            answer=QtWidgets.QMessageBox.question(self,'任务正在运行','关闭窗口将终止当前研究任务，是否关闭？')
            if answer!=QtWidgets.QMessageBox.StandardButton.Yes:event.ignore();return
            self.process.kill();self.process.waitForFinished(2000)
        event.accept()


def main():
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName('Personal Quant');app.setStyle('Fusion');app.setFont(QtGui.QFont('Microsoft YaHei UI',10))
    window=MainWindow(auto_load='--self-check' not in sys.argv)
    if '--self-check' in sys.argv:
        print('GUI_READY controls='+str(len(window.buttons))+' tables='+str(len(window.table_map)))
        return 0
    window.show()
    return app.exec()


if __name__=='__main__':raise SystemExit(main())
