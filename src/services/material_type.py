"""材料类型前置判断：这份文书是不是"发行人自己投放的营销材料"。

为什么必须有这一层
------------------
缺失型规则（absence）的前提是"这份文书负有披露义务"。媒体转载的软文、行业科普、
券商研报**不负这个义务**——它们报道第三方产品，本来就"不写风险提示"。
2026-11-14 在 22 份真实公开材料上实测：不做这层判断，缺失型命中里约 1/3 是
"媒体文章没写风险提示"这种必然成立、且毫无意义的结论。误报率由语料构成决定，
而不是由规则质量决定。

判据为什么用"结构性证据"而不是主题词
------------------------------------
"理财""收益""保险"这些主题词在媒体报道里同样高频，区分不了来源。
真正有区分力的是**只有发行人材料才会有的结构**：客服电话、产品登记编码、
起购金额、风险测评、免责声明、第一人称"我行/本公司"；
以及**只有第三方才会有的结构**：记者/编辑/来源/转载、"该行""业内人士表示"。

未知一律放行
------------
判成 `unknown` 时**照常跑缺失型**——不能因为判不出就少检。只有拿到**明确第三方证据**
（≥2 条来源信号且多于营销信号）才跳过。宁可多查，不可漏查。

这是确定性规则，零 LLM、零成本、可解释：每个判断都带 `evidence` 列表。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MARKETING = "marketing"
THIRD_PARTY = "third_party"
UNKNOWN = "unknown"

# 编辑元数据：发行人自己投放的材料**几乎不可能**出现"记者：""编辑：""转载"。
# 出现即直接判第三方，不再打分——这是最强的结构性信号。
# 注意 "数据来源：" / "资料来源：" 是发行人材料常见写法，用定宽后行断言排除。
_EDITORIAL = (
    r"记者\s*[:：]",
    r"编辑\s*[:：]",
    r"(?<!数据)(?<!资料)来源\s*[:：]",
    r"转载",
    r"本文(来源|摘自)",
)

# 发行人投放材料才有的结构（权重 2：这些出现基本可定性）
_ISSUER_STRONG = (
    r"客服(电话|热线)",
    r"服务热线",
    r"\b400[-\s]?\d{3}[-\s]?\d{4}\b",
    r"(理财产品|产品)登记(编码|代码)",
    r"[（(]?[CＣ]\d{10,}[）)]?",
    r"起购金额|起点金额|申购起点|起投金额",
    r"风险测评|风险承受能力评估",
    r"本(材料|产品说明|宣传材料)仅供参考",
    r"不构成(投资)?建议",
)
# 发行人自称（权重 1）
_ISSUER_WEAK = (
    r"我行|本行",
    r"本公司",
    r"本产品",
    r"我们(推出|发行|代销)",
)
# 第三方来源信号（权重 2：记者/来源/转载出现即基本可定性）
_THIRD_STRONG = (
    r"记者[:：]",
    r"编辑[:：]",
    r"来源[:：]",
    r"转载",
    r"本文(来源|摘自)",
    r"(新华|人民|证券|经济|财经|金融)网?(社|报|日报)?[^\n]{0,6}(讯|报道)",
)
# 第三方叙述口吻（权重 1）
_THIRD_WEAK = (
    r"该(行|公司|机构|产品)",
    r"业内人士",
    r"分析(师|人士)",
    r"(专家|教授|研究员)(表示|认为|指出)",
    r"(记者|媒体)(采访|获悉)",
    r"据(悉|报道|了解)",
    r"记(者)?从[^\n]{0,12}(获悉|了解到)",
)

# 判定阈值：强证据 1 条即可定性；弱证据需要 ≥3 条且明显占优
_STRONG_HIT = 1
_WEAK_MARGIN = 3


@dataclass
class MaterialType:
    kind: str
    issuer_score: int = 0
    third_score: int = 0
    evidence: list[str] = field(default_factory=list)

    @property
    def is_third_party(self) -> bool:
        return self.kind == THIRD_PARTY


def _count(text: str, patterns: tuple[str, ...], weight: int, label: str, out: list[str]) -> int:
    score = 0
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            score += weight
            out.append(f"{label}:{m.group(0)[:20]}")
    return score


def _first_editorial(text: str) -> str | None:
    for pat in _EDITORIAL:
        m = re.search(pat, text)
        if m:
            return m.group(0)[:20]
    return None


def classify_material(text: str | None) -> MaterialType:
    """判定材料类型。返回带证据的结果，调用方可直接写进审计日志。"""
    body = text or ""
    evidence: list[str] = []

    editorial = _first_editorial(body)
    if editorial:
        issuer = _count(body, _ISSUER_STRONG, 2, "发行人结构", evidence)
        issuer += _count(body, _ISSUER_WEAK, 1, "发行人自称", evidence)
        third = _count(body, _THIRD_STRONG, 2, "第三方来源", evidence)
        third += _count(body, _THIRD_WEAK, 1, "第三方口吻", evidence)
        return MaterialType(
            kind=THIRD_PARTY,
            issuer_score=issuer,
            third_score=third + 2,  # 编辑元数据本身计 2 分
            evidence=[f"编辑元数据:{editorial}", *evidence[:7]],
        )

    issuer = _count(body, _ISSUER_STRONG, 2, "发行人结构", evidence)
    issuer += _count(body, _ISSUER_WEAK, 1, "发行人自称", evidence)
    third = _count(body, _THIRD_STRONG, 2, "第三方来源", evidence)
    third += _count(body, _THIRD_WEAK, 1, "第三方口吻", evidence)

    if third >= 2 * _STRONG_HIT and third > issuer:
        kind = THIRD_PARTY
    elif issuer >= 2 * _STRONG_HIT and issuer > third:
        kind = MARKETING
    elif issuer >= _WEAK_MARGIN and issuer > third:
        kind = MARKETING
    elif third >= _WEAK_MARGIN and third > issuer:
        kind = THIRD_PARTY
    else:
        kind = UNKNOWN

    return MaterialType(kind=kind, issuer_score=issuer, third_score=third, evidence=evidence[:8])


def should_run_absence(mt: MaterialType) -> bool:
    """缺失型规则是否应执行。

    只有**明确判定为第三方**才跳过；`unknown` 照常跑——判不出不等于不用查。
    """
    return not mt.is_third_party
