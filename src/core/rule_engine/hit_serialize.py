"""RuleHit 的唯一序列化入口：规则路与 LLM 路的报告字段必须同口径。

这个文件存在的理由，是同一个 bug 犯了两次：

1) 2026-10-22——规则命中只写 `related_regulations`（"《法规》第X条" 列表），
   不写 `regulation`（"法规名 第X条"）。任何按 `regulation` 统计引用支撑率的
   口径，都会把规则检出当成"无依据"：同一份报告 38%/47% → 合并口径 81%/84%。
   修复落在 `rule_scan._hit_to_dict`，由 `tests/unit/test_rule_finding_shape.py` 锁住。

2) 2026-11——`scripts/evaluate/evaluate.py::_scan_rule_engine` 为了拿"精确 span"
   又自建了一套精简 dict，只剩 source/rule_name/original_text/window_text/
   confidence/位置。而 `scripts/evaluate/judge.py::judge_finding` 读的是
   type/issue/regulation/reason/severity —— 规则路上这五个全是空串。
   判分器 prompt 明写"举证责任在审查系统，拿不准判 false_positive"，
   于是 112 条规则检出被判 102 条误报，产出 `judge_precision=0.081`。
   旧文档据此以为"规则引擎在真实材料上只有 8% 精度"，实际上尺子根本没喂进证据。

结论：序列化只允许一个入口，评估脚本也必须走它。新增字段时改这里，不要改调用方。
"""

from __future__ import annotations

import re
from dataclasses import asdict

from src.core.rule_engine.engine import RuleHit

# 规则 DSL 无"违规性质"字段，按 severity 推导。
# 与 src/core/agents/nodes/conflict_resolve.py::_SEVERITY_TYPE_MAP 同口径；
# 那边是内联私有常量，这里导出为公共实现，后续应合并为一处。
SEVERITY_TYPE_MAP = {"high": "禁止性", "medium": "限制性", "low": "披露性"}

_ARTICLE_RE = re.compile(r"(第[一二三四五六七八九十百零〇0-9]+条)")


def severity_to_type(severity: str | None) -> str:
    """severity → 违规性质（禁止性/限制性/披露性）。未知值按限制性兜底。"""
    return SEVERITY_TYPE_MAP.get(str(severity or "").strip().lower(), "限制性")


def primary_regulation(related_regulations: list[str] | None) -> str:
    """从"《法规》第X条"列表取首条做主引用，去书名号、条号前留空格（对齐 LLM 侧格式）。"""
    for raw in related_regulations or []:
        text = str(raw).replace("《", "").replace("》", "").strip()
        if text:
            return _ARTICLE_RE.sub(r" \1", text, count=1).strip()
    return ""


def serialize_hit(hit: RuleHit) -> dict:
    """RuleHit → 报告/评估通用 dict。缺字段一律补默认值，不留给消费方判空。"""
    data = asdict(hit)
    regs = list(data.get("related_regulations") or [])
    data["related_regulations"] = regs

    # 主引用：键始终存在（空串也写），消费方不必判 None/缺键
    if not str(data.get("regulation") or "").strip():
        data["regulation"] = primary_regulation(regs)

    if not str(data.get("type") or "").strip():
        data["type"] = severity_to_type(data.get("severity"))

    if not str(data.get("issue") or "").strip():
        data["issue"] = data.get("description") or data.get("rule_name") or ""

    if not str(data.get("reason") or "").strip():
        data["reason"] = (
            f"命中规则「{data.get('rule_name', '')}」"
            f"（严重度 {data.get('severity', '')}，类型 {data.get('rule_type', '')}）"
        )

    return data
