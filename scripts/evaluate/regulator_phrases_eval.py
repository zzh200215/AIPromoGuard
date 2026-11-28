"""新规落地首日覆盖率：监管明文列出的禁止表述，规则引擎能自动覆盖多少。

为什么单独一个脚本、单独一个口径
--------------------------------
`penalty_quotes_eval.py` 测的是"罚单召回"——监管认定违法的具体语句。
本脚本测的是另一件事：**一份刚发布、我们从未编码过的新规，系统当天能自动覆盖多少**。
两者数字不能互换：前者是历史召回，后者是规则落地的自动化率，直接决定新规来时要配多少人工。

样本来源：《金融产品网络营销管理办法》（2026-09-30 施行）第七条各项明文禁止的内容，
以及银发〔2019〕316号的相关禁止项。phrase 级、单句、无上下文。

用法：
    python scripts/evaluate/regulator_phrases_eval.py [--write]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.core.rule_engine import rule_scanner  # noqa: E402
from src.infrastructure.database.mysql import SessionLocal  # noqa: E402
from src.models import Rule  # noqa: E402
from src.parsers.base import TextBlock  # noqa: E402


def _load_rules() -> list:
    db = SessionLocal()
    try:
        return db.query(Rule).filter(Rule.is_active == 1, Rule.status == "active").all()
    finally:
        db.close()


def main() -> None:
    write = "--write" in sys.argv
    path = ROOT / "scripts/evaluate" / (
        sys.argv[sys.argv.index("--file") + 1]
        if "--file" in sys.argv
        else "regulator_phrases.json"
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    phrases = data["phrases"]
    rules = _load_rules()

    rows = []
    for p in phrases:
        block = [TextBlock(text=p["text"], page=1, paragraph=1, heading=False)]
        hits = rule_scanner.scan(block, rules, domain=None)
        rows.append(
            {
                "id": p["id"],
                "text": p["text"],
                "category": p.get("category") or p.get("family") or "-",
                "rule_ref": p.get("rule_ref"),
                "detected": bool(hits),
                "hits": [h.rule_name[:26] for h in hits][:3],
            }
        )

    hit = sum(1 for r in rows if r["detected"])
    n = len(rows)
    by_cat: Counter = Counter()
    by_cat_n: Counter = Counter()
    for r in rows:
        by_cat_n[r["category"]] += 1
        if r["detected"]:
            by_cat[r["category"]] += 1

    print(f"新规禁止表述 {n} 条 → 自动覆盖 {hit} = {hit / n:.1%}\n")
    for r in rows:
        mark = "✓" if r["detected"] else "✗"
        who = ",".join(r["hits"]) or "—"
        print(f"  {mark} {r['id']:10s} {r['text'][:30]:32s} {who}")

    print("\n分类覆盖：")
    for c in by_cat_n:
        print(f"  {c:22s} {by_cat[c]}/{by_cat_n[c]}")

    if write:
        # 输出名随输入文件（holdout2/3 各自落盘，不再互相覆盖）：
        # regulator_phrases.json → …_eval.json；…_holdout3.json → …_holdout3_eval.json
        out = ROOT / "data/eval" / f"{path.stem}_eval.json"
        from report_utils import write_report

        write_report(
            out,
            {
                "note": "新规落地自动化覆盖（phrase 级），与罚单召回不同口径；"
                "#1/#2/#3 成色标注见 data/eval/口径对账_20261128.md §0",
                "source_cases": path.name,
                "covered": hit,
                "total": n,
                "rate": round(hit / n, 4),
                "by_category": {c: {"hit": by_cat[c], "n": by_cat_n[c]} for c in by_cat_n},
                "rows": rows,
            },
            model="rule-engine + fastembed（零 LLM）",
        )
        print(f"已写入 {out}")


if __name__ == "__main__":
    main()
