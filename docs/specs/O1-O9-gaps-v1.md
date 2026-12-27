# O1–O9 规格与实物差异清单 V1.0 初稿

> **文档定位**：配套 [总体技术设计与验收规格](O1-O9-design-acceptance-v1.md) 和 [模块数据契约](O1-O9-contracts-v1.md)，逐项登记定稿规格、当前代码与 `data/o2-v08/` 实际产物之间的偏差、工程缺口、拟议演进决策及领域专家待决事项。  
> **核对基线**：分支 `feat-o2-skeleton-rules`（代码 `194edfe`、验收文档 `74672cc`）、`docs/ontology-builder-architecture.md`（v2.0）、`docs/specs/S2-ir-compiler.md`（v1.0）、`docs/specs/O2-domain-scope-skeleton.md`（v1.0）、`docs/S2-acceptance.md`、`docs/O2-acceptance-v0.8.md`、`data/o2-v08/`。  
> **范围声明**：本清单仅作只读核对与评审支撑；未修改代码或数据，未冻结配置，未启动 O3 开发，未提前筛选或指定任何留存验证材料。

---

## 一、核心核对结论摘要

1. **已实现闭环**：S2 v1.0（JSONL 仓储、独立审核、表格导出回写、确定性 TTL 编译与往返校验）与 O2 v0.8（四源试跑摸底、9 类 20 关系 3+1 路由草案、100 条绑定示例、跨表一致性对账与空白 4 表导出）已在本地验证通过（O2 41 项测试 + Ruff 通过，固定时点重放 25 个确定性文件 + 2 份 `batch.json` 字节一致）。
2. **核心阻断事实**：O2 v0.8 处于 **`可送审、禁止冻结`** 状态，存在四项硬发布阻断（`unfrozen_input`、`expert_review_pending`、`trial_only_sources`、`no_holdout`），37 个审核目标真实审核记录为 **0**，4 条骨干关系缺少 `core` 核心标准支撑。
3. **契约与建模关键落差**：S2 现有严格 `RequirementStatement` 模型为扁平单值/单检验结构，无法直接承载 O2 v0.8 在真实标准中暴露的多工况优先关系、联合判据、非对称偏差、先决条件及多阶段多车道检验方案；为不破坏 S2 `extra="forbid"` 严格模型，V1.0 拟议采用独立旁表（`o4/condition_nodes.jsonl`）按 `statement_id` / `elem_id` 关联。
4. **下游未开发**：v2 体系的 O1-Deep、O3、O4、O5、O6、O7、O8、O9 均未进入编码阶段，仓库中旧 `src/ontology/{terms,cq,tbox,abox,validation,export}/` 仍属 v1 6 阶段线性原型。

---

## 二、清单 A：定稿规格 vs 当前代码实现差距

