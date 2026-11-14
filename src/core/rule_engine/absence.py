"""缺失型检测（absence）：应有的披露项没有出现。

为什么必须与 regex/keyword 分开
-------------------------------
现有引擎是**逐块**匹配：每个 block 跑一遍规则，命中就出 hit。缺失型逻辑相反——
它需要"全文范围内某模式一次都没出现"，逐块评估会得到"这一块没有"这种错误结论。

为什么不做成纯 absence 规则
---------------------------
一条"文档里没有风险提示"的规则会在**每份**文档上命中，等于噪声。缺失型必须**有触发条件**：

    展示业绩 + 没写"过往业绩不预示未来表现"  → 才算"披露缺失"
    没有展示业绩                              → 不该报

所以本模块要求规则同时具备"存在型条件"（regex/keyword）与"缺失型条件"（absence），
且 operator 必须是 AND：

    {"operator": "AND",
     "conditions": [
       {"type": "regex",   "pattern": "近[一二三]年.{0,8}(收益|业绩|回报)"},
       {"type": "absence", "pattern": "过往业绩不预示未来表现", "scope": "document"}
     ]}

无存在型条件的 absence 规则会被**拒绝加载**（返回 None 并记原因），不允许它去污染结果。

scope
-----
- `document`：全文都不许出现（默认）
- `page`    ：逐页判定，任一页出现触发内容却没写披露项即命中

`section` 暂不支持（当前解析层没有章节模型），传了按 document 处理并在诊断里标注，
不静默当成分块。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.core.rule_engine.engine import ABSENCE_TYPE, RuleHit
from src.core.rule_engine.matchers.base import _is_negated
from src.parsers.base import TextBlock

DEFAULT_CONFIDENCE = 0.90  # 确定性存在性检查，但低于 regex(0.95)：它依赖窗口定义
_ANCHOR_WINDOW = 30
_ABSENCE_NEGATION_WINDOW = 12  # 比 keyword 的 8 宽：触发短语更长


@dataclass
class _Positioned:
    block: TextBlock
    start: int  # 该块在拼接文本中的起点


def _normalize(text: str) -> str:
    """NFKC 归一（全半角、兼容字符），与 RegexMatcher 同口径。"""
    import unicodedata

    return unicodedata.normalize("NFKC", text or "")


def _condition_pattern(cond: dict) -> str | None:
    """把 condition 归一成一个正则。

    regex 型直接用 pattern；keyword 型把关键词拼成 OR 分支。
    **2026-11-14 修**：此前只读 `pattern`，所以 keyword 型触发条件恒不命中——
    规则会被判成"触发条件未出现"而永不生效，且不报错。
    """
    pattern = cond.get("pattern")
    if pattern:
        return str(pattern)
    keywords = [str(k) for k in (cond.get("keywords") or []) if str(k).strip()]
    if not keywords:
        return None
    return "|".join(re.escape(k) for k in keywords)


def _presence_spans(cond: dict, text: str) -> list[re.Match]:
    """触发条件在 text 中的命中，**已剔除否定语境**。

    为什么必须过滤：真实语料里大量句子是在**否定**违规表述——
    "市场上不存在一劳永逸的'保本高收益'产品""不承诺保本保息"。
    不过滤的话，恰恰是写对了的那句话会被判成"出现保本表述"。
    2026-11-14 在 22 份真实材料上实测：不过滤时 DISC-GEN-01 的 4 条命中里有 3 条属于此类。

    复用 keyword matcher 的同一套否定词表与"不跨从句"规则（`base._is_negated`），
    窗口放宽到 12：缺失型规则的触发短语比单个关键词长，否定词离得更远。
    """
    pattern = _condition_pattern(cond)
    if not pattern:
        return []
    try:
        matches = list(re.finditer(pattern, text))
    except re.error:
        return []
    window = int(cond.get("negation_window", _ABSENCE_NEGATION_WINDOW))
    if window <= 0:
        return matches
    return [m for m in matches if not _is_negated(text, m.start(), window)]


def _absence_present(cond: dict, text: str) -> bool:
    """该缺失型条件要求"不许出现"的内容，是否出现了。

    支持 `patterns`（任一出现即视为已披露）与单个 `pattern`。
    注意：这里**不做否定过滤**——"已披露"的判定只看字面是否出现。
    """
    candidates = cond.get("patterns")
    if candidates:
        return any(
            re.search(str(p), text) for p in candidates if str(p).strip()
        )
    pattern = cond.get("pattern")
    return bool(pattern and re.search(str(pattern), text))


def evaluate_absence_rule(rule, blocks: list[TextBlock]) -> tuple[RuleHit | None, str | None]:
    """评估一条缺失型规则。

    返回 (hit, None) 或 (None, 跳过原因)。跳过原因用于诊断，不静默吞掉。
    """
    content = rule.rule_content or {}
    conditions = content.get("conditions") or []
    if str(content.get("operator", "OR")).upper() != "AND":
        return None, "absence 规则必须用 AND（否则缺失条件没有意义）"

    presence = [c for c in conditions if c.get("type") in ("regex", "keyword")]
    absences = [c for c in conditions if c.get("type") == ABSENCE_TYPE]
    if not presence:
        return None, "absence 规则缺少存在型触发条件，会命中一切文档"
    if not absences:
        return None, "没有 absence 条件"

    full_parts: list[str] = []
    positioned: list[_Positioned] = []
    cursor = 0
    for b in blocks:
        text = _normalize(b.text)
        positioned.append(_Positioned(block=b, start=cursor))
        full_parts.append(text)
        cursor += len(text) + 1  # +1 对应拼接的换行
    full_text = "\n".join(full_parts)

    # 存在型条件：全部（AND）都要命中。锚点取**最具体**的那个命中（匹配最长），
    # 而不是最早的那个——标题里常含"理财""收益"，按最早取会把锚点落在标题上，
    # 用户看到的是新闻标题而不是"需要配披露的那句数据"（2026-11-14 实测 12 条里有 8 条落到标题）。
    anchor_at: int | None = None
    anchor_len = 0
    for cond in presence:
        spans = _presence_spans(cond, full_text)
        if not spans:
            return None, "触发条件未出现"
        best = max(spans, key=lambda m: (m.end() - m.start(), -m.start()))
        width = best.end() - best.start()
        if width > anchor_len:
            anchor_len = width
            anchor_at = best.start()

    # 缺失型条件：按 scope 判定
    for cond in absences:
        scope = str(cond.get("scope") or "document").lower()
        if scope == "page":
            for pos in positioned:
                page_text = _normalize(pos.block.text)
                triggered = _presence_spans(presence[0], page_text)
                if triggered and not _absence_present(cond, page_text):
                    return _build_hit(rule, pos.block, 0, page_text), None
        if _absence_present(cond, full_text):
            return None, "缺失项已披露"

    if anchor_at is None:
        return None, "无锚点"

    block = _block_at(positioned, anchor_at)
    local = anchor_at - _offset_of(positioned, block)
    return _build_hit(rule, block, local, _normalize(block.text)), None


def _offset_of(positioned: list[_Positioned], block: TextBlock) -> int:
    for pos in positioned:
        if pos.block is block:
            return pos.start
    return 0


def _block_at(positioned: list[_Positioned], offset: int) -> TextBlock:
    chosen = positioned[0].block if positioned else TextBlock(text="", page=None, paragraph=None)
    for pos in positioned:
        if pos.start <= offset:
            chosen = pos.block
        else:
            break
    return chosen


def _build_hit(rule, block: TextBlock, local_start: int, text: str) -> RuleHit:
    start = max(0, min(local_start, len(text)))
    end = min(len(text), start + 1)
    window_start = max(0, start - _ANCHOR_WINDOW)
    window_end = min(len(text), start + _ANCHOR_WINDOW)
    content = rule.rule_content or {}
    return RuleHit(
        rule_id=rule.id,
        rule_name=rule.rule_name,
        domain=rule.domain,
        severity=rule.severity,
        rule_type=ABSENCE_TYPE,
        matched_text=text[window_start:window_end],
        char_start=start,
        char_end=end,
        page=block.page,
        paragraph=block.paragraph,
        confidence=float(content.get("confidence", DEFAULT_CONFIDENCE)),
        related_regulations=list(content.get("related_regulations") or []),
        description=rule.description,
    )
