# Personal Quant · 本地日线研究平台

依据上级目录《VeighNa 个人量化平台 Codex 开发任务书》实现的首个可运行增量。新项目与已有 `D:\veighna_studio` 分开；默认 `replay`，不加载真实下单通道。

## 快速开始（PowerShell）

```powershell
cd D:\量化开发\personal-quant
.\.venv\Scripts\python.exe -m personal_quant doctor
.\.venv\Scripts\python.exe -m personal_quant data import-csv --config configs/demo.toml --file tests/fixtures/bars.csv
.\.venv\Scripts\python.exe -m personal_quant data validate --config configs/demo.toml
.\.venv\Scripts\python.exe -m personal_quant data snapshot --config configs/demo.toml
.\.venv\Scripts\python.exe -m personal_quant backtest run --config configs/demo.toml --strategy hand_calculated --snapshot demo --stress
.\.venv\Scripts\python.exe -m personal_quant replay run --config configs/demo.toml --snapshot demo
.\.venv\Scripts\python.exe scripts/smoke.py
.\.venv\Scripts\python.exe -m pytest -q
```

命令会打印 `report` 的本机路径。用浏览器打开 `local/runs/<run_id>/report.html`；同目录保留运行清单、统计和订单、成交、持仓、权益、信号、事件 Parquet。`scripts/smoke.py` 运行全部离线命令，并写 `evidence/smoke.json` 以定位手算与等权报告。

## 重建独立环境

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-build-isolation -e .
.\.venv\Scripts\python.exe -m pip check
```

锁文件为本机 Windows x64 / Python 3.13 实测版本。运行阶段离线；重装时需预备锁定版本的 wheels 或启用下载。现有 VeighNa 的依赖问题只记录，不在原安装中修复。

## 已实现

- CSV 严格校验、幂等导入、原始文件留存、失败阻断新快照、Parquet 分区和 DuckDB 查询、内容哈希、固定快照、PIT 数据视图。
- BaoStock 原价股票历史、股票/ETF 日批量、交易日历适配；有界重试、schema 检查、能力标记、单进程超时。默认不联网。
- 独立日频事件回放：数据可用之后生成信号、下一交易会话开盘参考、限价/手数、T+1、停牌、缺行情、限制价、历史可见容量和费用版本。
- Decimal 会计、现金与冻结/应收分账、现金分红登记/除息/付款、持有/等权/手算基准、三种压力情景和 HTML 证据报告。
- SQLite 模拟 Broker 雏形：幂等提交、成交去重、冻结、撤单/迟到成交、UNKNOWN、停单、重启、单写者锁、备份与只读对账。
- 已装 VeighNa 的只读导入检查和隔离 SQLite 投影往返验证。

完整验收边界和后续任务见 [milestones](docs/milestones.md)。这不是 P0–P6 全部完成的声明。

## 数据与配置

`tests/fixtures/bars.csv` 是两只证券、五个会话的合成数据，不是真实行情。限制价、费用和交易日均是测试合同。`configs/demo.toml` 中显式列出产品、交易单位、tick 和交收天数。示例固定费用 1 元不代表券商收费。

`data snapshot` 只发布完整且最新一次导入成功的内容。失败时保留已有固定快照供历史复算，不将旧快照伪装成当天已更新数据。`MarketDataView.as_of` 单独支持按可见时刻选修订；事件回测目前要求每证券/日仅一条原价 Bar，含多修订输入会明确报错，不能把最新修订简单混入历史。

网络最小测试：

```powershell
.\.venv\Scripts\python.exe -m personal_quant doctor --network --output evidence/network_probe.json
.\.venv\Scripts\python.exe -m personal_quant data fetch-baostock --kind stock-history --code sh.600000 --start 2026-02-02 --end 2026-02-06 --allow-network
```

取数只写 `local/provider_responses/` 的原始 JSON 与规范 CSV，不自动发布。将样本范围、证券主档和会话写入独立 TOML 后，先核验原价、数量单位、停牌、限制价及公司行动，再导入发布。真实源的限制价和公司行动尚未完成覆盖验收；能力缺项不会标为通过。

## VeighNa 投影

```powershell
.\.venv\Scripts\python.exe -m personal_quant doctor --veighna-python D:\veighna_studio\python.exe --output evidence/environment.json
.\.venv\Scripts\python.exe -m personal_quant data export-vnpy --snapshot demo --veighna-python D:\veighna_studio\python.exe
```

输出到 `local/projections/<snapshot_id>/.vntrader/research_projection.db`，不写原数据库。原版 GUI 加载和 CTA 对照仍需单独验收。桥接层按本机 `vnpy_sqlite 1.1.3` 的数据库时区转换查询边界，并对每条时间、收盘和量往返核对。

## 对账与运行恢复

```powershell
.\.venv\Scripts\python.exe -m personal_quant reconcile run --session 2026-01-09
```

上例读取 smoke 生成的本地模拟账本对照。真实外部对账可传 `--expected 文件 --actual 文件`；二者需是完整规范快照。差异返回非零退出码，不覆盖外部记录。华宝实际账单格式尚未接入。

见 [执行层合同](src/personal_quant/execution/README.md)（若提供）和 [运维说明](docs/operations.md)。

## 继续开发提示词

```text
阅读上级任务书、docs/milestones.md 和 evidence/VERIFICATION.txt。
先运行 pytest 与 scripts/smoke.py，不改动现有 VeighNa 安装和真实账户。
下一迭代优先完成 BaoStock 20 标的×60 交易日覆盖审计、限制价/公司行动证据、
按可用时点消费多修订数据，以及原版 CTA 同口径对照。
每项新增能力补确定性与故障测试；仅更新有证据通过的里程碑状态。
```
