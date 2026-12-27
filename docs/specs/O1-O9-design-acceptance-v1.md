# O1–O9 总体技术设计与验收规格 V1.0 初稿

供任务评审。目录依次为基线与边界、模块交接、生命周期与增量、审核一致性、质量门禁与独立验收。配套 [数据契约](O1-O9-contracts-v1.md) 和 [差异清单](O1-O9-gaps-v1.md)。

**结论**　O2 v0.8 可送审，37 项须复审，禁止冻结。四源均参与起草，不能充当独立留存集。O3–O9 新接口为设计提案，本稿不构成开发、选样或发布授权。


> **文档状态**：V1.0 初稿（供任务评审；非开发、选样或发布授权）  
> **文档路径**：`docs/specs/O1-O9-design-acceptance-v1.md`  
> **上位与参照基线**：  
> - `docs/ontology-builder-architecture.md`（v2.0 总体架构基线，确立 `O1–O10 + S1–S3`）  
> - `docs/specs/S2-ir-compiler.md`（S2 v1.0 已定稿）与 `docs/S2-acceptance.md`（S2 实测回放说明）  
> - `docs/specs/O2-domain-scope-skeleton.md`（O2 v1.0 已定稿）与 `docs/O2-acceptance-v0.8.md`（O2 v0.8 复核与送审验收）  
> - 实物核对目录：`data/o2-v08/`（代码 `194edfe`，复核报告提交 `74672cc`，基线 `89f6773`，本地运行产物，不入库）  
> **状态标注约定**：全文严格区分四类成熟度标签：  
> - **`【已实现】`**：已在当前分支 `feat-o2-skeleton-rules` 代码中落地并在 `data/o2-v08/` 或 S2/O2 测试中实证核验；  
> - **`【已定未实现】`**：已在上位架构、S2/O2 定稿规格或项目既定规则中拍板确认，但尚未进入代码开发；  
> - **`【拟议】`**：本稿面向 O3–O9（及 O2 下游衔接）提出的技术设计与验收提案，待评审确认后方可排期；  
> - **`【待决】`**：涉及业务口径、领域边界、数据源合规或模型取舍，须由领域专家或项目负责人裁定。

---

## 一、基线、边界与既定规则总览

### 1.1 实物与规格基线核对【已实现】

经核对当前分支 `feat-o2-skeleton-rules`（最近代码提交 `194edfe`、验收说明提交 `74672cc`）及本机产物 `data/o2-v08/`，本设计基线锁定如下客观事实：

| 基线维度 | 实际核对状态 | 精确指针 / 摘要 |
| --- | --- | --- |
| **S2 底座实现** | `【已实现】`（v1.0 JSONL 仓储 + 独立审核 + 表格往返 + TTL 编译器） | `src/ontology/support/ir/`、`src/ontology/support/compiler/`；Pydantic v2 `IRRecord(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)`；确定性 16 位 SHA-256 ID；`pyoxigraph==0.5.14` 确定性 TTL 编译与往返校验 |
| **O2 试跑实现（v0.8）** | `【已实现】`（离线四源试跑草案，**可送审、禁止冻结**） | `src/ontology/scope/`；批次 `data/o2-v08/`；`status: "trial_input_unfrozen"`；`corpus_digest: 38e311d5...4379f1b`；`o1_lite_digest: 040f9346...262bb7a` |
| **三份版本化 YAML（v0.8）** | `【已实现】`（均为 `review_status: draft`） | `scope_v0.8_4da192f8.yaml`（`4da192f8...`）、`skeleton_v0.8_9c3a4971.yaml`（`9c3a4971...`）、`extraction_rules_v0.8_ec3b6e4d.yaml`（`ec3b6e4d...`） |
| **四源输入规模** | `【已实现】`（737 个单元全部归档复核，**零留存文档**） | A `cc4aa4ac`（DB61/T 1770—2023，MinerU，132 单元，M7=`WARNING` v5 豁免，`formal_eligible`）；B `4e083948`（DB62/T 4970—2024，MinerU，440 单元，M7=`FAILED`，`trial_only`）；C `1b6a1e6d`（钻爆法相关工序.docx，Docling，60 单元，`UNCHECKED`，`trial_only`）；D `63b9166c`（二衬典型事故案例.docx，Docling，105 单元，`UNCHECKED`，`trial_only`） |
| **人工审核现状** | `【已实现】`（导出就绪，**零真实签审**） | 4 文档 + 9 顶层类 + 20 骨干关系 + 4 抽取规则 = **37 个审核目标**；XLSX/CSV 导出均为空白决定栏；`reviews/review_records.jsonl` 不存在、`prior_reviews.jsonl` 为 0 字节；4 项发布阻断全部保留：`unfrozen_input`、`expert_review_pending`、`trial_only_sources`、`no_holdout` |
| **旧版 v1 代码存量** | `【已实现（旧基线，需重构）】` | `src/ontology/contracts.py`、`builds.py`、`release.py`、`terms/`、`cq/`、`tbox/`、`abox/`、`validation/`、`export/` 仍属 v1 6 阶段线性原型（旧编号 `O0–O9`），不能直接充当 v2 的 O3–O9 实现，仅按能力复用 |
| **O1-Deep 与 O3–O9（v2）** | `【未实现 / 拟议】` | 尚未开始工程开发；O2 v0.8 的 100 条 `bindings.jsonl` 仅覆盖 35 个单元，明确标记 `complete_extraction: false`，属于规则示例与候选支持，不是完整 O1-Deep 抽取结果 |

### 1.2 范围边界与严格禁令

1. **模块覆盖范围**：本规格覆盖 **O1（含 O1-Lite 与 O1-Deep）至 O9** 的完整技术设计、交接门禁与独立验收标准，并明确与 **O10（人工终审、版本冻结与多格式发布）** 及 **S1（RAG 检索与证据管理）/ S2（中间模型与编译器）/ S3（流程编排与状态机）** 的职责界面。
2. **禁止越权与反作弊红线**：
   - **禁止冻结当前 O2 v0.8**：存在 `unfrozen_input`、`expert_review_pending`、`trial_only_sources`、`no_holdout` 四项阻断，且 37 个目标须按 v0.8 新摘要由获授权专家独立复审；
   - **禁止把四源起草文档充当留存集**：A/B/C/D 均已参与 O2 骨架与规则起草，`scope.yaml` 中 `holdout: []` 为空；留存验证标准文档的选型与解析放行须由项目负责人独立决策，本规格不提前筛选或圈定留存材料；
   - **禁止人工模拟样例替代真实语料验收**：除纯函数边界单元测试夹具外，所有阶段效果评估、抽取准确度抽检与 O9 验收均必须基于真实工程语料与真实解析锚点；
   - **禁止以自动测试代签专家审核**：41 项 O2 测试通过与字节级确定性重放仅证明工程一致性，绝不代表领域语义已获专家认可；
   - **严守四分离原则**：**原文证据（`ir/evidence.jsonl`）、局部释读（`local_readings`）、人工决定（`reviews/review_records.jsonl`）、规范效力（`fact_status` / `source_grade` / `release_eligibility`）** 物理与语义分开存储，不得混写、覆盖或自动升格。

### 1.3 六项既定硬规则落地映射

