"""RuleScanner 节点：加载 active 规则，按领域对文档块执行规则扫描。

W18：按 app.yaml rule_engine.min_confidence 过滤低置信命中，降低误报；
方向③调阈值杠杆：规则 rule_content.min_confidence 覆盖全局（只影响本规则）。
"""

from src.core.agents.state import ReviewState
from src.core.rule_engine import RuleHit, rule_scanner
from src.core.rule_engine.consistency import scan_consistency
from src.core.rule_engine.hit_serialize import serialize_hit
from src.core.rule_engine.pii_scan import scan_pii, scan_pii_from_spans
from src.infrastructure.database.mysql import SessionLocal
from src.models import Rule
from src.parsers.base import TextBlock
from src.services.material_type import classify_material, should_run_absence
from src.utils.config import settings


def _hit_to_dict(hit: RuleHit) -> dict:
    """规则命中 → 报告字段。

    序列化实现统一在 `src/core/rule_engine/hit_serialize.py`。这里曾经内联一套逻辑，
    后来 `scripts/evaluate/evaluate.py` 又复制了一套更精简的，结果判分器拿不到
    type/issue/regulation/reason（详见该模块 docstring 里的两次事故）。
    保留本函数名只是为了不打断既有调用方与测试。
    """
    return serialize_hit(hit)


def rule_scan(state: ReviewState) -> dict:
    db = SessionLocal()
    try:
        # 双保险：is_active 是运行期开关，status 是发布门禁，两者同时满足才参与扫描
        rules = (
            db.query(Rule).filter(Rule.is_active == 1, Rule.status == "active").all()
        )
    finally:
        db.close()

    blocks = [
        TextBlock(
            text=b["text"],
            page=b.get("page"),
            paragraph=b.get("paragraph"),
            heading=b.get("heading", False),
        )
        for b in state.get("blocks", [])
    ]
    hits = rule_scanner.scan(blocks, rules, domain=state.get("domain"))
    # 材料类型前置判断：缺失型规则的前提是"这份文书负有披露义务"。
    # 媒体转载/科普/研报报道第三方产品，本来就不写风险提示，对它们跑缺失型
    # 只会产出"必然成立且毫无意义"的结论（2026-11-14 在 22 份真实材料上实测）。
    # 只有**明确判定为第三方**才跳过；unknown 照常跑——判不出不等于不用查。
    material = classify_material("\n".join(b.text for b in blocks))
    if should_run_absence(material):
        hits = hits + rule_scanner.scan_document(blocks, rules, domain=state.get("domain"))
    # 内置 PII 检测（R1-1）：代码内置不可停用，材料含客户身份/联系方式一票命中；
    # 不受规则表/领域路由约束（与领域无关），confidence=1.0 不受 min_confidence 过滤
    # 方案 A：优先消费解析脱敏时采集的命中元数据（脱敏后文本正则扫不出 PII）；
    # 无元数据时（如历史 state / 单测直构）回退为对文本直接扫描
    mask_spans = state.get("mask_spans") or []
    if mask_spans:
        hits = hits + scan_pii_from_spans(mask_spans)
    else:
        hits = hits + scan_pii(blocks)
    # 内置勾稽检测（R2-2）：markdown 表格算术一致性（模板未识别的表静默跳过，
    # 零误报优先）；confidence=1.0 同样不过滤
    # 注意：上面的 blocks 已经是 TextBlock 列表，此处直接复用——
    # 曾误写为对 blocks 再做一次 dict→TextBlock 转换（b["text"]），
    # 导致任何非空文档的任务执行时 TypeError（'TextBlock' object is not subscriptable）。
    hits = hits + scan_consistency(blocks)

    # W18：过滤低于置信度阈值的命中（app.yaml rule_engine.min_confidence）
    min_conf = settings.app_config("rule_engine").get("min_confidence", 0.5)
    # 调阈值杠杆：rule_content.min_confidence 覆盖全局（精调后只抬本规则）
    per_rule = {
        r.id: float(r.rule_content.get("min_confidence"))
        for r in rules
        if (r.rule_content or {}).get("min_confidence") is not None
    }
    if min_conf > 0 or per_rule:
        hits = [
            h for h in hits
            if h.confidence >= per_rule.get(h.rule_id, min_conf)
        ]

    return {
        "rule_hits": [_hit_to_dict(h) for h in hits],
        # 材料类型随 state 落库，审计时能回答"为什么这份没跑缺失型"
        "material_type": {
            "kind": material.kind,
            "issuer_score": material.issuer_score,
            "third_score": material.third_score,
            "evidence": material.evidence,
            "absence_skipped": not should_run_absence(material),
        },
    }
