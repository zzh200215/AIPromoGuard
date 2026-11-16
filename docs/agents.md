# Agent 与组件合约（Agent Registry）

本系统是**基于 LangGraph 的受控多 Agent 合规审查工作流**：专业审查 Agent 负责语义判断（生成者与验证者对抗协作），
确定性工具负责字面检测与溯源，协作控制节点负责路由、融合与人工交接。本文按五类组件
给出职责合约——每项组件明确七件事：负责什么/不负责什么、输入、可调用的工具、输出
Schema、何时交接、失败与降级、是否允许自动通过、用什么指标衡量。

> 分类原则：不以"是否叫 Agent"命名，而以"是否有独立任务、工具调用、结构化输出、
> 交接决定"四标准判定。确定性工具不包装成 Agent；业务闭环（影响中心）是工作流而非 Agent。

## 一、专业审查 Agent（LLM 驱动，有自主判断与工具调用）

### 语义审查 Agent（`llm_scan` 节点）

| 合约项 | 内容 |
|---|---|
| 职责边界 | 负责：变体化/语义化违规的识别（换说法的保本承诺、夸大宣传、适当性误导、披露缺失）；不负责：字面红线（规则引擎已覆盖）、产品设计与投资策略评价 |
| 输入 | 文档块（blocks）、召回法规条款（matched_articles，含文号/日期）、领域、同类材料判定先例（precedent_memory 召回注入，零 LLM 成本） |
| 工具 | 真 Function Calling：审查中主动调 `search_regulations` 查证再判定（成本护栏：调用次数上限）；深查通道（deep）升格为 4 工具箱——`search_regulations` / `search_penalty_cases`（真实罚单）/ `search_precedents`（判定先例）/ `get_document_context`（跨块取证），回合 6/调用 8 |
| 输出 Schema | `{type(禁止性/限制性/披露性), issue, original_text(原文摘录), regulation(法规名+条款号), reason, suggestion, severity, confidence}`；非法枚举/缺失关键字段自动丢弃（幻觉抑制） |
| 交接条件 | 输出经 conflict_resolve 与规则命中做 span 重叠：交叉命中→hybrid（升级高置信），单独命中→llm（"建议关注"） |
| 失败与降级 | LLM 无 Key/调用失败→空 findings 继续走规则路；模型 fallback 链；输出不合法自纠错重试一次；light 通道（零风险信号短文本）直接跳过 LLM 只走规则路 |
| 自动通过 | 不允许（纯 llm 一律进人工复核） |
| 评估指标 | Judge 结论判分精度 **95.7%**、span 口径召回 100%（71 例变体集）；基线对照见 [benchmark.md](benchmark.md) |

### 法规检索自评子流程（P3 Agentic RAG，可选 `workflow.agentic_retrieval`）

| 合约项 | 内容 |
|---|---|
| 职责边界 | 负责：判断召回条款对文档的覆盖充分性、生成监管术语化补检查询；不负责：直接判定违规 |
| 输入 | 文档全文、基础召回条款 |
| 工具 | 复用混合检索（自评产生的查询再走 RRF 融合） |
| 输出 Schema | `retrieval_meta = {rounds, queries[], added, sufficient, usage}` |
| 交接条件 | 补检结果与基础召回 RRF 融合后交回语义审查 |
| 失败与降级 | LLM 未配置/失败→保持基础召回；轮次/查询数/无新增三重护栏 |
| 自动通过 | 不适用（检索子流程） |
| 评估指标 | judge 检索相关性 48.7%（观察口径，未进门禁） |

### 独立验证 Agent（`verify` 节点，可选 `workflow.verifier`，缺省关）

生成-验证对偶的验证侧：与生成者（llm_scan）相互独立，在融合后、人工复核前
以质疑者视角对 LLM 单独命中做批量复核。人机协同从「人兜底一切 LLM 命中」
升级为「机器先自我验证、人只看分歧样本」。

