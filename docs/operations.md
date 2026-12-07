# 本机运行、告警与恢复

本项目的运行目标是：离线可复算、失败关闭、旧快照可读、模拟账本不冒充真实资金。当前没有后台定时任务、自动下单或生产网关。

## 1. 日常顺序

### 盘前/运行前

1. 运行 `doctor`，确认解释器、依赖、VeighNa 只读检查和磁盘余量。
2. 检查最新快照的 `date_end` 是否覆盖预期交易日；检查 `quality/validation.json` 与 `quality/last_import.json` 是否都通过。
3. 若上一会话存在 `UNKNOWN` 订单、停单标记或对账差异，保持新单关闭，先完成对账。
4. 运行回测/回放时固定 `--snapshot`，不要把别名指向的“最新”当作历史结果。

### 盘后

1. 取数或导入新数据，查看原始响应/CSV 和质量报告。
2. 只有完整校验通过才发布新快照；失败时保留旧快照并记录原因。
3. 运行策略并归档整个 `local/runs/<run_id>/`，不要只保存 HTML。
4. 在与券商/外部账单有交集时执行对账；未解决差异阻断下一会话新单。
5. 备份快照、运行结果、SQLite 账本和配置。

### 每周/每月

- 检查磁盘余量与备份可恢复性；做一次恢复演练。
- 复核依赖锁、规则/费用版本、数据来源授权和已知缺口。
- 检查 `evidence/` 是否需要更新；不把未验证能力写入里程碑通过状态。

## 2. 健康检查与告警阈值

| 指标 | 建议阈值 | 触发动作 |
|---|---|---|
| 最新快照日期 | 预期交易日 19:30（北京时间）前仍缺 | 标记数据陈旧，停止依赖该快照的新信号 |
| `last_import.json` | `status != passed` | 停止发布新快照；保留旧快照可读 |
| `validation.json` | `status != passed` 或 `complete=false` | 停止新信号；查看 `missing_bars` 与错误 |
| 快照哈希/身份 | 任一 `SNAPSHOT_*_MISMATCH` | 停止使用该别名；从原始 CSV 重导或从备份恢复 |
| 磁盘余量 | 低于 20 GiB | 停止新下载/备份，清理临时文件；不要删除唯一快照 |
| 测试 | 任一失败 | 不发布代码/不更新里程碑 |
| 模拟订单 | 存在 `UNKNOWN` | 停止新单；补齐成交/订单/持仓查询后恢复 |
| 对账 | `matched=false` | 阻断下一会话生产新单；逐字段定位 |
| GUI 启动 | `launch-check.json` 为 `ok=false` | 查看 `local/gui/launch-error.log`，检查解释器路径 |
| 运行产物 | 报告/Parquet/清单缺失或哈希不符 | 不信任该次运行；重跑并保留旧目录 |

说明：19:30 是任务书的初始检查时点，可按实际数据到达时间调整；调晚不等于放宽完整性要求。

## 3. 数据失败与信号冻结

- 导入失败、缺行、冲突、单位错误、时间倒置、OHLC 越界、停牌带量、来源冲突都会阻止发布。
- 失败时旧快照仍可读，但 `validate_catalog` 会把 `LAST_IMPORT_FAILED` 写入报告并使新信号关闭。
- 不允许前值填充、零填充或凭空补 Bar；停牌必须是显式 `tradestatus=0`，缺行是未知。
- 同一证券/交易日只能有一个来源；跨源差异先人工审查，不自动合并。
- 多修订数据当前不能进入事件回测；`DUPLICATE_BAR` 是明确的失败，不是自动取最新。

## 4. 备份与恢复

### 备份

1. `local/catalog/`：原始文件、暂存区、质量报告、快照和别名。
2. `local/runs/`：报告、清单、统计和 Parquet 明细。
3. `local/paper/`、`local/sessions/`：模拟 SQLite、备份和规范化的对账快照。
4. `configs/`、`requirements.lock`、`pyproject.toml`、`docs/` 和 `evidence/`。
5. SQLite 使用 `LocalPaperBroker.backup(path)` 生成一致副本；不要在写入过程中直接复制 WAL 文件。

### 恢复演练

