"""把依据强度评定（direct / indirect）回填到 rule_regulation_links。

评定结果在 `data/audits/citation_level_decisions.json`，由人工逐条比对条款原文得出
（2026-11-14，51 条）。本脚本只做一件事：把 `link_type='support'`（未评定）改成
`direct` 或 `indirect`，**不动 article_id、不动 citation、不新增行**。

为什么必须显式评定
------------------
`support` 的含义是"有依据，但强度未知"。报告把它渲染成"—"是对的：未知就该显示未知。
但长期留白会让"可追溯到条款"这句话失去分辨率——76 条可追溯里到底多少能扛住追问，
取决于 direct/indirect 的分布，而不是总数。

用法
----
    python scripts/maintenance/apply_citation_levels.py            # dry-run
    python scripts/maintenance/apply_citation_levels.py --apply
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

DECISIONS = Path("data/audits/citation_level_decisions.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="回填依据强度（direct / indirect）")
    parser.add_argument("--decisions", default=str(DECISIONS))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--out", default="data/audits/citation_level_applied.json")
    args = parser.parse_args()

    payload = json.loads(Path(args.decisions).read_text(encoding="utf-8"))
    wanted: dict[int, str] = {}
    for level in ("direct", "indirect"):
        for rid in payload.get(level) or []:
            wanted[int(rid)] = level

    from src.infrastructure.database.mysql import SessionLocal, engine
    from src.models import Rule, RuleRegulationLink

    engine.logger.echo = False
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    db = SessionLocal()
    report = {"applied": args.apply, "updated": [], "missing": [], "counts": {}}
    try:
        for rid, level in sorted(wanted.items()):
            links = (
                db.query(RuleRegulationLink)
                .filter(
                    RuleRegulationLink.rule_id == rid,
                    RuleRegulationLink.link_type == "support",
                )
                .all()
            )
            if not links:
                report["missing"].append(rid)
                continue
            for link in links:
                link.link_type = level
                report["updated"].append(
                    {"rule_id": rid, "link_id": link.id, "level": level}
                )

        # 顺带报出改动后的总体分布，便于和报告里的"—"数量对照
        all_links = db.query(RuleRegulationLink).all()
        rules = db.query(Rule).filter(Rule.is_active == 1).all()
        active_ids = {r.id for r in rules}
        counts: dict[str, int] = {}
        for link in all_links:
            if link.rule_id not in active_ids:
                continue
            counts[link.link_type] = counts.get(link.link_type, 0) + 1
        report["counts"] = counts

        if args.apply:
            db.commit()
        else:
            db.rollback()
    finally:
        db.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"== 依据强度回填（{'APPLY' if args.apply else 'DRY-RUN'}）==")
    print(f"  计划 {len(wanted)} 条 / 实际改动 {len(report['updated'])} 个关联行")
    if report["missing"]:
        print(f"  ! 未找到 support 关联：{report['missing']}")
    print(f"  在役规则关联分布：{report['counts']}")
    print(f"\n明细 {out}")
    return 1 if report["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
