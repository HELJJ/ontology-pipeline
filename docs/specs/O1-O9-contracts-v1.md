# O1–O9 模块数据契约 V1.0 初稿

目录依次为契约边界、O1/O2 实物、O3 问题与检索、O4 陈述与挂载、真实走查、O5–O9 交接与错误处理。参见 [总规](O1-O9-design-acceptance-v1.md) 和 [差异清单](O1-O9-gaps-v1.md)。

**结论**　现有 routes 与 bindings 只能支撑候选和复查。原文、局部释读、人工决定、规范效力分开保存。扩展字段通过独立旁表关联，不能直接写入 S2 严格模型。


> **文档状态**：V1.0 初稿（供任务评审；O3–O9 契约为设计提案，非开发、选样或发布授权）  
> **文档路径**：`docs/specs/O1-O9-contracts-v1.md`  
> **核对基线**：`src/ontology/support/ir/{base,models,review,config_store,jsonl_store,tabular_review}.py`、`src/ontology/support/compiler/{precheck,ttl_compiler}.py`、`src/ontology/scope/{o1_lite_contract,boundary,review_bridge,consistency,usage,rules_drafter}.py`、`data/o2-v08/`（代码 `194edfe`）  
> **状态标签**：`【已实现】`（当前代码及 `data/o2-v08/` 实物核对一致）、`【已定未实现】`（上位规格已确认，待编码）、`【拟议】`（V1.0 新增契约提案）、`【待决】`（待专家或负责人拍板）。

---

## 一、契约边界与全局约定

### 1.1 S2 严格模型护栏与旁表关联原则【已实现（S2）+ 拟议固化（O3–O9）】

S2 基类 `IRRecord`（`src/ontology/support/ir/base.py:40`）全局锁定：

```python
ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)
```

由此形成本契约体系的三条刚性工程约束：
1. **严禁向 S2 严格模型塞扩展字段**：`Evidence`、`GeneralStatement`、`RequirementStatement`、`Concept`、`UnclassifiedItem`、`OntologyElement`、`ReviewRecord` 及三份 YAML 配置模型均禁止未声明字段；O2 的路由/绑定/提醒/引用审计，以及 O3–O9 的二跳检索轨迹、多工况中间节点细节、候选元素载荷、盲测评估矩阵等扩展属性，**一律通过独立旁表（Sidecar JSONL/JSON）按确定性主键关联**。
2. **四分离物理落盘**：
   - **原文证据**：仅存 `ir/evidence.jsonl`（只读真相源，包含 `source_text`、`quote`、`span`、`locator`、`table_context`）；
   - **局部释读与候选结构**：存 `routes.jsonl`（`local_readings`）、`bindings.jsonl`、旁表 `requirement_bindings.jsonl` / `condition_nodes.jsonl` / `element_candidates.jsonl`；
   - **人工决定**：独占追加存 `reviews/review_records.jsonl`，流水线重跑绝不覆盖、不截断；
   - **规范效力与准入**：由 `fact_status`、`m7_status`、`release_eligibility`、`source_grade`、`currency` 及 `case_checks.jsonl` 显式承载，禁止隐式升级。
3. **文件编码与原子写盘【已实现】**：所有 JSONL 严格 UTF-8（无 BOM）、单行紧凑 JSON、`\n` 结尾，重写走 `.tmp → flush + fsync → os.replace()`；CSV 审核/索引表统一 UTF-8-SIG 兼容电子表格；`reviews/review_records.jsonl` 仅在 `FileLock` 保护下追加写。

### 1.2 全链路确定性 ID、IRI 与 `elem_id` 统一规范【已实现（S2/O2）+ 拟议贯通（O3–O9）】

所有持久化主键均通过 `identifier(prefix, *keys) = prefix + "-" + fingerprint(keys)[:16]`（SHA-256 规范化 JSON 摘要前 16 位小写十六进制；文本经 NFKC + casefold + 折叠空白规范化）由程序确定性生成，**严禁接受 LLM 自造 ID**。正式 IRI 固定为 `urn:ontology:<project_slug>:<id>`（如 `urn:ontology:tunnel-secondary-lining:el-cls-<16hex>`）。

| 层级 / 旁表对象 | 前缀与格式 | 字段名约定 | 确定性指纹输入键 | 状态 |
| --- | --- | --- | --- | --- |
| L1 `Evidence` | `ev-<16hex>` | `evidence_id` / `id` | `(document_sha256, result_sha256, parser, locator_json, span[0], span[1], sha256(quote))` | `【已实现】` |
| O1-Lite `Section` | `sec-<16hex>` | `section_id` | `(document_sha256, section_path)` | `【已实现】` |
| O2 `TopClass` / `BackboneRelation` | `sk-cls-<16hex>` / `sk-rel-<16hex>` | `skeleton_anchor_id` / `target_id` | 骨架起草/新增规则对规范名取 16 位哈希（注：v0.8 实体类/关系已落盘稳定 ID） | `【已实现】` |
| O2 规则绑定示例（试跑预览） | `preview-<16hex>` | `binding_id` | 来源版本/单元/表行列/分项/分支/原句规范键 | `【已实现】` |
| L2 `GeneralStatement` | `stmt-<16hex>` | `statement_id` / `id` | `(kind, norm(subject), norm(predicate), norm(object), sorted(evidence_ids))` | `【已实现】` |
| L2 `RequirementStatement` | `req-<16hex>` | `statement_id` / `id` | `(subject, parameter, action_requirement, comparator, value, unit, modality, conditions, exceptions, inspection_method, inspection_frequency, sorted(evidence_ids))` | `【已实现】` |
| L3 `Concept` | `con-<16hex>` | `concept_id` / `id` | `(concept_kind, norm(canonical_label), skeleton_anchor_id)` | `【已实现】` |
| L3 `UnclassifiedItem` | `unc-<16hex>` | `unclassified_id` / `id` | `(candidate_kind, norm(surface_label), sorted(statement_ids))` | `【已实现】` |
| **L4 `OntologyElement`（正式 `elem_id`）** | `el-cls-<16hex>` / `el-op-<16hex>` / `el-dp-<16hex>` / `el-ax-<16hex>` | **`elem_id`**（对应 S2 `Element.id`） | `(type, canonical_key, derivation.skeleton_version)` | `【已实现（S2）】` |
| 独立审核 `ReviewRecord` | `rev-<16hex>` | `review_id` | `(target_type, target_id, reviewed_at.isoformat(), reviewer, sequence_no)` | `【已实现】` |
| O3 `CompetencyQuestion` | `cq-<16hex>` | `cq_id` | `(source_type, eval_partition, norm(question_text), scope_digest)` | `【拟议】` |
| O3 二跳检索轨迹 `TwoHopRetrievalTrace` | `hop-<16hex>` | `trace_id` | `(cq_id, query_digest, corpus_digest, index_digest)` | `【拟议】` |
| O4 候选旁表 `ElementCandidate` | `el-cand-<16hex>` | **`elem_id`**（挂载定型前候选 ID；入 O6 后映射至 `el-cls/op/dp/ax-*` 并保留 `source_candidate_ids`） | `(candidate_kind, norm(canonical_label), skeleton_anchor_id, skeleton_version)` | `【拟议】` |
| O4/O7 多工况中间节点 `ConditionBindingNode` | `cnd-<16hex>` | `node_id`（O7 形式化后挂 `elem_id: el-req-<16hex>`） | `(source_version, unit_id, row, column, item, branch, span, norm(raw))` | `【拟议】` |
| O7 规范约束 / 规则 | `el-req-<16hex>` / `el-rul-<16hex>` | `elem_id` / `rule_elem_id` | `(target_elem_id, node_id, rules_version)` | `【拟议】` |
| O8 实例 / 观测节点 | `el-ins-<16hex>` / `el-obs-<16hex>` | `elem_id` / `instance_id` | `(mode, class_elem_id, norm(entity_key), case_id_or_doc_sha)` | `【拟议】` |
| O9 验证发现 / 修复工单 | `fnd-<16hex>` / `rep-<16hex>` | `finding_id` / `repair_id` | `(check_code, target_elem_id_or_cq_id, detail_digest)` | `【拟议】` |