本规格与配套 [数据契约](O1-O9-contracts-v1.md) 强制落实以下六项既定规则，并在后续章节给出可执行的数据结构与验收判据：

| 序号 | 既定规则 | 状态 | 核心落位与约束 |
| --- | --- | --- | --- |
| **G-01** | **S2 JSONL 审核独存** | `【已实现（S2）/ 拟议扩展（O3–O9）】` | 流水线自动产物落盘于 `ir/*.jsonl` 及模块工作目录，人工审核结论独占追加写入 `reviews/review_records.jsonl`；重跑只替换自动快照，永不修改或截断审核日志；读取按 `content_digest` 动态投影，上游改动触发 `stale_review`；扩展字段走独立旁表按 ID 关联，严禁破坏 S2 `extra="forbid"` 模型。 |
| **G-02** | **M7 双准入** | `【已实现（S2/O2/release.py）/ 拟议贯通（O3–O9）】` | 同时执行两层准入：① **质量与发布资格双轨**：`PASS`/合规豁免 `WARNING` 获 `formal_eligible`，`FAILED`（如 4970）与 `UNCHECKED`（未做 M5–M7 的 Word）仅限 `trial_only` 试跑并强制标风险，禁止进入正式编译与发布；② **用途与证据分级双门槛**：上游工作台按 `terms`/`cq`/`rag` 用途放行（`release.py`），叠加 O2 四级证据分级（`core` / `quality_pending` / `terms_process_only` / `risk_cq_only`），受限来源禁止越权生成规范约束或单独支撑骨架采纳。 |
| **G-03** | **二跳检索区分缺口** | `【拟议（O3/O4/S1）】` | O3 跨章查证与 O4 CQ 查漏补盲调用 S1 时执行两跳检索（Hop-1 直达召回 → Hop-2 沿章节/表题续表/引表列项/术语定义/规范转引扩展），强制输出四分类缺口归因：`corpus_gap`（语料真缺口）、`retrieval_gap`（检索召回缺口）、`schema_gap`（骨架或模式缺口）、`evidence_restricted`（证据受限缺口），杜绝把外标未入库或召回失败误归咎于本体建模。 |
| **G-04** | **O9 业务盲测隔离** | `【已定未实现 / 拟议细化】` | O3 显式区分 `llm_extracted`、`expert_verified`、`expert_authored` 三种题源及 `dev_check` / `blind_acceptance` 两种评估分区；`blind_acceptance` 业务盲测题与 `holdout` 留存文档在 O2 起草、O1-Deep 调参、O4 补盲全过程中物理隔离；O9 报告分桶单独统计业务盲测题通过率与溯源率，禁止合并混算。 |
| **G-05** | **`elem_id` 统一稳定标识** | `【已定（程序生成16位哈希）/ 拟议全链路贯通】` | 所有本体元素与候选均由程序按规范化语义键生成确定性 16 位 SHA-256 哈希标识（禁 LLM 自造 ID）；S2 正式元素采用 `el-cls-/el-op-/el-dp-/el-ax-<16hex>`，O4–O9 跨表旁表与验证工单统一以 `elem_id` 引用（候选阶段 `el-cand-<16hex>` 或绑定 `con-<16hex>`，O7 扩展 `el-req-/el-rul-<16hex>`，O8 扩展 `el-ins-/el-obs-<16hex>`），改标签不漂移 IRI，归并旧 ID 入 `merge_history`。 |
| **G-06** | **多工况中间节点** | `【已实现示例（O2 v0.8）/ 拟议正式建模（O4/O7）】` | 拒绝将含工况条件、例外、多阶段检验与联合判据的规范条文扁平化为二元三元组；以顶层类 `要求`（`sk-cls-042efde3dc3b8b17`）作为多工况中间节点，按“来源版本/单元/表行格/分项/条件分支/span”唯一标识原子要求，成组绑定对象、参数或动作、极性、强弱词、比较符/量值/单位、条件与 `priority_over` 优先关系、联合判据 `AND/OR`、先决条件与分阶段/分车道检验方案。 |

---

## 二、O1–O9 模块职责与输入输出交接

### 2.1 端到端数据流与模块边界

```text
上游解析与放行（MinerU / Docling → M1–M7 质检与工作台账本 ledger.sqlite3 + R1–R5 混合索引）
  │  [M7 双准入校验：PASS/WARNING+waiver=formal_eligible；FAILED/UNCHECKED=trial_only]
  ▼
[O1-Lite] 全量轻量摸底（8 维确定性扫描，不依赖 RAG 截断）           ──► o1_lite.json + ir/evidence.jsonl
  │
  ▼
[O2] 领域边界、文档分层、8–10 顶层骨架与 3+1 抽取规则起草与表格送审  ──► scope/skeleton/extraction_rules YAML
  │  [人工表格审核门禁 → 独立写入 reviews/review_records.jsonl]        + routes/bindings/grounding/consistency
  ├──────────────────────────────────────────────────────────────┐
  ▼                                                              ▼
[O1-Deep] 按 3+1 路由与冻结配置深度抽取（保留原文与数值零篡改）     [O3] 文档驱动 CQ + 业务独立盲测题管理
  │  ──► ir/statements.jsonl + requirement_bindings.jsonl        │  ──► cq_registry.jsonl（dev_check | blind_acceptance）
  │      （GeneralStatement | RequirementStatement + 多工况旁表） │      + two_hop_traces.jsonl（仅 dev_check 供 O4）
  ▼                                                              │
[O4] 元素识别、骨架挂载、5 类设计模式护栏、待归类清单与 CQ 补盲  ◄──┘（仅消费 dev_check，物理屏蔽 blind_acceptance）
  │  ──► ir/concepts.jsonl + ir/unclassified.jsonl + element_candidates.jsonl + gap_check_report.json
  ▼
[O5] 分类归一化与语义对齐（类 / 对象属性 / 数据属性三通道隔离）     ──► normalized_elements.jsonl + alias_merge_log.jsonl
  │
  ▼
[O6] TBox 形式化建模（层级/定义域值域/公理/多工况中间类声明）       ──► ir/elements.jsonl（L4 OntologyElement）
  │
  ▼
[O7] 规范性要求与约束建模（多工况中间节点 → SHACL + rules.json）    ──► normative_constraints.jsonl + shapes.ttl + rules.json
  │
  ▼
[O8] ABox 实例与观测事实构建（冻结前试抽 trial / 冻结后正式 formal）──► abox_instances.jsonl
  │
  ▼
[O9] 独立质量验证与辅助修复（语法/推理机/陷阱/CQ与业务盲测隔离验） ◄── [O3 blind_acceptance 盲测题 + holdout 留存集]
  │  ──► validation_report.json + cq_verification_matrix.json + repair_suggestions.jsonl
  ▼
[移交 O10] 专家终审、版本 Diff、语义化冻结与受控多格式发布包导出（本规格边界止于 O9→O10 交接门禁）
────────────────────────────────────────────────────────────────────────────────────────────────────
公共支撑：S1（R1–R5 混合检索与二跳/证据回放）| S2（四层 IR + 独立审核 + 表格往返 + TTL/多目标编译）| S3（编排/断点/成本）
```

### 2.2 逐模块职责、输入输出与成熟度矩阵

