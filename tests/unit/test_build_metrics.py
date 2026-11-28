"""build_metrics（卡① metrics.json 单一源）的 schema 与成色分组测试。

不依赖 DB / 报告文件：_load 打桩返回 None → 全部进 missing，只剩 STATIC_ENTRIES；
markdown() 的成色排序与"归档不入主表"行为单独验证。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "evaluate"))

import build_metrics  # noqa: E402


def test_build_marks_missing_reports_and_keeps_static(monkeypatch):
    monkeypatch.setattr(build_metrics, "_load", lambda name: None)
    result = build_metrics.build()

    assert result["schema"] == 1
    assert result["commit"], "commit 应由 report_utils 取到（git 环境）"
    # 报告全缺 → 每个适配器都登记缺失，且不算静默失败
    assert len(result["missing"]) >= 5
    # 静态指标（绑 commit 的无报告项）始终在列
    metrics = {e["metric"] for e in result["entries"]}
    assert "semantic_holdout_violation_case_hit" in metrics
    assert "rule_citation_traceability" in metrics
    assert "llm_scan_single_block_median_s" in metrics


def test_entry_schema_fields():
    e = build_metrics._entry(
        "m", 0.579, n=19, quality="sample_in", note="口径", model="rule",
        commit="abc1234", date="2026-11-28", source_report="r.json", detail={"hit": 11},
    )
    for key in ("metric", "value", "n", "quality", "note", "model", "commit", "date",
                "source_report", "detail"):
        assert key in e
    assert e["value"] == 0.579


def test_markdown_archived_sorted_last_and_row_shape():
    entries = [
        build_metrics._entry("arch_metric", 0.978, quality="archived", note="qwen 归档",
                             source_report="baseline.json"),
        build_metrics._entry("clean_metric", 0.571, n=14, quality="clean", note="干净 held-out",
                             source_report="holdout3_eval.json"),
        build_metrics._entry("reg_metric", 1.0, n=173, quality="regression", note="回归集",
                             source_report="regression_eval.json"),
    ]
    text = build_metrics.markdown(entries)
    lines = [ln for ln in text.splitlines() if ln.startswith("|")][2:]  # 去表头
    # clean → regression → archived（archived 殿后，README 主表可只取前段）
    order = [ln.split("|")[1].strip() for ln in lines]
    assert order == ["clean_metric", "reg_metric", "arch_metric"]
    # 每行都带出处（验收：对外数字可追溯）
    assert all(("source_report" in ln or ln.split("|")[-2].strip() not in ("", "—"))
               for ln in lines)


def test_regression_entry_requires_gate_fields(monkeypatch):
    report = {
        "recall": 1.0, "fpr": 0.013, "precision": 0.987, "gt_points": 173,
        "tp": 173, "fn": 0, "found": 176, "fp": 3, "n_cases": 50,
        "include_absence": True, "gate_pass": True, "model": "rule-engine（零 LLM）",
        "commit": "abc1234", "date": "2026-11-28",
    }
    monkeypatch.setattr(
        build_metrics, "_load",
        lambda name: report if name == "regression_eval.json" else None,
    )
    entries: list = []
    missing: list = []
    build_metrics._regression(entries, missing)
    assert not missing
    e = entries[0]
    assert e["metric"] == "regression_set_recall"
    assert e["value"] == 1.0 and e["n"] == 173 and e["quality"] == "regression"
    assert e["detail"]["fp"] == 3 and e["detail"]["n_cases"] == 50