> **`elem_id` 全链路贯通约定**：下游旁表与报表（O4 挂载候选、O5 归并日志、O6 TBox 关联、O7 规范约束目标、O8 实例类型、O9 缺陷与 CQ 查询路径）统一使用字段名 `elem_id` 引用本体元素。O4 候选阶段取 `el-cand-<16hex>`（同时携带 `concept_id: con-<16hex>`）；进入 O6 写入 S2 `ir/elements.jsonl` 时，`elem_id` 精确等于 S2 `OntologyElement.id`（`el-cls/op/dp/ax-<16hex>`），并通过 `canonical_key` 保持标签修订后 IRI 稳定；O5 合并旧候选 ID 全部沉淀入 `merge_history` 不可丢失。

---

## 二、O1/O2 实物契约核对【已实现】

以下契约全部对照 `src/ontology/support/ir/`、`src/ontology/scope/` 源码与 `data/o2-v08/` 实际落盘文件逐字段核实。

### 2.1 L1 `Evidence`（`ir/evidence.jsonl`，v0.8 实测 737 行）

| 字段名 | 类型 | 必填 | 约束、引用与实测口径 |
| --- | --- | --- | --- |
| `id` | `str` | 是（留空自算） | `ev-<16hex>`；传非空值时验算不一致即报 `noncanonical id` |
| `schema_version` | `Literal["2.0"]` | 是 | 固定 `"2.0"` |
| `document_sha256` | `Digest` | 是 | 原件 64 位小写 SHA-256（v0.8 已复核 PDF 与原 Word SHA） |
| `result_sha256` | `Digest` | 是 | 解析归档/JSON 的 64 位 SHA-256 |
| `release_version` | `int \| None` | 条件必填 | `parser=="mineru"` 且 `m7_status in {"PASS","WARNING"}` 时必填（如 A 为 `5`）；Docling 或 `FAILED` 可为 `None` |
| `m7_status` | `enum` | 是 | `PASS` / `WARNING` / `FAILED` / `UNCHECKED` |
| `waiver_ref` | `Text \| None` | 条件必填 | `m7_status=="FAILED"` 时必填（v0.8 中 B 引用试跑依据，非正式发布豁免） |
| `parser` | `Literal["mineru","docling"]` | 是 | 须与 `locator` 类型严格匹配（`mineru↔PdfLocator`，`docling↔DoclingLocator`） |
| `unit_id` | `Text` | 是 | 文档短前缀 + 序号（如 `cc4aa4ac-119`、`4e083948-293`、`63b9166c-092`） |
| `unit_kind` | `enum` | 是 | `heading` / `paragraph` / `clause` / `term` / `table` / `list` / `caption` |
| `section_path` | `tuple[Text, ...]` | 是 | 章节路径（v0.8 已修复 B114/119/126 同级标题，B 路径数 94→97） |
| `clause_no` | `Text \| None` | 否 | 条款号或表号 |
| `locator` | `PdfLocator \| DoclingLocator` | 是 | `PdfLocator`: `physical_page==page_idx+1`、`block_path=="/pages/{page_idx}/blocks/{block_idx}"`、`bbox[0]<=bbox[2] && bbox[1]<=bbox[3]`；`DoclingLocator`: `self_ref`、`prov`（v0.8 实测 270 个 Docling 节点 `prov=[]`） |
| `source_text` / `quote` / `span` | `Text` / `Text` / `tuple[int,int]` | 是 | 强校验 `0 <= a < b <= len(source_text)` 且 `source_text[a:b] == quote` |
| `table_context` | `TableContext \| None` | 否 | 含 `headers`(非空)、`caption`、`notes`、`is_continued`、`no_th_only_td`（v0.8 共 29 表全部 `no_th_only_td=true`） |
| `fact_status` | `enum` | 是 | `normative_source` / `process_source` / `case_pending_verification` / `reference_only` |

### 2.2 `O1-Lite v0.1`（`o1_lite.trial.json`，v0.8 摘要 `040f9346...`）

顶层严格模型 `Lite(IRRecord)`（`o1_lite_contract.py:185`）必填字段：`schema_version: "0.1"`、`status: "trial_input_unfrozen"`、`generated_at: datetime(UTC)`、`corpus_digest: Digest`、`corpus_tf: dict[str,int]`、`corpus_df: dict[str,int]`，以及 **8 维字典**（均以 64 位 `document_sha256` 为键，强制与输入清单文档集合完全一致）：
1. `document_types`（`Kind`：`filename`, `document_type`, `genre`, `basis`, `confidence`）
2. `versions_and_duplicates`（`Version`：`standard_code`, `year`, `currency="unknown"`, `duplicates`, `near_duplicates`, `publication_and_reference_notes`, `replacement_clues`）
3. `sections_and_zones`（`list[Section]`：`section_id`, `section_path`, `level`, `pages`, `unit_count`, `characters`, `tables`, `zones`, `unit_ids`）
4. `table_headers`（`list[Header]`：`unit_id`, `section_path`, `caption`, `headers`, `notes`, `is_continued`, `no_th_only_td`, `merged_cells_complex`, `parent_id`, `needs_review`）
5. `terms_and_keywords`（`Words`：`terms`[含 `label/english/unit_id/definition/definition_id`], `aliases`, `tf`, `header_tf`, `before`, `after`）
6. `parse_quality`（`Quality`：`parser`, `m7_status`, `result_sha256`, `gate_reasons`, `empty_pages`, `waiver_ref`, `image`, `equation`, `unverified_continuations`, `unresolved_boundaries`）
7. `normative_references`（`References`：`corpus_scope="four_pinned_archives_only"`, `citations`, `candidates`, `missing_from_corpus`；校验 `citations`/`missing_from_corpus` 与 `candidates` 严格自洽）
8. `condition_exception_signals`（`dict[signal_group, dict[signal_text, list[unit_id]]]`，含 `modality`/`stage`/`condition`/`exception`）

### 2.3 O2 三份版本化配置 YAML（`configs/versions/<kind>/<kind>_<version>_<digest8>.yaml`）

| 配置文件 | v0.8 实测摘要前 8 位 | 核心必填字段与 Pydantic 强约束（`config_store.py`） |
| --- | --- | --- |
| `scope.yaml` | `4da192f8`（`v0.8`, `draft`） | `project_slug`、`o1_lite_digest`、`created_at`(UTC)、`domain`(`theme/application/granularity/in_scope/out_of_scope/fact_policy`)、`section_policy`（必排除 `front_matter`/`normative_refs`，必保底 `terms_definitions`/`parameter_table`/`inspection_acceptance`，二者零交集）、`documents`(`drafting>=1`、`holdout`、`excluded` 三集合零交集；`FAILED`/`UNCHECKED` 强制 `release_eligibility="trial_only"`) |
| `skeleton.yaml` | `9c3a4971`（`v0.8`, `draft`） | `scope_version`、`scope_digest`、`o1_lite_digest`、`constraints`(`8–10` 类、`forbid_misc_catchall_class=True`、`subclasses_deferred_to="O6"`)、`top_classes`(8–10 项，v0.8 为 **9 类**，禁“其他/杂项”，`supporting_doc_shas <= drafting`)、`backbone_relations`(v0.8 为 **20 条**，`domain_class_ids`/`range_class_ids` 均闭合于 `top_classes`)、`unclassified_policy`(`enabled=True`, `route_to="unclassified.jsonl"`, `min_mount_confidence=0.7`, `review_trigger_min_frequency=3`) |
| `extraction_rules.yaml` | `ec3b6e4d`（`v0.8`, `draft`） | `scope_version`、`skeleton_version`、`skeleton_digest`、`routing_order == ["R3_table","R1_terminology","R2_normative_clause","R4_open_fallback"]`、`allow_multi_match == [["R1_terminology","R2_normative_clause"]]`、`rules`(精确 4 条，R1–R4 各必填 `match`、`validation.require_exact_quote=True`、R2 必填槽位与原子拆参、R3 四项表预处理与按格拆参、R4 案例映射 `case_pending_verification` 与待归类策略) |