| 模块 | 成熟度 | 核心职责 | 合法上游输入 | 核心输出产物 | 关键门禁与硬边界 |
| --- | --- | --- | --- | --- | --- |
| **O1-Lite** | `【已实现试跑版】`（`o1_lite_contract.py` 锁定 4 源）/`【待扩为通用 O1】` | 全量确定性扫描放行语料（禁止仅靠 RAG 召回截断），生成 8 维摸底快照与 L1 原文证据快照 | 上游解析归档（MinerU `result.zip` / Docling `.json`）+ M7 放行元数据（`release.py` 或试跑清单） | `ir/evidence.jsonl`、`o1_lite.json`（v0.8 称 `o1_lite.trial.json`） | 8 维必填齐全；`quote == source_text[span[0]:span[1]]`；无权威依据一律 `currency="unknown"`；不改写原字/原标点 |
| **O2** | `【已实现 v0.8 草案】`（可送审、禁冻结） | 结合 `project_brief` 与 O1-Lite 完成领域定界、文档分层（`drafting`/`holdout`/`excluded`）、8–10 顶层类与骨干关系起草、3+1 路由规则配置、跨表对账与审核工作簿导出 | `O1-Lite v0.1` + `project_brief.json` + L1 `Evidence` | 三份独立版本 YAML（`scope`/`skeleton`/`extraction_rules`）、`routes.jsonl`、`bindings.jsonl`、`grounding.jsonl`、`review_notices.jsonl`、`reference_audit.jsonl`、`case_checks.jsonl`、`consistency.json`、`review_evidence.csv`、4 表 XLSX/CSV | 8–10 顶层类、禁“其他”类、细分子类留 O6；`drafting`/`holdout`/`excluded` 零交集；无 `core` 依据的骨干关系禁直接采纳；`holdout` 物理屏蔽 |
| **O1-Deep** | `【已定未实现 / 拟议细化】` | 严格按 O2 冻结后的 `extraction_rules.yaml` 与 `routes.jsonl` 对范围内单元执行全量深度抽取（R3 表→R1 术语→R2 正文条款→R4 开放兜底；R1/R2 混合双命中） | 冻结版 O2 三份 YAML + `routes.jsonl` + L1 `Evidence` | S2 `ir/statements.jsonl`（`GeneralStatement` / `RequirementStatement`）+ 旁表 `requirement_bindings.jsonl`（多工况中间节点载荷） | 数值与强弱词零篡改；多参数行/句强制原子拆分；表头带+表注+续表继承；`case_pending_verification` 严禁写入 `RequirementStatement` |
| **O3** | `【已定未实现 / 拟议细化】`（v1 旧版 `src/ontology/cq/` 仅作局部参考） | 建立双轨能力问题集：文档驱动提炼（12 类按需生成、禁止凑类）+ 业务专家独立编写盲测题；提供二跳检索溯源与评估分区隔离 | 冻结版 `scope.yaml` + `skeleton.yaml` + O1-Lite + S1 检索 + 专家盲编输入 | `cq_registry.jsonl`、`user_stories.json`、`two_hop_traces.jsonl` | 显式标记 `source_type` 与 `eval_partition`；`blind_acceptance` 与 O2/O4 物理隔离；每个文档提炼 CQ 绑定可核验原文锚点 |
| **O4** | `【已定未实现 / 拟议细化】` | 将 O1-Deep 陈述与多工况中间节点映射为候选本体元素（分配 `elem_id`），执行 5 类工程设计模式护栏检查、顶层骨架挂载、待归类分流，并消费 O3 `dev_check` CQ 做二跳查漏补盲 | `ir/statements.jsonl` + `requirement_bindings.jsonl` + 冻结版 `skeleton.yaml` + O3 `dev_check` CQ + S1 二跳检索 | S2 `ir/concepts.jsonl`、`ir/unclassified.jsonl` + 旁表 `element_candidates.jsonl`、`condition_nodes.jsonl`、`gap_check_report.json` | 挂载置信度低于阈值或跨类歧义**严禁强行归类**，100% 进 `unclassified.jsonl`；严格执行 5 类模式护栏；四分类归因 CQ 断链 |
| **O5** | `【已定未实现 / 拟议细化】` | 按类、对象属性、数据属性三通道独立执行同义归并、简称/全称对齐、同名异义分拆（Embedding 聚类 + LLM 裁决 + 原文定义核对） | O4 `ir/concepts.jsonl` + `element_candidates.jsonl` + L1 `Evidence` + S1 | `normalized_elements.jsonl`、`alias_merge_log.jsonl`（同步更新 `Concept.merge_history`） | 跨类别禁合并；高风险或定义冲突项标 `needs_review` 交人工表格审核；保留原候选 ID 溯源 |
| **O6** | `【已定未实现 / 拟议细化】`（复用 v1 `tbox/compiler.py` 无环检查与 S2 L4 模型） | 基于 O5 归一化结果与 O2 顶层骨架形式化构建 TBox：细分子类树、对象/数据属性、审慎定义域/值域、属性特征、基数/互斥公理，并形式化声明多工况中间类 | O5 `normalized_elements.jsonl` + 冻结版 `skeleton.yaml` + 人工审核记录 | S2 `ir/elements.jsonl`（L4 `OntologyElement` 四类载荷）+ 旁表 `tbox_pattern_links.jsonl` | 类继承严格无环；数据属性限 7 种 XSD；10 个上位必填字段齐全；正式编译仅含审过元素且无未审悬空依赖 |
| **O7** | `【已定未实现 / 拟议细化】` | 将多工况中间节点与 `RequirementStatement` 形式化为规范约束与可执行规则（适用对象、工况条件、优先关系、联合判据、量值单位偏差、强弱词分级、检验方案） | O6 `ir/elements.jsonl` + O4 `condition_nodes.jsonl` + O1-Deep `ir/statements.jsonl` | `normative_constraints.jsonl`、`rules_draft.json`、S2 扩展编译产物 `shapes.ttl` + `rules.json` | 仅采信经审核且具 `core` / 合法 `formal_eligible` 证据的规范条文；`strength_unstated` 与口径冲突未裁定前不得生成强阻断规则 |
| **O8** | `【已定未实现 / 拟议细化】`（v1 `abox/` 仅作参考） | 按需从工程案例、检测记录或具体项目抽取实体/事件/实测观测实例；支持冻结前试抽与冻结后正式全量双模式 | O6 TBox + O7 约束 +（正式模式必填）O10 冻结版本清单 | `abox_instances.jsonl`（标 `mode: trial | formal` 及 `bound_ontology_version`） | 案例事件按 `case_id` 隔离，禁止跨案例拼接；试抽结果不得充当正式发布事实；正式全量强制绑定 O10 冻结版本 |
| **O9** | `【已定未实现 / 拟议细化】`（复用 v1 `validation/graph.py` 词法/结构检查） | 独立执行语法往返、OWL 推理机一致性、工程建模陷阱扫描、CQ 与**业务盲测题隔离验证**、留存文档规则复用率验证，输出定位到模块的修复工单 | O6/O7/O8 产物 + S2 编译 TTL/SHACL + O3 `blind_acceptance` 盲测题 + `holdout` 试跑结果 | `validation_report.json`、`cq_verification_matrix.json`、`blind_eval_report.json`、`repair_suggestions.jsonl` | 严禁把 `dev_check` 与 `blind_acceptance` 混算；自动修复仅限低风险确定性问题，语义冲突一律转人工/局部重算工单 |

