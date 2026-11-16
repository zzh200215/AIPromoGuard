"""补齐规则引到、但法规库缺的条款（按处罚决定书正文的引用文本入库）。

背景（2026-11-16）：补了 7 条"整族缺失"的规则后，条款级可追溯从 96.2% 掉到 94.4%——
新增规则引的法条库里没有。缺口 8 条规则，其中：
- `保险法 第一百一十六条`：法规在库（id=4），但这**一条**条款没入库；
- `人身保险销售误导行为认定指引`：整部法规不在库。

条款原文从哪来：不是自己编的，取自**监管决定书正文对法条的逐字引用**
（晋银保监罚决字〔2022〕37号），出处写在 provenance 里。

用法：
    python scripts/maintenance/add_cited_articles.py          # 只读预览
    python scripts/maintenance/add_cited_articles.py --apply
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.infrastructure.database.mysql import SessionLocal  # noqa: E402
from src.models import Article, Regulation  # noqa: E402

PROVENANCE = "引自 晋银保监罚决字〔2022〕37号 决定书正文对法条的逐字引用"

# 需要新增的法规（整体不在库）
NEW_REGULATIONS = [
    {
        "regulation_name": "人身保险销售误导行为认定指引",
        "regulation_no": "保监发〔2012〕87号",
        "issuer": "中国保险监督管理委员会",
        "domain": "insurance",
        "status": "effective",
    }
]

# 需要新增的条款：(法规名, 条号, 原文)
NEW_ARTICLES = [
    (
        "中华人民共和国保险法",
        "第一百一十六条",
        "保险公司及其工作人员在保险业务活动中不得有下列行为："
        "（一）欺骗投保人、被保险人或者受益人；（二）对投保人隐瞒与保险合同有关的重要情况；"
        "（三）阻碍投保人履行本法规定的如实告知义务，或者诱导其不履行本法规定的如实告知义务；"
        "（四）给予或者承诺给予投保人、被保险人、受益人保险合同约定以外的保险费回扣或者其他利益。",
    ),
    (
        "人身保险销售误导行为认定指引",
        "第六条",
        "人身保险公司、保险代理机构以及办理保险销售业务的人员，在人身保险业务活动中，"
        "不得有下列欺骗行为：（一）夸大保险责任或者保险产品收益。",
    ),
    (
        "人身保险销售误导行为认定指引",
        "第九条",
        "人身保险公司、保险代理机构以及办理保险销售业务的人员，在人身保险业务活动中，"
        "还不得有下列销售误导行为：（一）对保险产品的不确定利益承诺保证收益；"
        "（三）使用保险产品的分红率、结算利率等比率性指标，"
        "与银行存款利率、国债利率等其他金融产品收益率进行简单对比。",
    ),
]


def _find_regulation(db, name: str) -> Regulation | None:
    """按别名归一查找（库里存的是带「（2015年修正）」后缀的全称）。"""
    from src.services.regulation_alias import build_alias_index

    alias = build_alias_index(db.query(Regulation).all())
    rid = alias.get(name)
    return db.get(Regulation, rid) if rid else None


def main() -> None:
    apply = "--apply" in sys.argv
    db = SessionLocal()
    created_regs = created_arts = 0
    try:
        for spec in NEW_REGULATIONS:
            if _find_regulation(db, spec["regulation_name"]):
                print(f"  存在，跳过法规：{spec['regulation_name']}")
                continue
            print(f"  {'新增' if apply else '待增'}法规：{spec['regulation_name']}")
            if apply:
                db.add(Regulation(**spec))
                db.flush()
                created_regs += 1

        for reg_name, article_no, content in NEW_ARTICLES:
            reg = _find_regulation(db, reg_name)
            if reg is None:
                print(f"  ! 找不到法规，跳过条款：{reg_name} {article_no}")
                continue
            exists = (
                db.query(Article)
                .filter(Article.regulation_id == reg.id, Article.article_no == article_no)
                .first()
            )
            if exists:
                print(f"  存在，跳过条款：{reg_name} {article_no}")
                continue
            print(f"  {'新增' if apply else '待增'}条款：{reg_name} {article_no}")
            if apply:
                db.add(
                    Article(
                        regulation_id=reg.id,
                        article_no=article_no,
                        content=content,
                        # provenance 记在章节字段：Article 没有专门的来源列，
                        # 但审计要能回答"这条法条哪来的"，不能只留一句"补的"
                        chapter_no=PROVENANCE[:32],
                    )
                )
                db.flush()
                created_arts += 1

        if apply:
            db.commit()
        print(f"\n{'已写入' if apply else '预览'}：法规 {created_regs} 条 / 条款 {created_arts} 条")
        if not apply:
            print("（未加 --apply，未写库）")
    finally:
        db.close()


if __name__ == "__main__":
    main()
