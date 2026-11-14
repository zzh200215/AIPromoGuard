"""为"DSL 有法源引用、但 rule_regulation_links 没有行"的规则补结构化关联。

背景
----
`_citation_for_rule` 只认 `rule_regulation_links`。规则 DSL 里的 `related_regulations`
是自由文本，写得再准，报告也拿不到结构化引用（不可点跳、无文号、无生效日期）。

2026-11-14 实测：79 条在役规则里 **19 条没有任何 link 行**，且都是核心规则
（禁止刚性兑付承诺、禁止承诺保本保收益、禁止使用预期收益率表述…）。它们的 DSL 引用
其实能解析到真实条款——只是从没被写进关联表。

与 26 条决策回填的分工
----------------------
- `apply_rule_article_decisions.py`：26 条缺条号规则，带**人工评审过的 direct/indirect 判定**；
- 本脚本：只补"一条 link 都没有"的空白，**不覆盖已有行、不改已有 link_type**，
  新行 `link_type='support'`（含义：有依据但未评定强度，报告显示"—"）。

用法
----
    python scripts/maintenance/backfill_rule_links_from_citations.py
    python scripts/maintenance/backfill_rule_links_from_citations.py --apply
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.services.regulation_alias import (  # noqa: E402
    build_alias_index,
    build_article_index,
    resolve_rule,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="按 DSL 引用补齐规则-法规关联")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--out", default="data/audits/rule_link_backfill.json")
    args = parser.parse_args()

    from src.infrastructure.database.mysql import SessionLocal, engine
    from src.models import Article, Regulation, Rule, RuleRegulationLink

    engine.logger.echo = False
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    db = SessionLocal()
    report = {"applied": args.apply, "filled": [], "skipped": [], "unresolved": []}
    try:
        rules = db.query(Rule).filter(Rule.is_active == 1).all()
        alias = build_alias_index(db.query(Regulation).all())
        art_idx = build_article_index(db.query(Article).all())
        linked = {lk.rule_id for lk in db.query(RuleRegulationLink).all() if lk.regulation_id}

        for rule in rules:
            if rule.id in linked:
                report["skipped"].append({"rule_id": rule.id, "reason": "already linked"})
                continue
            state, res = resolve_rule(rule, alias, art_idx)
            if res is None or res.regulation_id is None:
                report["unresolved"].append(
                    {"rule_id": rule.id, "rule_name": rule.rule_name, "state": state}
                )
                continue

            db.add(
                RuleRegulationLink(
                    rule_id=rule.id,
                    regulation_id=res.regulation_id,
                    article_id=res.article_id,
                    citation=(((rule.rule_content or {}).get("related_regulations")) or [None])[0],
                    # 到条款=有依据但强度未评定（报告显示"—"）；
                    # 只到法规=显式声明"未指明条款"，禁止读时用启发式猜条号
                    link_type="support" if res.article_id else "regulation_only",
                    source="backfill",  # 列宽 VARCHAR(16)，勿用长串
                )
            )
            report["filled"].append(
                {
                    "rule_id": rule.id,
                    "rule_name": rule.rule_name,
                    "regulation_id": res.regulation_id,
                    "article_id": res.article_id,
                    "state": state,
                }
            )

        if args.apply:
            db.commit()
        else:
            db.rollback()
    finally:
        db.close()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    filled_art = sum(1 for f in report["filled"] if f["article_id"])
    filled_reg = len(report["filled"]) - filled_art
    print(f"== 规则关联补齐（{'APPLY' if args.apply else 'DRY-RUN'}）==")
    print(f"  补 {len(report['filled'])} 条（到条款 {filled_art} / 到法规 {filled_reg}）")
    print(f"  跳过（已有 link） {len(report['skipped'])}")
    print(f"  无法解析 {len(report['unresolved'])}")
    for u in report["unresolved"][:8]:
        print(f"    ! [{u['rule_id']}] {u['rule_name']} ({u['state']})")
    print(f"\n明细 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
