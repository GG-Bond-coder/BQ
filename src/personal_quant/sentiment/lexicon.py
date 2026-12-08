"""Deterministic Chinese financial-news sentiment scoring.

The scorer is intentionally local and dependency-free: a phrase lexicon with
negation, intensity and uncertainty rules. It is designed for short forum
titles, where generic NLP models often miss finance-specific slang. It is a
reference indicator, not a trading signal.
"""
from __future__ import annotations

import math
import re


POSITIVE = {
    "利好": 1.2, "利好消息": 1.2, "超预期": 1.1, "业绩预增": 1.1, "预增": 1.0,
    "扭亏": 1.1, "盈利": .8, "增长": .7, "同比增长": .6, "中标": .7, "获批": .6,
    "突破": .9, "新高": 1.0, "反弹": .8, "上涨": 1.1, "涨停": 1.4, "大涨": 1.3,
    "暴涨": 1.3, "连涨": 1.0, "走强": .9, "强势": .8, "牛市": 1.2, "慢牛": 1.0,
    "金叉": .8, "红盘": .7, "收红": .6, "阳线": .6, "翻倍": 1.2, "起飞": 1.1,
    "主升浪": 1.2, "抄底": .7, "低吸": .7, "满仓": .5, "梭哈": .6, "看多": .9,
    "做多": .9, "多头": .8, "加仓": .8, "建仓": .5, "持有": .4, "买入": .9,
    "增持": 1.0, "增持计划": .9, "回购": .9, "分红": .7, "高股息": .8, "股息": .6,
    "低估值": .8, "低估": .7, "便宜": .6, "安全边际": .7, "价值回归": 1.0,
    "修复": .6, "企稳": .8, "稳住": .6, "漂亮": .8, "厉害": .7, "优秀": .8,
    "牛逼": 1.2, "成功": .5, "摘帽": 1.0, "高送转": .8, "资产注入": .7,
    "整体上市": .6, "供不应求": .9, "涨价": .6, "扩张": .4, "不跌": .9, "抗跌": .8,
    "不是利空": .8, "没问题": .6, "放心": .5, "看好": 1.0, "机会": .4,
    "收复": .6, "收复失地": .8, "低开高走": .9, "探底回升": .8, "补涨": .6,
    "唱多": .8, "护盘": .5, "预盈": .9, "业绩预盈": 1.0,
}

NEGATIVE = {
    "利空": 1.2, "不及预期": 1.2, "低于预期": 1.1, "业绩预亏": 1.1, "预亏": 1.0,
    "亏损": 1.0, "下滑": .8, "下降": .6, "同比下降": .7, "下跌": 1.1, "跌停": 1.4,
    "大跌": 1.3, "暴跌": 1.4, "阴跌": 1.0, "连跌": 1.0, "走弱": .9, "弱势": .8,
    "熊市": 1.2, "破位": 1.0, "新低": 1.0, "死叉": .8, "绿盘": .7, "收绿": .6,
    "阴线": .6, "缩量": .4, "无量": .6, "不涨": 1.0, "没戏": 1.0, "垃圾": 1.4,
    "骗局": 1.4, "坑": .8, "雷": .8, "暴雷": 1.4, "退市": 1.4, "退市风险": 1.4,
    "st": 1.0, "戴帽": 1.0, "违规": 1.0, "罚款": .9, "罚单": .9, "处罚": .9,
    "调查": .8, "诉讼": .7, "仲裁": .5, "破产": 1.4, "清算": 1.0, "违约": 1.1,
    "坏账": .9, "不良": .6, "假账": 1.4, "造假": 1.4, "圈钱": 1.3, "抽血": 1.2,
    "减持": 1.0, "减持计划": .8, "解禁": .7, "质押": .7, "增发": .6, "配股": .5,
    "商誉": .5, "高估": .7, "泡沫": .9, "风险": .5, "套牢": 1.1, "割肉": 1.2,
    "韭菜": .9, "砸盘": 1.1, "出货": 1.0, "跑路": 1.2, "崩盘": 1.4, "跳水": 1.2,
    "接盘": 1.1, "站岗": 1.0, "踩雷": 1.2, "爆仓": 1.3, "清仓": .8, "减仓": .9,
    "看空": .9, "做空": .9, "空头": .8, "卖出": .9, "呵呵": .5, "失败": .7,
    "终止": .7, "暂停": .6, "停牌": .5, "裁员": .8, "关店": .8, "收缩": .5,
    "降价": .5, "不是利好": 1.0, "不看好": 1.2, "风险提示": .8, "亏钱": 1.1,
    "烂": .9, "差": .6, "假": .8, "骗": 1.0, "跌": 1.0, "熊": .8,
    "后悔": .6, "长阴": .8, "没买": .5, "高开低走": 1.0, "冲高回落": .9,
    "补跌": .8, "唱空": .8, "接盘侠": 1.0, "限售": .5, "业绩暴雷": 1.5,
    # 论坛口语：跟涨乏力、盘中砸盘。
    "怕死": 1.5, "砸": .8,
}

