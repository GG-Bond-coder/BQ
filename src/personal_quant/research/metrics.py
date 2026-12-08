"""聚宽风格的组合回测指标与自动分析。

所有输出均为 JSON 安全的有限数值；样本不足时年化指标返回 None，并在
``analysis`` 中明确说明，避免把短样本的统计噪声当成结论。
"""
from __future__ import annotations

import math
import statistics

TRADING_DAYS = 252


def _finite(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _returns(values: list[float], initial: float) -> list[float]:
    previous, result = initial, []
    for value in values:
        result.append(value / previous - 1 if previous > 0 else 0.0)
        previous = value
    return result


def _stdev(values: list[float]) -> float | None:
    return statistics.stdev(values) if len(values) >= 2 else None


def _mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return ordered[index]


def _covariance(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or len(left) < 2:
        return None
    mean_left, mean_right = statistics.mean(left), statistics.mean(right)
    return sum((a - mean_left) * (b - mean_right) for a, b in zip(left, right)) / (len(left) - 1)


def drawdown_episodes(values: list[float], labels: list[str], initial=None) -> list[dict]:
    peak = float(initial) if initial is not None else (values[0] if values else 0)
    peak_index = -1
    episodes, current = [], None
    for index, value in enumerate(values):
        if value >= peak:
            if current:
                current["recovery"] = labels[index]
                current["recovery_days"] = index - current["trough_index"]
                episodes.append(current)
                current = None
            peak, peak_index = value, index
        else:
            depth = 1 - value / peak if peak > 0 else 0
            if current is None:
                current = {"depth": depth,
                           "peak": "initial" if peak_index < 0 else labels[peak_index],
                           "peak_index": peak_index, "trough": labels[index],
                           "trough_index": index, "recovery": None,
                           "recovery_days": None, "duration": index - peak_index}
            elif depth > current["depth"]:
                current.update(depth=depth, trough=labels[index],
                               trough_index=index, duration=index - peak_index)
    if current:
        episodes.append(current)
    return episodes


def _monthly(values: list[float], labels: list[str], initial: float) -> dict:
    months, prior = {}, initial
    for value, label in zip(values, labels):
        month = str(label)[:7]
        entry = months.setdefault(month, {"start": prior, "end": value})
        entry["end"] = value
        prior = value
    return {month: entry["end"] / entry["start"] - 1 if entry["start"] else 0.0
            for month, entry in months.items()}


def metrics(equity, initial_cash, benchmark=None) -> dict:
    """计算收益、风险、风险调整、基准比较和交易统计。

    ``benchmark`` 为与 ``equity`` 等长的基准权益序列（首日后的逐日估值），
    缺省时基准相关字段为 None。
    """
    values = [float(row.get("equity", row.get("total_equity", 0))) for row in equity]
    labels = [str(row.get("trade_date", row.get("date", ""))) for row in equity]
    initial = float(initial_cash)
    if not values or initial <= 0 or not all(_finite(value) for value in values):
        return {"total_return": None, "reason": "no_equity_observations"}
    if benchmark is not None and (len(benchmark) != len(values)
                                  or not all(_finite(value) for value in benchmark)):
        benchmark = None
    returns = _returns(values, initial)
    bench_returns = _returns([float(value) for value in benchmark], initial) if benchmark else None
    peak, drawdowns = initial, []
    for value in values:
        if value > peak:
            peak = value
        drawdowns.append(1 - value / peak if peak > 0 else 0.0)
    episodes = drawdown_episodes(values, labels, initial)
    worst_episode = max(episodes, key=lambda item: item["depth"]) if episodes else None
    drawdown = worst_episode["depth"] if worst_episode else 0.0
    sufficient = len(returns) >= 20
    volatility = _stdev(returns)
    annual_volatility = volatility * math.sqrt(TRADING_DAYS) if sufficient and volatility else None
    mean_return = _mean(returns)
    sharpe = (mean_return / volatility * math.sqrt(TRADING_DAYS)
              if sufficient and volatility else None)
    downside_deviation = math.sqrt(statistics.mean(min(value, 0.0) ** 2 for value in returns)) \
        if returns else 0.0
    sortino = (mean_return / downside_deviation * math.sqrt(TRADING_DAYS)
               if sufficient and downside_deviation > 0 else None)
    cagr = ((values[-1] / initial) ** (TRADING_DAYS / len(returns)) - 1
            if sufficient and values[-1] > 0 else None)
    calmar = cagr / drawdown if cagr is not None and drawdown > 0 else None
    monthly = _monthly(values, labels, initial)
    positive = [value for value in returns if value > 0]
    negative = [value for value in returns if value < 0]
    profit_loss_ratio = (statistics.mean(positive) / abs(statistics.mean(negative))
                         if positive and negative else None)
    var_95 = -_percentile(returns, 0.05) if returns else None
    tail = sorted(returns)[:max(1, round(len(returns) * 0.05))] if returns else []
    cvar_95 = -sum(tail) / len(tail) if tail else None

    result = {
        "total_return": values[-1] / initial - 1,
        "annualized_return": cagr,
        "max_drawdown": drawdown,
        "drawdown_peak": worst_episode.get("peak") if worst_episode else None,
        "drawdown_trough": worst_episode.get("trough") if worst_episode else None,
        "drawdown_recovery": worst_episode.get("recovery") if worst_episode else None,
        "drawdown_days": worst_episode.get("duration") if worst_episode else None,
        "drawdown_recovery_days": worst_episode.get("recovery_days") if worst_episode else None,
        "drawdown_top": sorted(
            [{key: item[key] for key in ("depth", "peak", "trough", "recovery", "duration")}
             for item in episodes], key=lambda item: item["depth"], reverse=True
        )[:5],
        "annual_volatility": annual_volatility,
        "downside_volatility": (downside_deviation * math.sqrt(TRADING_DAYS)
                                if sufficient and downside_deviation else None),
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "cagr": cagr,
        "var_95": var_95,
        "cvar_95": cvar_95,
        "max_daily_gain": max(returns) if returns else None,
        "max_daily_loss": min(returns) if returns else None,
        "win_rate": len(positive) / len(returns) if returns else None,
        "profit_days": len(positive),
        "loss_days": len(negative),
        "flat_days": len(returns) - len(positive) - len(negative),
        "profit_loss_ratio": profit_loss_ratio,
        "best_month": max(monthly, key=monthly.get) if monthly else None,
        "best_month_return": max(monthly.values()) if monthly else None,
        "worst_month": min(monthly, key=monthly.get) if monthly else None,
        "worst_month_return": min(monthly.values()) if monthly else None,
        "monthly_win_rate": (sum(1 for value in monthly.values() if value > 0) / len(monthly)
                             if monthly else None),
        "annualization": TRADING_DAYS,
        "risk_free_rate": 0,
        "sample_sufficient": sufficient,
        "metric_note": "rf=0；少于 20 个会话时年化与风险调整指标留空",
        "monthly_returns": monthly,
        "drawdowns": drawdowns,
    }
    if benchmark:
        benchmark_total = benchmark[-1] / initial - 1
        beta = None
        variance = _stdev(bench_returns) ** 2 if bench_returns and len(bench_returns) >= 2 else None
        covariance = _covariance(returns, bench_returns) if bench_returns else None
        if variance and covariance is not None:
            beta = covariance / variance
        alpha = None
        if sufficient and beta is not None and mean_return is not None:
            alpha = (mean_return - beta * statistics.mean(bench_returns)) * TRADING_DAYS
        differences = [left - right for left, right in zip(returns, bench_returns)] if bench_returns else []
        tracking = _stdev(differences)
        result.update({
            "benchmark_return": benchmark_total,
            "excess_return": result["total_return"] - benchmark_total,
            "benchmark_volatility": (statistics.stdev(bench_returns) * math.sqrt(TRADING_DAYS)
                                     if sufficient and bench_returns and len(bench_returns) >= 2 else None),
            "beta": beta,
            "alpha": alpha,
            "tracking_error": tracking * math.sqrt(TRADING_DAYS) if sufficient and tracking else None,
            "information_ratio": (statistics.mean(differences) / tracking * math.sqrt(TRADING_DAYS)
                                  if sufficient and tracking else None),
            "daily_beat_benchmark": (sum(1 for left, right in zip(returns, bench_returns) if left > right)
                                     / len(returns) if bench_returns and returns else None),
            "benchmark_name": "equal_weight_universe",
        })
    else:
        result.update({
            "benchmark_return": None, "excess_return": None, "benchmark_volatility": None,
            "beta": None, "alpha": None, "tracking_error": None, "information_ratio": None,
            "daily_beat_benchmark": None, "benchmark_name": None,
        })
    return result


def _pct(value) -> str:
    return f"{float(value):.2%}" if value is not None else "—"


def build_analysis(summary: dict) -> list[str]:
    """把指标翻译成可读的结论，明确区分事实、风险与样本限制。"""
    notes = []
    total, benchmark = summary.get("total_return"), summary.get("benchmark_return")
    if total is not None:
        relative = (f"；基准 {_pct(benchmark)}，超额 {_pct(total - benchmark)}"
                    if benchmark is not None else "；未提供基准")
        notes.append(f"区间收益 {_pct(total)}{relative}。")
    if summary.get("annualized_return") is not None:
        notes.append(f"年化收益 {_pct(summary['annualized_return'])}，"
                     f"年化波动 {_pct(summary.get('annual_volatility'))}。")
    else:
        notes.append("样本少于 20 个会话，年化、夏普等统计量不具稳定性，已留空。")
    if summary.get("sharpe") is not None:
        notes.append(f"夏普 {float(summary['sharpe']):.2f}，索提诺 {summary.get('sortino') or 0:.2f}，"
                     f"卡玛 {summary.get('calmar') or 0:.2f}。")
    drawdown = summary.get("max_drawdown")
    if drawdown:
        days = summary.get("drawdown_days")
        notes.append(f"最大回撤 {_pct(drawdown)}"
                     + (f"，峰谷间隔 {days} 个会话" if days is not None else "")
                     + (f"，修复日 {summary['drawdown_recovery']}" if summary.get("drawdown_recovery") else "，样本内尚未修复")
                     + "。")
    elif drawdown == 0:
        notes.append("样本内未出现回撤。")
    if summary.get("beta") is not None:
        notes.append(f"Beta {float(summary['beta']):.2f}，Alpha {_pct(summary.get('alpha'))}，"
                     f"信息比率 {summary.get('information_ratio') or 0:.2f}，"
                     f"跟踪误差 {_pct(summary.get('tracking_error'))}。")
    if summary.get("win_rate") is not None:
        notes.append(f"日胜率 {_pct(summary['win_rate'])}，盈亏比 "
                     f"{summary.get('profit_loss_ratio') or 0:.2f}，"
                     f"月度胜率 {_pct(summary.get('monthly_win_rate'))}。")
    if summary.get("gross_turnover") is not None:
        notes.append(f"换手率（累计成交额/平均权益）{float(summary['gross_turnover']):.2f}，"
                     f"平均仓位 {_pct(summary.get('average_exposure'))}，"
                     f"费用 {summary.get('total_fees', '—')} 元。")
    if summary.get("filled_quantity_rate") is not None:
        notes.append(f"委托成交率 {_pct(summary['filled_quantity_rate'])}；"
                     "未成交原因见委托表，包含涨跌停、停牌、容量不足或限价不可成交。")
    if summary.get("data_complete") is False:
        notes.append("数据存在缺口，结果只用于定位问题，不应作为策略结论。")
    notes.append("以上为历史样本的机械统计，不构成投资建议；参数微调也可能改变结论。")
    return notes
