"""罚单语料可行性审计（W1-A）：判断能从中抽出多少"可作真值"的样本。

背景与结论口径
--------------
监管处罚决定书是免费、权威、带条款的真值来源，但它有一个必须正视的陷阱：
**罚单描述的是"违规行为"，不是"违规原文"**。直接拿罚单当评测材料是错的。

因此本脚本把每条罚单归入三类：

- A 类：与宣传推介/营销相关 **且** 摘要里带引号原文引用
        → 真实违规原文 + 监管认定，**唯一可用于对外指标**
- B 类：与宣传推介相关但**无原文引用**
        → 只能按违规事实重构营销片段（合成，锚定真实条款）
- 无关：与营销材料审查无关（如"贷款管理不审慎"）

产出率 = A 类 / 全部。这个数决定对外指标能不能成立（见 升级方案_V2 §3.6.1 / R1）：
A 类 < 30% 时，240 案的置信区间会宽到 ±8pp 以上，方案必须回退到
"罚单条款 + 公开营销文案"的配对口径。

用法
----
    # 审计种子 JSON
    python scripts/evaluate/penalty_audit.py

    # 审计数据库里的罚单（需 MySQL 可用）
    python scripts/evaluate/penalty_audit.py --from-db

    # 指定输入/输出
    python scripts/evaluate/penalty_audit.py --cases scripts/init_data/penalty_cases.json \\
        --out data/eval/penalty_audit.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# 营销材料审查关心的主题词。刻意宽：宁多判"相关"再人工剔，也不要漏掉整类罚单。
# 2026-11-14 修订：原词表只收"宣传/营销/销售"这类**行为名词**，漏掉了监管文书里的
# **行为描述**（"欺骗投保人""给予合同外利益"）——后者恰恰是保险销售误导的标准案由，
# 在 128 条库里成批出现却被判成"无关"。行为描述词与行为名词同等重要。
_MARKETING_TERMS = (
    # 行为名词
    "宣传",
    "营销",
    "推介",
    "推荐",
    "销售",
    "代销",
    "广告",
    "误导",
    "披露",
    "说明书",
    "收益率",
    "业绩",
    "承诺",
    "保本",
    "保收益",
    "预期收益",
    "适当性",
    "风险揭示",
    "风险提示",
    # 行为描述（监管文书常用语）
    "欺骗投保人",
    "销售误导",
    "误导投保",
    "合同外利益",
    "夸大保险责任",
    "隐瞒与保险合同",
    "如实告知",
    "虚假宣传",
    "夸大宣传",
)

# 罚单里的原文引用形态：中文引号、直角引号、英文双引号
_QUOTE_RE = re.compile(r"[“”「」『』\u201c\u201d].+?[”」』\u201d]|\"[^\"]{4,}\"")

# 明显与营销文案无关的处罚事由（用于解释"无关"占比，不是硬过滤）
_IRRELEVANT_HINTS = ("审慎", "财务资料", "财务数据", "费率", "虚挂", "中介业务", "内控", "贷款管理")


def classify(summary: str) -> tuple[str, dict]:
    """单条罚单 → (类别, 诊断)。类别 ∈ {A, B, irrelevant}。"""
    text = summary or ""
    clicked = [t for t in _MARKETING_TERMS if t in text]
    quotes = _QUOTE_RE.findall(text)
    hints = [t for t in _IRRELEVANT_HINTS if t in text]

    diag = {
        "len": len(text),
        "marketing_terms": clicked,
        "quote_count": len(quotes),
        "quotes": quotes[:3],
        "irrelevant_hints": hints,
    }

    if not clicked:
        return "irrelevant", diag
    if quotes:
        return "A", diag
    return "B", diag


def load_cases(args) -> tuple[list[dict], str]:
    if args.from_db:
        from src.infrastructure.database.mysql import SessionLocal
        from src.models import PenaltyCase

        db = SessionLocal()
        try:
            rows = db.query(PenaltyCase).all()
            cases = [
                {
                    "case_name": r.case_name,
                    "penalty_org": r.penalty_org,
                    "penalty_date": str(r.penalty_date) if r.penalty_date else None,
                    "violation_summary": r.violation_summary,
                }
                for r in rows
            ]
            return cases, "db"
        finally:
            db.close()

    payload = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = payload if isinstance(payload, list) else payload.get("cases", [])
    return cases, str(args.cases)


def audit(cases: list[dict]) -> dict:
    buckets: dict[str, list[dict]] = {"A": [], "B": [], "irrelevant": []}
    orgs: Counter = Counter()
    lengths: list[int] = []

    for c in cases:
        summary = c.get("violation_summary") or ""
        label, diag = classify(summary)
        lengths.append(len(summary))
        orgs[c.get("penalty_org") or "unknown"] += 1
        buckets[label].append(
            {
                "case_name": c.get("case_name"),
                "penalty_org": c.get("penalty_org"),
                "penalty_date": c.get("penalty_date"),
                "summary": summary[:200],
                **diag,
            }
        )

    total = len(cases) or 1
    a, b, ir = len(buckets["A"]), len(buckets["B"]), len(buckets["irrelevant"])
    relevant = a + b

    out = {
        "total": len(cases),
        "class_counts": {"A": a, "B": b, "irrelevant": ir},
        "rates": {
            "marketing_relevant": round(relevant / total, 4),
            "a_class": round(a / total, 4),
            "b_class": round(b / total, 4),
            "irrelevant": round(ir / total, 4),
            # 在"相关"里的 A 类占比——决定重构工作量
            "a_share_of_relevant": round(a / relevant, 4) if relevant else 0.0,
        },
        "summary_len": {
            "min": min(lengths) if lengths else 0,
            "max": max(lengths) if lengths else 0,
            "mean": round(sum(lengths) / len(lengths), 1) if lengths else 0,
        },
        "top_orgs": orgs.most_common(8),
        "verdict": _verdict(a, relevant, total),
        "samples": {k: v[:5] for k, v in buckets.items()},
    }
    return out


def _verdict(a: int, relevant: int, total: int) -> dict:
    """把产出率翻译成"方案还成不成立"的判断。"""
    if total == 0:
        return {"level": "unknown", "message": "没有可用罚单样本"}
    share = a / total
    if a == 0:
        return {
            "level": "fail",
            "message": (
                "A 类产出率为 0：现有罚单摘要里没有任何原文引用，也可能是整批罚单"
                "与营销宣传无关。当前语料不能支撑对外指标，必须换数据源。"
            ),
        }
    if share < 0.3:
        return {
            "level": "fail",
            "message": (
                f"A 类产出率 {share:.1%} < 30%：240 案的置信区间会宽于 ±8pp，"
                "对外指标不可引用。建议改用「罚单条款 + 公开营销文案」配对口径。"
            ),
        }
    if share < 0.5:
        return {
            "level": "marginal",
            "message": (
                f"A 类产出率 {share:.1%}：可用，但需把 B 类重构量计入阶段 0 工时。"
            ),
        }
    return {"level": "pass", "message": f"A 类产出率 {share:.1%}：可支撑对外指标。"}


def main() -> int:
    parser = argparse.ArgumentParser(description="罚单语料 A/B 可行性审计")
    parser.add_argument(
        "--cases",
        default="scripts/init_data/penalty_cases.json",
        help="罚单种子 JSON（--from-db 时忽略）",
    )
    parser.add_argument("--from-db", action="store_true", help="从 penalty_cases 表读取")
    parser.add_argument("--out", default="data/eval/penalty_audit.json")
    parser.add_argument("--show", type=int, default=3, help="打印前 N 条样本")
    args = parser.parse_args()

    try:
        cases, source = load_cases(args)
    except Exception as exc:  # 无 DB 时给出可操作提示，而不是堆栈
        print(f"[FAIL] 读取罚单失败（{type(exc).__name__}: {exc}）")
        print("       去掉 --from-db 可改用种子 JSON；或先起 MySQL。")
        return 2

    report = audit(cases)
    report["source"] = source

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    c = report["class_counts"]
    r = report["rates"]
    print(f"== 罚单语料审计（{source}）==")
    print(f"总数 {report['total']}  |  A {c['A']}  B {c['B']}  无关 {c['irrelevant']}")
    print(
        f"营销相关率 {r['marketing_relevant']:.1%}  |  "
        f"A 类产出率 {r['a_class']:.1%}  |  相关样本中 A 占 {r['a_share_of_relevant']:.1%}"
    )
    print(f"摘要长度 mean={report['summary_len']['mean']} max={report['summary_len']['max']}")
    print(f"判定 [{report['verdict']['level']}] {report['verdict']['message']}")

    for label in ("A", "B", "irrelevant"):
        samples = report["samples"].get(label) or []
        if not samples:
            continue
        print(f"\n-- {label} 类样本（前 {min(args.show, len(samples))} 条）--")
        for s in samples[: args.show]:
            print(f"  [{s['penalty_org']}] {s['summary'][:90]}")

    print(f"\n明细已写入 {out}")
    return 0 if report["verdict"]["level"] != "fail" else 1


if __name__ == "__main__":
    sys.exit(main())
