"""Chinese financial sentiment lexicon and scoring for HSI news.

Supports both Traditional Chinese (zh-Hant) and Simplified Chinese (zh-Hans).
Handles financial terminology specific to Hong Kong and China markets.
"""
from __future__ import annotations

import re

# ── Sentiment Lexicon with Intensity Weights (-3.0 to +3.0) ─────────────
ZH_FINANCE_LEXICON: dict[str, float] = {
    # ── Bullish (Traditional + Simplified) ──
    # Strong Bullish (+2.0 to +3.0)
    "暴漲": 2.5, "暴涨": 2.5,
    "飆升": 2.5, "飙升": 2.5,
    "大漲": 2.0, "大涨": 2.0,
    "大升": 2.0,
    "狂飆": 2.5, "狂飙": 2.5,
    "急升": 2.0,
    "抽升": 2.0,
    "急漲": 2.0, "急涨": 2.0,
    "強勁": 1.8, "强劲": 1.8,
    "重磅利好": 2.5,
    "爆升": 2.5,

    # Moderate Bullish (+1.0 to +1.8)
    "上漲": 1.2, "上涨": 1.2,
    "上升": 1.2,
    "走高": 1.2,
    "走強": 1.5, "走强": 1.5,
    "造好": 1.5,
    "衝高": 1.4, "冲高": 1.4,
    "反彈": 1.3, "反弹": 1.3,
    "回升": 1.2,
    "回暖": 1.2,
    "轉升": 1.4, "转升": 1.4,
    "倒升": 1.5,
    "突破": 1.4,
    "升穿": 1.4,
    "漲停": 2.0, "涨停": 2.0,
    "攀升": 1.3,
    "擴大升幅": 1.5, "扩大升幅": 1.5,
    "利好": 1.6,
    "看好": 1.5,
    "買入": 1.3, "买入": 1.3,
    "增持": 1.3,
    "回購": 1.2, "回购": 1.2,
    "跑贏": 1.4, "跑赢": 1.4,
    "超預期": 1.6, "超预期": 1.6,
    "勝預期": 1.6, "胜预期": 1.6,
    "盈利增長": 1.4, "盈利增长": 1.4,
    "轉虧為盈": 1.8, "转亏为盈": 1.8,
    "扭虧": 1.6, "扭亏": 1.6,
    "淨流入": 1.3, "净流入": 1.3,
    "資金湧入": 1.7, "资金涌入": 1.7,
    "降息": 1.4,
    "降準": 1.4, "降准": 1.4,
    "刺激措施": 1.5,
    "復甦": 1.3, "复苏": 1.3,
    "創高": 1.5, "创高": 1.5,
    "創歷史新高": 2.2, "创历史新高": 2.2,

    # Mild Bullish (+0.5 to +0.9)
    "微升": 0.5, "微漲": 0.5, "微涨": 0.5,
    "偏好": 0.7,
    "穩步": 0.6, "稳步": 0.6,
    "企穩": 0.8, "企稳": 0.8,
    "回穩": 0.8, "回稳": 0.8,
    "支持": 0.6,

    # ── Bearish (Traditional + Simplified) ──
    # Strong Bearish (-2.0 to -3.0)
    "暴跌": -2.5,
    "急瀉": -2.5, "急泻": -2.5,
    "崩盤": -3.0, "崩盘": -3.0,
    "大跌": -2.0,
    "大挫": -2.2,
    "重挫": -2.2,
    "血洗": -3.0,
    "跳水": -2.2,
    "重創": -2.4, "重创": -2.4,
    "斬倉": -2.2, "斩仓": -2.2,
    "爆倉": -2.5, "爆仓": -2.5,
    "暴瀉": -2.5, "暴泻": -2.5,

    # Moderate Bearish (-1.0 to -1.8)
    "下跌": -1.2,
    "下挫": -1.5,
    "走低": -1.2,
    "走弱": -1.5,
    "造淡": -1.5,
    "下滑": -1.2,
    "回落": -1.0,
    "急跌": -1.8,
    "轉跌": -1.4, "转跌": -1.4,
    "倒跌": -1.5,
    "跌穿": -1.5,
    "跌破": -1.5,
    "跌停": -2.0,
    "探底": -1.2,
    "擴大跌幅": -1.5, "扩大跌幅": -1.5,
    "利淡": -1.6, "利空": -1.6,
    "看淡": -1.5, "看空": -1.5,
    "賣出": -1.3, "卖出": -1.3,
    "減持": -1.3, "减持": -1.3,
    "拋售": -1.8, "抛售": -1.8,
    "沽空": -1.3,
    "跑輸": -1.4, "跑输": -1.4,
    "遜預期": -1.6, "逊预期": -1.6,
    "不及預期": -1.6, "不及预期": -1.6,
    "虧損": -1.5, "亏损": -1.5,
    "轉盈為虧": -1.8, "转盈为亏": -1.8,
    "淨流出": -1.3, "净流出": -1.3,
    "資金撤離": -1.7, "资金撤离": -1.7,
    "加息": -1.2,
    "收緊": -1.2, "收紧": -1.2,
    "承壓": -1.2, "承压": -1.2,
    "違約": -2.0, "违约": -2.0,
    "破產": -2.2, "破产": -2.2,
    "衰退": -1.8,
    "制裁": -1.5,
    "關稅": -1.4, "关税": -1.4,
    "創低": -1.5, "创低": -1.5,
    "創歷史新低": -2.2, "创历史新低": -2.2,

    # Mild Bearish (-0.5 to -0.9)
    "微跌": -0.5,
    "偏弱": -0.7,
    "受阻": -0.8,
    "受壓": -0.8, "受压": -0.8,
    "震盪": -0.4, "震荡": -0.4,
    "波動": -0.3, "波动": -0.3,
    "謹慎": -0.4, "谨慎": -0.4,
    "觀望": -0.3, "观望": -0.3,
}