| 合约项 | 内容 |
|---|---|
| 职责边界 | 负责：对 source=llm 的判定做独立复核（原文/判定/法规三者是否自洽、是否合规披露误报）；不负责：rule/hybrid（确定性/已交叉确认）与 vlm 通道 |
| 输入 | merged_findings 中 source=llm 的判定（上限 `verifier_max_findings`=20） |
| 工具 | 无外部工具——**单次批量调用**（全部判定一次 LLM 复核，每任务固定 +1 次调用，与监管打标同构，配额墙下可运转） |
| 输出 Schema | `verification_meta = {verified, upheld, downgraded, rejected_dropped, rejected_kept, failed, dropped[], prompt}`；逐条 `finding.verification = {verdict, confidence, reason}`（审计可溯） |
| 交接条件 | upheld→维持原判定；downgraded→confidence×0.8 保留人工可见；rejected 且验证置信度≥0.75→**剔除**（明细进 stage_log），低置信驳回按降级处理（宁少杀不错杀） |
| 失败与降级 | 功能关/LLM 未配置→节点直通；调用失败/输出不可解析→判定原样保留，failed 计数 |
| 自动通过 | 不适用（不改变自动确认语义，只做机器侧过滤与置信校准） |
| 评估指标 | stage_log 复核漏斗（验证 N/维持/降级/剔除）；行为层效果（人工负载下降幅度）待 llm-eval 真实数据 |

## 二、确定性工具（零 LLM，可解释可复现）

### 规则引擎（`rule_scan` 节点 + `src/core/rule_engine`）

| 合约项 | 内容 |
|---|---|
| 职责边界 | 负责：字面红线（禁用词/绝对化表述/适当性话术）的确定性检测；不负责：换说法的语义违规 |
| 输入 | 文档块、激活规则库（135 条：51 种子 + 26 挖掘 + 18 缺失型 + 40 语义） |
| 工具 | regex/keyword/semantic matcher + absence（全文缺失判定）+ 否定语境抑制 + 每规则阈值 |
| 输出 Schema | `RuleHit{rule_id, rule_name, matched_text, char_start/end, confidence, page/paragraph}` |
| 交接条件 | 命中→conflict_resolve（规则优先采信）；落库时经 `_citation_for_rule` 反查规则-法规关联表回填条款级溯源 |
| 失败与降级 | 非法 regex 预编译拦截（不入库）；规则库为空→空结果不阻塞 |
| 自动通过 | 允许（rule/hybrid 高置信自动确认，`confirmed_by=0`）——但 evidence_supported=False 的引用幻觉除外 |
| 评估指标 | 回归门禁 100%/1.4%（含 absence 与 semantic，2026-11-16 口径，gate 0.98/0.02）；逐规则隔离门禁（自证召回 100%+自身零误报）。**语义路在 `var_*` 19 案上把召回从 0% 拉到 35.7%**（阈值 0.70）；0.62 可达 71.4% 但合规句误报 39.8%，已放弃 |

### 证据核验关卡（`src/services/evidence`，零 LLM）

| 合约项 | 内容 |
|---|---|
| 职责边界 | 负责：核验 llm/hybrid 结论引用的法规是否真在召回条款中（含泛引检测）；不负责：核验规则路（其依据是规则-法规关联表的结构化溯源） |
| 输入 | finding 的 regulation 自由文本 + 召回条款列表 |
| 工具 | 书名号名匹配 + 子串退化匹配（确定性） |
| 输出 Schema | `evidence_supported ∈ {True, False, None}`（None=未引用/召回为空，不参与统计） |
| 交接条件 | False → Markdown 报告标"⚠️证据待核" + 强制人工复核（不参与自动确认） |
| 失败与降级 | 纯函数无失败路径 |
| 自动通过 | 只允许 True/None 参与；False 一律人工 |
| 评估指标 | 引用可支撑率 62.1%（judge 口径，71 例）——引用可能正确但不在召回上下文，故 False 的处置是人工复核而非直接丢弃 |

### 其他确定性工具

| 组件 | 职责 | 输出/指标 |
|---|---|---|
| 解析器（parsers：txt/docx/pdf/ocr） | 材料→文本块+位置 | 块结构；OCR 质量列入已知限制 |
| 影响分析（`src/core/impact/analysis`） | 新规→受影响规则定位+存量材料风险预扫打分 | 结构化影响评估；全程无 LLM 参与决策 |
| 判定先例记忆（`src/services/precedent_memory`） | 人工终态结论（confirmed/误报纠正，confirmed_by>0）沉淀为语义先例并召回注入 llm_scan 上下文 | `review_precedents` 表 + Chroma `legal_precedents`；三纪律：翻案覆盖/撤销删除/自动确认不沉淀；stage_log 记 `precedents` 注入数 |
| 执行强度分级（`classify._scan_intensity`） | 确定性复杂度打分：light（≤120 字且零风险信号词→只走规则引擎）/ standard / deep（`workflow.deep_scan` 开且长文多段→多工具深查） | `scan_intensity` 进 state、`channel` 进 stage_log；保义改写必含风险语言→变体集进不了 light（有测试钉死） |
| 提示注入防护（规则层） | 被审材料中的指令性文本（忽略要求/冒充系统/指示输出结论）按 general 域全局规则检出 | 高置信 high 风险进人工复核；历史评估语料 150+ 案例零误报（`test_injection_guard.py`） |

