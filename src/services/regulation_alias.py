"""法规名称归一化与引用解析。

为什么需要
----------
规则库里写的是简称（《中华人民共和国广告法》第九条），法规库里存的是带版本后缀的
全称（`中华人民共和国广告法（2021年修正）`）。按字面比对全部落空，于是 11 条规则
被判成"引用了不存在的法规"——**实际这三部法规和它们被引的条款都在库里**。

2026-11 实测：79 条在役规则中 11 条因此被误判为 unresolved；修正后全部可解析。
这不是数据缺失，是匹配层缺失。往库里塞一份"不带后缀的重复法规"是错误修法——
会造成同一部法律两份记录，影响分析、引用支撑率、图谱边全部要跟着去重。

归一化规则
----------
只剥「（YYYY年修正）」这类**版本后缀**。`（试行）`、`（2026—2030年）` 等属于法规名
本身，不能剥。若剥完后两个法规撞名，**标记为歧义并拒绝自动解析**——宁可报错，
也不要把 A 法规的条款挂到 B 法规上。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NAME_RE = re.compile(r"《([^》]+)》")
_ARTICLE_RE = re.compile(r"(第[一二三四五六七八九十百零〇0-9]+条)")
# 仅匹配「（2015年修正）」「(2021年修正)」这类纯版本后缀
_VERSION_SUFFIX_RE = re.compile(r"[（(]\s*\d{4}\s*年\s*修正\s*[）)]\s*$")
# 印发类文号名：库里存「关于印发X的通知」，规则引用「X」。
# 实测例：rule 844 引《商业银行负债质量管理办法》，库内存
# 「关于印发商业银行负债质量管理办法的通知」(id=370)，其第二十四条正文与规则完全对应。
_DISPATCH_RE = re.compile(r"^关于\s*印发\s*(.+?)\s*的\s*通知\s*$")


def normalize(text: str | None) -> str:
    """去空白与书名号，用于跨来源比对（库里存的名字未必带书名号）。"""
    return re.sub(r"\s+", "", (text or "")).replace("《", "").replace("》", "")


def strip_version_suffix(name: str | None) -> str:
    """剥掉「（YYYY年修正）」版本后缀；`（试行）` 之类保留。"""
    return _VERSION_SUFFIX_RE.sub("", (name or "").strip()).strip()


def strip_dispatch_prefix(name: str | None) -> str:
    """把「关于印发X的通知」剥成「X」；不是这种形态就原样返回。"""
    m = _DISPATCH_RE.match((name or "").strip())
    return m.group(1).strip() if m else (name or "").strip()


def alias_candidates(name: str | None) -> set[str]:
    """一个法规名可被引用的全部归一化写法。

    只做两种**结构性**剥离（版本后缀、印发前缀），不做模糊匹配、不做同义词。
    任何可能撞名的结果都由 `build_alias_index` 判为歧义并拒绝解析。
    """
    base = (name or "").strip()
    if not base:
        return set()
    variants = {base}
    variants.add(strip_version_suffix(base))
    variants.add(strip_dispatch_prefix(base))
    variants.add(strip_version_suffix(strip_dispatch_prefix(base)))
    return {normalize(v) for v in variants if v}


def extract_regulation_name(raw: str | None) -> str | None:
    """从 "《商业银行理财业务监督管理办法》第二十六条" 取法规名。"""
    m = _NAME_RE.search(raw or "")
    return m.group(1).strip() if m else None


def extract_article_no(raw: str | None) -> str | None:
    """取条号（"第二十六条"）。没有就返回 None，不猜。"""
    m = _ARTICLE_RE.search(raw or "")
    return m.group(1) if m else None


def build_alias_index(regulations) -> dict[str, int | None]:
    """{归一化名称: regulation_id}，含"去版本后缀"的别名。

    撞名的键映射为 None（歧义，拒绝自动解析）。
    """
    index: dict[str, int | None] = {}
    for reg in regulations:
        for key in alias_candidates(reg.regulation_name):
            if key in index and index[key] != reg.id:
                index[key] = None
            else:
                index[key] = reg.id
    return index


def build_article_index(articles) -> dict[tuple[int, str], int]:
    """{(regulation_id, 归一化条号): article_id}"""
    return {
        (a.regulation_id, normalize(a.article_no)): a.id
        for a in articles
        if a.article_no
    }


@dataclass(frozen=True)
class Resolution:
    state: str  # resolved | reg_only | unresolved
    regulation_id: int | None
    article_id: int | None
    reason: str


_ORDER = ("unresolved", "reg_only", "resolved")


def better(a: str, b: str) -> str:
    return a if _ORDER.index(a) >= _ORDER.index(b) else b


def resolve_citation(raw: str, alias_index: dict, article_index: dict) -> Resolution:
    """单条引用串 → 解析结果。"""
    name = extract_regulation_name(raw)
    if name is None:
        return Resolution("unresolved", None, None, "no_book_mark")

    rid = alias_index.get(normalize(name))
    if rid is None:
        return Resolution("unresolved", None, None, "reg_name_miss_or_ambiguous")

    article_no = extract_article_no(raw)
    if article_no is None:
        return Resolution("reg_only", rid, None, "no_article_no")

    aid = article_index.get((rid, normalize(article_no)))
    if aid is None:
        return Resolution("reg_only", rid, None, "article_no_miss")

    return Resolution("resolved", rid, aid, "ok")


def resolve_rule(rule, alias_index: dict, article_index: dict) -> tuple[str, Resolution | None]:
    """一条规则的多条引用 → (最好的状态, 对应的解析结果)。

    取最好的一条：一条烂引用不能把整条规则拖成 unresolved。
    """
    cites = list(((rule.rule_content or {}).get("related_regulations")) or [])
    if not cites:
        return "none", None

    best_state, best_res = "unresolved", None
    for raw in cites:
        res = resolve_citation(str(raw), alias_index, article_index)
        if best_res is None or _ORDER.index(res.state) > _ORDER.index(best_state):
            best_state, best_res = res.state, res
    return best_state, best_res