### 2.4 O2 旁表产物（`data/o2-v08/` 实测结构，仅供候选与复查）

| 文件 | 实测行数 | 关键字段与 ID 引用 | 与下游的关系边界 |
| --- | ---: | --- | --- |
| `routes.jsonl` | 737 | `document_sha256`、`unit_id`、`evidence_id`→`ev-*`、`section_id`→`sec-*`、`zones`、`selection`(`guaranteed/context/excluded`)、`source_grade`(`core/quality_pending/terms_process_only/risk_cq_only`)、`local_readings`、`rules`(命中规则 ID 列表，B287 双命中)、`fact_status`、`topic`、`use`、`binding_ids`→`preview-*`、`statement_status`、`scope`、`definition`(含 `definition_id` 与双 `evidence_ids`)、`alias`、`table_evidence_ids`、`list_groups`/`list_evidence_ids`、`case_id`、`needs_review`、`review_notices` | O1-Deep 全量路由输入与 O3/O4 跨单元（定义/列表/指表）二跳链接底表；`local_readings` 限紧邻动作且标 `local_scope_pending` |
| `bindings.jsonl` | 100（覆盖 35 单元） | `id`→`preview-*`、`source_version`、`document_sha256`、`unit_id`、`section_path`、`status="rule_example_pending_review"`、`subject`、`subject_role`、`objects`、`parameter_or_action`、`condition`、`exception`、`polarity`、`modality`、`comparator`、`value`、`unit`、`inspection`（多方案数组）、`branch`、`row`/`column`/`item`/`logical_row`、`span`、`raw`、`scope`、`evidence_ids`→`ev-*`、`review`、以及按需扩展键（`priority_over`、`joint`/`joint_group`、`prerequisite`、`time_origin`、`prevention_target`、`deviation`、`indicator_definition`、`location`） | **仅规则示例与复查预览**（`complete_extraction: false`），为 O4/O7 多工况中间节点旁表契约提供真实蓝本 |
| `grounding.jsonl` | 904 | `source_grade`、`target`→`sk-cls-*`/`sk-rel-*`、`label`、`role`、`layer`、`unit_id`、`evidence_id`、`evidence_ids`、`anchors`、`domain_anchors`/`range_anchors`、`domain_evidence_id`/`range_evidence_id`、`basis`、`binding_id`→`preview-*`、`assertion`、`modality`、`polarity`、`raw` | 支撑骨架 9 类 20 关系的候选依据明细，经 `consistency.py` 校验端点锚词必存于对应原文 |
| `review_notices.jsonl` | 121 | `unit_id`、`evidence_id`、`locator`、`span`、`category`（强弱词/引用/示例/表结构/上下文）、`reason`、`binding_id`、`message` | 独立去重提醒表；表间关联不可重复相加 |
| `reference_audit.jsonl` | 52 | `source_unit_id`、`evidence_id`、`document`、`section`、`locator`、`fact_status`、`zone`、`raw`、`canonical`、`kind`、`status`(`self/present/missing/unknown/excluded`)、`in_corpus`、`ref_title`、`title_source_unit_id`、`span`、`reason` | 支撑 O3/O4 二跳检索判定 `corpus_gap`（如 12 个缺失外标键） |
| `case_checks.jsonl` | 16 | `unit_id`、`citation`、`case_year`、`date_unit`、`currency_pending`、`checks`（逐分项 `raw`/`span`/`status="version_item_text_pending"`） | 案例引述核查旁表，防止跨年代/跨行业转述冒充现行规范 |
| `consistency.json` | 1 文件 | `primary_units`(737)、`links`(2200)、`support`(37 目标按 `source_grade` 计数)、`blocked_without_core`(4 条关系)、`conflicts_pending`(2 组待定口径) | 跨表对账与人工审核阻断输入 |
| `review_evidence.csv` | 2200 条记录（CSV 含换行符共 2210 物理行） | 43 列，首列 `target_id` 连接 4 张审核表与 737 主单元，末两列 `source_grade`、`local_readings` | 人工审核配套明细索引（不参与导入） |

---

## 三、O3 能力问题与二跳检索契约【拟议】

O3 模块（`src/ontology/cq/` 重构，旁表落盘于 `<project_root>/o3/`，不修改 S2 严格模型）承接冻结版 `scope.yaml`、`skeleton.yaml`、`routes.jsonl`、`reference_audit.jsonl` 与 S1 检索服务，输出三份严格 Pydantic v2 产物：`cq_registry.jsonl`、`two_hop_traces.jsonl` 与 `cq_audit_summary.json`。

### 3.1 `CompetencyQuestion`（`o3/cq_registry.jsonl`）【拟议】

| 字段名 | 类型 | 必填 | 约束、ID 引用与校验规则 |
| --- | --- | --- | --- |
| `cq_id` | `str` | 是（程序生成） | `cq-<16hex>`，确定性指纹 `(source_type, eval_partition, norm(question), scope_digest)`，禁 LLM 自造 ID |
| `schema_version` | `Literal["1.0"]` | 是 | 固定 `"1.0"` |
| `scope_version` / `scope_digest` | `Version` / `Digest` | 是 | 绑定 O2 冻结版 `scope.yaml`（试跑期须明标 `trial_unfrozen`） |
| `source_type` | `Literal["llm_extracted", "expert_verified", "expert_authored"]` | 是 | 显式区分系统文档提炼、专家审定修订与业务专家独立盲编 |
| `eval_partition` | `Literal["dev_check", "blind_acceptance"]` | 是 | **硬隔离键**：`llm_extracted` 强制仅允许 `dev_check`；`blind_acceptance` 仅允许 `expert_authored`（或独立盲审确认）且对 O2/O1-Deep/O4 物理不可读 |
| `question` | `Text` | 是 | 原子化中文完整问句，须以 `?` 或 `？` 结尾；复合问题强制拆分为多条原子 CQ |
| `cq_category` | `Literal["定义","分类","组成","关系","属性","数值","条件","约束","过程","实例","判定","溯源"]` | 是 | 12 类按需标注，**严禁为了凑齐 12 类凭空杜撰问题** |
| `user_role` | `Text` | 是 | 目标业务角色（如施工质检员、监理工程师、设备选型工程师、安全审计员） |
| `story_id` | `Text \| None` | 否 | 关联 `user_stories.json` 中的业务场景 ID |
| `answer_type` | `Literal["entity","list","number_with_unit","range_or_tolerance","boolean","procedure","inspection_plan","citation","structured_condition_matrix"]` | 是 | 预期返回形态，用于指导 O9 查询计划生成 |
| `expected_skeleton_classes` | `tuple[str, ...]` | 是（`min_length=1`） | 引用 O2 `skeleton.yaml` 合法 `sk-cls-<16hex>`，校验全部存在于绑定骨架 |
| `expected_skeleton_relations` | `tuple[str, ...]` | 否 | 引用合法 `sk-rel-<16hex>` |
| `anchor_terms` | `tuple[Text, ...]` | 条件必填 | `source_type in {"llm_extracted","expert_verified"}` 时 `min_length=1`，且至少 1 个锚词（长度 ≥2）同时字面出现于 `question` 与绑定 `Evidence.quote` |
| `evidence_ids` | `tuple[str, ...]` | 条件必填 | `llm_extracted`/`expert_verified` 时 `min_length=1` 且全部存在于 `ir/evidence.jsonl`（禁引用 `excluded` 单元）；`expert_authored` 盲编题在盲测前允许为空元组 `()`，由 O9 核验时填补查证轨迹 |
| `source_grade_ceiling` | `Literal["core","quality_pending","terms_process_only","risk_cq_only","blind_ungrounded"]` | 是 | 标识该 CQ 依据的最高证据等级；若仅源自 D 案例（`risk_cq_only`），只能标记为风险/场景类问题，不得要求返回强制国家/地方标准限值 |
| `acceptance_weight` | `Literal["must_pass","should_pass","exploratory"]` | 是 | O9 验收权重；`blind_acceptance` 必设权重 |
| `two_hop_trace_id` | `str \| None` | 否 | 指向 `o3/two_hop_traces.jsonl` 的 `hop-<16hex>`（`blind_acceptance` 在 O3 阶段强制为 `None`，由 O9 独立执行生成） |
| `review_status` | `Status` | 是 | 运行态由 `reviews/review_records.jsonl` 动态投影 |
| `derivation` | `Derivation` | 是 | 记录产生模块、模型/Prompt 版本或专家录入标识 |