NEGATORS = ("不", "没", "没有", "无", "非", "未", "并非", "不是", "不会", "不能", "不要")
INTENSIFIERS = {
    "非常": 1.6, "特别": 1.5, "十分": 1.5, "极其": 1.7, "极度": 1.7, "超": 1.4,
    "巨": 1.5, "暴": 1.6, "大": 1.25, "很": 1.25, "太": 1.3, "最": 1.4, "更": 1.2,
}
UNCERTAIN = ("吗", "？", "?", "可能", "也许", "或许", "是否", "会不会", "能不能", "何时", "什么时候", "感觉", "猜测", "希望")
DEFAULT_SPAM = (
    "加微信", "加群", "进群", "荐股", "老师带", "免费领取", "qq群", "公众号",
    "直播间", "配资", "开户", "牛股推荐", "内部消息", "稳赚", "带你赚钱",
)

_TERMS = {**{term: weight for term, weight in POSITIVE.items()},
          **{term: -weight for term, weight in NEGATIVE.items()}}
_TERMS_SORTED = sorted(_TERMS, key=len, reverse=True)


def _clean(text: str) -> str:
    text = text or ""
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _match(text: str):
    """Longest-match scan so 涨停 is not double-counted as 涨 + 停."""
    consumed = [False] * len(text)
    matches = []
    for term in _TERMS_SORTED:
        start = 0
        while True:
            index = text.find(term, start)
            if index < 0:
                break
            end = index + len(term)
            if not any(consumed[index:end]):
                matches.append((index, term))
                for position in range(index, end):
                    consumed[position] = True
            start = end
    matches.sort()
    return matches


def _score(text: str, multiplier: float, spam_keywords):
    text = _clean(text).lower()
    if not text:
        return 0.0, [], [], False
    spam = any(keyword.lower() in text for keyword in spam_keywords)
    raw = 0.0
    positive_hits, negative_hits = [], []
    seen = {}
    for index, term in _match(text):
        seen[term] = seen.get(term, 0) + 1
        if seen[term] > 3:
            continue
        prefix = text[max(0, index - 3):index]
        # A negation only governs the nearest phrase. In 不涨反跌 the 跌 must
        # stay negative instead of inheriting the 不 from the preceding 不涨.
        for other in _TERMS_SORTED:
            position = prefix.rfind(other)
            if position >= 0:
                prefix = prefix[position + len(other):]
                break
        intensity = max(
            (value for word, value in INTENSIFIERS.items() if word in prefix),
            default=1.0,
        )
        weight = _TERMS[term] * intensity
        if any(negator in prefix for negator in NEGATORS):
            weight *= -0.8
        if weight > 0:
            positive_hits.append(term)
        elif weight < 0:
            negative_hits.append(term)
        raw += weight * multiplier
    if any(word in text for word in UNCERTAIN):
        raw *= 0.65
    return raw, positive_hits, negative_hits, spam


def analyze_text(title: str, content: str = "", spam_keywords=()) -> dict:
    """Return a score in [-1, 1] plus explainable matched terms."""
    title, content = str(title or "")[:500], str(content or "")[:2000]
    keywords = tuple(DEFAULT_SPAM) + tuple(spam_keywords or ())
    title_raw, title_pos, title_neg, title_spam = _score(title, 1.2, keywords)
    content_raw, content_pos, content_neg, content_spam = _score(content, .8, keywords) if content else (0.0, [], [], False)
    combined = title_raw + content_raw
    score = math.tanh(combined / 2.2)
    if score >= .55:
        label = "强偏多"
    elif score >= .18:
        label = "偏多"
    elif score <= -.55:
        label = "强偏空"
    elif score <= -.18:
        label = "偏空"
    else:
        label = "中性"
    return {
        "score": round(score, 4),
        "raw": round(combined, 4),
        "label": label,
        "spam": bool(title_spam or content_spam),
        "positive_hits": list(dict.fromkeys(title_pos + content_pos)),
        "negative_hits": list(dict.fromkeys(title_neg + content_neg)),
    }


def label_for(score: float) -> str:
    if score >= .55:
        return "强偏多"
    if score >= .18:
        return "偏多"
    if score <= -.55:
        return "强偏空"
    if score <= -.18:
        return "偏空"
    return "中性"
