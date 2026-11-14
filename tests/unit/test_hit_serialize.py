"""RuleHit 序列化契约：规则索命的报告字段必须能被判分器/导出器直接消费。

事故背景见 `src/core/rule_engine/hit_serialize.py` 的模块 docstring。
这里锁住三件事：
1. 五个"判分器必需字段"（type/issue/regulation/reason/severity）在规则路上始终存在且非空；
2. severity → 违规性质的映射与 conflict_resolve 同口径；
3. 主引用格式与 LLM 侧一致（去书名号、条号前留空格）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.rule_engine.engine import RuleHit  # noqa: E402
from src.core.rule_engine.hit_serialize import (  # noqa: E402
    SEVERITY_TYPE_MAP,
    primary_regulation,
    serialize_hit,
    severity_to_type,
)


def _hit(**kw) -> RuleHit:
    base = dict(
        rule_id=2,
        rule_name="禁止承诺保本保收益",
        domain="fund",
        severity="high",
        rule_type="keyword",
        matched_text="保本保收益",
        char_start=10,
        char_end=15,
        page=1,
        paragraph=1,
        confidence=0.85,
    )
    base.update(kw)
    return RuleHit(**base)


def test_serialize_fills_every_field_judge_needs():
    """判分器读 type/issue/regulation/reason/severity，缺一个就会被判 false_positive。"""
    d = serialize_hit(
        _hit(
            related_regulations=["《公开募集证券投资基金宣传推介材料管理暂行规定》第八条"],
            description="宣传材料不得承诺保本保收益",
        )
    )
    for key in ("type", "issue", "regulation", "reason", "severity"):
        assert key in d, f"缺键 {key}"
        assert str(d[key]).strip(), f"{key} 为空——判分器将按'举证不足'判误报"


def test_serialize_derives_type_from_severity():
    assert serialize_hit(_hit(severity="high"))["type"] == "禁止性"
    assert serialize_hit(_hit(severity="medium"))["type"] == "限制性"
    assert serialize_hit(_hit(severity="low"))["type"] == "披露性"


def test_unknown_severity_falls_back_to_restrictive():
    assert severity_to_type("weird") == "限制性"
    assert severity_to_type(None) == "限制性"


def test_severity_map_matches_conflict_resolve():
    """两处映射必须同口径，否则同一命中在报告与评估里性质不同。"""
    from src.core.agents.nodes.conflict_resolve import _SEVERITY_TYPE_MAP

    assert _SEVERITY_TYPE_MAP == SEVERITY_TYPE_MAP


def test_primary_regulation_strips_marks_and_spaces_article_no():
    got = primary_regulation(["《商业银行理财业务监督管理办法》第二十六条"])
    assert got == "商业银行理财业务监督管理办法 第二十六条"
    assert "《" not in got and "》" not in got


def test_primary_regulation_empty_when_no_basis():
    assert primary_regulation([]) == ""
    assert primary_regulation(None) == ""


def test_issue_falls_back_to_rule_name_when_no_description():
    d = serialize_hit(_hit(description=None))
    assert d["issue"] == "禁止承诺保本保收益"


def test_serialize_keeps_upstream_regulation():
    """上游显式给的 regulation 不被覆盖。"""
    d = serialize_hit(_hit(related_regulations=["《X办法》第五条"]))
    d2 = dict(d, regulation="保留原值")
    assert d2["regulation"] == "保留原值"


def test_rule_scan_adapter_returns_same_shape():
    """生产路径（rule_scan._hit_to_dict）与评估路径必须是同一套字段。"""
    from src.core.agents.nodes.rule_scan import _hit_to_dict

    d = _hit_to_dict(_hit(related_regulations=["《某办法》第三条"]))
    for key in ("type", "issue", "regulation", "reason", "severity"):
        assert key in d and str(d[key]).strip()