### 3.2 二跳检索轨迹与四分类缺口判定（`o3/two_hop_traces.jsonl`）【拟议】

面向跨章节、跨表注、续表与转引查询（如“某工序控制指标 → 对应检验方法与频率 → 适用例外条件”），规定 S1 受控两跳检索与缺口归因契约：

| 字段名 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- |
| `trace_id` | `str` | 是 | `hop-<16hex>` |
| `cq_id` | `str` | 是 | 引用 `cq_registry.jsonl` 合法 `cq-<16hex>` |
| `consumer_stage` | `Literal["O3_grounding","O4_gap_check","O9_blind_eval"]` | 是 | 审计调用阶段；`eval_partition=="blind_acceptance"` 的 CQ 仅允许 `O9_blind_eval` |
| `allowed_doc_shas` | `tuple[Digest, ...]` | 是 | 本次检索允许的白名单文档摘要（严格隔离 `holdout` 与未放行文档） |
| `hop1_query` | `Text` | 是 | 第一跳检索问句/锚词查询 |
| `hop1_hits` | `tuple[HopHit, ...]` | 是 | 第一跳命中列表；每项含 `evidence_id`、`unit_id`、`document_sha256`、`score`、`retrieval_channel`（`dense`/`bm25`/`rrf`/`full_scan`）、`source_grade`、`m7_purposes` |
| `hop2_expansion_edges` | `tuple[HopEdge, ...]` | 是 | 第二跳确定性/检索扩展路径；每项含 `from_evidence_id`、`edge_kind`（`parent_table` / `continued_table` / `table_navigation` / `list_children` / `definition_pair` / `section_neighbor` / `normative_reference` / `entity_relation_hop`）、`to_evidence_id`（外标未入库时为 `None`）、`ref_canonical`（引用标准键，如 `JTG/T3660`） |
| `hop2_hits` | `tuple[HopHit, ...]` | 是 | 第二跳扩展命中的附加证据列表（同样校验在 `allowed_doc_shas` 白名单内） |
| `full_scan_cross_check` | `bool` | 是 | 是否已与 O1 全量 `routes.jsonl`/`reference_audit.jsonl` 交叉核对（判定 `retrieval_gap` 与 `corpus_gap` 的必要依据） |
| `gap_classification` | `Literal["no_gap","corpus_gap","retrieval_gap","schema_gap","evidence_restricted"]` | 是 | **核心缺口归因枚举**（见下表判定逻辑） |
| `gap_detail` | `Text \| None` | 条件必填 | 非 `no_gap` 时必填：列出缺失外标键（如 `JTG/T3660`）、未召回但全量存在的 `unit_id`、落入 `unclassified.jsonl` 的 `unc-*` ID，或受限 `source_grade` |

**二跳检索四分类缺口判定规则（强制确定性判定，禁止自由猜测）**：
1. **`corpus_gap`（语料真缺口）**：Hop-1 与 Hop-2 均无足够原文，且 `full_scan_cross_check=True` 证实全量 `routes.jsonl` 中无对应陈述，或 Hop-2 触达 `reference_audit.jsonl` 中 `status=="missing"` 的未入库外标（如 `JTG/T3660`、`JGJ107`、`JTGF80/1`）。
2. **`retrieval_gap`（检索召回缺口）**：Hop-1（Top-K 混合检索）漏检，但通过 Hop-2 邻接结构链接（如 A068→A069 指表、A118→A119 续表、B287→B288–298 列项）或 O1 全量扫描找回有效原文证据。用于驱动 S1 检索器/切块优化，**不归咎于本体骨架**。
3. **`schema_gap`（骨架/模式缺口）**：原文证据在 `core`（或合法正式源）中充分存在且已召回，但在 O4 中因顶层类/骨干关系/多工况槽位不足导致无法挂载（进入 `unclassified.jsonl`）或跨章关系链断裂。用于驱动 O2 骨架升版或 O4/O6 建模补齐。
4. **`evidence_restricted`（证据受限缺口）**：召回到了相关线索，但全部线索均处于 `quality_pending`（M7 `FAILED`）、`terms_process_only`（工序 Word）或 `risk_cq_only`（事故案例 Word），缺乏 `core` 正式规范支撑，按 M7 双准入规则禁止升格为正式结论。

---

## 四、O1-Deep / O4 陈述、多工况中间节点与骨架挂载契约【S2 已实现 + 旁表拟议】

### 4.1 S2 已有 L2/L3 严格模型衔接【已实现】

O1-Deep 与 O4 的主干数据严格写入 S2 `JsonlRepository` 的四张标准 JSONL（完整字段定义以 `src/ontology/support/ir/models.py` 为准）：
- **`ir/statements.jsonl`**：判别联合 `GeneralStatement`（`stmt-<16hex>`，`kind` 覆盖 `definition/taxonomy/part_whole/relation/attribute/process/open_statement`）与 `RequirementStatement`（`req-<16hex>`，11 业务槽位含独立 `inspection_method`/`inspection_frequency`）。**写前自动审计（`jsonl_store.py:37`）**：
  - 含 `case_pending_verification` 证据的 `RequirementStatement` → 抛 `EvidenceIntegrityError("case is not normative")`；
  - 表格来源缺失 `table_context` → 抛 `EvidenceIntegrityError("missing headers")`；
  - `definition` 的 `subject` 或 `object` 未字面出现在 `quote` → 抛 `EvidenceIntegrityError("definition not in quote")`；
  - 数值或 `modality_raw` 未字面出现在 `quote`、强弱词非 `unspecified` 却缺 `modality_raw`、或表头 `no_th_only_td=True` → 自动降级 `extraction_status="needs_review"` 并追加 `review_reasons`。
- **`ir/concepts.jsonl`**（`con-<16hex>`）与 **`ir/unclassified.jsonl`**（`unc-<16hex>`）：写前强校验 `statement_ids` 全部存在、`evidence_ids == union(statement.evidence_ids)`；写入 `concepts.jsonl` 时强校验 `skeleton_anchor_id` 存在于当前 `skeleton.yaml` 且 `mount_confidence >= min_mount_confidence`（0.70），否则报错 `send to unclassified` 强制退回待归类清单。

### 4.2 多工况中间节点旁表契约（`o4/condition_nodes.jsonl`）【拟议】

