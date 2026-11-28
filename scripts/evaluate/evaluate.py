"""准确率评估脚本（PRD §14 测试策略 / §9 KPI）。

加载人工标注基准集，对每份样本文档跑审查，将系统检出与人工标注做文本重叠匹配，
计算召回率 / 精确率 / 误报率（整体 + 分领域 + 分检出来源），并输出逐条明细。

用法:
    python scripts/evaluate/evaluate.py
    python scripts/evaluate/evaluate.py --engine rule            # 仅规则引擎（快，无需 LLM key）
    python scripts/evaluate/evaluate.py --engine full            # 完整 workflow（含 LLM 语义审查）
    python scripts/evaluate/evaluate.py --cases data/eval/cases.json \
        --min-recall 0.91 --max-fpr 0.15

--engine:
    rule  按样本声明的 domain 过滤规则做扫描，隔离规则检测质量（不含领域分类与 LLM）。
    full  跑真实 LangGraph workflow（含关键词领域分类 + 混合检索 + LLM），反映系统真实行为。
--min-recall / --max-fpr: 给定时指标不达标则退出码非 0（CI / 上线门禁）。

指标口径:
    召回率 recall = 被至少一条系统检出命中的标注点数 / 标注点总数
    误报率 fpr   = **检出误报占比 FP/(TP+FP)**（未命中任何标注点的检出 / 检出总数）。
                   ⚠ 非经典 FPR = FP/(FP+TN)——span 匹配口径没有"文档内无违规"的 TN
                   空间。字段名与 --max-fpr 参数保留（CI/测试兼容），对外表述一律写
                   "检出误报占比"（P0-1 口径统一，2026-11-28）。
    精确率 precision = 1 - fpr
匹配规则: 任一系统检出的原文片段与标注片段互为子串即算命中（与 conflict_resolve._overlaps 一致）。

负面标注 negative_ground_truth（方向③真实复核回流）:
    样本可带 negative_ground_truth: [{text, rule_name?}] —— 人工判定为“误报”的片段。
    系统检出只要与其任一互为子串即计为误报（不进命中、不进召回），
    使“人工标记误报的 case 自动进回归基准集”可直接由规则门禁守住，
    也允许同一文档同时含 confirmed 与 FP（混合任务，不再整份跳过）。
每规则阈值（调阈值杠杆）:
    rule_content.min_confidence 存在时覆盖全局 rule_engine.min_confidence ——
    规则误报率高可只抬该规则阈值而不动全局，避免误伤其他规则。
"""

import argparse
import json
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Windows 控制台默认 GBK 打不出部分 Unicode（✓/✗ 等），统一强制 UTF-8
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
# 评估只看指标，静默 SQL echo 日志（覆盖 sqlalchemy.engine / pool / dialect 整棵子树）
logging.getLogger("sqlalchemy").setLevel(logging.ERROR)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
# 同目录 report_utils（卡①：报告落盘统一绑 commit/日期/模型）
sys.path.insert(0, str(Path(__file__).resolve().parent))

from report_utils import write_report  # noqa: E402
from src.core.agents.graph import run_review
from src.core.rule_engine import RuleHit, rule_scanner
from src.core.rule_engine.hit_serialize import serialize_hit
from src.infrastructure.database.mysql import SessionLocal
from src.infrastructure.database.mysql import engine as _engine
from src.models import Rule
from src.parsers.base import TextBlock
from src.utils.config import settings

# SQLAlchemy InstanceLogger 按 echo 标志绕过 logger 级别（_echo_map[echo]=INFO），
# 只设 logger level 压不住，需直接把 engine echo 关掉，避免评估输出被 SQL 刷屏。
_engine.logger.echo = False