## 三、RAG 工具与子流程

| 组件 | 职责 | 工具/数据 | 输出 | 失败与降级 |
|---|---|---|---|---|
| 混合检索（`regulation_match`） | 条款级召回：语义+关键词 RRF 融合，生效法规优先，可选 rerank；**第四路同义扩展**（营销话术→监管术语映射，确定性零 LLM，`workflow.synonym_expansion`）——2026-10-24 诊断检索相关性 0.413 且缺失主题集中于核心监管主题，根因是口语与书面语零词面重叠（"稳赚"全库 0 命中）；机制验证：最差 5 例中 4 例正主条款进 Top-5 且主题锚定 | ChromaDB+fastembed / 规则匹配 / `MARKETING_SYNONYMS` 映射表（库内命中由测试守护） | `matched_articles[{article_id, regulation_name, article_no, content, status, 文号/发布/生效日期}]` | 混合失败→纯关键词回退；同义路失败静默跳过（不阻断） |
| 图谱召回（P2 GraphRAG，`graph_service`） | "违规模式→条款"多跳：规则引擎实扫命中的模式经条款级 VIOLATES 边展开为第三路 | Neo4j | 图谱条款列表（RRF 并入） | Neo4j 未启用/失败→跳过图谱路 |
| 处罚案例佐证（`risk_assess` → Neo4j） | 相似历史罚单检索 | Neo4j 案例网络 | `similar_cases[{case_name, penalty_org, similarity, ...}]` | 图谱未启用→无佐证不阻塞 |

### 问答 Copilot Agent（P3 工具化，`review_copilot._copilot_agent_answer`）

| 合约项 | 内容 |
|---|---|
| 职责边界 | 负责：面向复核员的任务级问答——查证法规原文、引用本任务违规清单/判定轨迹、检索处罚先例后给出带引用回答；不负责：审查判定本身（那是工作流的事）、合规改写（独立端点，嵌套 LLM 成本翻倍不进工具箱） |
| 输入 | 用户问题 + 任务上下文（报告违规清单 + 初始混合检索条款）+ 最近 10 轮会话历史（`copilot_messages`） |
| 工具 | 真 Function Calling 受限循环：`search_regulations`（命中进引用校验池）/ `get_task_results`（结构化违规清单）/ `get_result_trail`（单条轨迹，任务隔离）/ `search_penalty_cases`（真实罚单） |
| 输出 Schema | `{answer, refs[{regulation_id, name, article_no, quote}], tools_used}`——refs 的 regulation_id 必须来自初始召回 ∪ 工具命中，越池引用置空 |
| 交接条件 | 回答落 `copilot_messages`（失败不落，成对干净）；前端气泡展示"已查证 N 次" |
| 失败与降级 | 回合 4/调用 8 双护栏耗尽 → 回退一次无工具补全（保证有答案）；工具单次失败返回错误串不中断循环；LLM 未配置 503 显式报错 |
| 自动通过 | 不适用（问答不产生判定） |
| 评估指标 | 机制级单测（循环收敛/预算回退/任务隔离）；回答质量未做金标准校准（诚实口径） |

## 四、协作控制节点（编排层）

| 节点 | 职责 | 交接/分流 |
|---|---|---|
| `classify` | 领域识别（配置驱动关键词打分）+ 执行强度分级（确定性，零 LLM） | 条件路由到 banking/fund/insurance 子图，general 兜底；输出 scan_intensity（light/standard/deep） |
| `conflict_resolve` | 信任分级融合：rule 采信 / llm 建议关注 / hybrid 交叉确认；证据核验交接；**三要素闸**（span 回溯原文 + 条款存在性 + 置信度重算，`src/services/triple_check.py`）：编造原文丢弃、编造依据降级，结果落 `stage_log.detail.triple_check` | merged_findings → verify → human_review |
| `verify` | 独立验证关卡（可选，缺省关）：批量质疑式复核 LLM 单独命中，见「一」节 Agent 合约 | 三态应用后 → human_review |
| `human_review` | 人工复核关卡：`interrupt()` 暂停 + MySQL checkpoint 续跑；auto-confirm 分流（高置信 rule/hybrid 自动确认 `confirmed_by=0`，其余 pending） | 高风险/意见分歧/证据不可支撑→人工裁决；人可确认/驳回/翻案（全程审计留痕） |
| `risk_assess` | 风险定级打分卡（类型×来源×置信度，经验权重，已知限制） | 定级结果进报告与台账 |
| `report` | JSON/Markdown/PDF 报告生成落盘 | `evidence_supported=False` 在报告中可见 |

