"""规则法源可追溯率审计：`related_regulations` 能不能落到真实的 `articles` 行上。

为什么需要它
------------
「字段非空」不等于「有依据」，而「能解析」也不等于「有条款号」。历史口径用
"有/无 related_regulations"统计，得到"29/79 无依据"，容易被读成"规则是拍脑袋写的"。
按条款级解析后真相分三层（2026-11-14 实测）：

- 44 条能落到具体条款；
- 22 条只写法规名不写条号（依据不精确，可补）；
- 11 条"引用了不存在的法规"——实际是《广告法》《保险法》《证券投资基金法》在库里
  存成了带「（20XX年修正）」后缀的全称，规则用的是简称。**加别名后全部可解析**，
  详见 `src/services/regulation_alias.py`。

四类口径
--------
- resolved   ：法规名 + 条号都能落到 `articles` 行 —— **条款级可追溯**
- reg_only   ：法规对得上，条号缺失或对不上 —— **仅法规级可追溯**
- unresolved ：法规名对不上（或别名撞名）
- link_only  ：DSL 无引用，但 `rule_regulation_links` 有结构化记录

因此报告两个率，不要混用：
- `article_rate`    = (resolved + link_only) / total —— 能指到条款
- `regulation_rate` = (resolved + reg_only + link_only) / total —— 只到法规级

用法
----
    python scripts/maintenance/rule_citation_audit.py
    python scripts/maintenance/rule_citation_audit.py --strict-threshold 0.95
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.services.regulation_alias import (  # noqa: F401  (normalize/extract_* 对外保留)
    build_alias_index,
    build_article_index,
    extract_article_no,
    extract_regulation_name,
    normalize,
    resolve_rule,
    strip_version_suffix,
)

_ORDER = ("unresolved", "reg_only", "resolved")


def audit_rules(rules, alias_index, article_index, linked_rule_ids) -> dict:
    """对规则列表做审计（无 DB 依赖，便于单测）。"""
    buckets: dict[str, list[dict]] = {k: [] for k in (*_ORDER, "link_only")}
    lost: Counter = Counter()

    for rule in rules:
        row = {"rule_id": rule.id, "rule_name": rule.rule_name, "domain": rule.domain}
        state, res = resolve_rule(rule, alias_index, article_index)

        if state == "none":
            key = "link_only" if rule.id in linked_rule_ids else "unresolved"
            if key == "unresolved":
                lost["no_citation_at_all"] += 1
            buckets[key].append({**row, "citation": None})
            continue

        lost[res.reason] += 1
        buckets[state].append(
            {
                **row,
                "citation": (((rule.rule_content or {}).get("related_regulations")) or [None])[0],
                "regulation_id": res.regulation_id,
            }
        )

    total = len(rules) or 1
    counts = {k: len(v) for k, v in buckets.items()}
    article_level = counts["resolved"] + counts["link_only"]
    regulation_level = counts["resolved"] + counts["reg_only"] + counts["link_only"]

    return {
        "total": len(rules),
        "counts": counts,
        "article_traceable": article_level,
        "article_rate": round(article_level / total, 4),
        "regulation_traceable": regulation_level,
        "regulation_rate": round(regulation_level / total, 4),
        "resolved_rate": round(counts["resolved"] / total, 4),
        "lost_reasons": dict(lost),
        "gaps": {k: buckets[k][:20] for k in ("reg_only", "unresolved")},
    }


def _load_from_db():  # pragma: no cover - 需要真实 DB
    from src.infrastructure.database.mysql import SessionLocal, engine
    from src.models import Article, Regulation, Rule, RuleRegulationLink

    engine.logger.echo = False
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    db = SessionLocal()
    try:
        rules = db.query(Rule).filter(Rule.is_active == 1).all()
        alias_index = build_alias_index(db.query(Regulation).all())
        article_index = build_article_index(db.query(Article).all())
        linked = {lk.rule_id for lk in db.query(RuleRegulationLink).all()}
        return rules, alias_index, article_index, linked
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="规则法源可追溯率审计")
    parser.add_argument("--out", default="data/audits/rule_citation_audit.json")
    parser.add_argument(
        "--strict-threshold",
        type=float,
        default=None,
        help="条款级可追溯率低于此值时退出码 1（供 CI 使用）",
    )
    args = parser.parse_args()

    try:
        rules, alias_index, article_index, linked = _load_from_db()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 读取 DB 失败（{type(exc).__name__}: {exc}）")
        print("       先起 MySQL：docker compose up -d mysql")
        return 2

    report = audit_rules(rules, alias_index, article_index, linked)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    c = report["counts"]
    print("== 规则法源可追溯率 ==")
    print(f"在役规则 {report['total']}")
    print(f"  resolved   {c['resolved']:3d}  （条款级）")
    print(f"  reg_only   {c['reg_only']:3d}  （仅法规级：缺条号 / 条号不在库）")
    print(f"  unresolved {c['unresolved']:3d}  （法规名对不上或别名歧义）")
    print(f"  link_only  {c['link_only']:3d}")
    print()
    print(f"条款级可追溯 {report['article_traceable']:3d}  ({report['article_rate']:.1%})")
    print(f"法规级可追溯 {report['regulation_traceable']:3d}  ({report['regulation_rate']:.1%})")
    print(f"丢失原因     {report['lost_reasons']}")

    for key, title in (("unresolved", "法规名对不上/无书名号"), ("reg_only", "缺条号")):
        rows = report["gaps"][key]
        if rows:
            print(f"\n-- {title}（前 {min(8, len(rows))} 条）--")
            for r in rows[:8]:
                print(f"  [{r['rule_id']}] {r['rule_name']}  <-  {r['citation']}")

    print(f"\n明细已写入 {out}")

    if args.strict_threshold is not None and report["article_rate"] < args.strict_threshold:
        print(
            f"FAIL: 条款级可追溯率 {report['article_rate']:.1%} "
            f"< 阈值 {args.strict_threshold:.1%}"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