由于 S2 `RequirementStatement` v1 采用严格单层字段（不含 `priority_over`、`joint_group`、多阶段/多车道检验方案数组、对象角色拆分、非对称上下偏差结构、`time_origin`、`prevention_target` 等 O2 v0.8 实证必需的多工况绑定字段），按旁表关联原则，O1-Deep/O4 在落盘 `ir/statements.jsonl` 的同时生成独立旁表 `o4/condition_nodes.jsonl`，以 `statement_id` 1:1 绑定 S2 `RequirementStatement`，并在骨架中挂载至顶层类 `要求`（`sk-cls-042efde3dc3b8b17`）：

| 字段名 | 类型 | 必填 | 约束、ID 引用与工程语义 |
| --- | --- | --- | --- |
| `node_id` | `str` | 是（程序生成） | `cnd-<16hex>`，指纹 `(source_version, unit_id, row, column, item, branch, span, norm(raw))` |
| `statement_id` | `str` | 是 | 强制引用 S2 `ir/statements.jsonl` 中已落盘的 `req-<16hex>` |
| `elem_id` | `str \| None` | 否（O7 必填） | O7 形式化规范约束后绑定 `el-req-<16hex>` |
| `skeleton_class_id` | `str` | 是 | 固定指向当前骨架“要求”顶层类（v0.8 为 `sk-cls-042efde3dc3b8b17`） |
| `source_version` / `document_sha256` / `unit_id` | `Digest` / `Digest` / `Text` | 是 | 与 `evidence_ids[0]` 指向的 L1 `Evidence` 一致 |
| `cell_coord` | `CellCoord \| None` | 表格来源必填 | `{row: PositiveInt, column: PositiveInt, item: str \| None, logical_row: str \| None}`（行号含表头从 1 计） |
| `branch` | `PositiveInt` | 是 | 同一条文或同格分项内的条件分支序号（从 1 起） |
| `span` | `tuple[int, int]` | 是 | 子句/分项在主 `Evidence.quote` 内的半开字符区间，强校验 `quote[a:b] == raw` |
| `raw` | `Text` | 是 | 逐字摘录的原子分句原文（禁止改写） |
| `subject_binding` | `ObjectBinding` | 是 | `{surface: Text, normalized_elem_id: str \| None, skeleton_role_id: str \| None, role_status: Literal["resolved","unresolved_pending"], coordinated_objects: tuple[ObjectPart, ...]}`（防 B293 并列材料误整体归类） |
| `metric_or_action` | `MetricOrAction` | 是 | `{kind: Literal["metric","action","qualitative_criterion"], name: Text, indicator_elem_id: str \| None, unit_definition: str \| None, process_context: str \| None, location: str \| None}`（位置另存 `location`，严禁把位置词推断为设备） |
| `polarity` | `Literal["positive","prohibition","conditional_permission","absence"]` | 是 | 区分正向要求、动作禁止（如 A119 初凝禁令）、条件许可（如 A119/B293“后方可”）、阴性合格判据（如 A126“无杂物、无空洞”，禁生成已发生缺陷） |
| `modality_binding` | `ModalityBinding` | 是 | `{level: RequirementStatement.modality, raw: str \| None, unstated_review: bool}`（缺强弱词时 `raw=None, level="unspecified", unstated_review=True`，绝不从前句继承） |
| `limit_spec` | `LimitSpec \| None` | 量化项必填 | 支持 `scalar` / `range` / `asymmetric_deviation`（`upper`, `lower`，如 A069 `+10, -5 mm`）/ `design_reference`（如“≥设计厚度”“符合设计”，不伪造具体数字）/ `ambiguous_raw_only`（如 A118 `≤` 与 `±50` 并列时禁用数值计算仅留原文待审） |
| `condition_group` | `ConditionGroup` | 是 | `{conditions: tuple[ConditionClause,...], logic: Literal["SINGLE","AND","OR","AMBIGUOUS_PENDING"], time_origin: str \| None, prevention_target: str \| None, scope_inherited: ScopeInherited}`（如 A101 并列逻辑标 `AMBIGUOUS_PENDING`，A119 保留共同起点“拌和后的混凝土”，B 继承“除盾构和TBM外”） |
| `prerequisite` | `PrerequisiteSpec \| None` | 条件许可必填 | 表达“先满足前提 A（可带 `AND`/`OR` 替代项），后方可动作 B”（如 A119 强度达到 5 MPa `OR` 设计拆模强度后方可拆模；B293 验收合格后方可使用） |
| `priority_over` | `tuple[str, ...]` | 否 | 指向被本特殊工况覆盖的一般工况 `node_id`（如 A101 特殊 ≤9 m 覆盖一般 9–12 m） |
| `joint_group` / `joint_logic` | `str \| None` / `Literal["AND","OR"] \| None` | 联合判据必填 | 如 A126 衬砌厚度两项判据（90% ≥ 设计厚度 `AND` 最小 ≥ 0.5 倍设计厚度）共享同一 `joint_group` |
| `inspection_plans` | `tuple[InspectionPlanBinding, ...]` | 否 | 多阶段、多车道、备选方法检验方案数组，每项含 `{plan_no, row, stage, lane_condition, method_raw, method_alternatives, method_separator_pending, frequency_raw, sampling_hierarchy, locations_not_frequency, external_ref_pending}` |
| `evidence_ids` | `Refs` | 是（`min_length=1`） | 首项必须为主原文 `ev-*`，后续为阶段引句（如 A068）、主表头（如 A118/A126）、文档适用范围（如 A024/B020） |
| `source_grade` | `Literal["core","quality_pending","terms_process_only","risk_cq_only"]` | 是 | 继承自主证据；`terms_process_only` 与 `risk_cq_only` **禁止写入本表** |
| `review_flags` | `tuple[Text, ...]` | 否 | 如 `strength_unstated`、`scope_coordination`、`object_role_unresolved`、`ambiguous_signed_limit`、`locations_not_frequency`、`ambiguous_method_separator`、`compare_general_curing` |

### 4.3 O4 候选元素与模式护栏旁表（`o4/element_candidates.jsonl` 与 `o4/gap_check_report.json`）【拟议】

| 产物 | 核心字段与校验约束 |
| --- | --- |
| **`o4/element_candidates.jsonl`** | `elem_id`(`el-cand-<16hex>`)、`concept_id`(已挂载时指向 `con-<16hex>`，否则为 `None` 并必填 `unclassified_id: unc-<16hex>`)、`candidate_kind`(`class_candidate`/`object_property_candidate`/`datatype_property_candidate`/`condition_node_candidate`)、`canonical_label`、`surface_forms`、`skeleton_anchor_id`(若已挂载)、`mount_confidence`(`0..1`)、`pattern_guard`(`part_whole` / `quantity_value` / `nary_condition` / `normative_requirement` / `process_participation` / `none`)、`pattern_violations`(护栏告警编码列表，如 `part_as_subclass_blocked`、`missing_unit_blocked`)、`linked_node_ids`(`cnd-*` 列表)、`statement_ids`(`min_length=1`)、`evidence_ids`(`== union(statement.evidence_ids)`)、`cq_ids`(仅来自 `dev_check` 分区)、`source_grade_counts`、`derivation` |
| **`o4/gap_check_report.json`** | `schema_version: "1.0"`、`scope_digest`、`skeleton_digest`、`checked_partition: Literal["dev_check"]`（**硬断言禁止 `blind_acceptance`**）、`total_dev_cqs`、`by_gap_classification`(`no_gap`/`corpus_gap`/`retrieval_gap`/`schema_gap`/`evidence_restricted` 计数)、`items`（逐条含 `cq_id`、`trace_id`、`gap_classification`、`matched_elem_ids`、`missing_links`、`recommended_action`: `add_corpus_doc` / `tune_s1_retrieval` / `propose_skeleton_upgrade` / `wait_m7_or_core_evidence`） |


---

## 五、O2→O3→O4 真实语料走查