| 编号 | 差距项 | 状态 | 规格要求 / 目标 | 当前代码与实物现状 | 处置建议（供评审） |
| --- | --- | --- | --- | --- | --- |
| **GAP-A01** | **多工况中间节点 vs S2 扁平 `RequirementStatement`** | `【已实现（局部）vs 拟议旁表】` | O2 审查与既定规则要求成组绑定工况优先级（`priority_over`）、联合判据（`AND/OR` + `joint_group`）、条件许可先决条件（`prerequisite`）、非对称偏差（`+10/-5`）、设计引用值（`≥设计厚度`）、共同时间起点（`time_origin`）、防治目标（`prevention_target`）及多阶段多车道 `inspection_plans` 数组 | S2 `models.py:170` 的 `RequirementStatement` 为 `extra="forbid"`，仅支持单个 `value`（`tolerance` 要求 `nominal`+上下公差）、单个 `inspection_method: str \| None`、单个 `inspection_frequency: str \| None`；O2 v0.8 仅在试跑预览 `bindings.jsonl` 中表达了上述结构 | V1.0 **不改 S2 严格模型**，通过旁表 `o4/condition_nodes.jsonl` 以 `statement_id` 1:1 关联；待 O4/O7 启动前评审是否升级 S2 v1.1 吸收核心字段 |
| **GAP-A02** | **`elem_id` 全链路命名与 S2 主键对齐** | `【已定（程序16位哈希）/ 拟议统一】` | 跨 O4–O9 的旁表、查询计划、约束目标与验证工单需以统一 `elem_id` 引用本体元素 | S2 `models.py` 中 L3 使用 `Concept.id`（`con-<16hex>`）、L4 使用 `OntologyElement.id`（`el-cls/op/dp/ax-<16hex>`），尚无 O4 候选旁表与 O7/O8 扩展元素类型（`el-req-*`/`el-rul-*`/`el-ins-*`/`el-obs-*`） | 在 O4–O9 旁表中统一字段名 `elem_id`：O4 候选期用 `el-cand-<16hex>`（并绑定 `concept_id`），O6 入 S2 后精确对齐 `OntologyElement.id`（`el-cls/op/dp/ax-*`），O7/O8 分别扩展 `el-req/rul/ins/obs-*` |
| **GAP-A03** | **O1-Lite 锁定四源试跑 vs 通用多库扫描** | `【已实现试跑版 / 待通用化】` | O2 规格要求通用消费任意放行语料并支持动态新增 `holdout` 留存标准文档 | `o1_lite_contract.py` 硬依赖 `archive.py` 中的 `PILOT` 4 份锁定清单，模型强制 `status="trial_input_unfrozen"`、`corpus_scope="four_pinned_archives_only"`，且 `review_bridge.py:116` 校验固定 4 源 `corpus_digest` | 保持当前试跑代码不变直至 O2 v0.8 复审完成；进入正式 O1 开发阶段再解耦 `PILOT` 硬编码并对接 `release.py` 动态账本读取 |
| **GAP-A04** | **独立审核 `target_type` 覆盖范围** | `【已实现 8 类 / 拟议扩展】` | 下游需审核 O3 能力问题、O7 跨条文口径冲突裁决、O9 豁免与修复工单 | `review.py:14` 的 `ReviewRecord.target_type` 为严格 8 枚举（`skeleton_class`/`skeleton_relation`/`concept`/`ontology_element`/`statement`/`unclassified`/`scope_document`/`extraction_rule`），不支持直接写入 CQ 或冲突裁决记录 | V1.0 阶段通过模块旁表审核日志或待 S2 v1.1 评审扩充 `target_type` 枚举；保持“流水线重跑绝不覆盖审核记录”原则不变 |
| **GAP-A05** | **M7 双准入在 O3–O9 的代码贯通** | `【上游与 S2 已实现 / O3–O9 拟议】` | 全链路按“M7 文档发布资格 + `terms/cq/rag` 用途门禁 + O2 四级证据分级”双准入执行 | `release.py` 已实现用途级只读校验，`config_store.py`/`precheck.py`/`ttl_compiler.py` 已阻断 `FAILED`/`UNCHECKED`/`trial_only` 进正式编译，`consistency.py` 已阻断 C/D 越权；但 O1-Deep、O3、O4、O7、O9 尚无实现 | 在 O3–O9 契约与门禁中固化 `source_grade` 与 `m7_status` 传递校验，防止试跑期误将 B/C/D 升格为正式规范 |
| **GAP-A06** | **S1 二跳检索与四分类缺口判定** | `【S1 R1–R5 已实现 / 二跳协议拟议】` | O3/O4 需沿章节、表题续表、引表、列项、术语定义与规范转引执行二跳检索并区分 4 类缺口 | 现有 `src/step1_ingest/path_b_rag/` 已实现 R5 混合检索（Dense+BM25+RRF）与 `ReleaseGuard`，但尚无二跳图/链扩展器与 `corpus_gap`/`retrieval_gap`/`schema_gap`/`evidence_restricted` 自动分类器 | 在 S1/O3 详细设计落地时封装受控二跳检索器，强制结合 O1 全量 `routes.jsonl` 与 `reference_audit.jsonl` 做交叉核对 |
| **GAP-A07** | **O3 业务盲测题与 `holdout` 物理隔离机制** | `【已定未实现 / 拟议】` | 严防“自己出题自己答”与留存文档泄漏 | O2 v0.8 仅验证了四源白名单打开日志 `opened_archives`（`holdout: []` 为空）；O3 盲测分区隔离与越界读取即失败测试尚未实现 | 未来在 O2/O3/O9 引入物理隔离目录与 S3 读取清单审计，检测到越界即报 `ERR_HOLDOUT_LEAKAGE` / `ERR_BLIND_EVAL_CONTAMINATED` |
| **GAP-A08** | **v1 旧本体原型与 v2 O1–O9 代码断层** | `【已实现旧原型 / 待重构】` | v2 架构要求 `O1–O10 + S1–S3` 解耦流水线，S3 不再把完整业务明细塞入 `builds.snapshot` 单列 JSON | `src/ontology/{contracts,builds,terms,cq,tbox,abox,validation,export}` 仍为旧 6 阶段线性实现（旧编号 `O0–O9`、`urn:o4:`/`urn:o5:`/`urn:o6:` IRI） | 仅复用其中纯算法能力（`validation/graph.py` 7 种 XSD 检查、`tbox/compiler.py` 环检测、`export` `pyoxigraph` 往返核验、`builds.py` 三模式状态机框架），不沿用旧线性契约与硬编码 6 类词尾分类 |
| **GAP-A09** | **跨文件提交无数据库事务原子性** | `【已实现已知限制】` | 表格回写需同时追加 `review_records.jsonl`、写新版本 YAML 并更新 `configs/current/manifest.json` | `S2-acceptance.md` 已明示：`commit_reviews` 虽持 `FileLock` 且各文件分别原子替换/追加，但跨多文件在断电场景下无数据库级 ACID 事务 | v1 维持先校验全量再持锁落盘 + 原始导入表归档 `reviews/imports/<batch_id>/`；未来切换仓储后端至 SQLite/PostgreSQL 时通过 `OntologyIRRepository` 协议透明补齐 |

