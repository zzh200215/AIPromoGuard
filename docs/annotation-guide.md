# 人工标注规范（P0-6 · 评估数据闭环）

> **定位**：把"系统检出的质量"与"系统漏检的质量"分开测量的操作规范。
> 复核确认测不了漏检——**漏检根本不进复核列表**；漏检只能靠独立标注。
> 回流工具：`scripts/evaluate/reflow_labels.py`（水位增量 + 指纹去重 + 混合任务拆正负，
> `registry.json` 单一事实源，产出 `full_cases.json` + `gate_cases.json` 双门禁，已接 eval-gate）。

## 0. 两套数据，不得混用（先读）

| 集 | 来源 | 能算什么 | 测不了什么 |
|---|---|---|---|
| **A 复核反馈集** | 系统检出项的人工判定（confirm / false_positive，`confirmed_by>0`） | 复核确认率、复核误报占比 | **召回**（漏检不在分母里） |
| **B 独立标注集** | 不看系统结果、通读材料独立标注的真值 | **真召回**（含漏检）、独立标注误报占比 | 复核动线质量 |

**指标术语拆分（对外表述按此，禁止混称）：**

| 术语 | 定义 | 数据来源 |
|---|---|---|
| 人工复核确认率 | 人工确认的检出 / 已复核检出总数 | A |
| 人工复核误报占比 | 人工判误报的检出 / 已复核检出总数 | A |
| 独立标注召回率 | 系统命中 / 人工独立标注真值（含漏检） | B |
| ~~用户采纳率~~ | 真实用户采用系统结果的比例 | **暂不统计**——没有真实用户就没有业务采纳率 |

## 1. 标注对象与顺序纪律

- **对象**：材料库 22 份真实材料（来源：监管官网/机构官网公开营销物料，清单见 `战例集.md` 与 `data/` 本地材料库）。
- **顺序不能反**：先做 **B 独立标注**（完全不看系统审查结果），再做 **A 复核**（逐条判定系统检出）。
  反过来会先入为主锚定系统结果，B 集就不再是独立真值。
- **诚实声明**：本标注为**单人标注**（无第二标注者）——无标注者间一致性（kappa）可算。
  缓解措施：判据写死成文（本文件）、争议案例单独留痕、后续引入第二标注者时可复算一致性。
  对外表述注明"单人标注、n=22"，召回率给实测读数不做总体推断。

## 2. B 独立标注：四类标注内容

对每份材料通读全文，产出四类记录：

1. **独立识别违规点**：不看系统结果，列出所有违规点。每条含：原文摘录（span，逐字）、违规类型
   （禁止性承诺 / 预期收益表述 / 风险披露缺失 / 适当性误导 / 夸大宣传 / 其他）。
2. **检出项判定**（A 集部分，做完 B 后再回来看系统结果）：对系统每条检出判定
   `confirm / false_positive / 存疑`，判定依据写一句话。存疑不硬判，单独列争议清单。
3. **违规族与依据条款**：每个违规点归入违规族，并给出依据条款（法规名 + 条款号）；
   **找不到依据的记"依据待查"，不硬编条款号**（宁缺毋错）。
4. **证据位置**：块/段落定位（paragraph 号或行号），保证可复核查证。

### 标注文件格式（与 `evaluate.py` 评估集同构，可直接进门禁评估）

```json
{
  "cases": [
    {
      "id": "ind_<材料名缩写>",
      "document_name": "<材料名>",
      "domain": "banking|fund|insurance",
      "text": "<材料全文>",
      "ground_truth": [
        {"text": "<违规原文 span>", "rule_name": "<违规族/条款>", "risk_level": "high|medium|low", "type": "禁止性|限制性|披露性"}
      ],
      "negative_ground_truth": ["<合规但容易被误报的表述 span>"],
      "notes": {"annotator": "single-annotator", "date": "2026-12-XX", "contested": ["<存疑项>"]}
    }
  ]
}
```

- 存放：`data/annotations/`（本地留档，不入公共仓库；如需公开先脱敏材料原文）。
- 命名：`independent_<批次>.json`；每份材料的标注记录与材料文件同名对应。
- `negative_ground_truth` 是 B 集质量的关键：**合规披露表述被系统命中即计误报**
  （与变体集口径一致，见 docs/evaluation.md FPR 口径注）。

## 3. A 复核回流操作动线

1. UI 复核一轮：对任务报告逐条结论标记 确认 / 误报（人工判定存进 `review_results.confirmed_by` /
   `false_positive`，系统自动确认不计入——口径 `confirmed_by>0` 且排除自动确认）。
2. 回流（跑一次吸收全部增量）：

   ```bash
   python scripts/evaluate/reflow_labels.py              # 水位增量 → registry → full/gate 双产出 → 末尾自跑门禁
   python scripts/evaluate/reflow_labels.py --dry-run    # 只看将吸收什么，不写文件
   ```

3. 提交回流产物（`registry.json` / `full_cases.json` / `gate_cases.json`）：
   **`gate_cases.json` 存在即被 `test_eval_gate.py` 优先用于 CI 门禁**——真实复核从此活在每次提交里。
4. 首次回流提示：当前 `registry.json` 是历史合成种子快照（50 案 `origin=synthetic`、0 条真实回流，
   2026-08 生成）。首次跑 reflow 会重新投影种子并吸收真实确认（`origin` 出现 `human` 血统），
   属预期行为，不是数据异常。

## 4. 标注完成后接 metrics.json

两套数据产出两个新条目（走 `--write` 链路，绑 commit/日期）：

| 条目 | 口径 | 成色 |
|---|---|---|
| `human_review_confirm_rate` | A 集：确认 / 已复核 | current（真实人工，但仅覆盖已检出项） |
| `independent_annotation_recall` | B 集：系统命中 / 独立真值（含漏检） | current（n=22，单人标注） |

验收对照（卡②）：①22 份独立标注完成留档（含单人标注声明）；②三数可算且不混用；
③gate_cases.json 进 CI 门禁；④real_cases.json 机制退役说明已写入 docs/evaluation.md。
