# 环境与版本锁

本文记录本项目实际使用的解释器、依赖、目录边界和重建步骤。任务书中提到的公开版本只作为选型依据，验收以本机和 `evidence/` 下的记录为准。最近一次核对：2026-12-07（北京时间）。

## 1. 两个环境，职责分离

| 环境 | 解释器 | 用途 | 明确不做 |
|---|---|---|---|
| 研究环境 | `D:\量化开发\personal-quant\.venv\Scripts\python.exe` | CSV/BaoStock 取数、校验、快照、回测、报告、测试、执行合同 | 不加载 Qt，不连接券商，不修改原 VeighNa |
| VeighNa 环境 | `D:\veighna_studio\python.exe`（GUI 可用 `pythonw.exe`） | 原生 Qt 工作台外壳、VeighNa SQLite 投影 | 不安装研究依赖，不修复原安装的依赖警告 |

这种分离是硬约束：GUI 进程只与 `personal_quant.gui_bridge` 交换一行 UTF-8 JSON，不直接导入 Arrow、DuckDB 或任何交易网关。研究进程也不导入 VeighNa，避免把两套 ABI、数据库和凭据混在一起。

## 2. 已核对版本

### 2.1 研究环境

| 组件 | 版本 | 说明 |
|---|---:|---|
| Python | 3.13.8（64 位） | `D:\量化开发\personal-quant\.venv` |
| duckdb | 2.0.1 | 快照读取与 Parquet 查询 |
| pyarrow | 26.0.1 | Parquet 写入 |
| pandas | 3.1.2 | 锁定依赖，当前核心路径不依赖其行为 |
| numpy | 2.5.5 | pandas/pyarrow 依赖 |
| baostock | 0.9.4 | 首发历史数据适配器 |
| pytest | 9.2.0 | 离线测试 |
| tzdata | 2026.6 | Windows 时区数据 |
| python-dateutil | 4.0.0 | 依赖锁 |
| setuptools / wheel | 84.2.1 / 0.48.0 | 构建与安装 |

完整锁定见 `requirements.lock`。研究环境 `pip check` 为 `No broken requirements found.`。

### 2.2 已有 VeighNa 环境

| 组件 | 版本 | 导入检查 |
|---|---:|---|
| Python | 3.13.8（64 位） | `D:\veighna_studio\python.exe` |
| vnpy | 4.4.0 | ok |
| vnpy_sqlite | 1.1.3 | ok |
| vnpy_ctastrategy | 1.4.1 | ok |
| vnpy_ctabacktester | 1.3.0 | ok |
| vnpy_portfoliostrategy | 1.3.0 | ok |
| vnpy_datamanager | 1.2.0 | ok |
| vnpy_datarecorder | 1.1.1 | ok |
| vnpy_paperaccount | 1.0.6 | ok |
| vnpy_riskmanager | 2.0.0 | ok |
| vnpy_xt | 1.4.6 | ok |
| baostock | 0.9.4 | 仅用于本机只读盘点 |

任务书公开资料提到 `vnpy 4.5.0`，本机实际为 `4.4.0`。本项目的投影和 GUI 只按 4.4.0 / `vnpy_sqlite 1.1.3` 验证，不把公开版本当作本机结果。证据见 `evidence/environment.json` 与 `evidence/gui/VERIFICATION.txt`。

### 2.3 已知警告，不修改原安装

- VeighNa 环境导入时出现 `requests` 的 `RequestsDependencyWarning`，来自原环境的 urllib3/chardet 组合。
- 原环境 `pip check` 曾检出 `gm 3.0.182` 缺少 `typing`；本项目只记录，不在原环境修复。
- 导入 `vnpy_xt` 时打印 xtquant 更新提示；不影响本项目的只读导入盘点。
- 上述警告不改变研究环境的 `pip check` 结果，也不作为本项目依赖通过的依据。

## 3. 目录与数据边界