### 2.3 公共支撑层（S1–S3）与 O10 交接界线

- **S1（RAG 检索与证据管理）**：承接 `src/step1_ingest/path_b_rag/`（R1–R5 混合检索）与 `src/ontology/release.py`（只读账本放行校验），对 O1–O9 提供两类能力：① **受控检索与二跳扩展接口**（携带 `document_sha256` 白名单、评估分区隔离标识与 M7 用途检查）；② **原文证据锚点回放**（按 `evidence_id` 解析 `PdfLocator`/`DoclingLocator` 与 `span`）。S1 **不替代 O1 全量扫描**。
- **S2（统一 IR、独立审核与编译器）**：`【已实现 v1】` 负责四层 Pydantic 严格模型、JSONL 原子仓储、配置版本库、`reviews/review_records.jsonl` 独立审核与表格往返、以及 `pyoxigraph` 确定性 TTL 编译。v2 后续演进（O7 SHACL/`rules.json` 编译器、O10 OWL/JSON-LD 导出）通过扩展编译器与旁表机制接入，不破坏现有 v1 门禁。
- **S3（流程编排与任务状态）**：承接 `src/ontology/builds.py` 三模式（`full`/`guided`/`module`）状态机，但**不再把大体积 IR 明细塞入 `builds.snapshot` 单列 JSON**，只存 `project_root` 引用、配置摘要指纹、`ir/manifest.json` 摘要、断点状态与 LLM 调用成本账本。
- **O10（人工终审、冻结与发布）**：位于本规格下游边界之外。O9 输出无阻断错误的验证包后移交 O10，由 O10 执行最终人工签批、版本 Diff、语义化版本冻结（`v1.0.0`）及 8 类发布包导出。

---

## 三、证据分级、生命周期与版本增量

### 3.1 证据分级与 M7 双准入正交矩阵【已实现（O2 v0.8）+ 拟议贯通（O3–O9）】

O2 v0.8 实践证明，仅靠单一的 `fact_status` 或单一的 `m7_status` 均不足以阻断受限材料越权升级。因此全链路采用 **“M7 质检与用途准入 × 事实口径 `fact_status` × 证据分级 `source_grade`”** 三维正交治理：

| 维度组合（O2 v0.8 真实示例） | `m7_status` | `release_eligibility` | `fact_status` | `source_grade` | O2/O1-Deep 允许路由 | O3–O9 下游准入红线 |
| --- | --- | --- | --- | --- | --- | --- |
| **核心标准**（A：`DB61/T 1770—2023`，132 单元） | `WARNING`（v5 豁免）或 `PASS` | `formal_eligible` | `normative_source` | `core` | R1 / R2 / R3 / R4（排除区外） | **唯一可单独支撑骨架采纳、O7 正式规范约束与 O10 正式发布的规范证据源**（仍须核实外部现行性，当前 `currency="unknown"`） |
| **待质检技术指南**（B：`DB62/T 4970—2024`，440 单元） | `FAILED`（离线复检仍存续表/父章节/边界风险） | `trial_only` | `normative_source`（参考附录标 `reference_only`） | `quality_pending` | R1 / R2 / R3 / R4（附录仅 R4 参考） | 允许试跑与候选补充；**禁止单独支撑骨干关系采纳**（如 `sk-rel-deb9f196865fd834` 具备）；**S2 正式编译硬阻断**，须完成 M5–M7 修复复检放行后方可升格 |
| **工序说明 Word**（C：`钻爆法相关工序.docx`，60 单元） | `UNCHECKED` | `trial_only` | `process_source` | `terms_process_only` | 仅 R4 或排除（严禁进 R1–R3） | **仅作术语与工序描述候选**；不得生成 `RequirementStatement`；不得单独支撑 `前置于`（`sk-rel-da645a0fb57dbad5`）等强制前置约束；正式发布前须补 M5–M7 |
| **事故案例 Word**（D：`二衬典型事故案例.docx`，105 单元） | `UNCHECKED` | `trial_only` | `case_pending_verification` | `risk_cq_only` | 仅 R4 或排除（按 `case_id` 隔离） | **仅作风险场景、O3 风险 CQ 线索与 O8 案例事件记录**；S2 `jsonl_store.audit()` 硬拦截其写入 `RequirementStatement`；禁止单独支撑 `伴随`/`导致` 通用公理；正式发布前须补 M5–M7 |

> **M7 双准入强制规则**：
> 1. **第一重准入（文档解析与发布资格）**：`m7_status in {"FAILED", "UNCHECKED"}` 在 `Scope` 校验层强制锁定 `release_eligibility == "trial_only"`（`config_store.py:115`），S2 正式编译前置门禁 `precheck.py:34` 与 `ttl_compiler.py:147` 双重阻断 `trial_only` 或 `FAILED`/`UNCHECKED` 证据进入 `compiled/<build_id>/ontology.ttl`；
> 2. **第二重准入（用途级放行与来源角色限制）**：工作台只读加载 `release.py:222` 按 `terms` / `cq` / `rag` 三用途独立校验 `decision == "pass"` 或合规 `waiver`（O2 v0.8 离线 `check_gate` 复检显示 A/B 均 `terms=pass`、`rag/cq=review`）；在 O2→O9 内部再叠加 `source_grade` 与 `source_policy` 限制，任何受限来源越权路由至非 R4 规则或生成规范绑定均触发 `consistency.py` 报错阻断。

### 3.2 对象生命周期与审核状态机

全链路所有可审对象（配置目标、陈述、概念、待归类项、本体元素、约束规则）遵循统一的不可变版本 + 独立审核投影生命周期：

```text
  [流水线首次生成] ──► draft / pending_review
                             │
        ┌────────────────────┼────────────────────┬──────────────────┐
        ▼                    ▼                    ▼                  ▼
    approved              edited              rejected            deferred
  (原样采纳)          (叠加 edits 视图)        (永久排除编译)       (映射回 pending_review，
        │                    │                                     O2 骨架终审禁止留存)
        └─────────┬──────────┘
                  │  [上游重跑，对象 content_digest 变化]
                  ▼
            stale_review（历史审核记录完好保留，禁止静默沿用批准，强制人工复核）
                  │  [人工重新确认]
                  ▼
          approved / edited ──► [O9 零阻断 + O10 签批] ──► frozen（不可变发布态）
```

**关键生命周期约束**：
1. **元素审核态只由独立账本投影【已实现】**：`jsonl_store.py:196` 在写入 `ir/elements.jsonl` 时强制不信任外部传入的 `approved`/`frozen` 状态（除 `draft` 外统一落盘 `pending_review`），读取时由 `review.project()` 按最新 `(reviewed_at, sequence_no)` 的 `ReviewRecord` 实时计算有效态。
2. **ABox 双阶段生命周期【已定未实现】**：O8 在 O6/O7 未冻结前仅允许 `mode="trial"` 小范围试抽，服务 O9 实测查询路径与 SHACL 校验；正式全量实例抽取必须切为 `mode="formal"` 并校验 `bound_ontology_version` 为 O10 已冻结版本，防止 TBox 漂移导致大面积实例失效。
3. **待归类清单演进闭环【已定未实现】**：无法自然挂载的候选写入 `ir/unclassified.jsonl`（不得硬塞顶层类）；当某类未挂载项满足 `frequency >= review_trigger_min_frequency`（当前配置为 `3`）或跨多文档反复出现时，在人工审核工作簿中触发骨架升版提案（如 `v0.x → v0.y`）。