1. 停止正在写入的执行进程；确认没有活动写者。
2. 复制备份到新数据库名，保留原文件。
3. 打开副本读取账户快照，与备份前的 `get_snapshot()` 比较；必要时用 `compare_snapshots` 核对。
4. 用只读方式打开快照，逐分区核对哈希和行数。
5. 恢复任务前先确认 `stop` 标记、`UNKNOWN` 订单和对账状态；停单不会因恢复而自动关闭。
6. 记录恢复时间、文件、差异和结论到 `evidence/` 或运维日志。

## 5. 故障处理矩阵

| 现象 | 可能原因 | 处理 |
|---|---|---|
| `NETWORK_NOT_ENABLED` | 未显式允许联网 | 确认需求后加 `--allow-network`；默认保持离线 |
| `PROVIDER_FETCH_FAILED` / `timeout` | 网络、登录、限流、schema 变化 | 查看原始 JSON 和 worker stderr；有界重试；schema 变化不重试 |
| `MISSING_BARS` | 缺行、日历/证券池配置错 | 补数据或修正配置；不得前值填充 |
| `LAST_IMPORT_FAILED` | 上一次导入失败 | 修正源文件，重新导入；旧快照仅供历史复算 |
| `SNAPSHOT_FILE_HASH_MISMATCH` / `SNAPSHOT_CONTENT_MISMATCH` | 文件损坏或被改动 | 停止使用该快照；从原始 CSV 重导或恢复备份 |
| `EXECUTOR_ALREADY_RUNNING` | 另一个进程持有单写者锁 | 找到并停止该进程；进程死亡后锁会自动释放，不要手工伪造账本 |
| `UNKNOWN` 订单 | 回报超时、进程死亡、查询不完整 | 保持停单；查询活动/终态订单、成交、持仓和现金，完整对账后恢复 |
| `matched=false` | 金额、数量、费用、字段差异 | 按字段定位；不覆盖外部记录；未解决前阻断新单 |
| 报告打不开 | 路径错误、HTML 未生成 | 查看 CLI 返回的 `report` 路径和 `local/runs/<id>/`；检查清单哈希 |
| GUI 无法启动 | 解释器路径、Qt、权限 | 用 CMD 入口看诊断；检查 `launch-check.json`、`launch-error.log` |
| 长路径错误 | Windows 路径过长 | 保持项目路径简短；不要手工改写快照内的相对路径 |

## 6. 日志与证据位置

| 路径 | 内容 |
|---|---|
| `local/catalog/quality/last_import.json` | 最近一次导入结果或失败原因 |
| `local/catalog/quality/validation.json` | 完整校验、缺行、错误与警告 |
| `local/provider_responses/` | BaoStock 原始 JSON 与规范化 CSV |
| `local/runs/<run_id>/run_manifest.json` | 代码/配置/快照/费用/规则/压力情景指纹 |
| `local/runs/<run_id>/summary.json` | 收益、回撤、换手、成交率、费用等 |
| `local/gui/launch-check.json` | GUI 启动条件检查 |
| `local/gui/launch-error.log` | GUI 启动异常 |
| `evidence/` | 交付证据；只追加，不改写历史 |

## 7. 定时任务

当前没有配置 Windows 任务计划程序或后台守护进程。若后续启用：

- 只对“盘后取数、校验、生成报告”做定时任务，先手动跑通并记录时间。
- 不自动启动生产交易、不自动恢复停单、不自动覆盖快照。
- 任务日志、退出码和产物路径要可追踪；失败时保留旧快照并告警。
- 券商终端依赖 Windows 登录会话时，先验证锁屏、断网、重启、系统更新和日切。

## 8. 安全与凭据

- 配置只放账户别名、路径和授权类别；不写密码、令牌、完整账号。
- 真实凭据用 OS 安全存储或进程注入；日志脱敏。
- API/本地服务默认只监听本机；不用时关闭。
- 对外分享报告前检查来源、账户别名、路径和策略参数是否已脱敏。

## 9. 参考接口

- [BaoStock SDK 文档](https://github.com/zxygithub/baostock/blob/master/docs/pythonAPI.md)：历史原价参数与字段映射的查核入口。
- [DuckDB Parquet 查询](https://duckdb.org/docs/current/guides/file_formats/query_parquet)：研究快照读取接口。

SDK 实际方法签名、版本与网络响应保存在本地证据中；公开说明不替代本机结果。
