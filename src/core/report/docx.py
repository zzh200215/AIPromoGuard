"""Word 报告渲染（python-docx），供监管报送/合规留档直接编辑。

结构与 markdown.py 同构：任务信息 / 审查摘要（含人工复核结论） / 违规明细 /
相关法规（结构化优先） / 关联处罚案例 / 待人工核验清单 / 版本变更对照。
中文字体设置 eastAsia，避免 Word 里中文回退成宋体以外的默认字形。
"""

from typing import Any

from src.core.report.markdown import (
    _CITE_LABEL,
    _HUMAN_LABEL,
    _RISK_LABEL,
    _SOURCE_LABEL,
    _reg_label,
)

_EASTASIA_FONT = "微软雅黑"


def _human_text(v: dict) -> str:
    status = v.get("human_status")
    if not status:
        return "—"
    if status == "confirmed" and v.get("human_auto_confirmed"):
        return "已确认（自动）"
    return _HUMAN_LABEL.get(status, status)


def render_docx(report: dict) -> bytes:
    """将结构化报告渲染为 docx 字节。"""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
    from docx.shared import Pt

    doc = Document()
    # 全局默认字体：中文用 eastAsia 声明，Word 才不会忽略
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), _EASTASIA_FONT)

    def heading(text: str, level: int = 1) -> None:
        h = doc.add_heading(text, level=level)
        for run in h.runs:
            run.font.name = "Calibri"
            run.element.rPr.rFonts.set(qn("w:eastAsia"), _EASTASIA_FONT)

    def para(text: str, size: int | None = None, bold: bool = False) -> None:
        p = doc.add_paragraph()
        run = p.add_run(text)
        if size:
            run.font.size = Pt(size)
        run.font.bold = bold
        run.font.name = "Calibri"
        run.element.rPr.rFonts.set(qn("w:eastAsia"), _EASTASIA_FONT)
        return p

    doc.add_heading("金融产品合规审查报告", level=0)
    para(
        f"文档：{_s(report.get('document_name'))}    "
        f"领域：{_s(report.get('domain')) or '未识别'}    "
        f"任务 ID：{report.get('task_id')}    生成时间：{_s(report.get('generated_at'))}",
        size=9,
    )

    # 一、审查摘要（含人工复核结论）
    heading("一、审查摘要")
    summary = report.get("summary", {})
    para(
        f"共发现 {summary.get('total_violations', 0)} 处潜在违规，其中高风险 "
        f"{summary.get('high_risk', 0)} 处、中风险 {summary.get('medium_risk', 0)} 处、"
        f"低风险 {summary.get('low_risk', 0)} 处。",
        bold=True,
    )
    if not report.get("llm_usage"):
        para("⚠️ 本次审查未调用 LLM 语义引擎（未配置 API Key 或已降级），结果仅来自规则引擎。")
    hr = report.get("human_review")
    if hr:
        para(
            f"人工复核：已确认 {hr.get('confirmed', 0)} 处、"
            f"剔除误报 {hr.get('false_positive', 0)} 处、"
            f"待复核 {hr.get('pending_confirm', 0)} 处"
            f"（含系统自动确认 {hr.get('auto_confirmed', 0)} 处）。"
        )
        para(
            f"剔除误报后，最终确认违规 {hr.get('final_total', 0)} 处"
            f"（高 {hr.get('final_high', 0)} / 中 {hr.get('final_medium', 0)} / "
            f"低 {hr.get('final_low', 0)}）。本报告已与最新人工复核结论同步。"
        )

    # AI 风险综述（review_copilot 生成后随报告落盘；结论变化后标记过期）
    ai = report.get("ai_summary")
    if isinstance(ai, dict) and ai.get("text"):
        stale_note = "（已过期，仅供参考）" if ai.get("stale") else ""
        para(f"AI 风险综述{stale_note}：{_s(ai['text'])}")
        para(
            f"（AI 生成，仅供参考 · 模型 {_s(ai.get('model'))} · {_s(ai.get('generated_at'))}）",
            size=9,
        )

    # 审核签发：报告的正式放行/驳回结论
    so = report.get("sign_off")
    if so:
        verdict = "✅ 同意放行" if so.get("decision") == "released" else "⛔ 驳回整改"
        sign_text = (
            f"审核签发：{verdict} — 签发人 {so.get('username', '—')} · {so.get('created_at', '—')}"
        )
        if so.get("note"):
            sign_text += f" · 意见：{so['note']}"
        para(sign_text, bold=True)

    # 二、违规明细（表格）
    heading("二、违规明细")
    violations = report.get("violations", [])
    if not violations:
        para("未发现明显违规表述。")
    else:
        headers = [
            "风险",
            "人工",
            "依据",
            "来源",
            "类型",
            "问题",
            "位置",
            "违规原文",
            "修改建议",
        ]
        table = doc.add_table(rows=1, cols=len(headers))
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, name in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.text = name
            for run in cell.paragraphs[0].runs:
                run.font.bold = True
                run.font.size = Pt(9)
        for v in violations:
            location = f"第{v.get('page') or '-'}页/第{v.get('paragraph') or '-'}段"
            source = _SOURCE_LABEL.get(v.get("source"), v.get("source"))
            # 语义命中 ≠ 字面命中：标出来，否则复核人会把"向量觉得像"当成确定结论
            if v.get("detector") == "semantic":
                source += "·语义疑似"
            if v.get("evidence_supported") is False:
                source += " ⚠️证据待核"
            row = table.add_row().cells
            values = [
                f"{_RISK_LABEL.get(v.get('risk_level'), v.get('risk_level'))}",
                _human_text(v),
                _CITE_LABEL.get(v.get("citation_level"), "—"),
                source,
                _s(v.get("type")) or "—",
                _s(v.get("rule_name") or v.get("description")),
                location,
                _s(v.get("original_text"))[:40],
                _s(v.get("suggestion")) or "—",
            ]
            for i, val in enumerate(values):
                row[i].text = val
                for run in row[i].paragraphs[0].runs:
                    run.font.size = Pt(9)

    # 三、相关法规（结构化引用优先，带文号）
    heading("三、相关法规")
    structured = [
        label for label in (_reg_label(r) for r in report.get("regulations") or []) if label
    ]
    related = structured or _collect_regulations(violations)
    if related:
        for reg in related:
            doc.add_paragraph(reg, style="List Bullet")
    else:
        para("无明确关联法规。")

    # 四、关联处罚案例
    heading("四、关联处罚案例")
    cases = _collect_cases(violations)
    if cases:
        for c in cases:
            para(
                f"{_s(c.get('case_name'))}（{_s(c.get('penalty_org'))}，"
                f"{_s(c.get('penalty_date'))}）相似度 {c.get('similarity', '-')} —— "
                f"{_s(c.get('penalty_result'))}",
            )
    else:
        para("知识图谱未匹配到关联处罚案例。")

    # 五、待人工核验清单
    heading("五、待人工核验清单")
    pending = report.get("pending_verification") or []
    if pending:
        para("以下各项自动核验未覆盖或需业务材料佐证，请人工确认后再对外发布结论：")
        for item in pending:
            location = f"第{item.get('page') or '-'}页/第{item.get('paragraph') or '-'}段"
            para(
                f"[{_RISK_LABEL.get(item.get('risk_level'), item.get('risk_level') or '—')}] "
                f"{_s(item.get('original_text'))[:60]} —— "
                f"{'；'.join(item.get('reasons') or [])}（{location}）",
            )
    else:
        para("无。本报告没有需要人工补充核验的存疑项。")

    diff = report.get("diff_changes") or []
    if diff:
        heading("附：版本变更对照")
        _LABEL = {"added": "新增", "removed": "删除", "modified": "修改"}
        for c in diff:
            marker = _LABEL.get(c.get("change_type"), c.get("change_type"))
            para(f"[{marker}] {_s(c.get('change_id'))}")
            if c.get("old_text"):
                para(f"  旧版：{_s(c.get('old_text'))[:100]}", size=9)
            if c.get("new_text"):
                para(f"  新版：{_s(c.get('new_text'))[:100]}", size=9)

    para("本报告由金融产品合规智能审查系统生成，结果供人工复核确认。", size=8)
    return _to_bytes(doc)


def _to_bytes(doc) -> bytes:
    import io

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _collect_regulations(violations: list[dict]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for v in violations:
        for reg in [v.get("regulation")] + list(v.get("related_regulations") or []):
            if reg and reg not in seen:
                seen.add(reg)
                result.append(reg)
    return result


def _collect_cases(violations: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for v in violations:
        for c in v.get("related_cases") or []:
            name = c.get("case_name")
            if name and (
                name not in seen or c.get("similarity", 0) > seen[name].get("similarity", 0)
            ):
                seen[name] = c
    return sorted(seen.values(), key=lambda x: x.get("similarity", 0), reverse=True)


def _s(text: Any) -> str:
    return str(text or "")