> **走查口径声明**：以下 4 组走查全部取材于 `data/o2-v08/` 真实落盘产物。每组均严格区分 **① O2 v0.8 实测落盘数据【已实现】**（保留真实 `unit_id`、`evidence_id`、`locator`、`span`、`binding_id`、`sk-cls-*`/`sk-rel-*`）与 **② O3/O4 下游契约推演【拟议示例，未运行 O3/O4 程序】**（仅演示数据契约如何承接，绝不声称已执行抽取或构建）。

### 5.1 走查 1：单条款多工况优先关系与文档级排除继承（A101 + B293）

1. **O2 v0.8 实测落盘【已实现】**：
   - **A101（`cc4aa4ac-101`）**：L1 `ev-225070e5228f1dfe`（`DB61/T 1770—2023`，`mineru`，`m7_status="WARNING"`，`source_grade="core"`，`/pages/10/blocks/7`，`span=[0,66)`）。路由 `selection="guaranteed"`、`rules=["R2_normative_clause"]`。`bindings.jsonl` 拆为两条预览：
     - `preview-f34d765c80aad679`（`branch=1`, `span=[12,29)`）：`"台车的长度一般为 9 m～12 m"`，`subject="台车"`、`parameter_or_action="长度"`、`comparator="range"`、`value="9～12"`、`unit="m"`、`modality="一般为"`；
     - `preview-4fefa0a24a9686b6`（`branch=2`, `span=[30,65)`）：`"黄土隧道及平曲线半径小于 1200 m 的隧道台车长度不应大于 9 m"`，`condition="黄土隧道及平曲线半径小于 1200 m 的隧道"`、`modality="不应"`、`comparator="≤"`、`value="9"`、`unit="m"`、`priority_over=["preview-f34d765c80aad679"]`、`review=["scope_coordination"]`；共同附带文档适用范围证据 `ev-05300b45e81c7aee`。
   - **B293（`4e083948-293`）**：L1 `ev-6715c01dbb3bab30`（`DB62/T 4970—2024`，`m7_status="FAILED"`，`source_grade="quality_pending"`，`/pages/21/blocks/8`）。`bindings.jsonl` 拆为 `preview-9b9b3e84577804e6`（`应进行验收`）与 `preview-5eefd2cfa26cdc66`（`合格后方可使用`，`polarity="conditional_permission"`，`prerequisite={"action":"验收","result":"合格"}`），均携带文档级排除 `scope.exception=["除盾构和TBM外"]`（源自 `ev-d673578c29f0445a`），并标 `review=["object_role_unresolved","coordinated_objects"]`（防止“二衬台车型钢、液压千斤顶等材料”整串归为材料）。
2. **O3 能力问题与二跳检索推演【拟议示例】**：
   - 生成 `dev_check` 原子 CQ（`cq_category="条件"`，`expected_skeleton_classes=["sk-cls-b79264b70c2a44c5","sk-cls-967aead5161ccb7b","sk-cls-042efde3dc3b8b17"]`，`anchor_terms=["台车","长度","1200"]`）：“在黄土隧道或平曲线半径小于 1200 m 的公路隧道中，拱墙衬砌模板台车的长度限值与一般隧道有何不同？”
   - 二跳轨迹 `hop-*`：Hop-1 命中 `ev-225070e5228f1dfe`；Hop-2 沿 `scope` 边取 `ev-05300b45e81c7aee` 确认适用于新建/改扩建公路隧道。对 B293 若发起正式规范查询，二跳检索因 `source_grade=="quality_pending"` 判定 `gap_classification="evidence_restricted"`，阻断直接入正式约束。
3. **O4 陈述与多工况中间节点挂载推演【拟议示例】**：
   - A101 落盘两条 `RequirementStatement`（共享 `evidence_ids=["ev-225070e5228f1dfe","ev-05300b45e81c7aee"]`，`1200 m` 严格留在 `conditions`，绝不进入 `value`）；
   - `o4/condition_nodes.jsonl` 建两条 `ConditionBindingNode`（挂载至 `sk-cls-042efde3dc3b8b17`，`branch=2` 节点 `priority_over` 指向 `branch=1` 节点，且 `condition_group.logic="AMBIGUOUS_PENDING"` 保留待专家裁定“黄土隧道及平曲线半径小于 1200 m”的逻辑连接）；
   - 挂载候选 `elem_id: el-cand-*` 绑定 `台车`（`sk-cls-b79264b70c2a44c5`）、`长度`（`sk-cls-967aead5161ccb7b`），并通过骨干关系 `sk-rel-820924eb773bac14`（适用设备）与 `sk-rel-2d4567aa017a301b`（限定参数）闭合。

### 5.2 走查 2：续表多工况、禁令防错配与跨条文冲突（A119 + A122）

1. **O2 v0.8 实测落盘【已实现】**：
   - **A119（`cc4aa4ac-119`）**：L1 `ev-9e2e3676935879f8`（表 8 续，`table_context.is_continued=true, no_th_only_td=true`，父表 `ev-84744c8c519cbed6`）。`bindings.jsonl` 严格按行、分项、条件分支展开，彻底阻断旧版“第 3 行不得 × 第 4 行强度”跨行错配：
     - 第 3 逻辑行第 6 项拆为 3 分支：`preview-2b3b2d03cbc570e8`（`[349,370)` 温暖干燥 ≤1 h，共享 `time_origin="拌和后的混凝土"`）、`preview-ec6ce2c98b57757e`（`[371,391)` 低温湿润 ≤2 h）、`preview-afb7a1a3856db226`（`[392,411)` 初凝后不得重新搅拌使用，`polarity="prohibition"`, `comparator=null`）；
     - 第 4 逻辑行第 1 项 `preview-e8c385d2845ea299`（`[492,529)` 不承受荷载，强度应达到 5 MPa `OR` 设计拆模强度后方可拆模）；第 2 项拆为 3 条养护分支：`preview-b0c3e5889702bab2`（一般 ≥7 d）、`preview-dda7b0ccb8ab5615`（洞口 100 m 范围内 ≥14 d）、`preview-688c2b5ad27da654`（掺引气剂或引气型减水剂 ≥14 d），三条均标 `strength_unstated`；
   - **A122（`cc4aa4ac-122`）**：L1 `ev-9acc91431c5a518b`，`preview-e2dc69420de52ead`（`[334,350)` `"混凝土的养护时间不得短于14 d"`，`modality="不得"`, `prevention_target="衬砌混凝土裂缝"`, `review=["compare_general_curing"]`），与 A119 及 B333/B338 一起被 `consistency.json` 归入 `conflicts_pending["养护时长"]`。
2. **O3 / O4 契约推演【拟议示例】**：
   - O3 跨章 CQ：“拱墙二次衬砌混凝土在不同环境与防裂要求下的最短养护时间分别是多少？”
   - 二跳检索：Hop-1 命中 `ev-9e2e3676935879f8`（表 8 续）与 `ev-9acc91431c5a518b`（表 9 预防措施）；Hop-2 沿 `parent_table` 回溯 `ev-84744c8c519cbed6` 继承主表头，沿同指标冲突边关联 `B333/B338`（标注其为 `quality_pending` 不参与正式覆盖）。
   - O4 落盘 7 条独立 `RequirementStatement`（每条 `extraction_status="needs_review"`，附带 `ambiguous_table_header` 及对应 `strength_unstated`）；`ConditionBindingNode` 严禁将“温暖干燥/低温湿润”与“1 h/2 h”做笛卡尔积，且将 A122 的 `衬砌混凝土裂缝` 写入 `condition_group.prevention_target`（`condition` 留空），养护冲突组在未获专家裁决前锁定 `conflict_unresolved`，阻断 O7 合并为单一限值。

### 5.3 走查 3：实测检验表时点继承、非对称偏差与多阶段多车道联合判据（A068–069 + A126）