### 3.3 配置版本独立管理与增量重算策略

| 变更触发场景 | 版本升版与不可变规则 | 受影响重算范围（S3 局部重算策略） | 历史审核保护规则 |
| --- | --- | --- | --- |
| **上游语料新增/修正或 M7 复检升格** | 生成新 `o1_lite_digest`，强制升版 `scope.yaml`（不可覆盖原 `scope_vX.Y_<digest8>.yaml`） | 若仅新增 `holdout` 文档：不触发 O2 起草，直接进入 O1-Deep→O4→O9 留存复用验收；若变更 `drafting` 文档：重跑 O2 起草与全下游 | `reviews/review_records.jsonl` 永不覆盖；`tabular_review.py:476` 检测 `drafting` 集合变动时强制要求 O2 重起草 |
| **专家通过表格修订骨架（`skeleton.yaml`）** | 经 `import_review` 原子校验后自动生成下一小版本（如 `v0.8 → v0.9`），同步更新 `configs/current/manifest.json` | 仅重算受变更顶层类/骨干关系影响的 O4 挂载、O5 归并及 O6–O9；O1-Lite 与未变条款的 O1-Deep 原文抽取结果可按配置指纹复用 | 原版本 YAML 永久只读保留；未变更对象 `content_digest` 不变则保留原审核态，变更对象标 `stale_review` |
| **修订 `extraction_rules.yaml` 某条规则（如仅改 R3 表处理）** | 独立升版 `extraction_rules.yaml`，校验 `skeleton_digest` 绑定一致 | 按 `rule_id` 仅重跑命中该规则的单元（如 R3 表格单元）的 O1-Deep 及关联下游陈述/挂载 | 其余规则对应的已审概念与元素不受影响 |
| **新增 O3 业务独立盲测题** | 仅更新 `cq_registry.jsonl`（`eval_partition="blind_acceptance"`） | **仅重跑 O9 验证与盲测报告**，严禁回流触发 O2/O1-Deep/O4 调参 | 零侵入上游 IR 与审核记录 |
| **跨批次 O2 重跑（`--previous`）** | 强制写入全新隔离目录（`review_bridge.py:103` 拒绝复用已存在输出目录） | 输出 `prior_reviews.jsonl` 仅作差异参考，**新批次所有目标决定栏强制空白** | 原批次目录、导出表与审核记录保持原样 |


---

## 四、跨表审核一致性与人工门禁

### 4.1 独立审核账本与表格往返体系【已实现（S2/O2）+ 拟议扩展（O4–O7）】

v1 阶段不做前端审核界面，统一通过 S2 `tabular_review.py` 导出 `.xlsx`（默认，含工作表保护、只读列锁定与枚举下拉校验）及 `.csv`（UTF-8-SIG）工作簿供领域专家审阅，改完后事务式校验回写：

| 审核工作簿类型 | 适用模块 | 标准 Sheet 集合 | 目标类型（`ReviewRecord.target_type`） | 当前实现状态 |
| --- | --- | --- | --- | --- |
| **O2 骨架与边界工作簿** | O2 | `scope_documents`（4）、`top_classes`（9）、`backbone_relations`（20）、`extraction_rules_preview`（4） | `scope_document`、`skeleton_class`、`skeleton_relation`、`extraction_rule` | `【已实现】`（v0.8 共 **37 个目标**，全部空白待审） |
| **概念与待归类工作簿** | O4 / O5 / O6 | `concepts`、`unclassified_backlog` | `concept`、`unclassified` | `【已实现（S2 接口）/ 待 O4–O6 产出驱动】` |
| **多工况约束与冲突裁决工作簿** | O7 / O9 | `normative_constraints`、`conflict_resolutions`、`cq_blind_audit` | 旁表独立审核或扩展 `target_type`（不破坏 S2 现有 8 类枚举） | `【拟议】` |

**只读防篡改与批次绑定规则【已实现】**：
1. 每张审核表固定前 9 列为 `[只读]` 标识与证据列（`target_id`、`target_content_digest`、`source_doc`、`section_path`、`quote_preview`、`evidence_ids`、`label`、`definition`、`details`），导出时同步落盘 `batch.json`（含配置摘要、各表单元格快照与 `review_digest`）。
2. 回写 `import_review()` 必须逐项校验：① 批次 `batch_id`（32 位十六进制）未被重复导入；② 当前仓储快照与 `batch.json` 完全一致（防过期批次覆盖）；③ 既有行前 9 列逐格未篡改；④ 仅允许在 `top_classes`/`backbone_relations` 末尾追加新行且必须 `decision="edited"`；⑤ `skeleton` 审核不允许留存 `deferred`，`scope_documents` 与 `extraction_rules_preview` 存在 `rejected` 即视为未决阻断报错中止。
3. **跨批次不继承批准【已实现】**：O2 v0.8 明确规定原代审同意建议不转入新表，全部 37 个目标须按新摘要复审；`prior_reviews.jsonl` 仅比对旧决策与新摘要是否 `unchanged/changed/removed`，不产生任何有效批准。

### 4.2 跨表审核一致性对账机制【已实现（O2 v0.8）+ 拟议推广（O3–O9）】

O2 v0.8 在 `src/ontology/scope/consistency.py` 与 `review_bridge.py` 中落地了严格的跨表对账闭环，所有后续模块（O3–O9）须沿用同一“源事实 → 汇总表 → 明细索引 → 审核工作簿”四向对账范式：