---

## 三、清单 B：O2 v0.8 实际产物核对与已知局限（`data/o2-v08/`）

### 3.1 实际产物关键指标核对表【已实现核实】

以下数值经逐文件直接核对 `data/o2-v08/` 与 `docs/O2-acceptance-v0.8.md` 一致确认：

| 核对项 | 实测数值 / 状态 | 对应产物文件 | 核对结论与口径提示 |
| --- | --- | --- | --- |
| 原文证据与归档复核 | **737** 单元（A 132 / B 440 / C 60 / D 105） | `ir/evidence.jsonl`、`index.json` | A/B 原 PDF 与 C/D 原 Word SHA-256 及文本匹配全过；C 60 单元命中 36 原段落、D 105 单元与 105 原段落逐条一致；270 个 Docling 节点 `prov=[]` |
| 路由与选入分布 | 保底 **211**（A 98、B 113）、上下文 **278**（A 3、B 146、C 25、D 104）、排除 **248**（A 31、B 181、C 35、D 1）；有路由 **489**（B287 唯一双路由） | `routes.jsonl`、`coverage.json` | 规则主单元计数：R1 **19**（A 7、B 12）、R2 **109**（A 40、B 69）、R3 **16**（A 13、B 3）、R4 **346**（A 41、B 176、C 25、D 104）；C/D 零条进入 R1–R3 |
| 绑定示例与关系线索 | 绑定示例 **100** 条（覆盖 **35** 单元，**`complete_extraction: false`**）；关系/类线索 **904** 条；边界提案 **21** 条 | `bindings.jsonl`、`grounding.jsonl`、`boundary_proposals.jsonl` | 仅支撑规则样例复查与骨架起草依据，**不可充当 O1-Deep 全量抽取结果或召回率/准确率统计** |
| 风险表双口径 | 文档级 **29** 张（A 13、B 16；29 张全部 `no_th_only_td=true`）；规则级 **24** 张（R3 16、R4 8；另有 B 5 张在排除区） | `coverage.json`、`o1_lite.trial.json`、`review_notices.jsonl` | 主表与续表各自独立计数；未逐格目视核完 29 张表 |
| 审核目标与跨表关联 | **37** 目标（文档 4、顶层类 9、骨干关系 20、规则 4）；`review_evidence.csv` **2200** 条关联记录；独立提醒 **121** 条；引用候选 **52** 处（31 外标分属 **12** 缺失键） | `consistency.json`、`review_evidence.csv`、`review_notices.jsonl`、`reference_audit.jsonl` | 四表关联计数：提醒 `121 / 357 / 369 / 113`，引用 `52 / 22 / 24 / 30`；**表间重复关联不可相加充当独立总数** |
| 强弱词、缺强弱与案例核查 | 强弱词逐字审计 **534** 位置（486 信号、48 排除，含 373 个“应”）；`strength_unstated` 共 **43** 处（五张实测表占 21 处）；案例引述核查 **16** 处 | `modality_audit.jsonl`、`modality_summary.json`、`case_checks.jsonl` | 所有 16 处案例引述分项均标 `version_item_text_pending`；D056(2018) 引 D070(2020 版)标 `currency_pending=true` |
| 真实人工审核记录 | **0 条**（`reviews/review_records.jsonl` 不存在，`prior_reviews.jsonl` 为 0 字节） | `reviews/exports/*`、`prior_reviews.jsonl` | XLSX 与 CSV 四表决定栏全部为空；原代审同意建议已废止且不转入 |
| 发布阻断项 | **4 项**：`unfrozen_input`、`expert_review_pending`、`trial_only_sources`、`no_holdout` | `index.json` | 满足任意一项即禁止冻结与正式发布 |

