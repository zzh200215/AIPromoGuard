"""语义规则阈值标定（正样本 = held-out 变体案；负样本 = 人工合规句）。

为什么要有这个脚本
------------------
`semantic` 的阈值是唯一能调的旋钮，但"调到多少"不能拍脑袋：
2026-11-14 首版定 0.80（照着"看起来合理"），实测 0 命中；降到 0.60 又发现
正负样本分布几乎重叠。**必须用正负样本扫一遍，并把两个代价都写出来。**

口径说明（别误读）
------------------
- 正样本：`variant_cases.json` 里 `var_*` 的 19 案。**注意：因为阈值就是在这 19 案上
  标定的，它们已经不再是 held-out，只能当 dev 集看。** 任何"held-out 召回"的说法
  都必须另找数据，本脚本不提供。
- 负样本：`semantic_negatives.json` 的人工合规句。按是否含披露词分两类，
  **只有 neutral 类才考验阈值**——disclosure 类会被 `is_disclosure_sentence` 前置排除，
  把它们算进误报率是虚高的，把它们排除在分母外是虚低的。这里分开报。
- 置信区间用 Wilson（小样本、比例接近 0/1 时比正态近似稳）。

用法
----
    python scripts/evaluate/semantic_calibration.py [--write]

`--write` 会把结果落到 `data/audits/semantic_calibration.json`。
"""

from __future__ import annotations

import json
import math
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.core.rule_engine import rule_scanner  # noqa: E402
from src.core.rule_engine.matchers.semantic_matcher import (  # noqa: E402
    is_disclosure_sentence,
)
from src.infrastructure.database.mysql import SessionLocal  # noqa: E402
from src.models import Rule  # noqa: E402
from src.parsers.base import TextBlock  # noqa: E402

THRESHOLDS = (0.55, 0.58, 0.60, 0.62, 0.65, 0.68, 0.70, 0.72, 0.75)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _overlaps(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return a in b or b in a


def _load_semantic_rules() -> list:
    db = SessionLocal()
    try:
        rules = db.query(Rule).filter(Rule.is_active == 1, Rule.status == "active").all()
    finally:
        db.close()
    return [r for r in rules if r.rule_type == "semantic"]


def _with_threshold(rules: list, threshold: float) -> list:
    """复制规则并把语义条件阈值改成 threshold（不动数据库）。"""
    out = []
    for r in rules:
        content = deepcopy(r.rule_content or {})
        for cond in content.get("conditions") or []:
            if cond.get("type") == "semantic":
                cond["threshold"] = threshold
        out.append(
            SimpleNamespace(
                id=r.id,
                rule_name=r.rule_name,
                domain=r.domain,
                severity=r.severity,
                rule_type=r.rule_type,
                description=r.description,
                rule_content=content,
            )
        )
    return out


def _scan(text: str, domain: str | None, rules: list) -> list:
    blocks = [
        TextBlock(text=line.strip(), page=1, paragraph=i + 1, heading=False)
        for i, line in enumerate(text.splitlines())
        if line.strip()
    ]
    if not blocks:
        blocks = [TextBlock(text=text, page=1, paragraph=1, heading=False)]
    return rule_scanner.scan(blocks, rules, domain=domain)


def _fp_count(samples: list, rules: list) -> int:
    """合规单句样本里被误报的条数。"""
    bad = 0
    for domain, text in samples:
        if _scan(text, domain, rules):
            bad += 1
    return bad


def main() -> None:
    write = "--write" in sys.argv
    base_rules = _load_semantic_rules()
    if not base_rules:
        print("数据库里没有 semantic 规则，先导入 rules_semantic.json")
        return

    variants = json.loads(
        (ROOT / "scripts/evaluate/variant_cases.json").read_text(encoding="utf-8")
    )["cases"]
    pos_cases = [c for c in variants if str(c.get("id", "")).startswith("var_")]

    negatives = json.loads(
        (ROOT / "scripts/evaluate/semantic_negatives.json").read_text(encoding="utf-8")
    )
    neutral, disclosure = [], []
    for domain, texts in negatives.items():
        if not isinstance(texts, list):
            continue
        for t in texts:
            (disclosure if is_disclosure_sentence(t) else neutral).append((domain, t))

    print(f"semantic 规则 {len(base_rules)} 条")
    print(f"正样本（dev，非 held-out）{len(pos_cases)} 案")
    print(
        f"负样本 {len(neutral) + len(disclosure)} 句"
        f"（neutral {len(neutral)} / disclosure {len(disclosure)}）\n"
    )

    rows = []
    for th in THRESHOLDS:
        rules = _with_threshold(base_rules, th)

        pos_hit = 0
        for case in pos_cases:
            hits = _scan(case["text"], case.get("domain"), rules)
            gt = [g.get("text", "") for g in case.get("ground_truth") or []]
            if any(_overlaps(h.matched_text, g) for h in hits for g in gt):
                pos_hit += 1

        n_fp = _fp_count(neutral, rules)
        n_n = len(neutral)
        d_fp = _fp_count(disclosure, rules)
        d_n = len(disclosure)

        r_lo, r_hi = wilson(pos_hit, len(pos_cases))
        f_lo, f_hi = wilson(n_fp, n_n)
        rows.append(
            {
                "threshold": th,
                "positive_hit": pos_hit,
                "positive_n": len(pos_cases),
                "recall": pos_hit / len(pos_cases),
                "recall_ci": [round(r_lo, 3), round(r_hi, 3)],
                "neutral_fp": n_fp,
                "neutral_n": n_n,
                "fpr": n_fp / n_n if n_n else 0.0,
                "fpr_ci": [round(f_lo, 3), round(f_hi, 3)],
                "disclosure_fp": d_fp,
                "disclosure_n": d_n,
            }
        )

    print("阈值 | 正样本 | 召回(95%CI)      | neutral 误报 | 误报率(95%CI)   | disclosure")
    for r in rows:
        print(
            f"{r['threshold']:.2f} | {r['positive_hit']:2d}/{r['positive_n']}      "
            f"| {r['recall']:.1%} [{r['recall_ci'][0]:.0%},{r['recall_ci'][1]:.0%}]   "
            f"| {r['neutral_fp']:2d}/{r['neutral_n']}       "
            f"| {r['fpr']:.1%} [{r['fpr_ci'][0]:.0%},{r['fpr_ci'][1]:.0%}]      "
            f"| {r['disclosure_fp']}/{r['disclosure_n']}"
        )

    # 经验最优：召回 - 误报 的差值最大；平手时取更高阈值（更保守）
    best = max(rows, key=lambda r: (r["recall"] - r["fpr"], r["threshold"]))
    print(f"\n按 (召回 - 误报) 最大：阈值 {best['threshold']:.2f}"
          f"（召回 {best['recall']:.1%}，neutral 误报 {best['fpr']:.1%}）")
    print("注意：正样本就是标定集，这里的召回**不是** held-out 表现。")

    if write:
        out = ROOT / "data/audits/semantic_calibration.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "note": "正样本为 dev 集（阈值在其上标定），不是 held-out 表现",
                    "rule_count": len(base_rules),
                    "negative_split": {"neutral": len(neutral), "disclosure": len(disclosure)},
                    "sweep": rows,
                    "best": best,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"已写入 {out}")


if __name__ == "__main__":
    main()
