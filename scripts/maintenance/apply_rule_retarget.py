"""规则改指：把规则的法源从"引错的那条"换成"真正禁止该行为的那条"。

场景（2026-11-14）：8 条基金规则引《公开募集证券投资基金信息披露管理办法》第六条，
而该条正文是"公开披露的基金信息包括：招募说明书、基金合同…"——**一份内容清单，
不含任何禁止性规定**。拿它当"承诺收益""夸大业绩"的依据，不是"间接"，是错配。

与其它回填脚本的分工
--------------------
- `apply_rule_article_decisions.py`：26 条缺条号规则，补条号（法规不变）；
- `apply_citation_levels.py`：只改 link_type（强度），不动法源；
- **本脚本**：改法源（regulation_id 会变）。这类改动最重，所以决策文件里必须逐条写
  `why`，且 `drop_contains` 精确指定要移除哪一条引用——不能整条规则覆盖，
  因为有的规则同时引了多条（如 rule 9 还引了《证券投资基金法》第七十七条，那条是对的）。

用法
----
    python scripts/maintenance/apply_rule_retarget.py            # dry-run
    python scripts/maintenance/apply_rule_retarget.py --apply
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
    extract_article_no,
    extract_regulation_name,
    normalize,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="规则改指（替换错误法源）")
    parser.add_argument("--decisions", default="data/audits/rule_retarget_decisions.json")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--out", default="data/audits/rule_retarget_applied.json")
    args = parser.parse_args()

    payload = json.loads(Path(args.decisions).read_text(encoding="utf-8"))
    items = payload.get("items") or []
    if not items:
        print("[FAIL] 决策文件为空")
        return 2

    from src.infrastructure.database.mysql import SessionLocal, engine
    from src.models import Article, Regulation, Rule, RuleRegulationLink

    engine.logger.echo = False
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    db = SessionLocal()
    report = {"applied": args.apply, "changed": [], "errors": []}
    try:
        alias = build_alias_index(db.query(Regulation).all())
        art_idx = build_article_index(db.query(Article).all())

        for it in items:
            rid = int(it["rule_id"])
            rule = db.query(Rule).filter(Rule.id == rid).first()
            if rule is None:
                report["errors"].append({"rule_id": rid, "error": "rule not found"})
                continue

            reg_name = extract_regulation_name(it["new_citation"]) or ""
            art_no = extract_article_no(it["new_citation"])
            new_rid = alias.get(normalize(reg_name))
            new_aid = art_idx.get((new_rid, normalize(art_no))) if (new_rid and art_no) else None
            if new_rid is None:
                report["errors"].append({"rule_id": rid, "error": f"法规未解析:{reg_name}"})
                continue
            if art_no and new_aid is None:
                report["errors"].append({"rule_id": rid, "error": f"条款未解析:{art_no}"})
                continue

            content = dict(rule.rule_content or {})
            old = list(content.get("related_regulations") or [])
            kept = [c for c in old if it["drop_contains"] not in str(c)]
            new_list = kept + [it["new_citation"]]
            content["related_regulations"] = new_list
            rule.rule_content = content

            # 移除指向旧法规的关联行，再 upsert 新法规的行
            removed = 0
            for link in (
                db.query(RuleRegulationLink)
                .filter(RuleRegulationLink.rule_id == rid)
                .all()
            ):
                if link.regulation_id != new_rid:
                    db.delete(link)
                    removed += 1

            link = (
                db.query(RuleRegulationLink)
                .filter(
                    RuleRegulationLink.rule_id == rid,
                    RuleRegulationLink.regulation_id == new_rid,
                )
                .first()
            )
            if link is None:
                link = RuleRegulationLink(rule_id=rid, regulation_id=new_rid, source="retarget")
                db.add(link)
            link.article_id = new_aid
            link.citation = it["new_citation"]
            link.link_type = it.get("level", "direct")

            report["changed"].append(
                {
                    "rule_id": rid,
                    "rule_name": rule.rule_name,
                    "old_citations": old,
                    "new_citations": new_list,
                    "removed_links": removed,
                    "new_regulation_id": new_rid,
                    "new_article_id": new_aid,
                    "why": it.get("why"),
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

    print(f"== 规则改指（{'APPLY' if args.apply else 'DRY-RUN'}）==")
    print(f"  改 {len(report['changed'])} 条 / 错误 {len(report['errors'])}")
    for c in report["changed"]:
        print(f"  [{c['rule_id']}] {c['rule_name'][:20]:22s} -> {c['new_citations'][-1]}")
    for e in report["errors"]:
        print(f"  ! {e}")
    print(f"\n明细 {out}")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
