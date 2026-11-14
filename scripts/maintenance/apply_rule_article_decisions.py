"""把 26 条缺条号规则的评审结论回填到规则库（可重跑、幂等、默认 dry-run）。

决策来源
--------
`data/audits/rule_article_review.md`（2026-11-14 人工评审表）：
- direct    8 条：条款原文直接禁止该行为
- indirect 15 条：只能落到"夸大/误导"等兜底条款，属间接依据
- pending   3 条：库里没有对应条款，**不硬挂**（硬挂会稀释依据密度）

硬挂 vs 不挂的取舍
------------------
一条规则挂错条款，比不挂更糟：报告的"依据"是这份底稿唯一的价值，
而"依据"错了读者无法自己发现。所以 pending 的 3 条宁可留空，并在输出里点名。

写库内容（每条约 2 处）
----------------------
1. `rules.rule_content.related_regulations` → 换成带条号的引用串（只替换该规则原本
   指向的那部法规，不追加新法规，除非决策表显式改指）；
2. `rule_regulation_links` → upsert 一行（rule_id, regulation_id, article_id,
   citation, link_type=direct/indirect, source=maintenance）。

用法
----
    python scripts/maintenance/apply_rule_article_decisions.py            # dry-run
    python scripts/maintenance/apply_rule_article_decisions.py --apply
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
    normalize,
)

# (rule_id, 新引用串, regulation_id 由名称解析, level)
# level: direct=直接依据 / indirect=间接依据 / pending=不挂
DECISIONS: list[tuple[int, str | None, str]] = [
    # ---- direct（条款原文直接禁止该行为）----
    (10, "《公开募集证券投资基金信息披露管理办法》第七条", "direct"),
    (16, "《保险销售行为管理办法》第十七条", "direct"),
    (18, "《保险销售行为管理办法》第十七条", "direct"),  # (五) 不得利用监管机构审核/备案程序
    (30, "《中华人民共和国广告法》第二十五条", "direct"),  # (二) 专业人士名义作推荐
    (31, "《商业银行理财业务监督管理办法》第二十六条", "direct"),  # banking 规则误引基金办法
    (37, "《中华人民共和国广告法》第二十五条", "direct"),
    (44, "《保险销售行为管理办法》第十七条", "direct"),
    (48, "《保险销售行为管理办法》第十七条", "direct"),
    # ---- indirect（只能落到兜底的"夸大/误导"条款）----
    (12, "《公开募集证券投资基金信息披露管理办法》第七条", "indirect"),
    (15, "《保险销售行为管理办法》第十七条", "indirect"),
    (17, "《保险销售行为管理办法》第十七条", "indirect"),  # 原文引保险法第十六条(如实告知)
    (21, "《保险销售行为管理办法》第十七条", "indirect"),
    (26, "《商业银行理财业务监督管理办法》第二十六条", "indirect"),
    (28, "《商业银行理财业务监督管理办法》第二十六条", "indirect"),
    (33, "《公开募集证券投资基金信息披露管理办法》第七条", "indirect"),
    (36, "《公开募集证券投资基金信息披露管理办法》第七条", "indirect"),
    (41, "《公开募集证券投资基金信息披露管理办法》第七条", "indirect"),
    (42, "《保险销售行为管理办法》第十七条", "indirect"),  # 原指第二十六条(免责提示)，文不对题
    (43, "《保险销售行为管理办法》第十七条", "indirect"),
    (45, "《保险销售行为管理办法》第二十五条", "indirect"),
    (46, "《保险销售行为管理办法》第十七条", "indirect"),
    (47, "《保险销售行为管理办法》第十七条", "indirect"),
    (51, "《保险销售行为管理办法》第十七条", "indirect"),
    # ---- pending（库里无对应条款，不硬挂）----
    (20, None, "pending"),  # 快速回本：第二十五条只要求披露现金价值，未禁止该表述
    (29, None, "pending"),  # 限量抢购：广告法仅入库 4 条，正确条款不在库
    (50, None, "pending"),  # 变更受益人：无对应禁令
]


def _parse(citation: str) -> tuple[str, str | None]:
    """'《X》第Y条' → (法规名, 条号)"""
    from src.services.regulation_alias import extract_article_no, extract_regulation_name

    return extract_regulation_name(citation) or "", extract_article_no(citation)


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 26 条规则的条款依据")
    parser.add_argument("--apply", action="store_true", help="真正写库")
    parser.add_argument("--out", default="data/audits/rule_article_backfill.json")
    args = parser.parse_args()

    from src.infrastructure.database.mysql import SessionLocal, engine
    from src.models import Article, Regulation, Rule, RuleRegulationLink

    engine.logger.echo = False
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    db = SessionLocal()
    report = {"applied": args.apply, "direct": [], "indirect": [], "pending": [], "errors": []}
    try:
        alias = build_alias_index(db.query(Regulation).all())
        art_idx = build_article_index(db.query(Article).all())

        for rule_id, citation, level in DECISIONS:
            rule = db.query(Rule).filter(Rule.id == rule_id).first()
            if rule is None:
                report["errors"].append({"rule_id": rule_id, "error": "rule not found"})
                continue

            if level == "pending":
                report["pending"].append(
                    {"rule_id": rule_id, "rule_name": rule.rule_name, "note": "无对应条款，不挂"}
                )
                continue

            reg_name, art_no = _parse(citation)
            rid = alias.get(normalize(reg_name))
            if rid is None:
                report["errors"].append({"rule_id": rule_id, "error": f"法规未解析:{reg_name}"})
                continue
            aid = art_idx.get((rid, normalize(art_no)))
            if aid is None:
                report["errors"].append(
                    {"rule_id": rule_id, "error": f"条款未解析:{reg_name}{art_no}"}
                )
                continue

            content = dict(rule.rule_content or {})
            old = list(content.get("related_regulations") or [])
            content["related_regulations"] = [citation]
            rule.rule_content = content

            link = (
                db.query(RuleRegulationLink)
                .filter(
                    RuleRegulationLink.rule_id == rule_id,
                    RuleRegulationLink.regulation_id == rid,
                )
                .first()
            )
            if link is None:
                link = RuleRegulationLink(rule_id=rule_id, regulation_id=rid, source="maintenance")
                db.add(link)
            link.article_id = aid
            link.citation = citation
            link.link_type = level

            report[level].append(
                {
                    "rule_id": rule_id,
                    "rule_name": rule.rule_name,
                    "old": old,
                    "new": citation,
                    "regulation_id": rid,
                    "article_id": aid,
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

    print(f"== 条款依据回填（{'APPLY' if args.apply else 'DRY-RUN'}）==")
    print(f"  direct   {len(report['direct'])}")
    print(f"  indirect {len(report['indirect'])}")
    print(f"  pending  {len(report['pending'])}（不挂条款）")
    print(f"  errors   {len(report['errors'])}")
    for e in report["errors"]:
        print(f"    ! {e}")
    for p in report["pending"]:
        print(f"    - [{p['rule_id']}] {p['rule_name']}")
    print(f"\n明细 {out}")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
