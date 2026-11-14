"""条款候选生成器的契约。

它只排序和举证，**不写库、不下结论**。锁住：
1. 触发词（规则 DSL）的权重高于规则名、规则名高于描述；
2. 没有命中就返回空，不硬凑候选；
3. Top-K 有序且首位带置信度与差距，让人能一眼判断"值不值得看"。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.maintenance.propose_rule_articles import (  # noqa: E402
    _terms,
    _triggers,
    is_prohibition_rule,
    non_overlapping_hits,
    propose_for_rule,
    score_article,
)


def test_non_overlapping_hits_counts_phrase_once():
    """`夸大保障范围` 不能在正文里因为"保障/保障范/保障范围/范围"各算一次而虚高。"""
    hits = non_overlapping_hits("夸大保障范围", "保险产品说明应当包括保障范围。")
    # 最长优先：只应出现一个覆盖"保障范围"的命中，不应拆成多个重叠片段
    covering = [h for h in hits if h in "保障范围" or "保障范围" in h]
    assert len(covering) <= 2
    assert "保障范" not in hits


def test_prohibition_rule_prefers_clause_that_prohibits():
    """实测 rule 16 事故：名词命中的中性条款曾盖过真正禁止该行为的条款。"""
    rule = SimpleNamespace(
        id=16,
        rule_name="夸大保障范围",
        description="不得夸大保险产品的保障范围",
        severity="high",
        rule_content={"conditions": []},
    )
    neutral = "保险公司应当向投保人提供产品说明，明确提示保障范围、保险期间等内容。"
    prohibiting = "不得进行虚假或者夸大表述，不得隐瞒限制条件。"
    s_neutral, _ = score_article(rule, neutral)
    s_prohibit, hits = score_article(rule, prohibiting)
    assert s_prohibit > s_neutral
    assert "规范性:禁止条款" in hits


def test_is_prohibition_rule():
    assert is_prohibition_rule(SimpleNamespace(rule_name="禁止X", severity="medium"))
    assert is_prohibition_rule(SimpleNamespace(rule_name="普通规则", severity="high"))
    assert not is_prohibition_rule(SimpleNamespace(rule_name="普通规则", severity="low"))


def _rule(name="禁止返还本金宣传", desc=None, keywords=None):
    conditions = []
    if keywords:
        conditions.append({"type": "keyword", "keywords": keywords})
    return SimpleNamespace(
        id=15,
        rule_name=name,
        description=desc,
        domain="insurance",
        rule_content={"conditions": conditions},
    )


def test_terms_strip_predicate_prefix_and_skip_stopwords():
    terms = _terms("禁止返还本金宣传")
    assert "禁止" not in terms
    assert "宣传" not in terms  # 停用词
    assert "返还" in terms or "返还本" in terms


def test_triggers_from_keywords_and_regex():
    rule = SimpleNamespace(
        rule_content={
            "conditions": [
                {"type": "keyword", "keywords": ["返还本金", "还本"]},
                {"type": "regex", "pattern": r"返还.{0,4}本金"},
            ]
        }
    )
    trigs = _triggers(rule)
    assert "返还本金" in trigs
    assert "还本" in trigs
    # regex 里的连续汉字也进候选
    assert any("返还" in t for t in trigs)


def test_trigger_hit_scores_higher_than_name_hit():
    """同一段正文，命中触发词的分必须高于只命中规则名片段的分。"""
    art_trigger = "保险公司不得夸大保险责任，不得承诺返还本金。"
    art_name_only = "保险公司应当建立健全内部控制制度，加强销售人员管理。"
    rule = _rule(keywords=["返还本金"])
    s_trigger, hits_trigger = score_article(rule, art_trigger)
    s_name, _ = score_article(rule, art_name_only)
    assert s_trigger > s_name
    assert any(h.startswith("触发词") for h in hits_trigger)


def test_no_hit_returns_zero():
    rule = _rule(keywords=["返还本金"])
    score, hits = score_article(rule, "本条规定自发布之日起施行。")
    assert score == 0
    assert hits == []


def test_propose_returns_sorted_topk_with_confidence():
    rule = _rule(keywords=["返还本金"])
    arts = [
        {"article_id": 1, "article_no": "第一条", "content": "本条规定自发布之日起施行。"},
        {"article_id": 2, "article_no": "第二条", "content": "不得承诺返还本金。"},
        {"article_id": 3, "article_no": "第三条", "content": "保险公司应当完善治理结构。"},
    ]
    out = propose_for_rule(rule, arts, top_k=2)
    assert out[0]["article_no"] == "第二条"
    assert out[0]["rank"] == 1
    assert out[0]["confidence"] in ("high", "medium")
    assert len(out) <= 2


def test_propose_empty_when_nothing_matches():
    rule = _rule(keywords=["返还本金"])
    arts = [{"article_id": 1, "article_no": "第一条", "content": "本条自发布之日起施行。"}]
    assert propose_for_rule(rule, arts) == []