1. **O2 v0.8 实测落盘【已实现】**：
   - **A069（`cc4aa4ac-069`，5.5 表 3）**：L1 `ev-fc7850fe54c92ad3`，承接前句 A068（`ev-ccc37d462e8e9491`）时点“混凝土浇筑前”。`preview-c77fb5d68e0ad544`（`[580,586)` 钢筋保护层厚度，`deviation={"upper":"+10","lower":"-5"}`，`unit="mm"`，`inspection=[{stage:"混凝土浇筑前", alternatives:["钻孔法","钢筋保护层测定仪"], sampling:["每模衬砌不少于两个断面","每个断面不少于5点"]}]`）；`preview-abdc7d68c276298b`（主筋数量 `"符合设计"`、`全部`、`逐根清点`，序号与抽样频率均未混入限值）。
   - **A126（`cc4aa4ac-126`，7.5 表 10）**：L1 `ev-24d2cf40ba675884`。第 2 项衬砌厚度拆为两条共享 `joint_group="joint-bbd0387e9636ba1e"`、`joint="AND"` 的联合判据：`preview-558c95277f925435`（`[264,277)` 90% ≥ 设计厚度）与 `preview-ff7b9ce8e48e6863`（`[278,291)` 最小厚度 ≥ 0.5 倍设计厚度），各绑定 3 份分阶段/分车道检验方案（立模后尺量；浇筑后地质雷达双车道 ≥3 条测线；三四车道 ≥5 条测线）。第 3 项密实状况 `preview-2657646f950a26df`（`[509,520)` `polarity="absence"` `"衬砌背后无杂物、无空洞"`，将“拱墙、两拱腰、边墙脚”单存 `locations`，频率留空，并标 `locations_not_frequency` 与 `ambiguous_method_separator`）。
2. **O3 / O4 契约推演【拟议示例】**：
   - O3 CQ：“拱墙衬砌混凝土厚度合格的联合判据是什么，立模后与浇筑后按车道数分别如何检验？”
   - O4 `ConditionBindingNode` 以 `joint_group + joint_logic="AND"` 关联两条厚度节点，通过 `inspection_plans` 完整保留 3 份方案并挂接骨干关系 `sk-rel-5d75e100fbec0651`（绑定检验）、`sk-rel-a087a861db61dde2`（核查指标）、`sk-rel-d2f460c8bf61d151`（检测对象）；第 3 项 `polarity="absence"` 禁止映射到 `质量偏差` 已发生实例，仅作为定性合格判据留存。

### 5.4 走查 4：受限来源隔离反例（D092 案例 4）

1. **O2 v0.8 实测落盘【已实现】**：
   - **D092（`63b9166c-092`）**：L1 `ev-63b9107b4afb453f`（Docling，`self_ref="#/texts/91"`，`prov=[]`，`m7_status="UNCHECKED"`，`fact_status="case_pending_verification"`）。路由 `selection="context"`、`source_grade="risk_cq_only"`、`rules=["R4_open_fallback"]`、`binding_ids=[]`、`case_id="案例4：某高铁隧道“6·28”二次衬砌开裂坍塌事故（混凝土浇筑+养护违规类）"`。该案例支撑的 `导致`（`sk-rel-38e8ecb6c03b2e60`）与 `伴随`（`sk-rel-d74afb2093cf2609`）已被 `consistency.json` 列入 `blocked_without_core`。
2. **O3 / O4 契约推演【拟议示例】**：
   - **允许流向**：O1-Deep 仅按 R4 产出 `GeneralStatement(kind="open_statement", qualifiers={"case_id":"案例4..."})`；O3 仅生成风险场景类 `dev_check` 线索 CQ（`source_grade_ceiling="risk_cq_only"`）；O8 可在隔离案例视图中建按 `case_id` 分区的事件记录，严禁与案例 3（D075）拼接。
   - **阻断流向**：若上游误将 `ev-63b9107b4afb453f` 写入 `RequirementStatement`，S2 `jsonl_store.audit()` 直接抛出 `EvidenceIntegrityError("case is not normative")`；若进入正式 TTL 编译，S2 `precheck.py` 与 `ttl_compiler.py` 亦因 `UNCHECKED`/`trial_only` 双重拦截。

---

## 六、O5–O9 模块间交接契约【拟议 + S2 现有对接】

| 交接界面 | 核心落盘文件（旁表 / S2 标准库） | 核心必填字段与 ID 引用 | 关键准入与校验规则 |
| --- | --- | --- | --- |
| **O4 → O5**（概念归一化） | 输入：`ir/concepts.jsonl` + `o4/element_candidates.jsonl`<br>输出：`o5/normalized_elements.jsonl`、`o5/alias_merge_log.jsonl`（同步回写 `Concept.merge_history`） | `norm_id`(`con-<16hex>`)、`concept_kind`（严禁跨类合并）、`canonical_label`、`aliases`、`merged_candidate_elem_ids`(`el-cand-*`)、`merge_decision`(`synonym`/`hyponym`/`related`/`homonym_split`)、`definition_evidence_diff`、`merge_confidence`、`needs_human_review` | 类/对象属性/数据属性三通道完全隔离；合并后 `evidence_ids` 与 `statement_ids` 必须等于被合并项并集；低置信度或定义冲突项强制入人工复核 |
| **O5 → O6**（TBox 模式构建） | 输入：`o5/normalized_elements.jsonl` + 冻结 `skeleton.yaml`<br>输出：**S2 `ir/elements.jsonl`**（L4 `OntologyElement`）+ 旁表 `o6/tbox_pattern_links.jsonl` | S2 10 必填基础字段（`id` 即正式 `elem_id`：`el-cls/op/dp/ax-<16hex>`、`type`、`label`、`definition`、`aliases`、`evidence_ids`、`cq_ids`、`derivation`、`review_status`、`version`）+ `canonical_key` + `content_digest` + 四类严格 `payload` | `TopologicalSorter` 继承无环；`DatatypePropertyPayload.xsd_datatype` 限于 7 种 XSD；多工况中间类作为 `ClassElement` 挂接 `sk-cls-042efde3dc3b8b17`；`review_status` 仅由独立 `reviews/review_records.jsonl` 投影 |
| **O6 → O7**（规范约束与规则） | 输入：`ir/elements.jsonl` + `o4/condition_nodes.jsonl` + `ir/statements.jsonl`<br>输出：`o7/normative_constraints.jsonl`、`o7/rules_draft.json`、扩展编译 `shapes.ttl` + `rules.json` | `elem_id`(`el-req-<16hex>`)、`target_class_elem_id`(`el-cls-*`)、`property_elem_id`(`el-op/dp-*`)、`node_id`(`cnd-*`)、`statement_id`(`req-*`)、`modality_level`、`limit_spec`、`condition_group`、`priority_over`、`joint_group`、`inspection_plans`、`conflict_resolution_review_id`(`rev-*` \| `None`)、`evidence_ids` | 严禁采信 `trial_only`/`terms_process_only`/`risk_cq_only` 生成正式约束；`strength_unstated` 与未裁定冲突组不得编译为强阻断 SHACL `sh:Violation`（至多降级 `sh:Warning` 调试预览） |
| **O6/O7 → O8**（ABox 实例构建） | 输入：`ir/elements.jsonl` + `o7/normative_constraints.jsonl` +（formal 必填）O10 `manifest.json`<br>输出：`o8/abox_instances.jsonl` | `elem_id`(`el-ins/el-obs-<16hex>`)、`mode`(`trial` \| `formal`)、`bound_ontology_version`、`bound_ontology_digest`、`class_elem_id`(`el-cls-*`)、`case_id`(案例来源必填)、`assertions`(对象/数据/观测值断言)、`evidence_ids` | `formal` 模式强校验绑定 O10 已冻结版本；案例实例按 `case_id` 强隔离；实测值须字面可回溯至 `Evidence.quote` |
| **O3/O6/O7/O8 → O9**（验证与盲测） | 输入：编译 `ontology.ttl` + `shapes.ttl` + `o3/cq_registry.jsonl`（含隔离 `blind_acceptance`）+ `holdout` 试跑结果<br>输出：`o9/validation_report.json`、`o9/cq_verification_matrix.json`、`o9/blind_eval_report.json`、`o9/repair_suggestions.jsonl` | `validation_report`: `syntax_roundtrip_ok`, `reasoner_consistent`, `unsatisfiable_elem_ids`, `trap_findings`, `blocking_error_count`；<br>`cq_verification_matrix`: `cq_id`, `eval_partition`, `source_type`, `status`(`answered`/`failed`/`unverified`/`missing_evidence`), `gap_classification`, `query_plan`, `matched_elem_ids`, `evidence_ids`；<br>`blind_eval_report`: `isolation_audit_passed`, `buckets`(A/B/C/D 独立统计)；<br>`repair_suggestions`: `repair_id`, `target_module`(`O4`/`O5`/`O6`/`O7`), `target_elem_id`, `auto_fixable: bool`, `patch_or_ticket` | 检测到 `blind_acceptance` 或 `holdout` 曾被 O2/O4 读取 → 强制 `isolation_audit_passed=False` 并报阻断错；仅 `auto_fixable=True` 的确定性低风险问题允许生成自动补丁，语义冲突只发人工/重算工单 |
| **O9 → O10**（移交终审发布） | 移交清单：`o9/validation_report.json` + `o9/blind_eval_report.json` + S2 `compile_manifest.json` + `ir/manifest.json` + `reviews/review_records.jsonl` | 校验 `blocking_error_count == 0`、`isolation_audit_passed == True`、正式编译无 `trial_only` 证据、配置均为 `approved`/`edited`、无未裁定冲突阻断 | O10 收到移交包后方可进入人工终审、版本 Diff、语义化冻结与 8 类发布包导出 |