### 3.2 四条缺少 `core` 支撑而被阻断直接采纳的骨干关系【已实现检出】

`data/o2-v08/consistency.json` 的 `blocked_without_core` 明确列出以下 4 条骨干关系，当前回写门禁禁止直接采纳：

| 关系 ID | 关系名 | 方向 | v0.8 实际证据分布 | 处置阻塞原因 |
| --- | --- | --- | --- | --- |
| `sk-rel-da645a0fb57dbad5` | `前置于` | 工序 → 工序 | 仅 `terms_process_only: 1`（C 工序说明） | 缺 A 核心标准支撑，列序不可推定为强制前置 |
| `sk-rel-deb9f196865fd834` | `具备` | 设备 → 工序 | 仅 `quality_pending: 1`（B 4970 M7 `FAILED`） | 缺已放行核心标准支撑，且设备功能陈述不等于实机或强制许可 |
| `sk-rel-d74afb2093cf2609` | `伴随` | 质量偏差 → 质量偏差 | 仅 `risk_cq_only: 2`（D 事故案例） | 案例同句观察待核，不可泛化为通用骨架公理 |
| `sk-rel-38e8ecb6c03b2e60` | `导致` | 质量偏差 → 质量偏差 | 仅 `risk_cq_only: 1`（D 事故案例） | 案例多因素归因待核，不可直接升级为因果公理 |

### 3.3 O2 v0.8 已知技术检出盲区（不可宣称已穷尽）

1. **条件信号漏检**：`O2-coverage.md` 明示 B187、B214、B283、B284 的“……时”条件信号仍存在漏检（例如不可脱离“通过栈桥”语境解释限速）。
2. **语义冲突检测有限**：`consistency.py:11` 仅针对绑定示例中的“养护时长”和“加装/配置/安装”设备强弱做比对，尚未覆盖全量条文和其他指标维度。
3. **局部释读范围有限**：`usage.readings()` 仅提取紧邻动作片段并标 `local_scope_pending`，长句其余分支须人工审阅或交后续 O1-Deep 全量处理。
4. **原件外部核验边界**：未核查扫描原图/流程图视觉内容、未核 OCR 潜在漏字、未核查 12 个缺失外标正文及官方发布/废止/勘误信息、四份文档 `currency` 均为 `unknown`。

---

## 四、清单 C：拟议接口与待决裁定清单

### 4.1 工程拟议待评审项【拟议】

| 编号 | 拟议设计项 | 所在文档位置 | 待评审关键问题 |
| --- | --- | --- | --- |
| **DEC-E01** | O4 多工况中间节点旁表 `o4/condition_nodes.jsonl` | 契约 §4.2 | 确认 V1.0 先以独立旁表关联 S2 `RequirementStatement`，还是在 O4/O7 开发前同步将 S2 升版至 v1.1 直接原生支持多工况与多检验方案数组？ |
| **DEC-E02** | `elem_id` 与 S2 `Concept.id`/`OntologyElement.id` 双层映射 | 契约 §1.2、§4.3、§6 | 确认 O4 候选旁表采用 `el-cand-<16hex>`（入 O6 后映射至 `el-cls/op/dp/ax-<16hex>` 并留存 `source_candidate_ids`）的稳定标识方案。 |
| **DEC-E03** | O3 二跳检索与四分类缺口判定协议 | 总规 §1.3、契约 §3.2 | 确认 `corpus_gap` / `retrieval_gap` / `schema_gap` / `evidence_restricted` 四类归因作为 O4 补盲与 O9 验收的统一口径，并明确 S1 二跳扩展边集合。 |
| **DEC-E04** | O9 业务盲测四桶独立汇报与防泄漏审计 | 总规 §6.3、契约 §3.1/§6 | 确认 `blind_acceptance` 物理隔离目录策略、S3 读取审计规则以及四个指标桶（A/B/C/D）各自的发布放行阈值（具体百分比阈值待评审设定）。 |
| **DEC-E05** | O3/O7 人工审核回写通道 | 总规 §4.1、契约 §7 | 确认 O3 盲测题审定与 O7 口径冲突裁决是沿用 S2 表格往返工具扩充 `target_type`，还是先落独立旁表审核记录。 |