## 五、业务工作流（场景，非 Agent）

三条业务链对应 README 中三张架构图，各组件在链中的位置如下：

1. **发布前联合审查**（README 架构图）：classify 路由 → 混合检索+图谱召回（法规证据）→ 规则引擎 ∥ 语义审查并行 → 证据核验 → 信任分级融合 → 风险定级 → 人工复核关卡 → 报告。多视角意见（规则=字面模式、语义=变体话术、适当性=适配误导）在 conflict_resolve 汇合，冲突以 hybrid 升级与"建议关注"分级表达，最终由人工裁决。
2. **新法规影响分析**（README 影响中心图）：监管动态轮询 → 影响分析（确定性预扫打分）→ 人工确认影响范围 → 批量复审（复用联合审查链 + interrupt 关卡）→ 台账回写/整改清单。
3. **整改复测闭环**（README 影响中心图后半）：业务部门上传整改版（台账升版）→ 全链路复测（新增违规同样会被检出）→ 复测通过自动销项 → 规则 draft → publish 的版本管理。

## 六、评估口径总览

| 口径 | 工具 | 数字（2026-08-30） |
|---|---|---|
| 字面红线（规则路） | 回归门禁 + 逐规则隔离门禁 | 100% / 1.4%（gate 口径 0.98/0.02，含 18 条 absence + 40 条 semantic；2026-11-16） |
| 语义层（全链路 vs 裸 LLM） | baseline_compare | 召回 97.8% vs 97.2%，误报 1.0% vs 9.3% |
| 组件贡献 | ablation.py（71 例/170 标注点） | 三臂召回均 100%；规则路检出 728→179（纯 LLM）放大 4 倍；图谱路本集召回贡献 0（与规则路信息重叠，冗余兜底价值） |
| 结论语义判分 | judge.py | 判分精度 95.7%（303 true / 9 FP / 1 依据错误） |
| 引用可支撑 | evidence（生产内联）+ judge（观察） | **95.2%**（2026-10-22 生产口径，10 任务/166 条；同日上线结论级证据补检前为 51.8%，+43.4pt）；对抗集 judge 口径仍为 62.1%（71 例，held-out 极端样本）；False→人工复核不丢弃 |
| 人机协同 | review_adoption.py | 漏斗 841 结论/84 自动分流；采纳率待真实使用积累 |

## 七、成本归因与待核验清单

两类报告内建的可观测产物，均为确定性逻辑（零 LLM 消耗）：

- **成本归因**：LLM 客户端逐次采集 `resp.usage`，节点经 `state.llm_usage` reducer 累加（llm_scan 扫描 + agentic 检索两处计入），报告生成时按牌价表换算预估金额（`src/core/llm/pricing.py`，家族子串匹配，未收录模型只报 token）。用量与预估随报告 JSON/Markdown 落盘并持久化到 `review_tasks.llm_usage`（API TaskOut 同步暴露）——每次审查"花了多少 token、约多少钱"可追溯。
- **待人工核验清单**：报告第五节聚合机器无法闭环背书的存疑项——证据门禁判 False（引用法规未命中召回条款）、LLM/hybrid 无引用或召回为空（自动核验未覆盖）、适当性判定（需产品风险等级与目标客群材料佐证）。清单按风险降序，空时显式声明"无"，与复核队列（`pending_confirm`）互补：清单面向"补充证据/材料"，队列面向"确认/否决结论"。

## 八、审查策略 profile

同一引擎按使用场景切换复核强度（`src/core/profiles.py`，任务级选择，`review_tasks.profile` 持久化）：

- **strict（对外投放）**：自动确认关闭 + 人工复核关卡强制全量拦截（全局 HIL 关闭也拦、不限 severity/source），任何结论未经人工确认不得视为已定；
- **standard（常规，默认）**：完全跟随 configs/app.yaml，行为与既有任务一致；
- **loose（内部预检）**：跳过人工复核关卡，自动确认阈值放宽 0.85→0.6（仍限 rule/hybrid 来源），草稿/培训材料快速预检少打扰。

接线点：API TaskCreate.profile（非法值 400）→ review_service 按 profile 解析 HIL 走向与自动确认配置 → state.profile 进图（human_review 节点覆盖开关）→ 报告头部标注策略。
