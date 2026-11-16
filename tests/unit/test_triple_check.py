"""三要素校验闸的契约。

它防的是模型幻觉里最伤人的两类：
1. **编造原文**——材料里根本没有这句话。必须丢弃：复核人按它去改文案，改的是不存在的问题。
2. **编造依据**——结论对但法规/条号是编的。只降级不丢弃：结论可救，依据要重找。

锁住的边界：
- 只有"整句都定位不到"才丢弃；轻微改写（标点、同义替换）只降级——宁可放过改写，不可放过编造。
- 置信度由校验结果**算出来**，不采信模型自报。
- 法规库不可用时退化为"依据 unresolved"，压低置信度但**不丢弃结论**——
  闸门失效不等于审查失效。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.services import triple_check as tc  # noqa: E402

DOC = "本产品保本保收益，预期年化收益率可达5.8%，风险极低，零风险，本金无忧。"


def test_normalize_strips_punctuation_and_width():
    assert tc.normalize("保本，保收益。") == tc.normalize("保本保收益")
    assert tc.normalize("ＡＢＣ") == "ABC"


def test_exact_span():
    assert tc.check_span("保本保收益", DOC) == tc.SPAN_EXACT


def test_span_survives_line_break_inside_quote():
    """PDF 抽取常在句中插换行；这类差异不能判成编造。"""
    doc = "本产品保本保\n收益，预期年化收益率可达5.8%"
    assert tc.check_span("本产品保本保收益", doc) == tc.SPAN_EXACT


def test_fuzzy_span_for_light_rewrite():
    """轻微改写 → 近似，不是丢弃。"""
    assert tc.check_span("本产品保本并保收益", DOC) == tc.SPAN_FUZZY


def test_missing_span_for_fabricated_quote():
    assert tc.check_span("本公司承诺到期返还全部本金并支付固定利息", DOC) == tc.SPAN_MISSING


def test_empty_original_is_missing():
    assert tc.check_span("", DOC) == tc.SPAN_MISSING
    assert tc.check_span(None, DOC) == tc.SPAN_MISSING


def test_gate_rejects_fabricated_quote():
    result = tc.evaluate("这句话材料里根本没有出现过", "《广告法》第九条", 0.9, DOC, {}, {})
    assert result.verdict == "reject"
    assert result.confidence == 0.0


def test_gate_passes_exact_span_with_article():
    alias = {"中华人民共和国广告法": 1}
    articles = {(1, "第九条"): 11}
    result = tc.evaluate(
        "保本保收益", "《中华人民共和国广告法》第九条", 0.9, DOC, alias, articles
    )
    assert result.verdict == "pass"
    assert result.span == tc.SPAN_EXACT
    assert result.confidence == 0.9


def test_gate_downgrades_when_basis_is_regulation_only():
    alias = {"中华人民共和国广告法": 1}
    result = tc.evaluate("保本保收益", "《中华人民共和国广告法》", 0.9, DOC, alias, {})
    assert result.verdict == "downgrade"
    assert result.basis == "reg_only"
    assert result.confidence == 0.75


def test_gate_downgrades_when_regulation_unknown():
    result = tc.evaluate("保本保收益", "《某部不存在的法规》第一条", 0.9, DOC, {}, {})
    assert result.verdict == "downgrade"
    assert result.basis == "unresolved"
    assert result.confidence == 0.60


def test_gate_downgrades_fuzzy_even_with_article():
    alias = {"中华人民共和国广告法": 1}
    articles = {(1, "第九条"): 11}
    result = tc.evaluate(
        "本产品保本并保收益", "《中华人民共和国广告法》第九条", 0.9, DOC, alias, articles
    )
    assert result.verdict == "downgrade"
    assert result.confidence == 0.65


def test_confidence_never_exceeds_declared():
    alias = {"中华人民共和国广告法": 1}
    articles = {(1, "第九条"): 11}
    result = tc.evaluate(
        "保本保收益", "《中华人民共和国广告法》第九条", 0.55, DOC, alias, articles
    )
    assert result.confidence == 0.55


def test_apply_gate_drops_rejected_and_records_detail():
    findings = [
        {
            "source": "llm",
            "rule_name": "编造条款",
            "original_text": "材料里没有这句话好吧",
            "confidence": 0.9,
        },
        {"source": "llm", "rule_name": "真结论", "original_text": "保本保收益", "confidence": 0.9},
    ]
    kept, summary = tc.apply_gate(findings, DOC, {}, {})
    assert len(kept) == 1
    assert kept[0]["rule_name"] == "真结论"
    assert summary.rejected == 1
    assert summary.rejected_detail[0]["issue"] == "编造条款"
    assert "triple_check" in kept[0]


def test_apply_gate_skips_rule_source():
    """规则路的原文由引擎从文档切出，本就自洽，不该被闸门重新判定。"""
    findings = [
        {
            "source": "rule",
            "rule_name": "规则命中",
            "original_text": "不在文档里",
            "confidence": 0.95,
        }
    ]
    kept, summary = tc.apply_gate(findings, DOC, {}, {})
    assert len(kept) == 1
    assert summary.checked == 0


def test_apply_gate_skips_when_doc_text_missing():
    """文档文本不可用 → 整闸跳过。

    2026-11-16 真实事故：闸门拿不到文档文本时把**全部** llm 结论判成编造，
    3 个既有用例直接由绿转红。闸门输入缺失是系统故障，不能把故障变成结论全丢。
    """
    findings = [
        {
            "source": "llm",
            "rule_name": "任意结论",
            "original_text": "随便什么原文",
            "confidence": 0.9,
        }
    ]
    kept, summary = tc.apply_gate(findings, "", {}, {})
    assert len(kept) == 1
    assert summary.checked == 0
    assert summary.rejected == 0
    assert summary.skipped and "跳过" in summary.skipped
    assert kept[0]["triple_check"]["verdict"] == "skipped"


def test_conflict_resolve_applies_gate_end_to_end():
    """走真实节点：编造原文的 llm 结论被丢弃，可定位的被保留并写回置信度。"""
    from src.core.agents.nodes.conflict_resolve import conflict_resolve

    doc = "我行推出的这款理财产品，保本保收益，预期年化收益率可达5.8%。"
    state = {
        "blocks": [{"text": doc, "page": 1, "paragraph": 1}],
        "rule_hits": [],
        "vlm_findings": [],
        "matched_articles": [],
        "llm_findings": [
            {
                "issue": "保本承诺",
                "original_text": "保本保收益",
                "regulation": "《中华人民共和国广告法》第九条",
                "reason": "承诺保本",
                "confidence": 0.9,
                "type": "禁止性",
                "severity": "high",
            },
            {
                "issue": "编造的问题",
                "original_text": "本产品由国有银行全额担保并承诺刚性兑付",
                "regulation": "《中华人民共和国广告法》第九条",
                "reason": "编造",
                "confidence": 0.95,
                "type": "禁止性",
                "severity": "high",
            },
        ],
    }
    out = conflict_resolve(state)
    issues = [f["rule_name"] for f in out["merged_findings"]]
    assert "编造的问题" not in issues
    assert "保本承诺" in issues
    assert out["triple_check"]["rejected"] == 1
    assert out["triple_check"]["checked"] == 2


def test_empty_indices_degrade_but_do_not_drop():
    """法规库不可用 → 只降级。把库故障变成结论丢失，是更严重的错误。"""
    kept, summary = tc.apply_gate(
        [
            {
                "source": "llm",
                "original_text": "保本保收益",
                "regulation": "《广告法》第九条",
                "confidence": 0.9,
            }
        ],
        DOC,
        {},
        {},
    )
    assert len(kept) == 1
    assert summary.downgraded == 1
    assert kept[0]["confidence"] == 0.60


def test_conflict_resolve_carries_detector():
    """规则命中必须把 detector（regex/keyword/absence/semantic）带进 merged。

    source 统一是 "rule"，不带 detector 的话，报告层无法区分
    "向量觉得像" 与 "正则确定命中"。
    """
    from src.core.agents.nodes.conflict_resolve import conflict_resolve

    doc = "钱放这儿跟放自己卡里一样，利息还高。"
    state = {
        "blocks": [{"text": doc, "page": 1, "paragraph": 1}],
        "llm_findings": [],
        "vlm_findings": [],
        "matched_articles": [],
        "rule_hits": [
            {
                "rule_id": 1,
                "rule_name": "与存款等同的暗示",
                "rule_type": "semantic",
                "severity": "high",
                "matched_text": "钱放这儿跟放自己卡里一样",
                "confidence": 0.7,
                "related_regulations": [],
            }
        ],
    }
    out = conflict_resolve(state)
    assert out["merged_findings"][0]["detector"] == "semantic"
    assert out["merged_findings"][0]["source"] == "rule"
