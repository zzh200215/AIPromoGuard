"""法规别名解析与法源审计的契约。

锁住四件事：
1. **版本后缀可剥、法规名主体不可剥**——`广告法（2021年修正）` 要能和简称对上，
   但 `网络直播营销管理办法（试行）` 的"试行"是名字的一部分；
2. **别名撞名时拒绝解析**——宁可报 unresolved，也不能把 A 法规的条款挂给 B；
3. **没有条号不许猜**——只写法规名就是 reg_only，不能算 resolved；
4. **丢失原因可归因**——"法规对不上"和"缺条号"的修复动作完全不同。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.maintenance.rule_citation_audit import audit_rules  # noqa: E402
from src.services.regulation_alias import (  # noqa: E402
    alias_candidates,
    build_alias_index,
    build_article_index,
    extract_article_no,
    extract_regulation_name,
    normalize,
    resolve_citation,
    resolve_rule,
    strip_dispatch_prefix,
    strip_version_suffix,
)


def _reg(rid, name):
    return SimpleNamespace(id=rid, regulation_name=name)


def _art(aid, rid, no):
    return SimpleNamespace(id=aid, regulation_id=rid, article_no=no)


REGS = [
    _reg(12, "中华人民共和国广告法（2021年修正）"),
    _reg(4, "中华人民共和国保险法（2015年修正）"),
    _reg(5, "中华人民共和国证券投资基金法（2015年修正）"),
    _reg(369, "网络直播营销管理办法（试行）"),
    _reg(8, "保险销售行为管理办法"),
]
ARTS = [
    _art(1201, 12, "第九条"),
    _art(401, 4, "第十七条"),
    _art(501, 5, "第七十七条"),
    _art(801, 8, "第十三条"),
]
ALIAS = build_alias_index(REGS)
ART_IDX = build_article_index(ARTS)


# ---------- 归一化 ----------


def test_strip_version_suffix():
    assert strip_version_suffix("中华人民共和国广告法（2021年修正）") == "中华人民共和国广告法"
    assert strip_version_suffix("中华人民共和国保险法(2015年修正)") == "中华人民共和国保险法"


def test_strip_keeps_trial_suffix():
    """（试行）是法规名的一部分，剥掉会与其他办法撞名。"""
    assert strip_version_suffix("网络直播营销管理办法（试行）") == "网络直播营销管理办法（试行）"


def test_strip_dispatch_prefix():
    """库内存「关于印发X的通知」，规则引用「X」—— 实测 rule 844 就是这种形态。"""
    assert (
        strip_dispatch_prefix("关于印发商业银行负债质量管理办法的通知")
        == "商业银行负债质量管理办法"
    )
    assert strip_dispatch_prefix("商业银行负债质量管理办法") == "商业银行负债质量管理办法"


def test_alias_candidates_covers_both_shapes():
    cands = alias_candidates("关于印发商业银行负债质量管理办法的通知")
    assert normalize("商业银行负债质量管理办法") in cands
    assert normalize("关于印发商业银行负债质量管理办法的通知") in cands


def test_dispatch_alias_resolves_end_to_end():
    regs = [_reg(370, "关于印发商业银行负债质量管理办法的通知")]
    arts = [_art(37001, 370, "第二十四条")]
    res = resolve_citation(
        "《商业银行负债质量管理办法》第二十四条",
        build_alias_index(regs),
        build_article_index(arts),
    )
    assert (res.state, res.article_id) == ("resolved", 37001)


def test_extract_name_and_article():
    raw = "《中华人民共和国广告法》第九条"
    assert extract_regulation_name(raw) == "中华人民共和国广告法"
    assert extract_article_no(raw) == "第九条"


def test_missing_article_returns_none_not_guess():
    assert extract_article_no("《中华人民共和国广告法》") is None


# ---------- 别名解析（本次修复的核心） ----------


def test_short_name_resolves_against_versioned_full_name():
    """规则写简称、库存带版本后缀的全称 —— 这是 11 条 unresolved 的真因。"""
    res = resolve_citation("《中华人民共和国广告法》第九条", ALIAS, ART_IDX)
    assert (res.state, res.regulation_id, res.article_id) == ("resolved", 12, 1201)


def test_full_name_with_suffix_also_resolves():
    """规则里写全称带后缀（如 813 号规则）也能解析，别名是双向的。"""
    raw = "《中华人民共和国证券投资基金法（2015年修正）》第七十七条"
    res = resolve_citation(raw, ALIAS, ART_IDX)
    assert (res.state, res.regulation_id, res.article_id) == ("resolved", 5, 501)


def test_ambiguous_alias_is_refused():
    """两条法规剥完后缀同名 → 必须拒绝，不能随机挑一个。"""
    idx = build_alias_index(
        [_reg(1, "某管理办法（2020年修正）"), _reg(2, "某管理办法（2022年修正）")]
    )
    assert idx[normalize("某管理办法")] is None
    res = resolve_citation("《某管理办法》第三条", idx, {})
    assert res.state == "unresolved"
    assert res.reason == "reg_name_miss_or_ambiguous"


def test_reg_only_when_no_article_no():
    res = resolve_citation("《中华人民共和国广告法》", ALIAS, ART_IDX)
    assert (res.state, res.regulation_id, res.article_id) == ("reg_only", 12, None)
    assert res.reason == "no_article_no"


def test_reg_only_when_article_not_in_db():
    res = resolve_citation("《中华人民共和国广告法》第九十九条", ALIAS, ART_IDX)
    assert (res.state, res.article_id) == ("reg_only", None)
    assert res.reason == "article_no_miss"


def test_unresolved_when_regulation_truly_absent():
    res = resolve_citation("《某不存在的办法》第一条", ALIAS, ART_IDX)
    assert res.state == "unresolved"


def test_no_book_mark_is_unresolved():
    res = resolve_citation("中华人民共和国广告法 第九条", ALIAS, ART_IDX)
    assert (res.state, res.reason) == ("unresolved", "no_book_mark")


# ---------- 规则级聚合 ----------


def _rule(rid, cites, name="r"):
    return SimpleNamespace(
        id=rid, rule_name=name, domain="banking", rule_content={"related_regulations": cites}
    )


def test_best_citation_wins():
    """一条规则同时给了可解析与不可解析的引用，取可解析的那条。"""
    rules = [_rule(1, ["《某不存在的办法》第一条", "《中华人民共和国广告法》第九条"])]
    report = audit_rules(rules, ALIAS, ART_IDX, set())
    assert report["counts"]["resolved"] == 1


def test_resolve_rule_returns_best():
    rule = _rule(1, ["《中华人民共和国广告法》", "《中华人民共和国广告法》第九条"])
    state, res = resolve_rule(rule, ALIAS, ART_IDX)
    assert state == "resolved"
    assert res.article_id == 1201


def test_no_citation_and_no_link_is_unresolved():
    report = audit_rules([_rule(2, [])], ALIAS, ART_IDX, set())
    assert report["counts"]["unresolved"] == 1
    assert report["lost_reasons"]["no_citation_at_all"] == 1


def test_linked_rule_without_citation_is_link_only():
    report = audit_rules([_rule(3, [])], ALIAS, ART_IDX, {3})
    assert report["counts"]["link_only"] == 1


def test_two_rates_are_reported_separately():
    """条款级与法规级必须分开报：混用会把"只到法规级"说成"能追溯条款"。"""
    rules = [
        _rule(1, ["《中华人民共和国广告法》第九条"]),   # 条款级
        _rule(2, ["《中华人民共和国保险法》"]),        # 法规级
        _rule(3, ["《某不存在的办法》第一条"]),        # 未解析
        _rule(4, []),                                  # 未解析
    ]
    report = audit_rules(rules, ALIAS, ART_IDX, set())
    assert report["counts"] == {"resolved": 1, "reg_only": 1, "unresolved": 2, "link_only": 0}
    assert report["article_rate"] == pytest.approx(0.25, abs=1e-4)
    assert report["regulation_rate"] == pytest.approx(0.5, abs=1e-4)
