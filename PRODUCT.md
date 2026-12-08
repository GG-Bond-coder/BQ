# BILLIONAIRE QUANT

面向 Windows 单机、个人账户、低频交易的日线研究工具。输入为合成样本、获授权 CSV 或显式启用的 BaoStock；输出为带内容指纹的快照、可逐格核对的回测账本和只读 HTML 报告。默认用户入口是可双击启动的原生 Qt 工作台，采用 Binance 风格的深色交易终端布局：顶部导航与模式徽标，左侧研究控制台，中间市场头部/净值与 K 线/账本，右侧自选行情、运行历史和系统状态。

## 当前范围

- 沪深 A 股与境内股票型 ETF 的日线研究、组合回测、离线回放和本地模拟。
- 原始价成交、次日开盘代理、T+1、停牌、限制价（有显式字段时）、费用、现金分红、容量和报表。
- 固定快照、PIT 可见时点、运行清单和确定性重跑。
- 本地 SQLite 模拟 Broker 的幂等、撤单竞态、UNKNOWN、单写者、备份和对账契约。
- 东方财富、新浪股吧和淘股吧公开列表的每日舆情指标、HTML 日报和云端两次定时工作流；舆情只作参考，不进入回测撮合。
- 聚宽风格的收益、风险、基准比较与交易质量指标，以及每次运行的自动分析。
- 快照驱动的本地模拟盘：下单、撤单、T+1 可卖、次日开盘撮合、逐日估值和持久化账本。

## 明确不在当前范围

- 真实下单、生产网关、券商 SDK 接入和自动交易。
- 期货、港美股、融资融券、卖空、期权、盘口/逐笔和日内高频。
- 完整交易所规则、历史退市池、PIT 财务、多修订事件消费和全收益基准。
- 华宝账户的终端内策略移植；需先取得书面权限。

## 入口与证据

- 桌面：双击 `启动量化平台.vbs`，操作见 [GUI 使用说明](docs/GUI使用说明.md)。
- 命令行：`python -m personal_quant ...`，见 [README](README.md)。
- 舆情：见 [股民舆情指标](docs/sentiment.md)。
- 模拟盘：桌面底部 **模拟盘** 页，或 `python -m personal_quant paper --help`。
- 当前完成度与未完成项：见 [milestones](docs/milestones.md) 和 [acceptance](docs/acceptance.md)。
- 环境、数据、规则、实盘准入和运维分别见 [environment](docs/environment.md)、[data-sources](docs/data-sources.md)、[market-rules](docs/market-rules.md)、[live-gateway](docs/live-gateway.md)、[operations](docs/operations.md)。
