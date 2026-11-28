"""metrics.json 单一源构建器（P0-1 卡①）。

把 data/eval/ 下各评估报告汇总为 data/eval/metrics.json——每条指标带
value / n / 成色（clean|sample_in|partial|archived）/ 口径 note / model / commit /
date / source_report。对外数字一律可追溯到本文件的某条 entry（验收标准①）；
重跑评估（各脚本 --write）后重新构建即可，README 表由 --markdown 再生成（验收②）。

成色口径（与 data/eval/口径对账_20261128.md §0 一致）：
    clean      干净 held-out（#3）
    sample_in  样本内（规则照该集漏检补过）
    partial    部分污染（部分族看过基线后补）
    archived   历史归档（绑模型/commit，不进对外口径）
    regression 合成回归集（防退化口径，非泛化）

用法:
    python scripts/evaluate/build_metrics.py             # 生成 data/eval/metrics.json
    python scripts/evaluate/build_metrics.py --markdown  # 同时打印 README 表片段
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from report_utils import current_commit  # noqa: E402

EVAL_DIR = ROOT / "data/eval"


def _load(name: str) -> dict | None:
    path = EVAL_DIR / name
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _entry(metric: str, value: float, *, n: int | None = None, quality: str = "current",
           note: str = "", model: str = "", commit: str = "", date: str = "",
           source_report: str = "", detail: dict | None = None) -> dict:
    e = {
        "metric": metric,
        "value": round(value, 4),
        "quality": quality,
        "note": note,
        "model": model,
        "commit": commit,
        "date": date,
        "source_report": source_report,
    }
    if n is not None:
        e["n"] = n
    if detail:
        e["detail"] = detail
    return e


def _regression(entries: list, missing: list) -> None:
    d = _load("regression_eval.json")
    if not d:
        missing.append("regression_eval.json（evaluate.py --engine rule --cases eval_cases.json "
                       "--include-absence --write 生成）")
        return
    entries.append(_entry(
        "regression_set_recall", d["recall"], n=d["gt_points"], quality="regression",
        note=f"合成回归集（防退化口径，非泛化）；含 absence={d.get('include_absence')}；"
             f"检出误报占比 {d['fpr']}（非经典 FPR）；gate_pass={d.get('gate_pass')}",
        model=d.get("model", ""), commit=d.get("commit", ""), date=d.get("date", ""),
        source_report="regression_eval.json",
        detail={"fp": d["fp"], "tp": d["tp"], "fn": d["fn"], "found": d["found"],
                "n_cases": d["n_cases"]},
    ))


def _penalty_quotes(entries: list, missing: list) -> None:
    d = _load("penalty_quotes_eval.json")
    if not d:
        missing.append("penalty_quotes_eval.json（penalty_quotes_eval.py --write 生成）")
        return
    common = dict(model=d.get("model", ""), commit=d.get("commit", ""), date=d.get("date", ""),
                  source_report="penalty_quotes_eval.json")
    for key, metric in [("main", "penalty_quotes_main"), ("in_scope", "penalty_quotes_in_scope"),
                        ("adjacent", "penalty_quotes_adjacent")]:
        blk = d[key]
        entries.append(_entry(
            metric, blk["rate"], n=blk["n"], quality="sample_in",
            note="罚单原文语料（单句、主口径=in_scope+adjacent；主指标不含 absence）；"
            "规则照本语料漏检补过 → 样本内读数",
            detail={"hit": blk["hit"]}, **common,
        ))


def _regulator_phrases(entries: list, missing: list) -> None:
    # #1 / #2 / #3 各自的报告文件（--write 输出名随输入 stem）
    quality_by_source = {
        "regulator_phrases.json":
            ("sample_in", "新规落地 #1（补四族后，纯样本内；首日读数 66.7% 见 3d99053）"),
        "regulator_phrases_holdout2.json":
            ("partial", "新规落地 #2 理财办法（部分污染：两族看过基线后补）"),
        "regulator_phrases_holdout3.json":
            ("clean", "新规落地 #3 保险销售办法——唯一干净 held-out，T16 基准"),
    }
    for src, (quality, note) in quality_by_source.items():
        report = f"{Path(src).stem}_eval.json"
        d = _load(report)
        if not d:
            missing.append(f"{report}（regulator_phrases_eval.py --file {src} --write 生成）")
            continue
        entries.append(_entry(
            f"regulator_coverage_{Path(src).stem}", d["rate"], n=d["total"], quality=quality,
            note=note, model=d.get("model", ""), commit=d.get("commit", ""),
            date=d.get("date", ""), source_report=report, detail={"covered": d["covered"]},
        ))


def _citation_audit(entries: list, missing: list) -> None:
    d = _load("citation_audit.json")
    if not d:
        missing.append("citation_audit.json（citation_audit.py 生成，离线零配额）")
        return
    s = d.get("summary", {})
    rate = s.get("support_rate_with_evidence_lookup", s.get("support_rate"))
    if rate is not None:
        entries.append(_entry(
            "citation_support_rate", rate, n=s.get("n_verifiable", s.get("n_tasks")),
            quality="current",
            note="结论引用可支撑率（2026-10-22 口径：整篇召回裸值 + 结论级证据补检；"
            "与 10-16 的 96.9% 不可跨期比较）",
            model="rule-engine + LLM（商汤网关，10-22 实测）",
            source_report="citation_audit.json",
            detail={k: v for k, v in s.items() if not isinstance(v, list | dict)},
        ))


def _archived(entries: list, missing: list) -> None:
    # 注：44 案正式对照报告（baseline_report.json）不在仓库数据里，97.8%/1.0% 走 STATIC 条目；
    # baseline_report_smoke.json 是 1 例冒烟，不进 metrics（避免被误当正式基线引用）
    ablation = _load("ablation.json")
    if ablation:
        arms = ablation.get("arms", {})
        if isinstance(arms, dict):
            items = list(arms.items())
        else:
            items = [(a.get("arm", "?"), a) for a in arms if isinstance(a, dict)]
        for arm_name, blk in items:
            if isinstance(blk, dict) and blk.get("recall") is not None:
                entries.append(_entry(
                    f"ablation_{arm_name}_recall", blk["recall"],
                    n=ablation.get("case_count"), quality="archived",
                    note=f"消融臂 {arm_name}（71 例 qwen 时代归档；误报率 {blk.get('fpr')}）",
                    model="qwen-plus", date="2026-08-30", source_report="ablation.json",
                ))


# 无 JSON 报告、由 commit/文档绑定的静态指标（构建器不重算，只登记出处）
STATIC_ENTRIES = [
    {"metric": "variant_set_44_full_recall", "value": 0.978, "n": 44,
     "quality": "archived",
     "note": "旧变体集 44 案全链路 97.8% / 检出误报占比 1.0%（裸 LLM 9.3%，规则单独 84.3%）"
             "——qwen-plus（2026-08-30）历史归档，未在 deepseek-v4-flash 重测",
     "model": "qwen-plus", "commit": "—", "date": "2026-08-30",
     "source_report": "docs/benchmark.md §1（baseline_compare.py --runs 2 可复跑）"},
    {"metric": "semantic_holdout_violation_case_hit", "value": 0.80, "n": 15,
     "quality": "partial",
     "note": "跨语体语义 held-out（口语体 15 违规 + 15 合规）；违规案 80% 案级命中、"
             "合规 0.2 FP/doc；命中全部来自语义规则。半独立成色（写集者看过 examples）。"
             "无独立报告文件与 runner——P1-4 召回迭代时补",
     "model": "rule-engine + fastembed（零 LLM）", "commit": "840243c", "date": "2026-11-16",
     "source_report": ""},
    {"metric": "rule_citation_traceability", "value": 0.980, "n": None,
     "quality": "current",
     "note": "在役规则条款级可追溯 98.0% / 法规级 100%（141→144 库，85e17f7 后）",
     "model": "rule-engine（零 LLM）", "commit": "85e17f7", "date": "2026-11-16",
     "source_report": "docs/W1-验证结论.md 结论 3"},
    {"metric": "llm_scan_single_block_median_s", "value": 33.85, "n": 10,
     "quality": "current",
     "note": "单块中位耗时（N=10，链路基线）；真实材料单任务分钟-小时级（429 期实测 381s/5471s），"
             "T9 60 秒目标当前架构与配额下不可达",
     "model": "deepseek-v4-flash", "commit": "—", "date": "2026-10-22",
     "source_report": "data/eval/吞吐诊断_20261022.md + 升级诊断与路线.md"},
    {"metric": "dual_worker_throughput", "value": 2.0, "n": None,
     "quality": "current",
     "note": "按模型分池双 worker 吞吐 ×2（1.5h 3 份 vs 串行 1.5 份）；拓扑入库 3e366da，"
             "batch profile 默认关，复现命令见升级诊断与路线.md",
     "model": "deepseek-v4-flash + glm-5.2", "commit": "3e366da", "date": "2026-10-13（实测）",
     "source_report": "docker/docker-compose.override.yml + 面试叙事.md"},
]


def build() -> dict:
    entries: list = []
    missing: list = []
    _regression(entries, missing)
    _penalty_quotes(entries, missing)
    _regulator_phrases(entries, missing)
    _citation_audit(entries, missing)
    _archived(entries, missing)
    for s in STATIC_ENTRIES:
        entries.append(_entry(s["metric"], s["value"], n=s["n"], quality=s["quality"],
                              note=s["note"], model=s["model"], commit=s["commit"],
                              date=s["date"], source_report=s["source_report"]))
    return {
        "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "commit": current_commit(),
        "entries": entries,
        "missing": missing,
    }


def markdown(entries: list) -> str:
    """README 表片段：只展示 current/clean/regression 成色；样本内与归档分开列。"""
    rank = {"clean": 0, "regression": 1, "current": 2, "partial": 3, "sample_in": 4, "archived": 9}
    rows = sorted(entries, key=lambda e: (rank.get(e["quality"], 5), e["metric"]))
    lines = [
        "| 指标 | 数值 | n | 成色 | 口径/出处 |",
        "|---|---|---|---|---|",
    ]
    for e in rows:
        n = e.get("n", "—")
        src = e["source_report"] or e["commit"] or "—"
        lines.append(
            f"| {e['metric']} | {e['value']} | {n} | {e['quality']} | {e['note']}（{src}） |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markdown", action="store_true", help="同时打印 README 表片段")
    parser.add_argument("--out", default=str(EVAL_DIR / "metrics.json"))
    args = parser.parse_args()

    result = build()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入 {out}（{len(result['entries'])} 条指标；缺失 {len(result['missing'])}）")
    for m in result["missing"]:
        print(f"  ! 缺: {m}")
    if args.markdown:
        print("\n" + markdown(result["entries"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
