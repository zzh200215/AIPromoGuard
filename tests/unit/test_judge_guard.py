"""判分器证据闸：空证据的结论不参与判分。

事故（2026-11）：`evaluate._scan_rule_engine` 自建的精简 dict 丢了
type/issue/regulation/reason，`judge_finding` 把它们全填成空串，判分器 prompt
明写"举证责任在审查系统，拿不准判 false_positive"——112 条规则检出被判 102 条
误报，产出 `judge_precision=0.081`。这个数字被当成"规则引擎精度 8%"引用。

本文件锁住：没有证据的结论不判分、不计入精度分母、并在汇总里显式报出来。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.evaluate.judge import _is_substantiated  # noqa: E402


def test_bare_rule_finding_is_not_substantiated():
    """复刻事故现场：只有 rule_name/original_text/confidence 的精简 dict。"""
    legacy = {
        "source": "rule",
        "rule_name": "禁止承诺保本保收益",
        "original_text": "保本保收益",
        "confidence": 0.95,
    }
    assert _is_substantiated(legacy) is False


def test_serialized_finding_is_substantiated():
    """走统一序列化后，同一命中带上 type/issue/regulation/reason。"""
    from src.core.rule_engine.engine import RuleHit
    from src.core.rule_engine.hit_serialize import serialize_hit

    hit = RuleHit(
        rule_id=2,
        rule_name="禁止承诺保本保收益",
        domain="fund",
        severity="high",
        rule_type="keyword",
        matched_text="保本保收益",
        char_start=0,
        char_end=5,
        page=1,
        paragraph=1,
        confidence=0.85,
        related_regulations=["《某办法》第八条"],
        description="不得承诺保本保收益",
    )
    assert _is_substantiated(serialize_hit(hit)) is True


def test_any_single_evidence_field_suffices():
    for key in ("type", "issue", "regulation", "reason"):
        assert _is_substantiated({key: "x"}) is True, key


def test_whitespace_only_evidence_counts_as_missing():
    assert _is_substantiated({"type": "   ", "issue": ""}) is False