---

## 七、统一错误处理、异常字典与跨表校验规则

### 7.1 异常分级与处置策略

- **阻断级（`BLOCKING_ERROR`）**：立即中止当前写入、导入或编译事务；保持目标文件原子不变（零半成品落盘）；返回精确位置（文件/行号/Sheet:Row 或 `target_id`）与原因码。
- **降级复核级（`REVIEW_WARNING`）**：允许落盘至中间层或旁表，但强制设置 `extraction_status="needs_review"` 或写入 `review_flags`/`review_notices.jsonl`，并在 O9/O10 门禁中阻止未经人工裁决的静默放行。
- **信息审计级（`AUDIT_INFO`）**：写入 `manifest.json`/`index.json`/`compile_manifest.json` 供回放核验与统计对账。

### 7.2 异常与错误码对照表【已实现 + 拟议统一】

| 错误码 / 异常类 | 级别 | 触发场景与校验条件 | 涉及模块 | 状态 |
| --- | --- | --- | --- | --- |
| `EvidenceIntegrityError`（`missing evidence_ids` / `would orphan` / `statement provenance mismatch`） | 阻断 | 写入缺失/不存在 `evidence_id`；重写 `evidence.jsonl` 导致下游孤儿引用；概念/待归类 `evidence_ids != union(statement.evidence_ids)` | S2 `jsonl_store` | `【已实现】` |
| `EvidenceIntegrityError`（`case is not normative` / `missing headers` / `definition not in quote`） | 阻断 | 案例证据写入 `RequirementStatement`；表格陈述缺 `table_context`；术语定义未逐字出现于原文 | S2 `jsonl_store.audit` | `【已实现】` |
| `EvidenceIntegrityError`（`trial_only` / `outside drafting scope`） | 阻断 | 正式 TTL 编译包含 `FAILED`/`UNCHECKED` 证据、非 `formal_eligible` 或 `drafting` 范围外证据 | S2 `precheck` / `ttl_compiler` | `【已实现】` |
| `DanglingUnapprovedDependencyError` | 阻断 | 正式编译中已审元素引用了未审通过的父类、定义域、值域或公理目标 | S2 `precheck` | `【已实现】` |
| `ValueError("noncanonical id" / "duplicate id" / "corrupt element digest")` | 阻断 | 传入非程序规范 ID、同层主键重复或 `content_digest` 被篡改 | S2 `base` / `models` / `jsonl_store` | `【已实现】` |
| `ValueError("trial_only required" / "overlapping document sets" / "catchall forbidden" / "dangling domain/range" / "invalid 3+1 routing")` | 阻断 | `FAILED`/`UNCHECKED` 标为 `formal_eligible`；文档集合重叠；顶层类含“其他”类或超出 8–10；关系端点悬空；破坏 `R3→R1→R2→R4` 顺序 | S2 `config_store` | `【已实现】` |
| `ValueError("stale export" / "already imported" / "read-only target_id or content changed" / "no core evidence; requires O2 redraft" / "source change requires O2 redraft")` | 阻断 | 表格回写批次过期或重复导入；篡改前 9 只读列；采纳无 `core` 支持的关系；回写改变 `drafting` 集合 | S2 `tabular_review` | `【已实现】` |
| `ValueError("source or scope mismatch" / "restricted evidence escalated" / "ungrounded relation endpoint" / "missing or duplicate evidence links" / "* statistics mismatch")` | 阻断 | `evidence.jsonl` 与 `routes.jsonl` 失配；受限源越权路由或产绑定；关系端点锚词不在原文；`review_evidence.csv` 计数不守恒；统计口径不符 | O2 `consistency` | `【已实现】` |
| `PermissionError("stale or unapproved revision" / "M6/M7 mismatch" / "unreleased RAG/CQ evidence")` | 阻断 | 工作台账本未放行、M6/M7 摘要不符或 RAG 检索命中越权片段 | 上游 `release.py` / `contracts.py` | `【已实现】` |
| `ERR_HOLDOUT_LEAKAGE` / `ERR_BLIND_EVAL_CONTAMINATED` | 阻断 | O2/O1-Deep/O4 试图读取 `holdout` 文档或 `eval_partition=="blind_acceptance"` 题集，或 O9 审计检测到历史越界读取 | O2 / O3 / O4 / O9 | `【拟议】` |
| `ERR_SIDECAR_SCHEMA_VIOLATION` / `ERR_DANGLING_ELEM_ID` | 阻断 | 旁表字段校验失败，或旁表引用的 `statement_id`/`concept_id`/`elem_id`/`node_id` 在目标表中不存在 | O3–O9 | `【拟议】` |
| `ERR_CONFLICT_UNRESOLVED_FOR_RELEASE` | 阻断 | O7/O9 发现存在未关联人工裁决 `ReviewRecord` 的跨条文冲突组（如养护时长、设备配置强弱）却试图生成正式强阻断规则或移交 O10 | O7 / O9 | `【拟议】` |
| `ERR_REASONER_INCONSISTENT` / `ERR_UNSATISFIABLE_CLASS` | 阻断 | O9 OWL 推理机判定本体逻辑不一致或存在不可满足类 | O9 | `【拟议】` |
| `WARN_NUMBER_OR_MODALITY_NOT_IN_QUOTE` / `WARN_AMBIGUOUS_TABLE_HEADER` / `WARN_STRENGTH_UNSTATED` / `WARN_PATTERN_GUARD_VIOLATION` | 降级复核 | 数值/强弱词未字面命中、纯 `<td>` 续表、原表缺强弱词（v0.8 实测 43 处）、5 类设计模式护栏告警；强制置 `needs_review` 送人工审阅 | S2 / O1-Deep / O4 / O7 | 部分 `【已实现】` / 模式护栏 `【拟议】` |