# Negations flip the sentiment of following term
ZH_NEGATIONS = ["不", "未", "無", "无", "非", "難", "难", "免", "莫", "防"]

# Modifiers
ZH_INTENSIFIERS = {
    "大幅": 1.4, "顯著": 1.3, "显著": 1.3, "極度": 1.5, "极度": 1.5,
    "持續": 1.2, "持续": 1.2, "全面": 1.3, "再度": 1.2, "連日": 1.2, "连日": 1.2,
}
ZH_DIMINISHERS = {
    "略為": 0.6, "略为": 0.6, "稍微": 0.6, "輕微": 0.5, "轻微": 0.5,
    "暫時": 0.7, "暂时": 0.7, "短期": 0.8,
}

# Compiled regex for token matching
_ZH_TOKENS = sorted(ZH_FINANCE_LEXICON.keys(), key=len, reverse=True)
_ZH_PATTERN = re.compile("|".join(re.escape(t) for t in _ZH_TOKENS))
_CHINESE_CHAR_PATTERN = re.compile(r"[\u4e00-\u9fff]")


def has_chinese(text: str) -> bool:
    """Check if string contains any Chinese characters."""
    return bool(_CHINESE_CHAR_PATTERN.search(text))


def score_chinese_sentiment(text: str) -> float:
    """Score sentiment of Chinese text in range [-1.0, +1.0].

    Extracts matched financial tokens, applies negations and modifiers,
    and returns a normalized composite score.
    """
    if not text:
        return 0.0

    matches: list[tuple[int, int, str, float]] = []
    for m in _ZH_PATTERN.finditer(text):
        token = m.group(0)
        score = ZH_FINANCE_LEXICON.get(token, 0.0)
        matches.append((m.start(), m.end(), token, score))

    if not matches:
        return 0.0

    scores = []
    for start, end, token, base_score in matches:
        score = base_score

        # Check prefix of up to 4 characters for negations or modifiers
        prefix = text[max(0, start - 4):start]

        # Negation check
        negated = False
        for neg in ZH_NEGATIONS:
            if neg in prefix:
                negated = True
                break
        if negated:
            score = -score * 0.8

        # Intensifiers
        for intensifier, mult in ZH_INTENSIFIERS.items():
            if intensifier in prefix:
                score *= mult
                break

        # Diminishers
        for diminisher, mult in ZH_DIMINISHERS.items():
            if diminisher in prefix:
                score *= mult
                break

        scores.append(score)

    # Composite sum with soft saturation
    total_score = sum(scores)
    # Normalize with hyperbolic tangent or standard scale
    # Typically 2-3 strong keywords saturate near +/-1.0
    normalized = total_score / (abs(total_score) + 2.5) if total_score != 0 else 0.0
    return max(-1.0, min(1.0, float(normalized)))


if __name__ == "__main__":
    test_cases = [
        "恒指半日大升400點 騰訊美團急升領跑",
        "港股全日暴跌逾600點 科技股遭拋售血洗",
        "港股未見大幅下跌 恒指維持窄幅震盪",
        "大行唱好阿里巴巴 評級升至買入 目標價調高",
        "人民銀行宣布降準0.5個百分點 釋放長期流動性利好港股",
        "受外圍加息陰霾影響 港股受壓走低 跌穿兩萬關",
    ]
    print("Chinese Financial Sentiment Lexicon Test:")
    for text in test_cases:
        score = score_chinese_sentiment(text)
        print(f"[{score:+.3f}] {text}")
