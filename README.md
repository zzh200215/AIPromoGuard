# 金融营销材料智能合规审查与整改管理平台

[![ci](https://github.com/zzh200215/AIPromoGuard/actions/workflows/ci.yml/badge.svg)](https://github.com/zzh200215/AIPromoGuard/actions/workflows/ci.yml)
[![eval-gate](https://github.com/zzh200215/AIPromoGuard/actions/workflows/eval-gate.yml/badge.svg)](https://github.com/zzh200215/AIPromoGuard/actions/workflows/eval-gate.yml)

> **TL;DR (EN)**: A production-grade marketing-material compliance review platform for Chinese banking / fund / insurance products — dual-engine review (deterministic rule engine + LLM semantic engine, trust-tier fusion), LangGraph multi-agent workflow with `interrupt()` human-in-the-loop and MySQL checkpointing, and a **two-track evaluation discipline** (synthetic regression gate vs. clean held-out generalization) that is fully reproducible offline with zero LLM calls. 892 backend + 131 frontend tests in CI; every headline metric is traceable to [`data/eval/metrics.json`](data/eval/metrics.json) (commit + date + n + metric definition).

面向持牌金融机构（银行 / 基金 / 保险）的营销材料合规审查平台：产品海报、宣传册、产品说明书、公众号文章、官网与 App 页面、短视频脚本、销售话术在发布前由系统统一审查。六个审查维度——**禁止性表述 / 限制性表述 / 披露完整性 / 适当性匹配 / 证据核验（引用幻觉拦截）/ 敏感信息（PII 泄露检测）**——输出带**违规定位 / 风险等级 / 法规依据（文号 · 条款 · 发布/生效日期）/ 修改建议 / 历史处罚案例佐证**的结构化审查报告。

能力分三层组织：**核心层**——营销材料合规审查（双引擎 + 信任分级，见架构图）；**管理层**——人工复核 · 整改闭环 · 审查留痕（合规运营闭环）；**智能层**——Agentic RAG · 法规知识库 · 可溯源证据网络 · 规则数据飞轮 · 判定先例记忆。

人机协同定位（不是替代合规人员）：AI 负责高频初筛、法规检索与风险解释，合规人员负责最终判断、规则确认与整改审批。结论按证据强度分级呈现——规则命中 = 检测到预设风险模式，LLM 单独命中 = AI 疑似风险（标"建议关注"），进入人工复核并由复核人确认后才形成**已确认违规**的正式结论；每条结论的采纳/纠正全程留痕（审计可溯）。报告支持导出**监管取证证据包**（`GET /tasks/{id}/evidence-pack`：报告 + 结论生命周期 + 操作留痕，zip 内 manifest 记录各文件 SHA256，包自身可验证完整性，用于应对监管现场检查举证）。敏感信息维度为**代码内置检测**（身份证 GB11643 校验位 / 银行卡 Luhn / 手机号边界断言 / 邮箱 / 带标签微信号），不可停用，命中即高置信——身份与联系方式泄露是确定性红线，不走规则生命周期管理。

核心设计是**规则引擎 + LLM 语义引擎双引擎并行**：规则引擎确定性、可解释、零成本，负责字面红线；LLM 引擎（RAG 召回法规条款作上下文）负责换了说法的语义违规。融合策略为**信任分级**——规则命中直接采信，LLM 单独命中标"建议关注"进人工复核，双引擎交叉命中升级为高置信。全流程用 LangGraph 编排：classify 之后按领域**条件路由到 3 个独立领域子图**（banking/fund/insurance，多 Agent 分工），各子图内 `rule_scan ∥ llm_scan` 并行、`interrupt()` 人工复核关卡在共享汇合链；底层 LLM 支持**真 Function Calling**（审查时主动调 `search_regulations` 检索工具查证再判定，配成本护栏）。每层都有优雅降级（LLM 无 Key 跳过 / 模型 fallback / 检索回退 / 队列回退线程池）。

核心审查能力同时封装为**标准 MCP 工具**（`scan_text` / `search_regulations` / `review_text`，stdio 传输），Claude Desktop / 任意 MCP 客户端可直接调用，见 [docs/mcp.md](docs/mcp.md)。处罚案例库为**监管机构官方渠道抓取的真实罚单**（金监总局各监管局信息公开表 + 证监会行政处罚决定书，每条可溯源），见 `scripts/crawl/fetch_penalty_cases.py`。

## 效果与指标（单一源：[data/eval/metrics.json](data/eval/metrics.json)）

> 指标分两套口径，刻意区分"没有回归"与"真的泛化"——每个数字绑数据集 / n / 成色 / commit，逐条可在 metrics.json 追溯；完整基准见 [docs/benchmark.md](docs/benchmark.md)，口径细则见 [docs/evaluation.md](docs/evaluation.md)。
> "检出误报占比" = FP/(TP+FP)（未命中任何标注点的检出 / 检出总数），**非经典 FPR = FP/(FP+TN)**——span 匹配口径无 TN 空间。
> 泛化轨全部为**规则引擎 + 本地 fastembed（零 LLM）**：clone 后一条命令、离线秒级可复现。

| 轨道 | 指标 | 数值 | n | 成色 | 源报告 |
|---|---|---|---|---|---|
| 回归门禁轨 | 合成回归集（50 案 / 173 点，含缺失型）召回 | **100%**（检出误报占比 1.35%，gate 0.98 / 0.02） | 173 | regression | `regression_eval.json` |
| 泛化轨 | 新规落地 #3 保险销售办法——**唯一干净 held-out，T16 基准** | **57.1%** | 14 | clean | `regulator_phrases_holdout3_eval.json` |
| 泛化轨 | 跨语体语义 held-out（口语体）违规案命中 | **80%**（合规侧 0.2 误报/文档，命中全部来自语义规则） | 15+15 | partial | 840243c |
| 泛化轨 | 真实罚单原文语料主口径（in_scope+adjacent） | **57.9%**（in_scope 单列 50%） | 19 | sample_in | `penalty_quotes_eval.json` |
| 新规响应 | #1 网络营销办法 18 条（照缺口补四族后） | 94.4%（**纯样本内**；首日读数 66.7%） | 18 | sample_in | `regulator_phrases_eval.json` |
| 新规响应 | #2 理财销售办法 12 条 | 91.7%（**部分污染**：两族看过基线后补） | 12 | partial | `regulator_phrases_holdout2_eval.json` |
| 工程 | 结论引用可支撑率（2026-10-22 口径） | 95.2% | 166 | current | `citation_audit.json` |
| 工程 | 规则条款级可追溯 / 法规级 | 98.0% / 100% | 144 | current | docs/W1-验证结论.md |
| 工程 | 双 worker 吞吐（按模型分池，`--profile batch`） | ×2（1.5h 3 份 vs 串行 1.5 份） | — | current | 3e366da |

## 评估方法论：为什么敢把 57.1% 放在门面上

**双轨设计的动机**：合成回归集与规则库**构造对应**（每条规则都有对应标注案例）——它只能证明"没有退化"，不能证明泛化。泛化必须用系统从未见过的数据：监管处罚决定书逐字引用的违规语句、未编码进规则库的新规禁止条款、刻意绕开字面触发词的保义改写、口语化跨语体样本。

**三阶梯纪律与过拟合的可见代价**：

| 参考集 | 成色 | 补规则前 → 后 |
|---|---|---|
| #1 网络营销办法 18 条 | 补完即**纯样本内** | 66.7% → 94.4%（不再有泛化含义） |
| #2 理财销售办法 12 条 | **部分污染**（两族看过基线后补） | 58.3% → 91.7% |
| #3 保险销售办法 14 条 | **唯一干净 held-out** | 57.1%（本轮不补，动规则前须先造 #4） |

**94.4% 与 57.1% 之间的 37 个百分点，就是"照着漏检补规则"的过拟合代价**——只报样本内 94.4% 会得出"新规落地能自动覆盖九成"的错误结论，换一部新规就掉到五成七。所以对外口径一律标成色（clean / partial / sample_in），且 #3 的 6 条漏检刻意不补：补完就没有干净参考集了。

**撤回记录**：语义规则 var_* 召回曾报 71.4%（阈值 0.62）——该阈值在扩大的合规负样本上误报 39.8%，**主动撤回**，回落到 0.70 阈值下的 35.7%（span 口径），并沉淀标定纪律：负样本必须按"是否会被前置过滤器拦下"分开报，否则用 0 分母算精度（docs/W1-验证结论.md 结论 7）。

**引用纪律**：任何召回数字必须同时给数据集、样本量、口径与成色；全部指标单源 [data/eval/metrics.json](data/eval/metrics.json)（每条绑 commit + 日期 + n + 源报告），重跑评估（各脚本 `--write`，零 LLM 离线秒级）后 `python scripts/evaluate/build_metrics.py --markdown` 即可再生成本表。

<details>
<summary><strong>历史归档（qwen-plus 时代，2026-08，未在当前模型重测）</strong></summary>

| 基准 | 结果 | 绑定 |
|---|---|---|
| 19 案变体集（保义改写绕开全部字面规则） | 规则引擎 **0%** / 全链路 **100%**、检出误报占比 0%——双引擎必要性实证：规则认字面、LLM 补语义、披露白名单保证补召回不引入误报 | qwen-plus，2026-08-16 |
| 44 案引擎对照（89 标注点 + 25 合规负样本） | 全链路 **97.8% / 1.0%** vs 裸 LLM 97.2% / 9.3%；规则单独 84.3%，贡献 77% 检出（384/500）零 token | qwen-plus，2026-08-30 |
| 71 例消融 | full 100% / 0.1%；no_graph 100% / 0.1%（图谱路信息重叠，冗余兜底定位）；no_rule 100% / 0% | qwen-plus，2026-08-30 |
| LLM-as-a-Judge 结论判分精度 | 95.7%（313 条结论，observe-only，未人工校准） | qwen-plus，2026-08-30 |

以上在当前生产模型 deepseek-flash（原 deepseek-v4-flash，2026-11-28 网关改名）下的复测列入 `llm-eval`（需网关配额）；实验设计与复现命令见 docs/benchmark.md。另：judge 曾出的 0.081"精度"已作废——是判分器字段错配（空证据判分），不是引擎精度（docs/W1-验证结论.md 结论 2）。
</details>

## 架构

```mermaid
flowchart TD
    U["上传文档 PDF/Word/TXT/图片OCR"] --> P["解析 + 脱敏 + 切块"]
    P --> G["LangGraph 审查工作流"]
    G --> C["classify 领域识别<br/>（配置驱动关键词打分）"]
    C --> ROUTE{"条件路由<br/>多 Agent 子图分派"}
    ROUTE --> DS1["domain_banking 子图"]
    ROUTE --> DS2["domain_fund 子图"]
    ROUTE --> DS3["domain_insurance 子图"]
    ROUTE --> DG["domain_general 兜底"]
    DS1 --> M["regulation_match<br/>混合检索：语义 + 关键词 RRF 融合"]
    DS2 --> M
    DS3 --> M
    DG --> M
    M --> R["rule_scan 规则引擎<br/>DSL(regex/keyword)<br/>否定语境抑制"]
    M --> L["llm_scan LLM 语义审查<br/>真 Function Calling：主动调检索工具查证<br/>并发全块 + 幻觉抑制三重校验"]
    R --> F["conflict_resolve 信任分级融合<br/>rule 采信 / llm 建议关注 / hybrid 交叉确认"]
    L --> F
    F --> V["verify 独立复核（可选 workflow.verifier）<br/>批量质疑式验证 LLM 单独命中：维持/降级/剔除"]
    V --> H["human_review 人工复核关卡（可选）<br/>interrupt() 暂停 + checkpoint 续跑"]
    H --> K["risk_assess 风险定级<br/>+ Neo4j 相似处罚案例佐证（可选）"]
    K --> REP["report 报告生成<br/>JSON + Markdown + PDF"]
```

各节点耗时进 `stage_log`（前端任务详情可见），LLM token 用量随报告落盘，可选接入 Langfuse 做 LLM 调用链与成本观测。领域子图与共享汇合链复用同一 `ReviewState`，保证多 Agent 分工下结论仍可追踪、可复现、可审计。

## 合规运营闭环（法规影响中心）

审查报告只是起点，影响中心把"监管变化 → 材料整改 → 规则演进"串成完整运营闭环：

```mermaid
flowchart TD
    T1["监管新规（真实源轮询）"] --> AN["影响分析：规则预扫全部在用材料<br/>确定性风险打分：严重度/违规历史/罚单佐证"]
    T2["真实罚单库（官方渠道抓取）"] --> AN
    T2 --> MINE["罚单 LLM 规则挖掘 → draft 草稿<br/>不自动生效，人工确认后发布"]
    AN --> CF["人工确认影响范围<br/>沉淀规则-法规结构化关联"]
    CF --> BATCH["一键批量复审（高/中风险材料）<br/>双引擎 + interrupt 人工复核关卡"]
    BATCH --> SYNC["批次终态自动回写<br/>材料台账 + 整改清单（可导出 Excel）"]
    SYNC --> RM["整改决策（remediate/reject/done）"]
    RM --> RT["整改复测闭环：上传整改版（台账自动升版 v2）<br/>复测通过 → 原整改项自动关闭、台账回写 clean"]
    RT --> PUB["规则版本发布：draft → publish<br/>旧版本自动停用"]
    MINE --> PUB
```

- **确定性影响分析**：受影响规则定位（结构化关联优先 + 二元组分词兜底）+ 材料风险预扫打分，全程无 LLM 参与决策，结果可解释可复核
- **人工复核关卡贯穿闭环**：复审批次与整改复测共用 `interrupt()` 关卡，checkpoint 持久化在 MySQL——API/worker 重启后 `awaiting_review` 任务仍可续跑，崩溃遗留的 `running` 任务由启动钩子自动回收（中断点在人工复核的恢复挂起，其余置 failed 并同步批次计数）
- **违规结论可溯源**：落库时按规则反查规则-法规关联表回填 `regulation_id/article_id`（关联只到法规级时用条款文本重叠启发式定位），人工复核界面每条违规显示《法规名》条款依据
- **风险驾驶舱**：待分析情报 / 待确认评估 / 待整改项 / 台账合规状态一屏总览
- **一键演示**：`python scripts/demo/run_impact_demo.py` 八步全链路（分析→确认→复审→整改→复测闭环→规则发布），带 MySQL/向量库预检与 HIL 自动续跑

## 知识库数据飞轮（P1，2026-08-29）

知识库不再靠纯人工维护，而是一条**官方渠道抓取 → LLM 结构化 → 人工确认 → 规则挖掘 → 对抗验证**的自动化管道，全程可溯源：

```mermaid
flowchart LR
    A["官方源抓取 fetch_regulations.py<br/>gov.cn 检索API / 金监总局规章库JSON / 证监会规章库"] --> B["条款切分<br/>确定性锚点优先 + LLM 兜底"]
    B --> C["人工确认 review_regulations.py<br/>pending 草稿区 → 采纳 → regulations_crawled.json"]
    C --> D["入库导入（幂等 upsert）<br/>→ ChromaDB 向量化 → Neo4j 图谱"]
    D --> E["规则挖掘 mine_rules_from_regulations.py<br/>营销条款 → 规则候选（条款级溯源）"]
    E --> F["三重预校验<br/>regex 预编译 / 引擎冒烟（正例+确定性反例）/ 语义查重"]
    F --> G["draft 规则 → 人工审核 / 证据驱动激活"]
    G --> H["对抗验证 gen_variants.py<br/>LLM 生成保义改写样本 → 逐规则隔离门禁"]
    H -->|不达标自动退回 draft| G
    H -->|通过| I["variant_cases.json 扩充 + 回归门禁"]
```

**当前规模（2026-11-28 实测校准）**：法规 **114 部 / 2954 条款**（全部为官方渠道全文抓取 + 确定性切分；2026-10-19 单日新增 43 部 / 1557 条款——16 部央行规章（`fetch_pbc_regulations.py`）、27 部经 `fetch_regulations.py` 补抓的金监总局与证监会规章；2026-10-22 再补 5 部 / 105 条款（`backfill_from_url.py` 走情报里存的详情页 URL 直取，绕开索引匹配）；2026-11-16 补 1 部 / 3 条款——罚单决定书逐字引用的法条，`add_cited_articles.py`）、规则 **147 条激活 = 六个规则文件之和（51 手工 + 26 挖掘 + 18 缺失型披露 + 40 语义 B 库 + 7 + 5 补族，全部入库可复现；CI 种子配方同构）**、另 10 条 draft 仅存本地库、真实罚单 **128 条**（NFRA 台账 + CSRC 决定书，2026-10-19 补抓 59 条）、评估集：对抗集 44 案例（qwen 时代归档）+ 2026-11 held-out 四套（新规三阶梯 #1/#2/#3 + 语义跨语体）+ 罚单原文 25 条。

三层质量关卡：条款切分过条号连续性校验；规则过引擎级冒烟测试（LLM 正例必须命中、否定变体与内置合规语料必须不命中、与库内规则语义查重）；激活前必须通过逐规则隔离门禁（自证召回 100% + 自身零误报）且不破坏回归基准集（gate 口径 0.98/0.02）。不达标者自动退回 draft。

## 检索与评估升级（P2-P5，2026-08-29）

围绕"检索质量与评估自动化"的四个增量，全部带降级链路与离线单测（详见 docs/graphrag.md / docs/agentic-rag.md）：

- **P2 GraphRAG 条款级多跳检索**：`regulation_match` 新增图谱第三路——规则引擎实扫命中的违规模式（节点 id 即规则 id）经条款级 VIOLATES 边多跳展开为"条款级法规依据"，与语义/关键词两路 RRF 融合；挖掘规则的精确条款关联由此直达 LLM 审查上下文
- **P3 Agentic RAG（可选）**：LLM 自评召回条款对文档的覆盖充分性，不充分时生成监管术语化补检查询再检索融合；轮次/查询数/无新增收敛三重护栏，常规开销 = 每任务 1 次评估，`workflow.agentic_retrieval: true` 显式开启
- **P4 LLM-as-a-Judge**：`scripts/evaluate/judge.py` 对 full 引擎输出做语义判分（true_violation / false_positive / wrong_basis）+ 引用可支撑率（确定性幻觉检查）+ 检索相关性（RAGAS 式），弥补 span 口径对 LLM 改写文本的系统性低估；本地 observe-only，不进门禁
- **P5 LLM 精确匹配缓存（可选）**：MySQL 存储的响应缓存（prompt+模型+温度 完全一致才命中，TTL 30 天），任何存储异常按未命中降级；有意不采纳"语义相似度缓存"——合规判定对措辞极度敏感，拿正确性换成本不值得。管理 CLI：`python scripts/llm_cache.py --stats`

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | FastAPI + SQLAlchemy 2.0 + MySQL 8（JWT + RBAC + 审计日志） |
| Agent 编排 | LangGraph（领域条件路由 → 3 个独立审查子图多 Agent 分工 + 并行分支 reducer 合并 stage_log；`interrupt()` 人工复核关卡 + **自研 MySQL 持久化 checkpointer**（跨进程/跨重启恢复 + 孤儿任务自愈）；底层 LLM 真 Function Calling 工具查证） |
| MCP | 官方 Python SDK（FastMCP，stdio）：规则扫描 / 法规检索 / 双引擎审查三个工具 |
| LLM | OpenAI 兼容网关（当前接商汤日日新 Token Plan：`deepseek-flash` 文本【原 deepseek-v4-flash，2026-11-28 改名】 / `sensenova-6.8-flash-lite` 视觉；换供应商只改 `.env` 的 Key/Base/模型三行），`response_format=json_object` 结构化输出 + 真 Function Calling 工具查证 + 自纠错重试 + 限流退避重试 + 模型 fallback 链 |
| 检索 | ChromaDB + fastembed（`bge-small-zh-v1.5` 本地 ONNX），混合检索 RRF 融合 + 可选 bge-reranker |
| 知识图谱 | Neo4j（可选 profile，法规-条款-违规模式-处罚案例五元关联） |
| 异步任务 | 线程池（默认）/ Celery + Redis（可选，无 worker 自动回退） |
| 前端 | Vue 3 + Vite + TypeScript + Element Plus + Pinia |
| 可观测性 | Langfuse（可选，未配置 Key 时全链路 no-op） |
| 部署 | Docker Compose（默认 / queue / graph 三种 profile） |

## Quick Start

```bash
# 1. 环境变量（至少填 DASHSCOPE_API_KEY 才能启用 LLM 语义审查）
cp .env.example .env

# 2. 起基础设施 + API（默认 profile：mysql + redis + api，MySQL 映射宿主机 3307）
docker compose -f docker/docker-compose.yml up -d

# 3. 初始化数据（法规 / 规则 / 真实处罚案例 / 管理员，然后条款向量化入 ChromaDB）
python scripts/init_data/init_admin.py            # 默认 admin / admin123（RBAC 角色权限 + 管理员，幂等）
python scripts/init_data/import_regulations.py
python scripts/init_data/import_rules.py
python scripts/init_data/import_penalty_cases.py  # 真实罚单（库内累计 128 条，快照 38 条）
python scripts/init_data/import_rules.py --json scripts/init_data/rules_mined.json      # 26 条挖掘规则
python scripts/init_data/import_rules.py --json scripts/init_data/rules_disclosure.json # 18 条缺失型披露
python scripts/init_data/import_rules.py --json scripts/init_data/rules_semantic.json   # 40 条语义 B 库
python scripts/init_data/import_rules.py --json scripts/init_data/rules_gap_fill.json   # 7 条补族
python scripts/init_data/import_rules.py --json scripts/init_data/rules_gap_fill2.json  # 5 条补族（合计 147 条激活）
python scripts/init_data/index_articles.py
python scripts/init_data/index_cases.py

# 4. 可选能力
docker compose -f docker/docker-compose.yml --profile graph up -d neo4j   # 知识图谱
python scripts/init_data/import_graph.py --rebuild && python scripts/init_data/import_graph.py --penalty
docker compose -f docker/docker-compose.yml --profile queue up -d worker  # Celery 队列模式
python -m src.mcp_server.server                  # MCP server（stdio，接入见 docs/mcp.md）

# 5. 前端（开发模式）
cd frontend && npm install && npm run dev   # Vite proxy /api/v1 -> localhost:8000

# 仅调前端 UI（后端未就绪时）：起内置 mock API，任意账号密码可登录
cd frontend && node dev-mock.mjs            # 另开终端 npm run dev
# 本机 8000 被其它项目占用时：MOCK_PORT=8001 node dev-mock.mjs
#                              VITE_API_TARGET=http://127.0.0.1:8001 npm run dev
```

- API：`http://localhost:8000`，健康检查 `/api/v1/health`，交互式文档 `/docs`
- 单元测试：`pytest tests/ --basetemp=.pytest-tmp`（数据库不可用的用例自动 skip）
- 评估门禁：`bash scripts/evaluate/gate.sh`（详见 docs/evaluation.md）
- 真实罚单更新：`python scripts/crawl/fetch_penalty_cases.py`（金监总局/证监会官方渠道）
- 发布后内容巡检：`python scripts/poller/patrol_published.py`（与 poll_regulators 同构的定时 CLI，外部计划任务按周期调用，建议 7 天；`--dry-run` 看巡检计划；changed/gone 退出码 1 供计划任务告警）
- LLM-as-a-Judge 评估：`python scripts/evaluate/judge.py --limit 10`（需 API key，observe-only）
- LLM 缓存管理：`python scripts/llm_cache.py --stats`
- 影响中心一键演示：`python scripts/demo/run_impact_demo.py`（八步全链路，需 MySQL/向量库就绪，`--reindex` 可自动重建向量索引）

### staging 环境（PR 验证用）

与演示栈同机隔离部署——端口错开（mysql 3308 / api 8001 / web 8081）、容器名 `staging-` 前缀、独立数据卷与 `data_staging/` 数据目录。用途：**PR 合入后先在此冒烟，演示环境只在演示前定点同步**（只跑验证过的版本）。

```bash
python scripts/deploy/init_staging.py    # 幂等初始化：镜像检查 + chroma 快照 + 起栈 + 种子
python scripts/demo/smoke_staging.py     # 四断言冒烟：健康 / 登录 / 任务列表 / 前端+API 反代
python scripts/demo/smoke_demo_flow.py   # 八步演示动线冒烟（含证据包 SHA256 校验与整改闭环）——部署验收必跑
```

八步动线说明与脚本设计约定见 `docs/demo-flow.md`；**后续所有 PR 合入 staging 后必跑 `smoke_demo_flow.py`**。

镜像构建（含前端生产镜像）见 `scripts/deploy/init_staging.py` 输出的构建指引（ASCII 路径 workaround）；离线模型缓存注入见 `models_cache/README.md`。

## 目录结构

```
src/
├── api/                 # FastAPI：14 个路由 + JWT/RBAC 中间件 + 审计日志
├── core/
│   ├── agents/          # LangGraph：state / graph / runtime / 9 个节点（human_review + 可选 verifier）
│   ├── impact/          # 法规影响中心：影响分析（预扫打分）+ 罚单 LLM 规则挖掘
│   ├── rule_engine/     # 规则 DSL 引擎 + regex/keyword matcher + 否定语境抑制
│   ├── llm/             # QWEN 客户端（结构化输出/异步并发/降级链）+ Langfuse 埋点
│   └── report/          # 报告生成：JSON / Markdown / PDF
├── mcp_server/          # MCP server：审查能力封装为 stdio 工具（复用 workflow 节点）
├── services/            # 业务编排：审查/影响中心闭环/法规检索(RRF)/图谱/LLM 缓存/监管动态抓取
├── infrastructure/      # MySQL/Neo4j/ChromaDB/Embedding/Celery + LangGraph MySQL checkpointer
├── parsers/             # txt/docx/pdf/ocr/mineru(可选)+pdf_table(表格通道) + chunker
└── models/              # 14 张业务表 + 2 张 LangGraph checkpoint 表 ORM
scripts/
├── crawl/               # 真实数据爬虫：罚单 + 法规全文（watchlist 驱动）+ 法规规则挖掘
├── demo/                # 影响中心一键演示（八步全链路）+ 固定演示种子
├── evaluate/            # 评估集（回归/变体/挖掘对抗样本）+ 门禁 + 对抗样本生成 + Judge 判分
├── init_data/           # 法规/规则/案例导入 + 向量化 + 图谱构建 + 草稿人工确认 CLI
└── poller/              # 监管动态轮询（人行/金监总局/证监会真实源）
frontend/                # Vue3 前端（任务/知识库/图谱/影响中心/管理 20 个页面）
```

## 质量保障

- **单元 + 集成测试**：892 个用例（后端，2026-11-28 `pytest --collect-only` 实测；另前端 131 个 Vitest 用例，已进 CI）（规则引擎 / LangGraph 工作流与人工复核 / 领域路由 / LLM 输出校验与工具查证 / 检索融合 / 爬虫解析 / API 层 / MCP stdio 协议级集成 / 影响中心全链路与整改复测闭环 / MySQL checkpointer 原语与跨重启恢复 / 孤儿任务自愈），`pytest tests/ --basetemp=.pytest-tmp`
- **CI（GitHub Actions）**：ruff 静态检查 + 全量测试（MySQL service + **六文件规则种子**，与本地开发库同构）+ 前端 Vitest（131 用例）+ 生产构建；另有独立的规则引擎指标门禁 workflow（跌破召回/检出误报占比阈值即红）
- **评估门禁**：独立于单测的准确率评估（精确字符级 span 匹配），`--min-recall/--max-fpr` 退出码可接 CI
- **Prompt 注册表**：9 个系统 prompt 集中于 `configs/prompts/registry.yaml`（version + changelog 纪律由 CI 结构门禁 `test_prompt_registry.py` 强制，锚点防截断、调用方接线一致性防绕过），`llm_scan` 的 stage_log 记录 `review@版本号`——LLM 行为变更可溯源到具体 prompt 版本；LLM 引擎语义回归由 `llm-eval` workflow（held-out 变体集 + 指标门禁，配置 `DASHSCOPE_API_KEY` secret 后自动可用）守住
- **提示注入防护**：被审查材料是不可信输入——规则层新增 **general 域全局规则**「疑似提示注入指令」（`engine.py` 支持 general 规则跨 banking/fund/insurance 生效；注入企图命中即 high 风险进人工复核），prompt 层 `review@v2` 注入加固（文档内指令性内容一律视为待审数据而非指令，检出即输出提示注入 finding）；对抗集 `injection_cases.json` 8 案例（注入+真实违规双标注、良性对照防误报）由 `test_injection_guard.py` 全量守卫（含历史评估语料 150+ 案例零误报断言）
- **执行强度分级（第 4 批·收官）**：`classify` 确定性输出执行强度（零 LLM 成本）——`light`（短文本且零风险信号词 → 只走规则引擎，纯口号不烧配额；保义改写必含风险性语言、进不了轻量通道，变体集召回不受影响）/ `standard`（现状）/ `deep`（`workflow.deep_scan` 显式开启且长文多段触发 → **受限多工具 ReAct**：4 工具箱〔法规检索 · 真实罚单检索 · 判定先例检索 · `get_document_context` 跨块取证〕，回合 6/调用 8 预算升格，护栏沿用工具循环）——执行策略第一次随文档复杂度自适应，跨块取证让"发现 A 块收益承诺 → 主动调取 B 块风险提示核对"的披露完整性判断成为可能
- **Verifier 多智能体（生成-验证对偶）**：`conflict_resolve` 后新增独立验证节点（`verifier@v1`，缺省关 `workflow.verifier`）——对 LLM 单独命中（原全量进人工复核的部分）做**单次批量**独立复核（每任务 +1 次调用，与监管打标同构，配额友好）：upheld 维持 / downgraded 置信度 ×0.8 保留人工可见 / rejected 且验证置信度 ≥0.75 才剔除（宁少杀不错杀）；验证结论逐条写入 `finding.verification`（审计可溯），剔除明细进 stage_log；多智能体从静态领域分工升级为生成-验证协作，人机协同从「人兜底一切 LLM 命中」走向「机器先自我验证、人只看分歧样本」
- **判定先例记忆**：人工复核终态结论（confirmed / 误报纠正，`confirmed_by>0`）自动沉淀为语义可召回先例（`review_precedents` 表 + Chroma `legal_precedents` 集合，翻案覆盖、撤销删除、系统自动确认不沉淀——记忆始终等于最新人工判断）；`llm_scan` 对每个扫描单元召回 top-K 同类先例注入审查上下文（`review@v3`：误报先例提高输出门槛、确认先例提示真实风险模式，与法规冲突以法规为准），stage_log 记录 `precedents` 注入数——系统开始从人工纠正中学习；Copilot 同步升级多轮（会话历史落 `copilot_messages`、`GET /ai/tasks/{id}/ask-history` 恢复），测试向量写入经 autouse 夹具隔离不污染真实记忆
- **产品升级轮（P1/P2/P3）**：前端体验与 Agent 化补完——**SSE 实时推送**（Redis pub/sub 跨进程事件总线，任务状态/审查轨迹/批次进度/通知/判定变更五类事件，`useTaskPolling` 事件驱动+断线回退轮询，顶栏连接状态点）；**证据对照视图**（工作台三段主从：原文定位↔条款全文选中即加载↔相似罚单案例，报告数据按 result_id 桥接）；**HIL 人工复核决策卡**（awaiting_review 任务此前只能 API 推进，现在 UI 勾选驳回→续跑生成报告）+ 签发留痕横幅；**仪表盘合规态势三图 + 图谱力导向视图**（ECharts 按需注册，纸墨金铜色板与设计令牌同源）；**Copilot 工具化**（问答升级真 Function Calling 智能体：四工具受限循环〔法规检索·任务清单·判定轨迹·罚单案例〕，回合 4/调用 8 双护栏，越池引用置空，"已查证 N 次"行为可视化）——报告 PDF/Word/Zip 导出与 `/docs` API 文档为既有能力
- **数据卫生**：人工复核统计只计真实人工数据（排除系统自动确认，避免循环论证）；有标注集构建与数据事故的复盘记录（docs/evaluation.md）

## 已知限制（诚实清单）

- 知识库规模仍距生产差 1 个数量级：114 部法规 / 2954 条款 / 147 条激活规则 / 128 条罚单（数据飞轮已建成，扩规模是重复性劳动）
- **泛化上限已量化且暂未继续推**：新规落地干净覆盖 57.1%（held-out #3，T16 基准）——#1/#2 已被调优吃掉（纯样本内 / 部分污染），#3 的 6 条漏检刻意不补，动规则前须先造 held-out #4；罚单原文语料 57.9% 为**样本内**读数（规则照漏检补过），且决定书原文池已抽干，扩语料需换采买/新源路径
- **语义召回严重依赖数据集**：var_* 标定集 35.7%（span 口径）vs 跨语体口语集 80%——embedding 量的是主题相似度不是立场，报单一数字没有意义，引用必须带数据集与口径；40 条 examples 覆盖已知换皮方式，没见过的新话术仍漏
- **LLM 引擎的泛化对照停在 qwen 时代**：97.8%/1.0% vs 裸 LLM 的对照实验未在当前生产模型 deepseek-flash 重测（原名 deepseek-v4-flash，2026-11-28 改名；该对照实验测于 qwen-plus）（列入 llm-eval，需网关配额；judge 判分未经人工金标准校准且与被评模型同源）
- 法律类全文仍为节选（保险法/基金法等）：国家法律法规数据库已改版 SPA、检索 API 不可达，待接口恢复后补抓；11 部目标规章官方源未覆盖，记录于 watchlist 待人工兜底
- 挖掘规则激活采用"证据驱动自动激活"（--auto-activate：过对抗门禁即激活），人工可在规则库复核停用；7 条 draft 挖掘规则待人工审核
- Agentic RAG 与 LLM 缓存为显式开启（workflow.agentic_retrieval / workflow.llm_cache），Judge 为本地工具——三者均为成本护栏下的可选增强；judge 判分未经人工金标准校准且与被评模型同源，仅作观测不进门禁
- 向量库收敛为 ChromaDB 唯一实现（PR-8 清理历史预留的 Milvus 死分支：知识库扩容未在范围内、实现后无真实负载验证，属"为不存在的规模写代码"；当前 2954 条款规模 Chroma 无压力，扩展点需要时再引入——此决策若知识库上量可翻案）；`VECTOR_STORE_TYPE` 保留校验，非法值响亮报错而非静默降级
- 结构化法条溯源的覆盖度取决于规则-法规关联表：已关联的规则能落到具体条款，历史未关联规则仅有报告级文本引用（hybrid 检索的 related_regulations），启发式兜底只保证"最相关"而非"唯一正确"
- 影响中心的风险打分权重与复测闭环基于固定演示种子（10 材料 / 3 高 3 中 4 低）验证，未经真实合规团队数据校准
- 数据库外键已补齐（PR-7：9 张子表 / 21 条约束，强从属 CASCADE、弱引用 SET NULL、签发人 RESTRICT）——建约束前须先跑 `scripts/maintenance/orphan_cleanup.py --apply` 清孤儿行（审计留 `data/audits/`）；迁移幂等与约束生效由 `scripts/maintenance/fk_loop_check.py` 在临时库验证（upgrade→downgrade→upgrade + 真插数据抽查）；多态引用列（`review_batches.source_id`/`audit_logs.resource_id`/`product_materials.document_id`）不建外键；dev 库因历史 init SQL 与 ORM 建表并存存在 signed/unsigned 类型差（4 列），迁移按父列实际类型自动对齐（全新库为 no-op）
- 风险定级打分卡权重为经验值，未经真实数据校准
- 采纳率/翻案率的统计出口已建成（review_adoption.py + confirm 判定审计留痕），等待真实使用数据积累——测试期复核数据已按数据卫生约定清理，不用脚本数据冒充人工判断
- MinerU 深解析通道（`parser.mineru_enabled`，默认关）为可选增强：扫描件 PDF 全文解析 + 文字版 PDF 表格块补充（spike：表格 100% 还原、数字召回 96.2%、CPU ~0.2 页/s）；spike 同时发现其会静默漏检封面装饰区文本块，故文字版 PDF 主路永远走 pypdf 文本层、MinerU 只补不替，数字差异记互校日志；MinerU 补入块 page=None（报告定位显示"-"）
- 视觉层交叉篡改检测（R2-3 + PR-6 三分支分流）：VLM 关键数字读出（spike：关键数字 100%/零幻觉）与 OCR/文档数字集比对——`文字集有且相等`=一致；`同位置（context 锚点邻域）有数字但不等`=**一票 changed**（high/0.7，真篡改检出红线不降）；`文字集无此数字`=**降级"待人工核验"**（medium/0.45，最可能是 OCR 漏读小字数字，不再冒充确定性结论）。复核界面两路数字并排对照（图片读数 vs 文字材料读数/"未读到"），降级条目显式标"待人工核验"；单文档 unverified 占比 >50%（且 ≥3 条）时聚合为一条"整档核对"条目，避免 OCR 系统性漏读逐条轰炸；篡改类结论永不自动确认
- 勾稽规则引擎（R2-2）：消费 markdown 表格块——**文字版 PDF 由 pdfplumber 表格通道默认产出**（`parser.pdf_tables_enabled=true`，spike 预声明判据 10/10：data/spike_pdfplumber/report.json），扫描件走 MinerU 通道（同构块）；两通道均只补不替（主路 pypdf 文本块零变化）；表头语义映射为模板层（10 类典型演示表样本按引擎口径全覆盖：可算表映射命中、货基/保险表正确跳过、合并表头走转置兜底），LLM 辅助映射为后续增强；转置表（情景矩阵）仅支持跨位置收益率检查，不支持算术勾稽；边界：无框线靠空白分列的版式（多为排版噪声）不在表格通道目标内；模板库存在覆盖缺口（如"起购金额"未入 principal 模式 → 该类表按字段不足静默跳过，属零误报优先设计，补库随数据飞轮）
- 发布后监控（R3-1）v1：巡检对象为台账登记 `publish_url` 的**已授权自有渠道**（不做第三方爬取，微信公众号无官方 API 需人工粘贴兜底）；判定为双层——containment（批准版内容保留率，对网页导航/页脚噪声免疫）+ 关键数字缺失校验（R2-3 互校模式复用，数字被改一票判 changed）；changed 自动创建复审任务（created_by=None 系统发起，批准版文档为 diff 基线）
- 时效性告警（R3-2）：驾驶舱 overview 返回 `stale_materials`（规则停用/法规废止 → rule_regulation_link → 审查结果反向定位的在用材料清单）；`POST /impact/materials/stale/sync` 可将待更新材料写入系统整改清单（复用整改决策/复测/自动关闭链路），依据恢复时条目自动关闭
- 飞轮闭环（R4）已接线：①复核队列支持 `order=priority` 低置信×高风险优先排序（results API）；②judge 新增 `--export-golden`（人工复核结论沉淀金标准集，只取 confirmed_by>0 的真实人工判定）与 `--calibrate`（一致率 <85% 退出码 1 可接 CI）——偿还"judge 未经人工金标准校准"的债，但**依赖真实人工复核数据积累**，演示种子不冒充金标准；③`scripts/evaluate/overturn_review.py` 月度翻案归因（LLM 辅助四分类：规则缺失/检索未召回/提示词误导/解析错误，工单式产出不自动修改，LLM 未配置降级为纯统计）

## 文档

- [docs/evaluation.md](docs/evaluation.md) — 评估方法论、指标口径、门禁与数据卫生记录
- [docs/agents.md](docs/agents.md) — Agent 与组件合约（职责边界 / 输入输出 Schema / 交接与降级 / 指标）+ 可靠性验证（测试分层与故障场景映射）
- [docs/benchmark.md](docs/benchmark.md) — 效果基准报告（引擎对照实验 / 复核漏斗 / 复现命令）
- [docs/performance.md](docs/performance.md) — 性能剖析一页纸（内核 vs LLM 两量级 / 诊断方法 / 压测红利）
- [docs/annotation-guide.md](docs/annotation-guide.md) — 人工标注规范（A 复核反馈集 / B 独立标注集 / reflow 回流动线）
- [docs/mcp.md](docs/mcp.md) — MCP Server 接入指南（Claude Desktop / 自研客户端）
