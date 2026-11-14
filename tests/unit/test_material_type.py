"""材料类型前置判断的契约。

它存在的理由：缺失型规则的前提是"这份文书负有披露义务"。媒体转载/科普报道第三方产品，
本来就不写风险提示——对它们跑缺失型，产出的是"必然成立且毫无意义"的结论，
误报率由语料构成决定而非规则质量。

锁住三件事：
1. 只有发行人材料才有的结构（客服电话/登记编码/起购金额/免责声明）→ marketing；
2. 只有第三方才有的结构（记者/编辑/来源/转载/业内人士）→ third_party；
3. **判不出时放行**——unknown 也必须跑缺失型，宁可多查不可漏查。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.services.material_type import (  # noqa: E402
    MARKETING,
    THIRD_PARTY,
    UNKNOWN,
    classify_material,
    should_run_absence,
)

ISSUER = (
    "本产品起购金额1万元，产品登记编码C1234567890123，"
    "客户风险测评后购买，详询客服热线400-123-4567。本材料仅供参考，不构成投资建议。"
)
MEDIA = (
    "记者：张三 编辑：李四 来源：中国经济网。"
    "业内人士表示，该行近期推出的产品收益走低，分析师认为后续仍有下行空间。"
)


def test_issuer_boilerplate_is_marketing():
    mt = classify_material(ISSUER)
    assert mt.kind == MARKETING
    assert mt.issuer_score > mt.third_score
    assert any("发行人结构" in e for e in mt.evidence)


def test_media_signals_are_third_party():
    mt = classify_material(MEDIA)
    assert mt.kind == THIRD_PARTY
    assert mt.third_score > mt.issuer_score


def test_unknown_when_no_structural_signal():
    """短文本没有任何结构线索 → unknown，不是强行二分。"""
    mt = classify_material("保本保收益，稳赚不赔。")
    assert mt.kind == UNKNOWN


def test_empty_input_is_unknown():
    assert classify_material("").kind == UNKNOWN
    assert classify_material(None).kind == UNKNOWN


def test_third_party_dominates_when_both_present():
    """转载的发行人材料（带客服电话但明确标注来源/转载）判第三方。"""
    text = ISSUER + "本文转载自某某网，记者：王五。"
    mt = classify_material(text)
    assert mt.kind == THIRD_PARTY


def test_unknown_still_runs_absence():
    """判不出 ≠ 不用查——这是防漏检的底线。"""
    assert should_run_absence(classify_material("保本保收益")) is True
    assert should_run_absence(classify_material(ISSUER)) is True
    assert should_run_absence(classify_material(MEDIA)) is False


def test_evidence_is_recorded_for_audit():
    """判定必须可解释：每一条都要能说出是哪个结构触发的。"""
    mt = classify_material(ISSUER)
    assert mt.evidence
    assert all(":" in e for e in mt.evidence)
