"""为"只写法规名不写条号"的规则生成候选条款（**只出建议，不写库**）。

背景
----
2026-11-14 实测：79 条在役规则中 26 条只写了法规名（如《保险销售行为管理办法》），
没有条号。选哪一条是**法律判断**，不能由字符串规则替人决定——一旦挂错条款，
报告的"依据"就是错的，而它恰好是这份底稿唯一的价值所在。

所以本脚本只做两件事：**排序**和**举证**。每条规则给出 Top-K 候选条款，并列出
"为什么认为它相关"（命中了哪些词）。人工确认后再用回填脚本入库（本脚本不写库）。

打分口径（可解释、无模型、零成本）
--------------------------------
1. 规则 DSL 里的触发词（keyword）命中条款正文 —— 权重最高；
2. 规则名去掉"禁止/不得/严禁"等谓词后的 2–4 字片段命中正文 —— 越长权重越高；
3. 规则 description 的片段命中 —— 权重最低。

不做语义向量：候选只需要"值得人看一眼"，不值得为它引入模型和不可解释性。

用法
----
    python scripts/maintenance/propose_rule_articles.py
    python scripts/maintenance/propose_rule_articles.py --top-k 3 --min-score 6
    python scripts/maintenance/propose_rule_articles.py --rule-id 15 --verbose
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.services.regulation_alias import (  # noqa: E402
    build_alias_index,
    build_article_index,
    resolve_rule,
)

# 谓词/虚词：去掉后才拿去做 n-gram，避免"禁止""不得"这类高频词制造假匹配
_STOP_PREFIX = re.compile(r"^(禁止|严禁|不得|限制|防止|杜绝|禁止性)")
_STOP_TERMS = frozenset(
    "禁止 严禁 不得 限制 防止 杜绝 使用 进行 宣传 表述 承诺 误导 相关 行为 规定 情形 方式".split()
)
_CN_RUN = re.compile(r"[\u4e00-\u9fa5]{2,}")
# 停用词不只是"不参与计分"，还要**切断**：否则「受益人误导」会切出「人误」这种碎片
# 去命中任何一个含"人""误"的条款（实测 rule 50 就靠这个拿到高分）。
_STOP_SPLIT = re.compile("|".join(sorted(_STOP_TERMS, key=len, reverse=True)))

_MIN_NGRAM = 2
_MAX_NGRAM = 4

# 规范性禁止语。禁止类规则的最佳文本依据，通常是**本身就在禁止**的那一条，
# 而不是仅仅"提到同一个名词"的条款（实测：rule 16「夸大保障范围」曾被排到
# 第二十五条——那条只是要求说明书披露保障范围，并非禁止夸大）。
_PROHIBITIVE_WORDS = ("不得", "严禁", "禁止", "不予")
_PROHIBITIVE_NAME_PREFIX = ("禁止", "严禁", "不得", "夸大", "保证", "承诺", "误导")
_PROHIBITIVE_BONUS = 8.0


def is_prohibition_rule(rule) -> bool:
    """这条规则是不是"禁止某行为"类。severity=high 或名字带禁止性谓词。"""
    name = (getattr(rule, "rule_name", "") or "").strip()
    if name.startswith(_PROHIBITIVE_NAME_PREFIX):
        return True
    return str(getattr(rule, "severity", "") or "").lower() == "high"


def _runs(text: str | None) -> list[str]:
    """按停用词切段后的连续汉字串。"""
    cleaned = _STOP_PREFIX.sub("", (text or "").strip())
    return _CN_RUN.findall(_STOP_SPLIT.sub("|", cleaned))


def _terms(text: str | None) -> list[str]:
    """把一段短文本拆成 2–4 字片段（切停用词、去重复）。"""
    out: set[str] = set()
    for run in _runs(text):
        for n in range(_MIN_NGRAM, _MAX_NGRAM + 1):
            for i in range(len(run) - n + 1):
                out.add(run[i : i + n])
    return sorted(out)


def non_overlapping_hits(source: str | None, target: str) -> list[str]:
    """在 target 里找 source 的**互不重叠**最长片段。

    为什么必须去重叠：`夸大保障范围` 会产出 保障 / 保障范 / 保障范围 / 范围 / 障范 …
    若逐条计分，同一句"保险产品说明应当包括保障范围"能被算 5 次，把一个只是
    **提到**该词的中性条款顶到第一，盖过真正写了"不得进行虚假或者夸大表述"的条款。
    实测就发生过（rule 16）。按最长优先、覆盖即占用，一个短语只计一次。
    """
    if not source or not target:
        return []
    hits: list[str] = []
    for run in _runs(source):
        covered = [False] * len(run)
        cands = []
        for n in range(_MAX_NGRAM, _MIN_NGRAM - 1, -1):
            for i in range(len(run) - n + 1):
                cands.append((n, i, run[i : i + n]))
        cands.sort(key=lambda x: -x[0])
        for n, i, term in cands:
            if any(covered[i : i + n]):
                continue
            if term in target:
                hits.append(term)
                for j in range(i, i + n):
                    covered[j] = True
    return hits


def _triggers(rule) -> list[str]:
    """规则 DSL 里的字面触发词（keyword 条件的 keywords；regex 模式里的汉字串）。"""
    content = getattr(rule, "rule_content", None) or {}
    out: set[str] = set()
    for cond in content.get("conditions") or []:
        for kw in cond.get("keywords") or []:
            kw = str(kw).strip()
            if 2 <= len(kw) <= 12:
                out.add(kw)
        pattern = cond.get("pattern")
        if pattern:
            # regex → 取其中的连续汉字，丢掉元字符
            for run in _CN_RUN.findall(str(pattern)):
                if 2 <= len(run) <= 8:
                    out.add(run)
    return sorted(out)


def score_article(rule, article_text: str) -> tuple[float, list[str]]:
    """返回 (分数, 命中证据)。分数只用于排序，不是概率。"""
    text = article_text or ""
    score = 0.0
    hits: list[str] = []

    for trig in _triggers(rule):
        if trig in text:
            score += 6.0 + len(trig)
            hits.append(f"触发词:{trig}")

    for term in non_overlapping_hits(getattr(rule, "rule_name", ""), text):
        score += 2.0 + len(term)
        hits.append(f"规则名:{term}")

    for term in non_overlapping_hits(getattr(rule, "description", ""), text):
        score += 1.0 + 0.5 * len(term)
        hits.append(f"描述:{term}")

    # 禁令对齐：禁止类规则优先落在本身就写着"不得/严禁/禁止"的条款上
    if is_prohibition_rule(rule) and any(w in text for w in _PROHIBITIVE_WORDS):
        score += _PROHIBITIVE_BONUS
        hits.append("规范性:禁止条款")

    # 命中太多短片段时容易虚高：按证据数做温和衰减
    if len(hits) > 12:
        score *= 0.85
    return round(score, 2), hits[:12]


def propose_for_rule(rule, articles, top_k: int = 3) -> list[dict]:
    """给一条规则在其法规的条款里排 Top-K。articles: [{article_id, article_no, content}]"""
    scored = []
    for art in articles:
        score, hits = score_article(rule, art.get("content"))
        if score > 0:
            scored.append(
                {
                    "article_id": art.get("article_id"),
                    "article_no": art.get("article_no"),
                    "score": score,
                    "evidence": hits,
                    "excerpt": (art.get("content") or "").strip()[:180],
                }
            )
    scored.sort(key=lambda x: (-x["score"], x["article_no"] or ""))
    out = scored[:top_k]
    if out:
        gap = out[0]["score"] - (out[1]["score"] if len(out) > 1 else 0)
        for i, cand in enumerate(out):
            lexical = [e for e in cand["evidence"] if not e.startswith("规范性")]
            cand["rank"] = i + 1
            cand["lexical_hits"] = len(lexical)
            # 只有一条"禁止条款"加成、没有任何词面依据的候选，必须报低置信——否则
            # 工具会替人制造"这条已经对上了"的错觉（实测 29/30/37/43/46/50 都是这种）。
            if i == 0 and lexical and gap >= 5:
                cand["confidence"] = "high"
            elif i == 0 and lexical:
                cand["confidence"] = "medium"
            else:
                cand["confidence"] = "low"
        out[0]["gap_to_next"] = round(gap, 2)
    return out


def _load():  # pragma: no cover - 需要真实 DB
    from src.infrastructure.database.mysql import SessionLocal, engine
    from src.models import Article, Regulation, Rule

    engine.logger.echo = False
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    db = SessionLocal()
    try:
        rules = db.query(Rule).filter(Rule.is_active == 1).all()
        regs = db.query(Regulation).all()
        alias_index = build_alias_index(regs)
        article_index = build_article_index(db.query(Article).all())
        by_reg: dict[int, list[dict]] = {}
        for a in db.query(Article).all():
            by_reg.setdefault(a.regulation_id, []).append(
                {"article_id": a.id, "article_no": a.article_no, "content": a.content}
            )
        return rules, alias_index, article_index, by_reg
    finally:
        db.close()


def _render_md(proposals: list[dict]) -> str:
    lines = ["# 规则条款候选（待人工确认，未入库）", ""]
    lines.append(f"共 {len(proposals)} 条规则需要补条号。以下候选由关键词匹配生成，**不是结论**。")
    lines.append("")
    for p in proposals:
        lines.append(f"## [{p['rule_id']}] {p['rule_name']}（{p['domain']}）")
        lines.append("")
        lines.append(f"现引用：`{p['citation']}`")
        lines.append("")
        if not p["candidates"]:
            lines.append("> 该法规下未匹配到任何条款，需人工指定。")
            lines.append("")
            continue
        lines.append("| # | 条号 | 分数 | 置信 | 命中证据 |")
        lines.append("|---|---|---|---|---|")
        for c in p["candidates"]:
            ev = "、".join(c["evidence"][:5])
            lines.append(
                f"| {c['rank']} | {c['article_no']} | {c['score']} | {c['confidence']} | {ev} |"
            )
        lines.append("")
        for c in p["candidates"][:2]:
            lines.append(f"- **{c['article_no']}**：{c['excerpt']}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成规则条款候选（不写库）")
    parser.add_argument("--out", default="data/audits/rule_article_proposals.json")
    parser.add_argument("--md", default="data/audits/rule_article_proposals.md")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--min-score", type=float, default=0.0)
    parser.add_argument("--rule-id", type=int, default=None)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    try:
        rules, alias_index, article_index, by_reg = _load()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] 读取 DB 失败（{type(exc).__name__}: {exc}）")
        return 2

    proposals = []
    for rule in rules:
        if args.rule_id is not None and rule.id != args.rule_id:
            continue
        state, res = resolve_rule(rule, alias_index, article_index)
        if state != "reg_only" or res is None or res.regulation_id is None:
            continue
        if res.reason != "no_article_no":
            continue  # 条号写错的情况另算，不在此建议范围
        cands = propose_for_rule(rule, by_reg.get(res.regulation_id, []), args.top_k)
        cands = [c for c in cands if c["score"] >= args.min_score]
        proposals.append(
            {
                "rule_id": rule.id,
                "rule_name": rule.rule_name,
                "domain": rule.domain,
                "citation": (((rule.rule_content or {}).get("related_regulations")) or [None])[0],
                "regulation_id": res.regulation_id,
                "candidates": cands,
            }
        )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(proposals, ensure_ascii=False, indent=2), encoding="utf-8")
    md = Path(args.md)
    md.write_text(_render_md(proposals), encoding="utf-8")

    print(f"== 条款候选生成（{len(proposals)} 条规则缺条号）==")
    high = sum(
        1 for p in proposals if p["candidates"] and p["candidates"][0]["confidence"] == "high"
    )
    none = sum(1 for p in proposals if not p["candidates"])
    print(f"  首选高置信 {high} 条 / 无候选 {none} 条 / 合计 {len(proposals)} 条")
    print(f"  JSON: {out}\n  人工评审稿: {md}")

    if args.verbose:
        for p in proposals:
            top = p["candidates"][0] if p["candidates"] else None
            tag = f"{top['article_no']}（{top['score']}）" if top else "无候选"
            print(f"  [{p['rule_id']:4d}] {p['rule_name'][:24]:26s} -> {tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
