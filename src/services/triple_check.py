"""三要素校验闸：把"模型说了什么"与"材料里到底有什么"对齐（零 LLM）。
三个要素
--------
1. **span 自洽**：结论引用的原文，必须真的能在被审材料里找到。
2. **条款存在性**：结论引用的法规/条款，必须真的在法规库里存在。
3. **置信度重算**：最终置信度由前两项的结果**算出来**，不采信模型自报的数字。

为什么必须做这一步
------------------
模型幻觉在合规审查里有两种表现，破坏力完全不同：

- **编造原文**（材料里根本没有这句话）——最致命。复核人按这句话去改文案，改的是一个不存在的问题；
  对外一旦被引用，整份底稿的可信度归零。
- **编造依据**（结论对，但法规名或条号是编的）——次致命。结论可救，依据要重找。

两者的处置也不同：前者必须**丢弃**，后者只该**降级并标注**（结论本身可能仍成立）。
一刀切"全部丢弃"会误杀正确结论，一刀切"全部保留"等于没有闸门。

判定与处置
----------
| span | 依据 | 处置 | 置信度 |
|---|---|---|---|
| 精确命中 | 条款级 | 通过 | min(自报, 0.95) |
| 精确命中 | 仅法规级 | 降级 | min(自报, 0.75) |
| 精确命中 | 查不到 | 降级 | min(自报, 0.60) |
| 近似命中 | 条款级 | 降级 | min(自报, 0.65) |
| 近似命中 | 其他 | 降级 | min(自报, 0.40~0.50) |
| **找不到** | 任意 | **丢弃** | — |

"近似"指原文被轻微改写（同义替换、增删标点、插入个别字）——字符二元组覆盖率 ≥0.75 但整串不匹配。
阈值取 0.75 而不是更严的 0.9：短句里插一个字就能把覆盖率从 1.0 打到 0.75 以下，
太严会把"模型转述同一句话"判成编造。**丢弃只发生在覆盖率也达不到 0.75 时**，
即"这段话的用词与材料里的任何一处都对不上"——这才是编造的特征。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from src.services.regulation_alias import Resolution, resolve_citation

SPAN_EXACT = "exact"
SPAN_FUZZY = "fuzzy"
SPAN_MISSING = "missing"

FUZZY_BIGRAM_RATIO = 0.75
# 只对这些来源做闸：规则路的原文由引擎从文档切出，本来就自洽；
# 视觉层同样来自文档，但保留校验以防 OCR 拼接错位。
GATED_SOURCES = ("llm", "hybrid", "vlm")

# (span, 依据等级) → 置信度上限
_CONF_CAP = {
    (SPAN_EXACT, "resolved"): 0.95,
    (SPAN_EXACT, "reg_only"): 0.75,
    (SPAN_EXACT, "unresolved"): 0.60,
    (SPAN_FUZZY, "resolved"): 0.65,
    (SPAN_FUZZY, "reg_only"): 0.50,
    (SPAN_FUZZY, "unresolved"): 0.40,
}


def normalize(text: str | None) -> str:
    """比对面用的归一：NFKC + 去空白 + 去常见标点。

    去标点是必须的：PDF 抽取常在句中插入换行，模型复述时也不带原标点。
    不去标点会把"标点差异"误判成"编造原文"。
    """
    if not text:
        return ""
    body = unicodedata.normalize("NFKC", text)
    drop = set(" \t\r\n　，。；：、！？,.;:!?（）()【】[]“”\"'‘’…—-·")
    return "".join(ch for ch in body if ch not in drop)


def _bigrams(s: str) -> set[str]:
    return {s[i : i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}


def check_span(original: str | None, doc_text: str | None) -> str:
    """判定引用的原文在材料里的可定位程度。"""
    orig = normalize(original)
    doc = normalize(doc_text)
    if not orig:
        return SPAN_MISSING
    if not doc:
        return SPAN_MISSING
    if orig in doc:
        return SPAN_EXACT
    # 近似：原文的字符二元组有多少能在文档里找到（顺序不敏感，够用且便宜）
    grams = _bigrams(orig)
    if not grams:
        return SPAN_MISSING
    hit = sum(1 for g in grams if g in doc)
    return SPAN_FUZZY if hit / len(grams) >= FUZZY_BIGRAM_RATIO else SPAN_MISSING


@dataclass
class GateResult:
    verdict: str  # pass | downgrade | reject
    span: str
    basis: str
    confidence: float
    reason: str


@dataclass
class GateSummary:
    checked: int = 0
    passed: int = 0
    downgraded: int = 0
    rejected: int = 0
    skipped: str | None = None
    rejected_detail: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "checked": self.checked,
            "passed": self.passed,
            "downgraded": self.downgraded,
            "rejected": self.rejected,
            "skipped": self.skipped,
            "rejected_detail": self.rejected_detail[:20],
        }


def evaluate(
    original: str | None,
    regulation: str | None,
    declared_confidence: float,
    doc_text: str,
    alias_index: dict,
    article_index: dict,
) -> GateResult:
    """对单条结论跑三要素。纯函数，不碰 DB。"""
    span = check_span(original, doc_text)
    if span == SPAN_MISSING:
        return GateResult(
            verdict="reject",
            span=span,
            basis="unchecked",
            confidence=0.0,
            reason="引用原文在材料中定位不到（编造或跨文档串用）",
        )

    res: Resolution = (
        resolve_citation(regulation, alias_index, article_index)
        if regulation
        else Resolution(
            state="unresolved", regulation_id=None, article_id=None, reason="未引用法规"
        )
    )
    cap = _CONF_CAP.get((span, res.state), 0.40)
    conf = round(min(float(declared_confidence or 0.0), cap), 3)

    if span == SPAN_EXACT and res.state == "resolved":
        return GateResult("pass", span, res.state, conf, "原文可定位且依据到条款")
    parts = []
    if span == SPAN_FUZZY:
        parts.append("原文为近似引用")
    if res.state == "reg_only":
        parts.append("依据仅到法规级")
    elif res.state == "unresolved":
        parts.append("依据法规库查不到")
    return GateResult("downgrade", span, res.state, conf, "；".join(parts) or "降级")


def build_indices() -> tuple[dict, dict]:
    """从库里取法规/条款索引（107 部法规 / 2951 条款，内存字典，查询很快）。

    拿不到库（测试替身、DB 不可用）时返回空字典：闸门会退化为"依据一律 unresolved"，
    即把置信度压低但**不丢弃结论**——闸门失效不应等于审查失效。
    """
    try:
        from src.infrastructure.database.mysql import SessionLocal
        from src.models import Article, Regulation
        from src.services.regulation_alias import build_alias_index, build_article_index

        db = SessionLocal()
        try:
            return (
                build_alias_index(db.query(Regulation).all()),
                build_article_index(db.query(Article).all()),
            )
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - 索引不可用不该让审查挂掉
        return {}, {}


def apply_gate(
    findings: list[dict],
    doc_text: str,
    alias_index: dict,
    article_index: dict,
) -> tuple[list[dict], GateSummary]:
    """原地给 findings 打上 triple_check 并返回保留的结论。

    被丢弃的结论不静默消失：明细进 summary.rejected_detail，由调用方写进 stage_log。
    """
    summary = GateSummary()
    # 文档文本不可用 → **整闸跳过**，不据此丢弃任何结论。
    # 这条不是防御性代码，是原则：闸门的输入缺失属于系统故障，把故障变成"结论全丢"
    # 比漏检严重得多（2026-11-16：本条缺失导致 3 个既有用例把全部 llm 结论判成编造）。
    if not normalize(doc_text):
        summary.skipped = "文档文本不可用，三要素闸跳过（不丢弃任何结论）"
        for item in findings:
            if item.get("source") in GATED_SOURCES:
                item.setdefault(
                    "triple_check", {"verdict": "skipped", "reason": summary.skipped}
                )
        return findings, summary

    kept: list[dict] = []
    for item in findings:
        if item.get("source") not in GATED_SOURCES:
            kept.append(item)
            continue
        summary.checked += 1
        result = evaluate(
            item.get("original_text"),
            item.get("regulation"),
            item.get("confidence", 0.7),
            doc_text,
            alias_index,
            article_index,
        )
        item["triple_check"] = {
            "verdict": result.verdict,
            "span": result.span,
            "basis": result.basis,
            "confidence_before": item.get("confidence"),
            "reason": result.reason,
        }
        if result.verdict == "reject":
            summary.rejected += 1
            summary.rejected_detail.append(
                {
                    "issue": (item.get("rule_name") or "")[:80],
                    "original_text": (item.get("original_text") or "")[:120],
                    "reason": result.reason,
                }
            )
            continue
        if result.verdict == "downgrade":
            summary.downgraded += 1
        else:
            summary.passed += 1
        item["confidence"] = result.confidence
        kept.append(item)
    return kept, summary
