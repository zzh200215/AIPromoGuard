"""语义条件（semantic）的契约。

核心不是"能匹配近义说法"，而是**不越权**：
1. 命中必须能定位到原文 span（不允许"向量觉得像"却没有出处）；
2. 置信度封顶 0.70（语义相似不构成硬判定，进不了"必改"档）；
3. 低于阈值就是没有——不设"差不多就算"的灰区。

单测注入假 embedder：跑真 ONNX 模型会让每个用例多几秒，且结果受模型版本影响。
这里测的是**管道**（断句、阈值、span、封顶），不是模型质量。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.rule_engine.engine import RuleScanner  # noqa: E402
from src.core.rule_engine.matchers.semantic_matcher import (  # noqa: E402
    CONFIDENCE_CAP,
    SemanticMatcher,
    cosine,
    split_sentences,
)

# 三维护假向量：维度不重要，重要的是余弦关系可预期
VECTORS = {
    "稳赚不赔，长期必涨": (1.0, 0.0, 0.0),
    "本产品旱涝保收，长期必涨。": (0.98, 0.19, 0.0),   # 与 anchor 高相似
    "本产品投资于债券市场。": (0.0, 0.0, 1.0),         # 无关
    "风险提示：投资有风险。": (0.0, 1.0, 0.0),         # 正交
}


def _fake_embed(text: str):
    return VECTORS.get(text, (0.0, 1.0, 0.0))


def test_split_sentences_breaks_on_chinese_stops():
    got = split_sentences("甲。乙；丙！丁？")
    assert got == ["甲。", "乙；", "丙！", "丁？"]


def test_split_keeps_comma_in_one_sentence():
    """逗号不断句——"稳健增值，稳赚不赔"是一句话，拆开会丢语义。"""
    assert split_sentences("稳健增值，稳赚不赔。") == ["稳健增值，稳赚不赔。"]


def test_match_returns_span_when_similar():
    m = SemanticMatcher(embed_fn=_fake_embed)
    spans = m.match(
        "本产品旱涝保收，长期必涨。", {"type": "semantic", "anchor": "稳赚不赔，长期必涨"}
    )
    assert len(spans) == 1
    assert spans[0].text == "本产品旱涝保收，长期必涨。"
    assert spans[0].start == 0


def test_match_skips_unrelated_sentence():
    m = SemanticMatcher(embed_fn=_fake_embed)
    spans = m.match(
        "本产品投资于债券市场。", {"type": "semantic", "anchor": "稳赚不赔，长期必涨"}
    )
    assert spans == []


def test_threshold_is_respected():
    m = SemanticMatcher(embed_fn=_fake_embed)
    cond = {"type": "semantic", "anchor": "稳赚不赔，长期必涨", "threshold": 0.999}
    assert m.match("本产品旱涝保收，长期必涨。", cond) == []


def test_multiple_examples_take_max_similarity():
    m = SemanticMatcher(embed_fn=_fake_embed)
    cond = {
        "type": "semantic",
        "examples": ["本产品投资于债券市场。", "稳赚不赔，长期必涨"],
        "threshold": 0.8,
    }
    spans = m.match("本产品旱涝保收，长期必涨。", cond)
    assert len(spans) == 1


def test_empty_anchor_and_short_sentence_are_skipped():
    m = SemanticMatcher(embed_fn=_fake_embed)
    assert m.match("任意文本", {"type": "semantic"}) == []
    assert m.match("风险低。", {"type": "semantic", "anchor": "稳赚不赔"}) == []


def test_rule_confidence_capped_for_semantic_rules():
    """含语义条件的规则整体封顶 0.70 —— 即使同时带了 regex(0.95)。"""
    scanner = RuleScanner()
    conf = scanner._confidence(
        {
            "conditions": [
                {"type": "regex", "pattern": "稳赚"},
                {"type": "semantic", "anchor": "稳赚不赔"},
            ]
        }
    )
    assert conf == CONFIDENCE_CAP


def test_pure_regex_rule_not_capped():
    scanner = RuleScanner()
    assert scanner._confidence({"conditions": [{"type": "regex", "pattern": "x"}]}) == 0.95


def test_cosine_handles_zero_vector():
    assert cosine((0.0, 0.0), (1.0, 1.0)) == 0.0


def test_processed_by_engine_end_to_end():
    """引擎真的会把 semantic 条件接上（而不是注册了却没人调）。"""
    scanner = RuleScanner()
    scanner._matchers["semantic"] = SemanticMatcher(embed_fn=_fake_embed)
    rule = SimpleNamespace(
        id=9901,
        rule_name="语义测试规则",
        domain="fund",
        severity="medium",
        rule_type="semantic",
        description="语义条件端到端",
        rule_content={
            "operator": "OR",
            "conditions": [{"type": "semantic", "anchor": "稳赚不赔，长期必涨"}],
        },
    )
    blocks = [
        SimpleNamespace(text="本产品旱涝保收，长期必涨。", page=1, paragraph=1, heading=False)
    ]
    hits = scanner.scan(blocks, [rule], domain="fund")
    assert len(hits) == 1
    assert hits[0].confidence == CONFIDENCE_CAP