| 一致性核验维度 | O2 v0.8 实测基线与核对口径【已实现】 | 下游 O3–O9 推广要求【拟议】 |
| --- | --- | --- |
| **1. 主证据与路由逐行对齐** | `ir/evidence.jsonl`（737 条）与 `routes.jsonl`（737 条）按序 1:1 校验 `evidence_id`、`unit_id`、`section_path`、`source_grade`、`local_readings`，任意不符即中止生成。 | O1-Deep `statements.jsonl`、O4 `concepts.jsonl`、`element_candidates.jsonl` 须与 `ir/evidence.jsonl` 主键、文档归属及 `source_grade` 100% 对齐。 |
| **2. 受限来源防越权** | `consistency.py:57` 硬校验 `terms_process_only`（C 60 单元）与 `risk_cq_only`（D 105 单元）不得产生任何 `binding_ids` 或非 `R4_*` 路由。 | O1-Deep 与 O7 扩展校验：受限来源零条进入 `RequirementStatement`、`NormativeConstraint` 或正式 SHACL 规则。 |
| **3. 四表明细双向守恒** | `review_evidence.csv` 实测 **2200 行**关联明细覆盖全部 **37 个目标**与 **737 个主单元**，且每行首 `evidence_id` 必等于该行 `unit_id` 的主证据、其余辅助证据必属同文档；`observed == expected` 精确相等。 | O4–O7 审核工作簿与证据索引表必须维护 `(target_id, primary_unit_id)` 双向计数守恒，防止导出漏行或静默重复。 |
| **4. 独立计数与关联计数严禁混加** | v0.8 实测独立提醒 **121 条**、引用候选 **52 处**；按四表（文档/类/关系/规则）关联后分别为提醒 `121 / 357 / 369 / 113`、引用 `52 / 22 / 24 / 30`；文档级风险表 **29 张**（A 13、B 16），规则级主单元口径 **24 张**（R3 16、R4 8，另有 5 张在 B 排除区）。规范明确**表间重复关联不可相加充当独立总数**。 | O9 质量报告与缺陷统计必须分列“去重独立问题数”与“按目标/按规则关联数”，禁止把跨表关联行求和汇报为独立缺陷数。 |
| **5. 无核心依据禁直接采纳** | `consistency.py:139` 自动筛出缺乏 `core`（A 核心标准）支撑的 4 条骨干关系：`前置于`（`sk-rel-da645a0fb57dbad5`，仅 C 1）、`具备`（`sk-rel-deb9f196865fd834`，仅 B 1）、`伴随`（`sk-rel-d74afb2093cf2609`，仅 D 2）、`导致`（`sk-rel-38e8ecb6c03b2e60`，仅 D 1）；`tabular_review.py:483` 在回写时硬阻断对无 `core` 支持目标的直接采纳，强制走 O2 重起草或补核心证据。 | O6/O7 正式公理与规范约束准入同样要求至少 1 条 `core`（或复检升格后的 `formal_eligible`）证据支撑；仅有待核线索者只能留作候选/待决。 |
| **6. 跨条文口径冲突自动标示** | `consistency.py:11` 自动检出 2 组待定口径并写入 `consistency.json`：① **养护时长**（A119 一般 7 d / 洞口 100 m 内 14 d / 掺引气剂 14 d、A122 防裂不得短于 14 d、B333/B338 喷淋养生 7 d）；② **二衬台车监测仪配置强弱**（B291 宜加装 vs B298 应配置）。明确声明仅覆盖示例规则，**不能宣称已穷尽语义冲突**。 | O7 须扩展通用同对象同指标跨条文冲突检测器，任何未由专家裁定适用边界的冲突组不得合并为单一限值，须在 O9 阻断正式发布。 |

### 4.3 四分离落盘边界【已实现 + 拟议固化】

为杜绝“模型推断被当成原文”或“临时试跑被当成专家签审”，全流程强制维持四类信息的物理分离：

1. **原文（Source Evidence）**：永久只读落盘于 `ir/evidence.jsonl`（含 `source_text`、`quote`、`span`、`locator`、`table_context`）；不修改原字、原叠字（如 B116）或原印标点（如 B393“应，及时清洗”）。
2. **局部释读（Local Readings / Preview Bindings）**：落盘于 `routes.jsonl` 的 `local_readings`、`bindings.jsonl` 及下游 O4 旁表 `condition_nodes.jsonl`，明确标注 `status: "local_scope_pending" | "rule_example_pending_review"`，限定局部语境且不冒充完整语义抽取或专家定论。
3. **人工决定（Human Review Decisions）**：独占追加落盘于 `reviews/review_records.jsonl`（及 `reviews/imports/<batch_id>/` 原始回传文件归档），永远不被重跑覆盖。
4. **规范效力（Normative Authority & Eligibility）**：通过 `fact_status`、`source_grade`、`currency`（无权威证明一律 `unknown`）、`release_eligibility` 与 `case_checks.jsonl`（标注案例引述版本时效待核）独立表达，严禁将参考附录、工序说明或案例转述升格为通用强制规范。

---

## 五、自动校验体系

全链路自动校验分为 **L1 静态契约校验、L2 原文零篡改校验、L3 跨表与统计对账、L4 语义与逻辑图校验、L5 隔离与复现性校验** 五道防线。每道防线明确区分 **阻断级（Error，中止落盘或编译）** 与 **复核级（Needs Review / Warning，允许落盘但强制带标记送人工）**。

| 校验层级 | 覆盖模块 | 核心校验项 | 处置级别 | 实现状态 |
| --- | --- | --- | --- | --- |
| **L1 静态契约与 ID 校验** | 全链路（S2 + O1–O9） | Pydantic v2 `IRRecord(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)`；确定性 16 位 SHA-256 ID 验算（拒绝非规范或 LLM 自造 ID）；同层主键零重复；无证据不入库（`evidence_ids` 存在性校验）；`Scope` 禁止 `drafting`/`holdout`/`excluded` 重叠；`Skeleton` 强制 8–10 顶层类、禁“其他”类、关系域/值域闭环；`ExtractionRules` 强制 `R3→R1→R2→R4` 顺序与 `R1/R2` 双命中声明 | **阻断级（Error）** | S2/O2 `【已实现】`；O3–O9 旁表 `【拟议】` |
| **L2 原文零篡改校验** | O1-Lite / O1-Deep / O2 / O3 / O4 / O7 | `source_text[span[0]:span[1]] == quote` 逐字节校验；PDF `physical_page == page_idx + 1`、`block_path` 与 `bbox` 合法性校验；Docling `self_ref` 与原 Word 段落核对；`GeneralStatement(kind="definition")` 主体与定义文本须在 `quote` 中逐字存在；`RequirementStatement` 中 `value.raw_text` 与数值字段及 `modality_raw` 未在原文命中时强制标 `needs_review`；纯 `<td>` 无 `<th>` 表格及跨页续表强制标 `ambiguous_table_header`/`needs_review`；O3 CQ 锚词须同时出现在问题与原文 | 子串/坐标不符为 **阻断级**；数值/强弱词/表头告警为 **复核级** | S2 `jsonl_store.audit()`、O2 `o1_lite_contract.py` / `scripts/o2_recheck.py` `【已实现】`；O1-Deep/O3/O7 全量扫描 `【拟议】` |
| **L3 跨表与统计对账校验** | O2 / O4 / O5 / O6 / O7 | `consistency.reconcile()` 校验主单元、路由、grounding、审核明细计数守恒与覆盖统计一致；受限来源防越权；概念与待归类 `evidence_ids == union(statement.evidence_ids)`（`jsonl_store.py:172`）；概念锚点必须存在于当前骨架且 `mount_confidence >= min_mount_confidence`（否则强制退回 `unclassified.jsonl`）；同对象跨条文口径冲突自动扫描 | 统计不符/越权/断链为 **阻断级**；口径冲突为 **复核级（发布前须裁定）** | S2 `jsonl_store.py`、O2 `consistency.py` `【已实现】`；O4–O7 扩展 `【拟议】` |
| **L4 图结构、推理与陷阱校验** | S2 编译器 / O6 / O7 / O9 | `TopologicalSorter` 类继承无环校验；7 种合法 XSD 数据类型校验；基数 `0 <= min <= max` 校验；正式编译仅纳入 `approved`/`edited`/`frozen` 且拒绝悬空未审依赖（`DanglingUnapprovedDependencyError`）；`pyoxigraph` 排序序列化与内存往返解析三元组 100% 一致；O9 扩展 OWL 推理机一致性/不可满足类检查、工程陷阱扫描（部件误建子类、量值缺单位、强弱词缺失、无证据悬空、跨工况错配）及 SHACL 试抽校验 | 编译环路/悬空/XSD/往返失败/推理不一致为 **阻断级**；软性风格提示为 **告警级** | S2 `precheck.py` / `ttl_compiler.py` 与 v1 `validation/graph.py` `【已实现】`；推理机/SHACL/陷阱全集 `【拟议】` |
| **L5 隔离、准入与确定性重放校验** | O1 / O2 / O3 / O8 / O9 | 白名单归档路径与 SHA-256 校验（`opened_archives` 审计日志）；`holdout` 留存集物理隔离与越界读取即失败测试；O3 `blind_acceptance` 盲测题物理隔离校验；M7 双准入与 `trial_only` 阻断正式编译（`precheck.py:34`）；固定时点重复运行输出文件字节级一致；预览目录（`compiled/preview/`）与正式编译目录物理隔离 | **阻断级（Error）** | O2 4 归档白名单、固定时点 25 文件 + 2 `batch.json` 字节重放、S2 预览隔离 `【已实现】`；非空 `holdout` 与 `blind_acceptance` 越界测试 `【拟议】` |