def _overlaps(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a in b or b in a


def _blocks_from_text(text: str) -> list[dict]:
    """把样本全文拆为块（按行），保留 page/paragraph 位置供定位。"""
    blocks = []
    for i, line in enumerate(text.splitlines() or [text]):
        line = line.strip()
        if line:
            blocks.append({"text": line, "page": 1, "paragraph": i + 1, "heading": False})
    return blocks


def _load_active_rules() -> list:
    db = SessionLocal()
    try:
        return db.query(Rule).filter(Rule.is_active == 1).all()
    finally:
        db.close()


def _rule_threshold_map(rules: list, default: float) -> dict:
    """每规则有效阈值：rule_content.min_confidence 覆盖全局默认（调阈值杠杆）。"""
    return {
        r.id: float(r.rule_content.get("min_confidence"))
        for r in rules
        if (r.rule_content or {}).get("min_confidence") is not None
    }


def _scan_rule_engine(case: dict, include_absence: bool = False) -> list[dict]:
    """仅规则引擎：按样本 domain 过滤，隔离规则检测质量。

    命中原文取精确关键词 span（RuleHit.char_start:char_end），不用加窗 evidence
    片段——窗口会覆盖相邻文本导致匹配过宽。窗口文本保留在 window_text 供诊断。

    `include_absence`（默认 **关**）：缺失型规则（absence）需要全文判定，且现有合成集
    **并未标注"缺披露"这类结论**。贸然开启会让每条正确检出的"缺风险提示"都被计成误报，
    指标假性恶化。缺失型能力的评估走 `tests/unit/test_absence.py` 的定向用例 +
    真实材料抽检，不混进本回归集——混进来的话，门禁测的就不是"有没有退化"，
    而是"新能力在没标注的数据集上表现如何"，后者不是门禁该回答的问题。
    """
    rules = _load_active_rules()
    min_conf = settings.app_config("rule_engine").get("min_confidence", 0.5)
    # 调阈值杠杆：rule_content.min_confidence 覆盖全局（重算/校准时写入规则 DSL）
    per_rule = _rule_threshold_map(rules, min_conf)

    findings = []
    for line in case["text"].splitlines() or [case["text"]]:
        line = line.strip()
        if not line:
            continue
        block = TextBlock(text=line, page=1, paragraph=1, heading=False)
        hits: list[RuleHit] = rule_scanner.scan([block], rules, domain=case.get("domain"))
        for h in hits:
            eff = per_rule.get(h.rule_id, min_conf)  # 每规则有效阈值
            if eff > 0 and h.confidence < eff:
                continue
            # 与生产路径共用同一个序列化入口，避免评估侧字段漂移
            # （2026-11：这里曾自建精简 dict，丢掉 type/issue/regulation/reason，
            #  导致 judge.py 拿空证据判分，产出 judge_precision=0.081 的假数字）
            data = serialize_hit(h)
            data.update(
                {
                    "source": "rule",
                    "original_text": line[h.char_start:h.char_end],  # 精确 span，不用证据窗
                    "window_text": h.matched_text,
                }
            )
            findings.append(data)

    if include_absence:
        blocks = [
            TextBlock(text=ln, page=1, paragraph=i + 1, heading=False)
            for i, ln in enumerate(case["text"].splitlines())
            if ln.strip()
        ]
        for h in rule_scanner.scan_document(blocks, rules, domain=case.get("domain")):
            data = serialize_hit(h)
            data.update({"source": "rule", "original_text": h.matched_text, "window_text": ""})
            findings.append(data)
    return findings


def _scan_full(case: dict) -> list[dict]:
    """完整 workflow：领域分类 + 法规匹配 + 规则引擎 ∥ LLM + 冲突融合 + 风险定级。"""
    result = run_review(
        {
            # 评估用虚拟 task_id，避免落盘冲突
            "task_id": int(1e9) + abs(hash(case["id"])) % 10_0000,
            "document_name": case.get("document_name", case["id"]),
            "document_path": f"/eval/{case['id']}.txt",
            "doc_type": "txt",
            "text": case["text"],
            "blocks": _blocks_from_text(case["text"]),
        }
    )
    return list((result.get("report") or {}).get("violations", []))


def _absence_annotations() -> dict[str, list[str]]:
    """缺失型标注（按 case id → 期望触发的规则前缀）。

    与 eval_cases/gate_cases 分开存：把 21 条标注写回 50 案的大 JSON 会因重新序列化
    产生约 1000 行格式噪声——diff 不可读、blame 被冲掉，而实际改动只有 21 个字段。
    标注缺失时返回空，免得老数据集直接报错。
    """
    path = Path(__file__).resolve().parent / "absence_annotations.json"
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("cases") or {}


_ABSENCE_ANNOTATIONS = _absence_annotations()


def _evaluate_case(case: dict, engine: str, include_absence: bool = False) -> dict:
    gt = case.get("ground_truth", [])
    negatives = case.get("negative_ground_truth") or []  # 人工判定误报片段（不得命中）
    # 缺失型标注：优先样本内字段，其次旁挂标注文件；用规则前缀（DISC-XXX-NN）而非
    # rule_id —— rule_id 是自增主键，重灌种子库就会变，拿 id 标注会把测试绑死在某次建库上。
    expected_absence = []
    if include_absence:
        expected_absence = case.get("expected_absence_rules") or _ABSENCE_ANNOTATIONS.get(
            case.get("id")
        ) or []
    findings = (
        _scan_rule_engine(case, include_absence) if engine == "rule" else _scan_full(case)
    )

    # 缺失型是"全文一次都没出现"的结论，没有可与标注做 span 重叠的原文，
    # 因此单独按规则前缀匹配；混进 span 口径只会被一律计成误报。
    absence_findings = [f for f in findings if f.get("rule_type") == "absence"]
    normal_findings = [f for f in findings if f.get("rule_type") != "absence"]

    matched_gt = set()
    matched_absence: set[str] = set()
    fp = 0
    hit_details = []
    for f in normal_findings:
        text = f.get("original_text") or ""
        # 命中负面标注 → 直接计误报，不再计命中/召回
        if any(_overlaps(text, n.get("text", "")) for n in negatives):
            fp += 1
            continue
        matched = [g for j, g in enumerate(gt) if _overlaps(text, g.get("text", ""))]
        if matched:
            matched_gt.update(id(g) for g in matched)
            for g in matched:
                hit_details.append((g, f))
        else:
            fp += 1

    for f in absence_findings:
        name = f.get("rule_name") or ""
        hit = next((e for e in expected_absence if name.startswith(e)), None)
        if hit:
            matched_absence.add(hit)
            hit_details.append(({"text": hit, "risk_level": f.get("severity")}, f))
        else:
            fp += 1

    gt_total = len(gt) + len(expected_absence)
    matched_total = len(matched_gt) + len(matched_absence)
    recall = matched_total / gt_total if gt_total else 1.0
    precision = (len(findings) - fp) / len(findings) if findings else 1.0
    return {
        "id": case["id"],
        "domain": case.get("domain"),
        "ground_truth": gt,
        "negative_gt_count": len(negatives),
        "gt_count": len(gt),
        "absence_expected": len(expected_absence),
        "absence_matched": len(matched_absence),
        "absence_missed": sorted(set(expected_absence) - matched_absence),
        "found_count": len(findings),
        "tp_gt": len(matched_gt),
        "fp": fp,
        "recall": recall,
        "precision": precision,
        "fpr": 1 - precision,
        "source_counter": Counter(f.get("source", "?") for f in findings),
        "findings": findings,
        "hit_details": hit_details,
    }


def _fmt_pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=str(Path(__file__).parent / "eval_cases.json"))
    parser.add_argument("--engine", choices=["rule", "full"], default="full")
    parser.add_argument("--min-recall", type=float, default=None)
    parser.add_argument("--max-fpr", type=float, default=None)
    parser.add_argument("--top", type=int, default=8, help="每份样本最多展示 N 条检出明细")
    parser.add_argument(
        "--include-absence",
        action="store_true",
        help="把缺失型（absence）规则计入评估。默认关：合成集未标注此类结论，"
        "开了会把正确检出计成误报（见 _scan_rule_engine docstring）",
    )
    parser.add_argument(
        "--write",
        nargs="?",
        const=str(Path(__file__).parents[2] / "data/eval/regression_eval.json"),
        default=None,
        help="结构化结果写 JSON（卡① metrics.json 单一源）。不带值用默认路径",
    )
    args = parser.parse_args()

    data = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = data["cases"]

    results = [_evaluate_case(c, args.engine, args.include_absence) for c in cases]

    # ---- 整体 / 分领域 / 分来源汇总 ----
    # 缺失型的期望条目必须进分母：否则"一条没检出"和"全部检出"的召回率都是 100%，
    # 门禁等于没测（2026-11-14 发现：加入 absence 后汇总仍显示 100%，因为它只累加 gt_count）。
    all_gt = sum(r["gt_count"] + r.get("absence_expected", 0) for r in results)
    all_tp = sum(r["tp_gt"] + r.get("absence_matched", 0) for r in results)
    all_found = sum(r["found_count"] for r in results)
    all_fp = sum(r["fp"] for r in results)

    by_domain = defaultdict(lambda: {"gt": 0, "tp": 0, "found": 0, "fp": 0})
    by_source = defaultdict(lambda: {"found": 0, "fp": 0})
    for r in results:
        d = by_domain[r["domain"] or "unknown"]
        d["gt"] += r["gt_count"] + r.get("absence_expected", 0)
        d["tp"] += r["tp_gt"] + r.get("absence_matched", 0)
        d["found"] += r["found_count"]
        d["fp"] += r["fp"]
        for src, n in r["source_counter"].items():
            by_source[src]["found"] += n
            # 无法逐来源区分 FP，仅标注 rule 口径
            by_source[src]["fp"] += r["fp"] if src == "rule" else 0

    recall = all_tp / all_gt if all_gt else 1.0
    fpr = all_fp / all_found if all_found else 0.0
    precision = 1 - fpr

    print(f"引擎: {args.engine} | 样本: {len(cases)} 份（标注点 {all_gt}） | 基准集: {args.cases}")
    print(f"{'=' * 66}")
    print(f"{'指标':<10}{'整体':>10}{'banking':>10}{'fund':>10}{'insurance':>10}")
    for name, fn in [("召回率", lambda d: d["tp"] / d["gt"] if d["gt"] else 1.0),
                     ("误报率", lambda d: d["fp"] / d["found"] if d["found"] else 0.0)]:
        row = f"{name:<10}"
        for key in ["整体", "banking", "fund", "insurance"]:
            if key == "整体":
                val = recall if name == "召回率" else fpr
            else:
                d = by_domain[key]
                val = fn(d)
            row += f"{_fmt_pct(val):>10}"
        print(row)
    print(f"{'-' * 66}")
    print(
        f"系统检出: {all_found} 条 | 命中标注: {all_tp} | 误报: {all_fp} | "
        f"精确率: {_fmt_pct(precision)}"
    )
    print(f"检出来源分布: {dict(by_source)}")

    # ---- 逐条明细 ----
    print(f"\n{'=' * 66}\n逐条明细:")
    for r in results:
        status = "PASS" if r["recall"] == 1.0 and r["fpr"] == 0.0 else "FAIL"
        line = (
            f"\n{status} [{r['id']}] ({r['domain']}) 标注 {r['gt_count']} "
            f"/ 检出 {r['found_count']} / 召回 {_fmt_pct(r['recall'])} "
            f"/ 误报 {_fmt_pct(r['fpr'])} / 来源 {dict(r['source_counter'])}"
        )
        print(line)
        for g, f in r["hit_details"][: args.top]:
            print(f"    + 标注命中: 「{g.get('text')}」 ← [{f.get('source')}] {f.get('rule_name')} "
                  f"(conf={f.get('confidence')})")
        fp_show = [
            f.get("original_text") for f in r["findings"]
            if not any(
                _overlaps(f.get("original_text", ""), g.get("text", ""))
                for g in r["ground_truth"]
            )
        ]
        for t in fp_show[: args.top]:
            print(f"    - 误报: 「{t}」")

    # ---- 门禁 ----
    print(f"\n{'=' * 66}")
    fail = False
    if args.min_recall is not None and recall < args.min_recall:
        print(f"FAIL: 召回率 {_fmt_pct(recall)} < 目标 {_fmt_pct(args.min_recall)}")
        fail = True
    if args.max_fpr is not None and fpr > args.max_fpr:
        print(f"FAIL: 误报率 {_fmt_pct(fpr)} > 上限 {_fmt_pct(args.max_fpr)}")
        fail = True
    print(
        f"结论: 召回率 {_fmt_pct(recall)} / 误报率 {_fmt_pct(fpr)} / 精确率 {_fmt_pct(precision)}"
    )

    # ---- 结构化落盘（卡①：metrics.json 单一源的数据入口）----
    if args.write:
        by_domain_out = {
            k: {
                "recall": round(d["tp"] / d["gt"], 4) if d["gt"] else 1.0,
                "fpr": round(d["fp"] / d["found"], 4) if d["found"] else 0.0,
                "gt": d["gt"],
                "tp": d["tp"],
                "fp": d["fp"],
                "found": d["found"],
            }
            for k, d in by_domain.items()
        }
        write_report(
            Path(args.write),
            {
                "note": "span 互为子串口径；fpr = 检出误报占比 FP/(TP+FP)，"
                        "非经典 FPR（无 TN 空间）",
                "cases_file": Path(args.cases).name,
                "engine": args.engine,
                "include_absence": args.include_absence,
                "n_cases": len(cases),
                "gt_points": all_gt,
                "tp": all_tp,
                "fn": all_gt - all_tp,
                "found": all_found,
                "fp": all_fp,
                "recall": round(recall, 4),
                "fpr": round(fpr, 4),
                "precision": round(precision, 4),
                "by_domain": by_domain_out,
                "by_source": {k: dict(v) for k, v in by_source.items()},
                "min_recall": args.min_recall,
                "max_fpr": args.max_fpr,
                "gate_pass": not fail,
            },
            model="rule-engine（零 LLM）" if args.engine == "rule" else "full workflow（含 LLM）",
        )
        print(f"已写入 {args.write}")

    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