```text
personal-quant/
  .venv/                  # 研究环境，Git 忽略
  configs/                # 显式配置；凭据不写入
  src/personal_quant/     # 研究、回测、执行、适配器、GUI
  tests/                  # 合成样本与故障回归
  scripts/                # 启动、烟测、GUI 测试、交付核验
  docs/                   # 环境、数据、规则、实盘准入、运维、验收
  evidence/               # 只读证据：环境、网络、烟测、GUI、回滚
  local/                  # 本机数据与报告，Git 忽略，可迁到其他盘
```

`local/` 下常见位置：

| 路径 | 内容 |
|---|---|
| `local/catalog/` | 原始 CSV、暂存区、质量报告、已发布快照与别名 |
| `local/runs/` | 每次回测的 HTML、清单、统计和 Parquet 明细 |
| `local/provider_responses/` | BaoStock 原始 JSON 与规范化 CSV |
| `local/projections/` | VeighNa SQLite 投影，不写原数据库 |
| `local/paper/` | 本地模拟 SQLite 与备份 |
| `local/sessions/` | 对账用的规范化账户快照 |
| `local/gui/` | 启动检查、错误日志、组件测试结果 |

## 4. 重建研究环境

```powershell
cd D:\量化开发\personal-quant
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-build-isolation -e .
.\.venv\Scripts\python.exe -m pip check
```

锁文件为本机 Windows x64 / Python 3.13 实测版本。运行阶段离线；重装时需预备锁定版本的 wheels，或临时启用下载。不要在 `D:\veighna_studio` 中执行上述安装。

## 5. 启动与自检

图形入口：

```powershell
cd D:\量化开发\personal-quant
cscript.exe //nologo ".\启动量化平台.vbs"
```

命令行自检：

```powershell
.\.venv\Scripts\python.exe -m personal_quant doctor --veighna-python D:\veighna_studio\python.exe
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/smoke.py
& D:\veighna_studio\python.exe scripts\launch_gui.py --check --no-dialog
```

最近一次结果：`123 passed`；烟测输出 `OFFLINE_SMOKE_PASS rows=10 final_equity=10198.00 reproducible=true reconcile=true`；GUI 自检 `controls=8 tables=6`，启动检查 `ok=true`、Qt 6.8.2.1，组件测试 13 项通过。`evidence/VERIFICATION.txt` 和 `evidence/gui/VERIFICATION.txt` 记录的是此前一次 87 项回归，属于历史证据；当前数量以本次 `pytest` 输出为准。

## 6. 网络与凭据策略

- 默认离线。只有显式 `doctor --network` 或 `data fetch-baostock --allow-network` 才允许联网；GUI 取数要求请求中 `allow_network=true`。
- BaoStock 调用在独立子进程中执行，带超时、有限重试和会话登出；原始响应写入 `local/provider_responses/`，不会自动发布快照。
- 配置只保存账户别名、数据授权类别和路径，不保存令牌、密码或券商凭据。真实凭据使用操作系统安全存储或进程注入，日志只保留别名。
- 研究数据和外部响应默认只在本机使用；对外分享前按提供方条款脱敏。

## 7. 变更与回滚

1. 修改依赖时先更新 `requirements.lock`，再执行重建和 `pip check`。
2. 每次代码变更运行 `pytest` 与 `scripts/smoke.py`；涉及 GUI 时再运行 `scripts/test_gui.py` 和启动检查。
3. 交付证据写入 `evidence/`；只有有证据通过的项目才更新里程碑状态。
4. `evidence/ROLLBACK.sh`、`evidence/gui/ROLLBACK.sh` 只用于把指定 CLI/GUI 副本恢复到启动基线，不恢复资金、快照、数据库或外部状态。
5. 原 VeighNa 安装和真实账户的任何变更都走独立授权流程，不在本项目的自动流程内。

## 8. 当前未完成

- 原版 VeighNa GUI 加载本项目小样本、CTA 同口径对照仍待验收。
- BaoStock 20 标的 × 60 交易日覆盖审计、连续 20 个交易日观察、限制价/公司行动证据尚未完成。
- GUI 的桌面点击确认（真实可见窗口）仍标记为待确认；组件级 QProcess 测试已通过。
- 磁盘余量按任务书试验额度保留约 20 GB；最近一次盘点约 346 GiB，但该数值会随本机使用变化，不作为长期承诺。
