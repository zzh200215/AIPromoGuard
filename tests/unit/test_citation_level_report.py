"""报告必须显式区分"直接依据"与"间接依据"。

背景（2026-11-14）：79 条在役规则回填后条款级可追溯率达 96.2%，但其中 15 条只能落到
"不得夸大/误导"这类兜底条款。若报告不区分，读者会把兜底当成精准命中——这正是
`升级方案_V2.md` 附录 D 第 5 条那个风险（"不声称覆盖"）换了个位置再次出现。

所以这里锁住：
1. direct → 显示「直接」，indirect → 显示「间接」；
2. 存量 NULL → 显示「—」，**绝不默认显示成直接**；
3. 只要表里出现间接依据，报告末尾必须带一句口径说明。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.report.markdown import render_markdown  # noqa: E402


def _report(level, risk="high"):
    return {
        "document_name": "测试材料",
        "domain": "fund",
        "summary": {"total_violations": 1, "high_risk": 1, "medium_risk": 0, "low_risk": 0},
        "violations": [
            {
                "source": "rule",
                "type": "禁止性",
                "risk_level": risk,
                "confidence": 0.85,
                "original_text": "保本保收益",
                "description": "承诺保本",
                "suggestion": "删除保本表述",
                "citation_level": level,
            }
        ],
    }


def test_direct_shows_direct_label():
    md = render_markdown(_report("direct"))
    assert "| 直接 |" in md
    assert "依据强度说明" not in md


def test_indirect_shows_label_and_legend():
    md = render_markdown(_report("indirect"))
    assert "| 间接 |" in md
    # 出现间接依据时必须有口径说明，否则读者无从判断举证力
    assert "依据强度说明" in md
    assert "兜底条款" in md


def test_null_level_renders_dash_not_direct():
    """存量结论未标注时必须显示「—」，不能悄悄升格为直接依据。"""
    md = render_markdown(_report(None))
    assert "| — |" in md
    assert "| 直接 |" not in md


def test_legend_only_when_indirect_present():
    assert "依据强度说明" not in render_markdown(_report("direct"))
    assert "依据强度说明" in render_markdown(_report("indirect"))

# ---- 检出方式：语义命中不能与正则命中长得一样（2026-11-16）----
def _semantic_report(detector="semantic"):
    return {
        "document_name": "测试材料",
        "domain": "fund",
        "summary": {"total_violations": 1, "high_risk": 0, "medium_risk": 1, "low_risk": 0},
        "violations": [
            {
                "source": "rule",
                "detector": detector,
                "type": "限制性",
                "risk_level": "medium",
                "confidence": 0.7,
                "original_text": "旱涝保收",
                "description": "隐含保本承诺",
                "suggestion": "删除",
                "citation_level": "direct",
            }
        ],
    }


def test_semantic_hit_is_marked_and_explained():
    """语义命中必须标「·语义疑似」并附口径说明。

    它的 source 也是 rule，不标出来，报告里"向量觉得像"就和"正则确定命中"
    长得一模一样——等于把疑似当事实。
    """
    md = render_markdown(_semantic_report())
    assert "·语义疑似" in md
    assert "语义疑似说明" in md


def test_regex_hit_is_not_marked_semantic():
    md = render_markdown(_semantic_report(detector="regex"))
    assert "·语义疑似" not in md