---

## 六、质量门禁与独立验收规格

### 6.1 O1–O9 逐模块阶段门禁矩阵

每个阶段须满足对应门禁方可放行至下一阶段；**任何自动测试通过不得替代明确标注为“人工门禁”的专家确认**：

| 阶段门禁 | 检验对象与真实语料要求 | 必须满足的量化/刚性通过判据 | 门禁性质 | 当前状态 |
| --- | --- | --- | --- | --- |
| **G-O1-Lite** | 全量放行语料（禁止模拟样例） | 8 维契约 100% 通过 Pydantic 校验；原件与解析归档 SHA-256 100% 核对；`quote == source_text[a:b]` 100% 成立；M7 状态、空页、纯 `<td>`/续表告警零漏报；无权威证据者 `currency == "unknown"` | 自动门禁 | 四源试跑 `【已实现】`（V-O2-01 部分核验）；通用多库 `【待扩】` |
| **G-O2（冻结前置门禁）** | 三份独立版本 YAML + 审核回写 + 非空留存集 | ① 8–10 顶层类、无“其他”类、无 O6 细分子类、骨干关系端点闭合；② 37+ 目标全部完成获授权领域专家表格审核并写入独立 `reviews/review_records.jsonl`；③ 无 `core` 依据的关系已补核心依据或显式剔除/降格；④ `holdout` 非空且与 `drafting` 零交集、起草日志证明未读 `holdout` 正文；⑤ 正式发布候选文档全部通过 M7（无 `FAILED`/`UNCHECKED` 混入正式集） | **自动 + 强制人工门禁** | `【未通过 / 禁止冻结】`（v0.8 仅达“可送审”状态，留存四项阻断） |
| **G-O1-Deep** | 冻结版 O2 规则驱动全量范围内单元抽取 | 路由严格遵循 `R3→R1→R2→R4` 与 `R1/R2` 混合双命中；`RequirementStatement` 与旁表 `requirement_bindings.jsonl` 数值、强弱词、表注零篡改；多参数行/句 100% 原子拆分；案例来源 0 条进入 `RequirementStatement`；人工抽检核心条款/参数表对齐精度达标 | 自动 + 抽检门禁 | `【拟议】` |
| **G-O3** | 文档驱动 CQ + 业务专家独立盲编验收题 | 12 类标签严格按原文存在性生成（禁止凑类）；文档提炼 CQ 100% 绑定可核验原文锚点；明确标注 `source_type` 与 `eval_partition`；业务独立盲测题数量与核心场景覆盖经负责人审定，且完成与 O2/O4 工作目录的物理隔离校验 | **自动 + 专家审定门禁** | `【拟议】` |
| **G-O4** | 骨架挂载 + 待归类清单 + 二跳 CQ 补盲 | 5 类工程设计模式护栏 100% 执行（无部件误建子类、无扁平丢失多工况条件）；低置信度/歧义候选 100% 入 `unclassified.jsonl`（抽查已挂载项零“硬塞”）；所有 `dev_check` CQ 完成二跳检索并输出四分类缺口归因（`corpus_gap`/`retrieval_gap`/`schema_gap`/`evidence_restricted`） | 自动 + 抽检门禁 | `【拟议】` |
| **G-O5** | 分类归一化与冲突消解 | 类/对象属性/数据属性严格分通道归并（零跨类误并）；同义归并 100% 附原文定义比对与 `merge_history`；同名异义与高风险合并项 100% 进入人工表格复核 | 自动 + 人工复核门禁 | `【拟议】` |
| **G-O6** | TBox 模式（S2 L4 `OntologyElement`） | 10 个上位必填字段齐全；`TopologicalSorter` 无环、7 种 XSD 合法；正式元素全部经独立审核投影且零悬空未审依赖；S2 `compile_ttl` 确定性编译与 `pyoxigraph` 往返 100% 一致；TTL 仅挂 `ont:hasEvidence` 引用不内嵌坐标 | 自动 + 人工审核门禁 | S2 编译门禁 `【已实现】`；O6 建模流水线 `【拟议】` |
| **G-O7** | 多工况规范约束与可执行规则 | 100% 源自已审核 `core`/`formal_eligible` 证据；多工况中间节点无损映射至 `shapes.ttl` 与 `rules.json`；`strength_unstated` 与跨条文冲突组 100% 获专家裁决标记（未裁决项不得生成强阻断规则）；A101/A113/A119/A069/A126 类正反例回归 100% 通过 | 自动 + 专家裁决门禁 | `【拟议】` |
| **G-O8** | 实例与事实（按需） | `trial` 模式仅作 O9 路径试跑且物理隔离；`formal` 模式强制绑定 O10 冻结版本号与摘要；案例事件按 `case_id` 严隔离、零跨案例拼接；实测数值 100% 绑定原文证据 | 自动门禁 | `【拟议】` |
| **G-O9（终验移交 O10 门禁）** | 综合质量报告 + 业务盲测隔离 + 留存复用 | ① 语法/往返/推理机一致性/不可满足类阻断错误为 **0**；② 工程陷阱阻断项为 **0**；③ **业务独立盲测题（`blind_acceptance`）** 分桶汇报通过率、查询路径与原文证据完整率，且审计日志证明盲测题零泄露至 O2/O4；④ **`holdout` 留存标准文档** 在不改冻结规则前提下汇报直接挂载率、待归类占比与规则复用率；⑤ 所有未决语义冲突已闭环或形成带授权签名的豁免项 | **独立综合门禁（移交 O10 终审）** | `【拟议】` |

### 6.2 O2 v0.8 实际验收盘点【已实现核对】

对照定稿规格 `docs/specs/O2-domain-scope-skeleton.md` §7.3 与 `docs/O2-acceptance-v0.8.md`，当前 `data/o2-v08/` 实际验收边界如下（绝不夸大已完成范围）：