### 4.2 领域专家与项目负责人待决事项【待决】

> **重要提醒**：以下事项全部须由获授权领域专家或项目负责人裁定，**本任务不代签、不代裁、不提前筛选留存材料**。

| 编号 | 待决类别 | 具体议题与涉及原文位置 | 归属角色 | 是否阻断冻结/正式发布 |
| --- | --- | --- | --- | --- |
| **DEC-B01** | O2 v0.8 37 目标真实签审 | 审阅 `data/o2-owner/v08` 空白四表与专题讨论表，完成 4 文档 + 9 类 + 20 关系 + 4 规则的正式决定与回写 | 领域专家 | **是（阻断 O2 冻结）** |
| **DEC-B02** | 养护时长口径冲突裁定 | 裁定 A119（一般 ≥7 d、洞口 100 m 内 ≥14 d、掺引气剂 ≥14 d）、A122（裂缝预防不得短于 14 d）与 B333/B338（喷淋养生 ≥7 d）的适用边界与冲突归属 | 领域专家 | **是（阻断 O7 正式规则）** |
| **DEC-B03** | 设备监测仪配置强弱冲突 | 裁定 B291（选型：宜加装）与 B298（加工安装：应配置）隧道二衬拱顶空洞预防监测仪的分层适用口径 | 领域专家 | **是（阻断 B 转正后入 O7）** |
| **DEC-B04** | 条文局部歧义与原印核对 | 裁定：① A101“黄土隧道及平曲线半径小于 1200 m”并列逻辑（AND/OR）；② A069 断面间距原文；③ A118 带符号偏差（`≤` 与 `±50`）；④ A126 方法冒号（`目测:地质雷达探测`）；⑤ A112 与表 8 出料点区分；⑥ B293 并列对象（型钢/千斤顶材料 vs 台车）归属；⑦ A063 截面积对象角色；⑧ B393“应，及时清洗”原印标点；⑨ B397 两处“可焊接”能力 vs 许可 | 领域专家 | **是（阻断对应条文形式化）** |
| **DEC-B05** | 4 条无 `core` 支撑关系去留 | 裁定 `前置于`（仅 C）、`具备`（仅 B）、`伴随`（仅 D）、`导致`（仅 D）是补充核心规范证据、降格为非骨架旁表关系，还是移出顶层骨架；确认关 4（A090 仅支持超挖同等级混凝土填充，不足替代 C055）处置 | 领域专家 | **是（阻断 O2 骨架冻结）** |
| **DEC-B06** | 事故建模与接口边界 | 裁定：① 事故事件采用独立案例记录（按 `case_id` 隔离）还是增设第 10 个顶层类；② 防排水、初支、仰拱填充与设备安全接口边界；③ B 附录 A.1–A.4 参考配置与 D 铁路案例（8.5.1–8.5.4 跨行业引用）的采信范围；④ 16 处案例引述及 5 处未知引用（含 A130 并列号 `J 1149-2011`）原件核查 | 领域专家 | **是（阻断边界定稿）** |
| **DEC-B07** | 独立留存验证标准文档决策 | 决定独立 `holdout` 留存验证标准文档的选定、解析与 M1–M7 质检放行安排（注：`O2-domain-scope-skeleton.md` §7.2 曾列历史只读候选核查结果，**本任务不提前筛选或指定任何留存材料**） | 项目负责人 | **是（阻断 `no_holdout` 解除与 V-O2-03/06 终验）** |
| **DEC-B08** | `trial_only` 文档转正与现行性核查 | 明确 B（`DB62/T 4970—2024` M7 `FAILED`）结构修复与复检排期、C/D 两份 Word 补做 M5–M7 质检排期，以及四份文档（尤其 A `DB61/T 1770—2023`）官方现行性与勘误核查责任 | 项目负责人 | **是（阻断 `trial_only_sources` 解除与 O10 正式发布）** |
