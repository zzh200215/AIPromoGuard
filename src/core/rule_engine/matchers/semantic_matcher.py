"""语义条件匹配（semantic）：识别"换了个说法"的同类违规。

为什么需要
----------
规则库只有 regex/keyword 时，引擎是**字面**的：营销话说成"稳赚不赔"能中，
说成"穿越牛熊、旱涝保收"就漏。2026-08 的 held-out 变体集上规则引擎召回 **0/14**，
这就是结构性上限，调参无解。

设计约束（三条都是刻意的）
--------------------------
1. **必须回传证据片段**：命中必须能定位到文档里的原文 span，否则丢弃。
   不允许"模型/向量觉得像"却没有出处的结论。
2. **置信度封顶 0.70**：低于 regex(0.95)/keyword(0.85)。语义相似不构成硬判定，
   在风险矩阵里只能落到"疑似"档，进不了"必改"。
3. **阈值可配、默认保守**：0.78。调低召回涨、误报也涨，必须用真实语料标定。

实现
----
按句子切块（中文标点），对每个句子算与 anchor 的余弦相似度。
句子级而不是段落级：段落里有一句违规、其余合规时，段落级会把整段标红。
embedding 走项目已有的 fastembed（bge-small-zh-v1.5，ONNX/CPU），零 GPU、零 API。
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache

from src.core.rule_engine.matchers.base import Matcher, MatchSpan
from src.utils.logger import get_logger

logger = get_logger(__name__)

# 中文断句：句号/分号/问叹号 + 换行。逗号不断——"稳健增值，稳赚不赔"是一句话。
_SENTENCE_SPLIT = re.compile(r"[^。；;！!？?\n]+[。；;！!？?]?")

DEFAULT_THRESHOLD = 0.78
CONFIDENCE_CAP = 0.70

# 披露语义词：命中句里出现这些，说明它在**履行**披露义务，不是在主张违规。
#
# 为什么必须有这一层（2026-11-14 实测）：embedding 衡量的是**主题相似度**，不是立场。
# "分红是不确定的" 与 "每年都能分红" 主题几乎重合，bge 相似度都在 0.7 上下，
# 单靠阈值无法分开——标定结果显示正负样本分布几乎完全重叠（阈值 0.60 时
# 正样本 18/19、负样本 11/12；阈值 0.75 时 2/19 vs 1/12），即阈值这个旋钮**无效**。
# 加上这条判据后，披露句被前置排除，剩下的才是"有主张、无披露"的疑似违规。
_DISCLOSURE_MARKERS = (
    "不预示", "不代表", "不保证", "不构成", "风险提示", "投资有风险", "谨慎",
    "风险等级", "详见", "责任免除", "除外责任", "不确定", "犹豫期", "如实告知",
    "请阅读", "以合同为准", "可能损失", "不保本", "非保本", "仅供参考", "过往业绩",
)


def is_disclosure_sentence(sentence: str) -> bool:
    return any(m in sentence for m in _DISCLOSURE_MARKERS)


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.findall(text or "") if s.strip()]


@lru_cache(maxsize=2048)
def _cached_embed_one(text: str) -> tuple[float, ...]:
    """单条文本的 embedding 缓存。

    命中缓存能省掉绝大部分开销：同一批 anchor 在一次扫描里会被反复用到，
    而文档块在 warm cache 场景（重审同一份材料）下也完全重复。
    """
    from src.infrastructure.embedding.factory import get_embedder

    vec = get_embedder().embed([text])[0]
    return tuple(vec)


def embed_one(text: str) -> tuple[float, ...]:
    return _cached_embed_one(text)


def cosine(a: tuple[float, ...] | list[float], b: tuple[float, ...] | list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class SemanticMatcher(Matcher):
    name = "semantic"
    confidence = CONFIDENCE_CAP

    # 模型不可用时的熔断（只告警一次，不刷屏）：
    # embedding 依赖模型文件，CI 或离线环境下可能加载失败。这条路径必须**静默降级**
    # 而不是让整份审查失败——语义规则少检几类，好过整个任务挂掉。
    _unavailable = False

    def __init__(self, embed_fn=None) -> None:
        # 注入点：单测用假 embedder，避免每次跑测试都加载 ONNX 模型
        self._embed = embed_fn or embed_one

    def _safe_embed(self, text: str):
        if SemanticMatcher._unavailable:
            return None
        try:
            return self._embed(text)
        except Exception as exc:  # noqa: BLE001 - 任何加载/推理失败都降级
            SemanticMatcher._unavailable = True
            logger.warning("语义条件不可用，已降级跳过（原因：%s）", str(exc)[:120])
            return None

    def match(self, text: str, condition: dict) -> list[MatchSpan]:
        # 支持两种写法：`anchor`（单条判定描述）与 `examples`（多条范例，取最大相似度）。
        # 实测范例比"抽象判定描述"更好用：bge 在"营销文案 ↔ 营销文案"之间的相似度
        # 显著高于"营销文案 ↔ 法律描述"，后者常落在阈值以下。
        targets = [str(e) for e in (condition.get("examples") or []) if str(e).strip()]
        anchor = str(condition.get("anchor") or "").strip()
        if anchor:
            targets.append(anchor)
        if not targets or not text:
            return []
        threshold = float(condition.get("threshold", DEFAULT_THRESHOLD))
        target_vecs = [v for v in (self._safe_embed(t) for t in targets) if v]
        if not target_vecs:
            return []

        spans: list[MatchSpan] = []
        cursor = 0
        for sentence in split_sentences(text):
            start = text.find(sentence, cursor)
            if start < 0:  # 理论上不会发生；保守跳过而不是猜位置
                continue
            cursor = start + len(sentence)
            if len(sentence) < 6:  # 过短句子语义不稳定（"风险低。"之类）
                continue
            if is_disclosure_sentence(sentence):
                # 披露句不是违规句：它在履行披露义务，不该被判成违规主张
                continue
            vec = self._safe_embed(sentence)
            if not vec:
                continue
            sim = max(cosine(v, vec) for v in target_vecs)
            if sim >= threshold:
                spans.append(MatchSpan(text=sentence, start=start, end=start + len(sentence)))
        return spans


def anchor_cache_key(anchor: str) -> str:
    return hashlib.sha256((anchor or "").encode("utf-8")).hexdigest()[:16]
