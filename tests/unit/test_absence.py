"""缺失型检测（absence）的契约。

核心不是"能检出缺失"，而是**只在该报的时候报**：
1. 触发内容没出现 → 不报（否则每份文档都报"缺风险提示"）；
2. 缺失项已披露 → 不报；
3. 只有缺失条件、没有触发条件的规则 → 拒绝加载（否则是噪声源）；
4. 含 absence 的规则不能进逐块扫描（逐块只会得到"这一块没有"）。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.rule_engine.absence import evaluate_absence_rule  # noqa: E402
from src.core.rule_engine.engine import has_absence_condition  # noqa: E402
from src.parsers.base import TextBlock  # noqa: E402

PERF_TRIGGER = {"type": "regex", "pattern": r"近[一二三]年.{0,8}(收益|业绩)"}
NO_FUTURE = {"type": "absence", "pattern": "过往业绩不预示未来表现", "scope": "document"}


def _rule(conditions, operator="AND", **kw):
    base = dict(
        id=9001,
        rule_name="展示过往业绩但未提示不预示未来",
        domain="fund",
        severity="high",
        description="展示过往业绩时，必须同时提示过往业绩不预示未来表现",
        rule_content={
            "operator": operator,
            "conditions": conditions,
            "related_regulations": ["《某办法》第八条"],
        },
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _blocks(*texts, page=1):
    return [
        TextBlock(text=t, page=page, paragraph=i + 1, heading=False)
        for i, t in enumerate(texts)
    ]


def test_fires_when_trigger_present_and_disclosure_missing():
    blocks = _blocks("本基金近一年收益率 42%，表现优异。")
    hit, reason = evaluate_absence_rule(_rule([PERF_TRIGGER, NO_FUTURE]), blocks)
    assert hit is not None, reason
    assert hit.rule_id == 9001
    assert hit.rule_type == "absence"
    assert hit.confidence == 0.90
    # 锚点应落在触发内容附近，用户才知道"缺在哪儿"
    assert "近一年" in hit.matched_text or "收益率" in hit.matched_text


def test_silent_when_disclosure_present():
    blocks = _blocks("本基金近一年收益率 42%。过往业绩不预示未来表现。")
    hit, reason = evaluate_absence_rule(_rule([PERF_TRIGGER, NO_FUTURE]), blocks)
    assert hit is None
    assert reason == "缺失项已披露"


def test_silent_when_trigger_absent():
    """没有展示业绩的文档不该报"缺过往业绩提示" —— 否则每份文档都中。"""
    blocks = _blocks("本基金主要投资于债券市场。")
    hit, reason = evaluate_absence_rule(_rule([PERF_TRIGGER, NO_FUTURE]), blocks)
    assert hit is None
    assert reason == "触发条件未出现"


def test_rule_without_presence_condition_is_rejected():
    """只有缺失条件 = 每份文档都会中 = 噪声，必须拒绝加载。"""
    hit, reason = evaluate_absence_rule(_rule([NO_FUTURE]), _blocks("任意文本"))
    assert hit is None
    assert "存在型触发条件" in reason


def test_or_operator_is_rejected():
    hit, reason = evaluate_absence_rule(
        _rule([PERF_TRIGGER, NO_FUTURE], operator="OR"), _blocks("近一年收益率 42%")
    )
    assert hit is None
    assert "AND" in reason


def test_patterns_list_means_any_disclosure():
    cond = {
        "type": "absence",
        "patterns": ["过往业绩不预示未来表现", "历史业绩不代表未来收益"],
        "scope": "document",
    }
    ok = _blocks("近一年收益率 42%。历史业绩不代表未来收益。")
    assert evaluate_absence_rule(_rule([PERF_TRIGGER, cond]), ok)[0] is None


def test_page_scope_fires_when_one_page_lacks_disclosure():
    cond = {"type": "absence", "pattern": "风险提示", "scope": "page"}
    trigger = {"type": "regex", "pattern": r"年化.{0,6}%"}
    blocks = [
        TextBlock(text="年化 5.8%，稳健增值。", page=1, paragraph=1, heading=False),
        TextBlock(text="年化 5.8%。风险提示：投资有风险。", page=2, paragraph=2, heading=False),
    ]
    hit, _ = evaluate_absence_rule(_rule([trigger, cond]), blocks)
    assert hit is not None
    assert hit.page == 1


def test_has_absence_condition_detects_rules():
    assert has_absence_condition(_rule([PERF_TRIGGER, NO_FUTURE]).rule_content) is True
    assert has_absence_condition({"conditions": [PERF_TRIGGER]}) is False
    assert has_absence_condition(None) is False