| 验收项 | 规格目标 | O2 v0.8 实测核验结果 | 尚未满足 / 阻塞项 |
| --- | --- | --- | --- |
| **V-O2-01** | `O1-Lite v0.1` 8 项完备性与体检 | 四源 737 单元通过 Pydantic 校验；原件 PDF/Word 哈希与解析归档逐项核对；534 处强弱词位置审计无剩余差异（486 信号、48 排除）；52 处引用候选分级（31 外标分属 12 缺失键、9 自身、7 排除、5 未知）；A/B 独立重跑 M7 复检（A WARNING 7 条、B WARNING 22 条，均 `terms=pass`、`rag/cq=review`） | 仍限四份锁定试跑输入（`status="trial_input_unfrozen"`）；B187/214/283/284 等局部条件信号漏检及原图/OCR/官方勘误/现行性未核 |
| **V-O2-02** | 功能区保底防漏选 | 已核 A067–069（`5.5 质量检测`，含表 3 五列六项）全部保底纳入；B062–064 混合章节恢复 R2；B114/119/126 修复同级编号标题使表 5/6/7/8 归入正确章节（B 章节路径 94→97） | 仅验证四源定向回归，尚未在未试跑标准上验证泛化 |
| **V-O2-03** | 起草集与留存集严格隔离 | 已核 `index.json` 的 `opened_archives` 仅打开四份锁定归档，未读取共享 `units.jsonl` 或 DB63 | **`no_holdout`**：`holdout: []` 为空，非空留存集的物理隔离与越界读取阻断测试尚未实跑验收 |
| **V-O2-04** | 顶层骨架 8–10 类合规性 | 9 个平级顶层类（无“其他”类、无 O6 子类）+ 20 条骨干关系端点闭合；2200 行 `review_evidence.csv` 全覆盖 37 目标 | **`expert_review_pending`**：尚未经领域专家真实审核确认；4 条骨干关系缺少 `core` 依据被 `consistency.json` 标为禁止直接采纳 |
| **V-O2-05** | 表格审核与回写 YAML 闭环 | 已导出空白 4 Sheet XLSX 与 CSV（逐格一致）；`tests/test_o2_real.py` 在隔离临时副本上验证了回写升版、过期拒绝、无核心支持拒绝与防覆盖保护（41 项测试 + Ruff 全通过，固定时点重放 25 确定性文件 + 2 `batch.json` 字节一致） | 真实批次 `data/o2-v08/` 中 `reviews/review_records.jsonl` 为空（零真实人工回写与签名） |
| **V-O2-06** | 3+1 规则覆盖与留存文档复用 | 已产出 489 路由单元（R1 19、R2 109、R3 16、R4 346，含 B287 唯一双路由）、248 排除单元、35 单元 100 条绑定示例（`complete_extraction: false`） | 未冻结配置、未启动 O1-Deep/O4 下游、未执行留存标准复用率与待归类清单真实检验 |

### 6.3 O9 业务盲测隔离与独立验收设计【拟议】

为从制度与技术双层面根除“自己出题自己答”，O9 独立验收必须同时执行 **双隔离 + 分桶汇报 + 负例回归**：

1. **双盲隔离机制**：
   - **题集隔离**：O3 产出的 `cq_registry.jsonl` 必须按 `eval_partition` 拆分为 `dev_check`（允许 O4 读取用于跨章查漏补盲）与 `blind_acceptance`（仅存储于受控隔离路径或带访问权限标识，O2/O1-Deep/O4 流水线运行日志须审计确认**零读取** `blind_acceptance`）；
   - **文档隔离**：`scope.yaml` 的 `holdout` 留存标准文档在 O2 起草与规则调参期间物理屏蔽，仅在冻结版本上由 O9 驱动只读试跑评估复用率；
   - **防泄漏审计**：O9 启动前自动比对 S3 历史任务读取清单（`opened_archives` / `read_cq_files`），一旦检测到 `blind_acceptance` 题目或 `holdout` 文档曾被 O2/O4 读取，直接判定 **盲测污染（`BLIND_EVAL_CONTAMINATED`）** 并阻断验收通过。
2. **分桶独立指标汇报**：O9 验收报告（`blind_eval_report.json`）强制分四桶独立呈现，严禁合并为一个总通过率：
   - 桶 A：`llm_extracted + dev_check`（系统提炼开发题）
   - 桶 B：`expert_verified + dev_check`（专家审定开发题）
   - 桶 C：**`expert_authored + blind_acceptance`（业务独立盲测题——核心放行指标）**
   - 桶 D：**`holdout` 留存标准泛化复用指标**（直接挂载率、待归类占比、数值/强弱词零篡改率、规则未改前提下的缺口四分类分布）
3. **强制反例与边界回归集**：O9 验收必须纳入本领域已暴露的典型反例回归（禁止退化）：
   - 多工况不串值（A101 曲线半径 1200 m 不得落入台车长度；A113 两侧 1.0 m 与同侧 0.5 m 位置与语气不互换）；
   - 防跨行错配（A119 初凝禁令不连接他行强度；B037 设备枚举不生成虚假工序/材料边；B125 监测仪名称不生成缺陷实例）；
   - 检验分层与联合判据（A068–069 浇筑前时点继承、非对称偏差 +10/−5 mm、A126 厚度 AND 联合判据及立模后/双车道/三四车道分支、A093/A095 外标号不误当频率或方法）；
   - 来源与范围隔离（B020“除盾构和TBM外”范围排除继承；D073/D092 案例不升级为通用规范；D075 与 D092 跨案例不拼接）。

### 6.4 当前待决事项（须领域专家与项目负责人拍板）【待决】

以下事项属于业务口径或项目治理决策，**不得由自动化脚本或工程规格越权代裁**，详见配套 [差异清单](O1-O9-gaps-v1.md)：

1. **O2 v0.8 37 个审核目标真实复审**：获授权领域专家须审阅 `data/o2-owner/v08` 空白四表与专题讨论表，完成正式回写（严禁沿用已废止的旧代审建议）。
2. **两类已检出口径冲突与条款歧义裁定**：
   - A119（一般 7 d、洞口 100 m 内 14 d、掺引气剂 14 d）、A122（防裂不得短于 14 d）与 B333/B338（喷淋养生 7 d）的适用条件与冲突裁定；
   - B291（宜加装）与 B298（应配置）隧道二衬拱顶空洞预防监测仪在“设备选型 vs 加工安装”两层语境下的强度裁定；
   - A101“黄土隧道及平曲线半径小于 1200 m 的隧道”并列逻辑（AND 还是 OR）、A069 断面间距原文、A118 带符号偏差（`≤` 与 `±50`）、A126 方法冒号（`目测:地质雷达探测`）、B293 并列材料归属、B393 标点异常、B397“可焊接”能力与许可辨析。
3. **四条无 `core` 支撑的骨干关系处置**：`前置于`（仅 C）、`具备`（仅 B）、`伴随`（仅 D）、`导致`（仅 D）是补充核心规范证据、降格为旁表/案例关系，还是移出顶层骨架。
4. **事故事件建模策略与领域接口边界**：事故是维持“独立案例记录（按 `case_id` 隔离）”还是增设第 10 个顶层类；防排水、初支、仰拱填充、B 参考附录与 D 铁路案例的采信边界；16 处案例引述（`case_checks.jsonl`）及 5 处未知引用/书目的原件核对。
5. **留存验证材料与 `trial_only` 文档转正路径**：由项目负责人决定独立留存验证标准文档（不在本任务中提前筛选或指定），并明确 B（4970）复检修复与 C/D 两份 Word 补做 M5–M7 质检的排期。
