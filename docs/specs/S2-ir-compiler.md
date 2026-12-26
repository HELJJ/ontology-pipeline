# S2 详细规格：本体中间数据模型、仓储与编译器（v1.0 已定）

> **文档状态**：详细规格已定稿（v1.0，核心设计决策全部确认）
> **文档路径**：`docs/specs/S2-ir-compiler.md`
> **上位基线**：`docs/ontology-builder-architecture.md`（v2.0 基线）
> **对照基线分支（只读核查）**：
> - `feat/ontology-contract`（`f07075e`）
> - `feat/ontology-integration`（`efc3575`）
> - `feat-ontology-v2-plan`（`628b843`）
> - `select-o1-o4-pilot`（工作区 `pearlside`，基线 `b607c79` + 工作区实跑代码 `src/evidence_pipeline/` 与 `runs/evidence_pipeline/`）
> **适用范围**：只定义 S2 的数据结构、仓储接口、审核记录管理、表格往返与 v1 编译器规格；不修改业务代码。

---

## 一、文档定位与决策基线

S2 是本体构建模块（`O1–O10`）的基础数据与编译底座，负责提供统一中间表示（IR）、版本化配置存储、独立人工审核账本、表格审核往返接口以及确定性本体编译器。

### 1.1 决策状态总览

以下 S2 核心设计决策均已由用户确认定稿，作为工程实施的刚性基线：

| 编号 | 设计项 | 状态 | 规格约定 |
| --- | --- | --- | --- |
| D-S2-01 | 中间数据存储形态 | **【已定】** | v1 使用 **JSONL 文件**持久化中间数据，所有读写统一封装在仓储接口层（Repository Protocol）内，便于后续平滑切换为数据库。 |
| D-S2-02 | 人工审核记录隔离 | **【已定】** | 人工审核记录**独立存储**（与流水线生成的中间产物分离），流水线重跑严禁覆盖或清空历史审核记录。 |
| D-S2-03 | 骨架与概念审核交互 | **【已定】** | v1 **不做审核界面**；骨架与概念默认导出 **`.xlsx`**（引入 `openpyxl` 依赖）同时支持 **`.csv`** 供人工审核修改，改完后校验并写回 YAML 配置及独立审核记录。 |
| D-S2-04 | 四层中间数据模型 | **【已定】** | 采用 `Evidence → Statement → Concept → OntologyElement` 四层模型；**要求类陈述单独建模**（对象、参数、比较符、数值、单位、条件、强弱词、例外、证据 ID，并将**检验方法**与**检验频率**作为可选字段单独列出）。 |
| D-S2-05 | Schema 定义与校验工具 | **【已定】** | 只使用 **Pydantic v2** 定义并严格校验全部结构，v1 **不引入 LinkML**。 |
| D-S2-06 | 证据与标识硬约束 | **【已定】** | **没有证据不入库**（写入门禁强制校验）；所有 ID **由程序确定性生成并取 16 位 SHA-256 十六进制哈希**，禁止采用 LLM 自造 ID；IRI 固定采用 `urn:ontology:<project_slug>:<id>`。 |
| D-S2-07 | 编译准入与目标格式 | **【已定】** | 正式编译**只含审核通过的元素**，调试时可手动开启草稿预览模式（独立输出目录）；v1 **只编译 TTL（`ontology.ttl`）**，TTL **只挂证据引用**，页码与坐标留在证据文件（`ir/evidence.jsonl`）；SHACL（`shapes.ttl`）留到 O7，OWL / JSON-LD 正式发布包留到 O10。 |

---

## 二、与现有实现逐项对照（含数据库使用现状审计）

### 2.1 现有代码数据库使用现状审计

经逐分支核查 `feat/ontology-contract`、`feat/ontology-integration`、`feat-ontology-v2-plan` 及 `pearlside` 工作区，现有代码**确实使用了本地嵌入式数据库 SQLite（Python 标准库 `sqlite3`）**，以及 RAG 层可选的外置 **Qdrant** 向量服务，**未引入 PostgreSQL / MySQL / Neo4j / MongoDB 等关系或图数据库**。具体分布如下：

| 所属层次 | 所在分支与代码位置 | 存储技术 | 实际存储内容 | 与 S2 v1 的关系与边界 |
| --- | --- | --- | --- | --- |
| **上游工作台审核账本** | `feat-ontology-v2-plan`：<br>`apps/workbench-api/ledger.py`<br>`migration.sql`、`preparation.sql` | **SQLite**（`ledger.sqlite3` / `demo.sqlite`） | 文档资产 `assets`、解析任务 `parse_tasks` / `attempts`、不可变解析候选 `candidates`、活动结果 `active_results`、M5–M7 预处理 `preparations`、审核状态头与事件流 `heads` / `events` / `jobs` | **只读外部数据源**。本体模块通过 `src/ontology/release.py` 或 `source.py` 以 `?mode=ro` 只读查询，**严禁写入**。 |
| **v1 本体构建状态库** | `feat/ontology-contract` / `integration` / `v2-plan`：<br>`src/ontology/builds.py`<br>`src/ontology/integration/__init__.py` | **SQLite**（`builds.sqlite` + `worker.sqlite`） | `builds(id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)` 存整个 `Snapshot` JSON 串；`calls(build_id, stage, model, at)` 记调用次数；`worker.sqlite` 仅作单进程写锁 | **未对本体元素建关系表**，只是把 6 阶段大 JSON 整包塞进 `builds.snapshot` 单列。v2 中由 **S3** 负责任务状态机，S2 中间数据改由独立 JSONL + 仓储接口承载，不再往单列 JSON 塞业务明细。 |
| **RAG 向量缓存与索引** | `feat-ontology-v2-plan`：<br>`src/step1_ingest/path_b_rag/embedder.py`<br>`vector_store.py` | **SQLite**（`bge.sqlite3`、R4 元数据绑定库）+ **Qdrant**（内网 REST 混合索引） | 向量缓存、集合绑定与权限元数据（`settings.yaml` 中的 `chroma` 仅为早期占位模板） | 归属 **S1** 支撑层，与 S2 仓储完全解耦。 |
| **O1–O4 试跑分支** | `pearlside`（`select-o1-o4-pilot`）：<br>`src/evidence_pipeline/source.py`<br>`run.py` | **无自建数据库**（纯 JSON / JSONL 文件；只读访问工作台 `demo.sqlite`） | `units.jsonl`、`terms.jsonl`、`statements.jsonl`、`documents.json`、`domain_scope.json`、`seed_selection.json`、`profile.json`、`cqs.json`、`cq_elements.json` | 证明了 JSONL + 临时文件原子替换（`.tmp → replace`）在真实语料试跑中的简洁性与可审计性，可直接演进为 S2 v1 的文件仓储实现。 |

**审计结论**：现有本体构建代码**从未建立本体元素级业务数据库表**；采用 **JSONL 文件 + 统一仓储接口（Repository Protocol）** 落地 S2 v1，不会推翻任何既有数据库表结构，且能避免 `builds.sqlite` 单列 JSON 无限膨胀，同时保留未来无痛替换为 SQLite / PostgreSQL 的扩展能力。

### 2.2 现有实现复用、改造与新增清单

| 现有文件 / 能力 | 所在分支 | 处置结论 | 说明与衔接方案 |
| --- | --- | --- | --- |
| `src/common/schemas.py`（`Digest`, `BBox`, `Model`, `Evidence`, `Formula`） | `feat/ontology-contract` 及以上 | **沿用** | 直接复用 `Model(extra="forbid", allow_inf_nan=False)`、`Digest` 校验及 M4 原始证据定位结构。 |
| `src/step1_ingest/processing/quality_gate.py`（`fingerprint`） | `feat/ontology-contract` 及以上 | **沿用** | 直接复用 `fingerprint()` 作为 S2 全链路确定性 ID 与内容摘要（Digest）计算函数。 |
| `src/ontology/release.py`（只读账本放行校验与 `read_release`） | `feat/ontology-contract` / `v2-plan` | **沿用并扩展** | 沿用 PDF/MinerU 严格放行回验逻辑；在 S1/O1 适配器层补充对接 Docling DOCX（参考 `pearlside/src/evidence_pipeline/source.py`）的证据定位结构。 |
| `src/ontology/contracts.py`（`Record`, `Revision`, `Release`, `Source`, `Unit`, `Citation`, `Material`） | `feat/ontology-contract` / `v2-plan` | **沿用底层契约，改造上层产物模型** | 保留 `Record(frozen=True, strict=True)` 风格与上游 `Release`/`Unit`/`Citation`/`Material`；上层 6 阶段线性产物（`Term`/`CQ`/`Axiom` 三元组直出）升级为 S2 四层模型（`Evidence`/`Statement`/`Concept`/`OntologyElement`）与独立 `ReviewRecord`。 |
| `src/ontology/tbox/compiler.py`（`TopologicalSorter` 环路检测、确定性 `fingerprint` ID、引文子串落地检查） | `feat/ontology-integration` / `v2-plan` | **改造迁移** | 吸收其无环继承校验、确定性 ID 生成与引文落地校验逻辑进入 S2 校验与编译器；解除旧版“仅从 `Terms` 定义直出 `Axiom`”的耦合限制。 |
| `src/ontology/validation/graph.py`（7 种 XSD 词法校验、定义域/值域与基数结构检查） | `feat/ontology-integration` / `v2-plan` | **沿用** | 复用 7 种 XSD 数据类型词法检查与图结构一致性检查作为 S2 编译前前置检查（Pre-compile Guard）。 |
| `src/ontology/export/graph.py` & `export/__init__.py`（`pyoxigraph==0.5.14` 序列化、排序三元组、内存 `_roundtrip` 往返核验、原子写盘） | `feat/ontology-integration` / `v2-plan` | **改造复用** | 直接复用 `pyoxigraph==0.5.14` 引擎与排序/往返/原子写盘机制；输入源从旧 5 阶段 `Context.previous` 改为 S2 `OntologyIRRepository` 中**已审核通过的 `OntologyElement`**；v1 编译目标收敛为 `ontology.ttl`（保留多格式扩展口给 O10）。 |
| `pearlside/src/evidence_pipeline/source.py`（`save` `.tmp → replace` 原子写 JSONL、PDF/Docling 双来源定位）与 `audit.py`（精确引文与数字核验） | `select-o1-o4-pilot`（`pearlside`） | **改造吸收** | 吸收原子写盘、PDF+Docling 双引擎锚点兼容、原文引文偏移与数字一致性校验；补齐 Pydantic 强校验与 `RequirementStatement` 结构化拆分。 |
| S2 仓储接口层（`OntologyIRRepository` + `JsonlRepository`） | 无（现有代码缺失） | **新增** | 位于 `src/ontology/support/ir/repository.py` 及 `jsonl_store.py`。 |
| 独立审核记录模型与防覆盖合并机制（`ReviewRecord`） | 无（现有代码缺失） | **新增** | 位于 `src/ontology/support/ir/review.py`。 |
| 版本化配置库（`scope.yaml` / `skeleton.yaml` / `extraction_rules.yaml` 注册与摘要） | 无（现有代码仅静态 `Scope` 白名单） | **新增** | 位于 `src/ontology/support/ir/config_store.py`。 |
| 表格审核导出与回写工具（CSV / XLSX ↔ YAML & `ReviewRecord`） | 无（现有代码缺失） | **新增** | 位于 `src/ontology/support/ir/tabular_review.py`。 |

### 2.3 目标代码目录落位

承接 `docs/ontology-builder-architecture.md` 第四章规划，S2 落位于 `src/ontology/support/` 下两个子包，旧 `src/ontology/contracts.py` 与 `src/ontology/export/` 在过渡期保持只读兼容或通过适配层桥接：

```text
src/ontology/support/
  ir/
    __init__.py
    base.py               # Record 基类、ID 生成器、无证据门禁、公共枚举
    models.py             # 四层模型：Evidence / Statement(含 RequirementStatement) / Concept / OntologyElement / UnclassifiedItem
    review.py             # 独立审核记录 ReviewRecord 与有效状态投影算法（重跑不覆盖）
    repository.py         # 统一仓储抽象接口（Protocol）
    jsonl_store.py        # v1 JSONL 文件仓储实现（原子写盘 + 行级 Pydantic 校验 + 写前证据门禁）
    config_store.py       # scope.yaml / skeleton.yaml / extraction_rules.yaml 版本存储与 Digest
    tabular_review.py     # 骨架/概念表格审核导出（CSV/XLSX）与校验回写
  compiler/
    __init__.py
    precheck.py           # 编译前置门禁（仅审过元素、证据完整性、无环与 XSD 检查）
    ttl_compiler.py       # v1 TTL 编译器（基于 pyoxigraph==0.5.14 + 确定性排序 + 往返校验）
```

---

## 三、四层中间数据模型规范（Pydantic v2）【已定】

### 3.1 分层架构与依赖原则

```text
上游放行解析产物（MinerU middle_json + structured_content / Docling json）
    │
    ▼
[L1] Evidence（证据层）              ← 最小可回溯原文锚点（页码/bbox/span 或 Docling 节点）
    │  (1..N 引用，强制存在)
    ▼
[L2] Statement（陈述层）             ← GeneralStatement | RequirementStatement（要求类单独建模）
    │  (归纳/聚合，保留 statement_ids + evidence_ids)
    ▼
[L3] Concept（概念层）               ← 候选/归一化概念（挂接顶层骨架；挂不上入 UnclassifiedItem）
    │  (O6/O7 形式化建模，绑定骨架与公理)
    ▼
[L4] OntologyElement（本体元素层）   ← 含架构 10 必填字段，作为编译唯一语义源
    │
    ╠═══ [旁路独立存储] ReviewRecord（审核记录层）【已定】 ← 重跑不覆盖；决定元素是否允许编译
    ▼
[Compiler] S2 TTL 编译器（v1 仅输出 ontology.ttl，TTL 仅挂证据引用）【已定】
```

### 3.2 全局公共约束【已定】

1. **Schema 引擎**：全部数据模型继承 `IRRecord(BaseModel)`，配置 `ConfigDict(frozen=True, strict=True, extra="forbid", allow_inf_nan=False)`（沿用 `src/ontology/contracts.py` 与 `src/common/schemas.py`）。v1 **只使用 Pydantic v2，不引入 LinkML**，JSON Schema 直接通过 Pydantic `model_json_schema()` 导出。
2. **无证据不入库（硬门禁）**：
   - `Statement`、`Concept`、`OntologyElement`、`UnclassifiedItem` 的 `evidence_ids` 均声明 `min_length=1`；
   - 仓储写入方法（`put_*` / `append_*`）在落盘前必须校验每条 `evidence_id` 在 `EvidenceStore` 中真实存在，缺失则直接抛出 `EvidenceIntegrityError` 并中止写入。
3. **ID 由程序确定性生成（16 位哈希）与 IRI 规范**：
   - 严禁接受 LLM 返回的任意 ID 作为持久化主键；LLM 输出仅可引用输入槽位序号（沿用 `pearlside/src/evidence_pipeline/model.py` 与 `tbox/compiler.py` 的索引校验做法）；
   - 所有主键统一使用 `fingerprint(...)[:16]`（SHA-256 规范化 JSON 摘要前 **16 位小写十六进制**）拼接固定类型前缀生成，确保相同输入重跑产出完全一致的 ID、同时兼顾表格人工审阅可读性，从而保证独立审核记录稳定挂载；
   - 项目内统一 IRI 规则固定为 **`urn:ontology:<project_slug>:<id>`**（例如 `urn:ontology:<项目>:el-cls-<16hex>`、`urn:ontology:<项目>:ev-<16hex>`）：

| 对象类型 | 固定 ID 格式（16 位哈希） | 确定性指纹输入键（规范化后） |
| --- | --- | --- |
| `Evidence` | `ev-<16hex>` | `(document_sha256, result_sha256, parser, locator_key, span_start, span_end, quote_sha256)` |
| `GeneralStatement` | `stmt-<16hex>` | `(statement_kind, subject_norm, predicate_norm, object_norm, sorted(evidence_ids))` |
| `RequirementStatement` | `req-<16hex>` | `(subject_norm, parameter_norm, action_norm, comparator, value_norm, unit_norm, modality, conditions_norm, exceptions_norm, inspection_method_norm, inspection_frequency_norm, sorted(evidence_ids))` |
| `Concept` | `con-<16hex>` | `(concept_kind, canonical_label_norm, skeleton_anchor_id)` |
| `UnclassifiedItem` | `unc-<16hex>` | `(candidate_kind, surface_label_norm, sorted(statement_ids))` |
| `OntologyElement` | `el-cls-<16hex>` / `el-op-<16hex>` / `el-dp-<16hex>` / `el-ax-<16hex>` | `(element_type, canonical_key, skeleton_version)` |
| `ReviewRecord` | `rev-<16hex>` | `(target_type, target_id, reviewed_at_iso, reviewer, sequence_no)` |

4. **与上位架构 10 个必填基础字段对齐**：上位架构 `docs/ontology-builder-architecture.md` 3.4 节定义的 10 个核心基础字段全部在 `OntologyElement`（L4）完整落地，并在 `Concept`（L3）预先承接核心追溯字段：

| 上位架构 10 必填字段 | L4 `OntologyElement` 字段 | 说明 |
| --- | --- | --- |
| `id` | `id: str` | 程序确定性生成，支持确定性 IRI 映射 |
| `type` | `type: ElementType` | `class` / `object_property` / `datatype_property` / `axiom`（O7/O8 扩展 `normative_requirement` / `rule` / `instance`） |
| `label` | `label: NonEmptyStr` | 规范主名称（中文标准术语为主） |
| `definition` | `definition: NonEmptyStr` | 规范定义或语义说明（优先取自标准原文定义） |
| `aliases` | `aliases: tuple[str, ...]` | 同义词、英文名、简称与跨文档变体 |
| `evidence_ids` | `evidence_ids: tuple[str, ...]` | `min_length=1`，指向 L1 `Evidence` |
| `cq_ids` | `cq_ids: tuple[str, ...]` | 关联 O3 能力问题 ID（可为空，由 O4/O9 填充核查） |
| `derivation` | `derivation: Derivation` | 产生模块、骨架/规则/Prompt 版本、模型名、上游 `statement_ids`/`concept_ids` 或人工来源 |
| `review_status` | `review_status: ReviewStatus` | 由独立 `ReviewRecord` 动态投影（见 3.7 节），落盘快照值不得覆盖独立审核库 |
| `version` | `version: str` | 本体草稿或冻结版本号（如 `0.1.0-draft`、`1.0.0`） |

---

### 3.3 L1：Evidence（证据层）

必须同时兼容仓库中已存在的两类真实上游解析定位（核查自 `src/ontology/contracts.py` 与 `pearlside/src/evidence_pipeline/source.py`）：
- **MinerU PDF**（经 M1–M7 放行）：含 `physical_page`、`page_idx`、`block_idx`、`middle_json` 块路径（`/pages/{page_idx}/blocks/{block_idx}`）、归一化 `bbox`、`span`、`subpath`；
- **Docling DOCX**（如 `pearlside` 中的 `.docx` 真实业务文档）：含 `docling` 节点引用 `self_ref` 与 `prov` 定位信息。

| 字段名 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- |
| `id` | `str` | 是 | `ev-<hash>`，程序确定性生成 |
| `schema_version` | `Literal["2.0"]` | 是 | 模型版本号 |
| `document_sha256` | `Digest` | 是 | 原件 64 位小写 SHA-256（用于原件精确去重与溯源） |
| `result_sha256` | `Digest` | 是 | 解析结果归档/文件 SHA-256 |
| `release_version` | `int \| None` | 否 | 上游工作台审核版本号（PDF 经 M7 放行时必填，Docling 暂未入 M7 时可为 `None`） |
| `m7_status` | `Literal["PASS", "WARNING", "FAILED", "UNCHECKED"]` | 是 | 上游质检状态快照；若为 `FAILED` 但经人工豁免进入试跑，须在 `waiver_ref` 留痕 |
| `waiver_ref` | `str \| None` | 否 | 豁免记录标识或说明 |
| `parser` | `Literal["mineru", "docling"]` | 是 | 解析引擎标识 |
| `unit_id` | `str` | 是 | 上游语义单元或分段单元 ID |
| `unit_kind` | `Literal["heading", "paragraph", "clause", "term", "table", "list", "caption"]` | 是 | 单元内容类型 |
| `section_path` | `tuple[str, ...]` | 是 | 完整章节标题路径（如 `["<章标题>", "<节标题>"]`） |
| `clause_no` | `str \| None` | 否 | 条款号或表号（若存在） |
| `locator` | `PdfLocator \| DoclingLocator` | 是 | 判别联合定位结构：<br>- `PdfLocator`: `physical_page`, `page_idx`, `block_idx`, `block_path`, `bbox`, `subpath`, `printed`<br>- `DoclingLocator`: `self_ref`, `prov` |
| `quote` | `NonEmptyStr` | 是 | 逐字摘录的连续原文片段 |
| `span` | `tuple[int, int]` | 是 | `quote` 在 `unit.source_text` 上的半开字符区间 `[start, end)`，写入前强校验 `source_text[start:end] == quote` |
| `table_context` | `TableContext \| None` | 否 | 若来源为表格，保留完整表头行 `headers`、表题 `caption`、附着表注 `notes` 与是否续表标记 `is_continued` |
| `fact_status` | `Literal["normative_source", "process_source", "case_pending_verification", "reference_only"]` | 是 | 区分标准条款事实与案例待核验事实（承接 `pearlside` 教训，防止案例个案被误当普遍规范） |

---

### 3.4 L2：Statement（陈述层）【已定】

陈述层承接 `O1-Deep` 抽取结果，采用判别联合 `Statement = GeneralStatement | RequirementStatement`（按 `statement_type` 判别）。

#### 3.4.1 通用陈述（`GeneralStatement`）

覆盖**术语定义**、**分类/组成/一般关系**、**工序步骤**以及**开放抽取兜底**陈述：

| 字段名 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- |
| `id` | `str` | 是 | `stmt-<hash>` |
| `statement_type` | `Literal["general"]` | 是 | 联合类型判别字段 |
| `kind` | `Literal["definition", "taxonomy", "part_whole", "relation", "attribute", "process", "open_statement"]` | 是 | 细分类别；开放抽取兜底固定填 `open_statement` |
| `rule_id` | `str` | 是 | 命中的 O2 抽取规则 ID（指向 `extraction_rules.yaml`） |
| `subject` | `NonEmptyStr` | 是 | 陈述主体原文短语 |
| `predicate` | `NonEmptyStr` | 是 | 关系、属性名或动作谓词 |
| `object` | `NonEmptyStr` | 是 | 定义文本、客体对象或描述值 |
| `aliases` | `tuple[str, ...]` | 否 | 仅 `kind="definition"` 时常用，记录英文名/简称/同义名 |
| `qualifiers` | `dict[str, str]` | 否 | 附加限定语（如步骤顺序、部位、阶段等） |
| `evidence_ids` | `tuple[str, ...]` | 是 | `min_length=1`，关联 L1 `Evidence` |
| `extraction_status` | `Literal["verified", "needs_review"]` | 是 | 原文子串与数字核验结果（承接 `pearlside/audit.py`） |
| `review_reasons` | `tuple[str, ...]` | 否 | 若 `needs_review`，记录原因（如 `number_not_in_quote`、`ambiguous_table_header`） |
| `derivation` | `Derivation` | 是 | 模块、规则版本、模型与 Prompt 版本 |

#### 3.4.2 要求类陈述（`RequirementStatement` — 单独建模）【已定】

针对标准规范的**正文要求条款**与**参数/检验表**单独建模，避免 `pearlside` 试跑中出现的“多指标打包成一段自由文本、丢失强弱词/比较符/例外条件”问题；同时将工程检验表高频出现的**检验方法**与**检验频率**作为独立可选字段显式列出：

| 字段名 | 对应业务要素 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- | --- |
| `id` | 唯一标识 | `str` | 是 | `req-<16hex>`，程序生成 |
| `statement_type` | 判别字段 | `Literal["requirement"]` | 是 | 固定值 |
| `rule_id` | 来源规则 | `str` | 是 | 命中的 O2 抽取规则 ID（正文要求条款规则或参数/检验表规则） |
| `subject` | **对象** | `NonEmptyStr` | 是 | 规范约束施加的适用对象（构件、材料、设备、工序或部位等） |
| `parameter` | **参数** | `str \| None` | 否 | 被约束的物理量、指标、检验项目或行为特征；纯行为要求（无量化参数）可为 `None` 并填写 `action_requirement` |
| `action_requirement` | 行为要求（补充） | `str \| None` | 否 | 非数值型条款的行为/配置要求；校验约束：`parameter` 与 `action_requirement` 至少一项非空 |
| `comparator` | **比较符** | `Literal["==", "!=", ">", ">=", "<", "<=", "range_closed", "range_open", "tolerance", "enum_in", "boolean", "none"]` | 是 | 标准化比较符；无数值比较的纯行为要求填 `"none"` |
| `value` | **数值** | `RequirementValue \| None` | 否 | 结构化量值对象（支持单值 `scalar`、区间 `min_value`/`max_value`、允许偏差 `nominal`+`plus_tol`/`minus_tol`、枚举值 `enum_values` 以及 `raw_text` 原文数值串）；当 `comparator != "none"` 时必填 |
| `unit` | **单位** | `str \| None` | 否 | 归一化标准单位符号（如 SI / 工程通用符号） |
| `unit_raw` | 单位原文 | `str \| None` | 否 | 原文中实际出现的单位写法（保留以便零篡改核对） |
| `conditions` | **条件** | `tuple[ConditionClause, ...]` | 否 | 适用前置条件/工况列表（每条含 `condition_type`、`expression`、`raw_text`），无前置条件时为空元组 `()` |
| `modality` | **强弱词（分级）** | `Literal["mandatory", "prohibited", "required", "forbidden", "recommended", "discouraged", "optional", "unspecified"]` | 是 | 标准化约束强度等级，对应工程规范用词（必须/严禁/应/不应/宜/不宜/可/未明示） |
| `modality_raw` | 强弱词原文 | `str \| None` | 否 | 原文逐字出现的强弱词，用于核对零篡改 |
| `exceptions` | **例外** | `tuple[ExceptionClause, ...]` | 否 | 明确排外/豁免情形列表（每条含 `expression`、`raw_text`、`ref_clause`） |
| `inspection_method` | **检验方法（可选）** | `str \| None` | 否 | 单独列出的检验/检测方法、仪器手段或试验规程引用；条款或检验表未给出时为 `None` |
| `inspection_frequency` | **检验频率（可选）** | `str \| None` | 否 | 单独列出的抽检频次、检验批次或检查周期；条款或检验表未给出时为 `None` |
| `evidence_ids` | **证据 ID** | `tuple[str, ...]` | 是 | `min_length=1`，指向 L1 `Evidence`（表行要求须同时保留表头与附着表注上下文） |
| `extraction_status` | 抽取核验态 | `Literal["verified", "needs_review"]` | 是 | 程序核验：凡 `value.raw_text` 中的数字或 `modality_raw` 未在绑定 `Evidence.quote` 中出现，强制标为 `needs_review` |
| `review_reasons` | 复核原因 | `tuple[str, ...]` | 否 | 机审告警编码列表 |
| `derivation` | 派生溯源 | `Derivation` | 是 | 模块、规则/骨架版本、模型与 Prompt 版本 |

> **原子性约束**：若一条规范条款或表格行同时约束多个独立参数，O1-Deep 必须按参数拆分为多条 `RequirementStatement`，共享同一 `evidence_ids`，禁止把多个不同量纲的数值拼入同一条 `value`。

---

### 3.5 L3：Concept（概念层）与待归类清单（`UnclassifiedItem`）

概念层承接 `O4` 骨架挂载与 `O5` 归一化结果，同时是 v1 **表格审核导出与回写**的核心操作对象：

| 字段名 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- |
| `id` | `str` | 是 | `con-<hash>` |
| `concept_kind` | `Literal["class_candidate", "object_property_candidate", "datatype_property_candidate"]` | 是 | 严格区分三类元素，支撑 O5 分类归一化 |
| `canonical_label` | `NonEmptyStr` | 是 | 规范主名称 |
| `aliases` | `tuple[str, ...]` | 否 | 归并后的别名、简称与外文名 |
| `definition` | `str` | 否 | 优先引用标准原文定义；进入 O6/编译前须补齐非空定义 |
| `skeleton_anchor_id` | `str` | 是 | 挂载到的 O2 `skeleton.yaml` 顶层类或骨干关系 ID（仅已挂载概念入 `concepts.jsonl`） |
| `mount_confidence` | `float` | 是 | `[0.0, 1.0]`，挂载置信度 |
| `statement_ids` | `tuple[str, ...]` | 是 | `min_length=1`，支撑该概念的 L2 陈述 ID 列表 |
| `evidence_ids` | `tuple[str, ...]` | 是 | `min_length=1`，从关联陈述继承并去重的 L1 证据 ID 列表 |
| `merge_history` | `tuple[MergeTrace, ...]` | 否 | O5 同义归并溯源（原候选 ID、合并策略、依据） |
| `derivation` | `Derivation` | 是 | 产生模块、骨架/规则版本等 |

**待归类清单项（`UnclassifiedItem`，独立落盘于 `unclassified.jsonl`）【已确认】**：
- 当候选概念/关系无法可靠挂载到当前版本 O2 顶层骨架（8–10 个顶层类及骨干关系）时，**严禁强行归类**，必须写入 `UnclassifiedItem`：
  - `id`（`unc-<hash>`）、`candidate_kind`、`surface_label`、`context_summary`、`statement_ids`（`min_length=1`）、`evidence_ids`（`min_length=1`）、`unclassified_reason`（枚举：`no_matching_top_class` / `ambiguous_multi_class` / `missing_backbone_relation` / `low_confidence`）、`frequency`、`source_doc_count`、`proposed_skeleton_change`（可选建议）。

---

### 3.6 L4：OntologyElement（本体元素层）

承接 O6 TBox 构建结果，严格落实上位架构 10 个必填基础字段，并按 `type` 承载语义载荷：

| 字段名 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- |
| `id` | `str` | 是 | 程序生成（`el-cls-` / `el-op-` / `el-dp-` / `el-ax-`） |
| `type` | `Literal["class", "object_property", "datatype_property", "axiom"]` | 是 | v1 覆盖 TBox 四类；O7/O8 扩展 `normative_requirement` / `rule` / `instance` |
| `label` | `NonEmptyStr` | 是 | 规范主名称 |
| `definition` | `NonEmptyStr` | 是 | 正式定义（非空） |
| `aliases` | `tuple[str, ...]` | 否 | 别名列表（编译为 `skos:altLabel`） |
| `evidence_ids` | `tuple[str, ...]` | 是 | `min_length=1`，强制绑定 L1 证据 |
| `cq_ids` | `tuple[str, ...]` | 否 | 关联 O3 能力问题 ID |
| `derivation` | `Derivation` | 是 | 含 `module`, `skeleton_version`, `rules_version`, `source_concept_ids`, `source_statement_ids`, `model`, `prompt_version` |
| `review_status` | `Literal["draft", "pending_review", "approved", "edited", "rejected", "stale_review", "frozen"]` | 是 | **运行态投影字段**（读取时由独立 `ReviewStore` 合入计算，见 3.7 节） |
| `version` | `str` | 是 | 所属本体版本（如 `0.1.0-draft`） |
| `content_digest` | `Digest` | 是 | 除 `review_status` 与 `version` 外全部语义字段的 `fingerprint`，用于审核漂移检测 |
| `payload` | `ClassPayload \| ObjectPropertyPayload \| DatatypePropertyPayload \| AxiomPayload` | 是 | 按 `type` 绑定的形式化建模字段：<br>- `ClassPayload`: `skeleton_class_id`, `parent_ids`, `disjoint_with`<br>- `ObjectPropertyPayload`: `domain_ids`, `range_ids`, `inverse_of`, `characteristics`（`symmetric`/`transitive`/`functional`）<br>- `DatatypePropertyPayload`: `domain_ids`, `xsd_datatype`（沿用 7 种 XSD）, `unit_hint`<br>- `AxiomPayload`: `axiom_kind`（`subclass_restriction`/`disjoint`/`equivalent`）, `subject_id`, `on_property_id`, `min_cardinality`, `max_cardinality` |

---

### 3.7 独立审核记录模型（`ReviewRecord`）与重跑不覆盖机制【已确认】

人工审核结论**严禁仅写入流水线生成的中间文件**，必须独立存储于 `reviews/review_records.jsonl`（追加写模式 + 按目标聚合最新有效记录）：

| 字段名 | 类型 | 必填 | 约束与语义说明 |
| --- | --- | --- | --- |
| `review_id` | `str` | 是 | `rev-<hash>` |
| `target_type` | `Literal["skeleton_class", "skeleton_relation", "concept", "ontology_element", "statement", "unclassified"]` | 是 | 被审对象类型 |
| `target_id` | `str` | 是 | 被审对象的确定性 ID |
| `target_content_digest` | `Digest` | 是 | 审核当下被审对象的内容指纹 |
| `decision` | `Literal["approved", "edited", "rejected", "deferred"]` | 是 | 审核结论 |
| `edits` | `dict[str, Any]` | 否 | 仅 `decision="edited"` 时记录人工修订字段（如修订后的 `label`、`definition`、`parent_ids`、`skeleton_anchor_id`） |
| `reviewer` | `NonEmptyStr` | 是 | 审核人标识 |
| `reviewed_at` | `datetime` | 是 | UTC ISO-8601 时间戳 |
| `reason` | `str \| None` | 否 | 审核说明、驳回理由或修改依据 |
| `source_channel` | `Literal["table_import", "yaml_commit", "cli"]` | 是 | 审核录入渠道（v1 主渠道为 `table_import`） |
| `batch_id` | `str \| None` | 否 | 表格回写批次标识 |

**重跑不覆盖与状态投影规则**：
1. 流水线重跑（如升级 Prompt 重跑 O1-Deep / O4 / O6）仅覆盖对应运行目录或 `ir/*.jsonl` 中的自动产物，**永远不修改、不截断、不覆盖 `reviews/review_records.jsonl`**。
2. 读取任意目标的有效审核状态时，仓储层按 `target_id` 取最新一条 `ReviewRecord`：
   - 无记录 → 投影状态为 `pending_review`（或 `draft`）；
   - 有记录且 `record.target_content_digest == current.content_digest` → 保留原审核结论（`approved` / `edited` / `rejected`），若为 `edited` 则在只读视图/编译输入中叠加 `record.edits`；
   - 有记录但 `record.target_content_digest != current.content_digest`（说明上游重跑改变了该对象实质内容）→ 投影状态为 `stale_review`，**历史审核记录原样保留供比对，禁止静默视为已通过或直接删除**，要求人工快速复核确认。

---

## 四、JSONL 存储布局与统一仓储接口层【已确认】

### 4.1 目录与文件布局

每个本体项目工作空间（独立于上游工作台 `ledger.sqlite3` 与 S3 `builds.sqlite`）采用如下目录布局：

```text
<project_root>/
  configs/
    current/                      # 当前生效的配置指针或软链/清单
    versions/
      scope/
        scope_v0.1_<digest8>.yaml
      skeleton/
        skeleton_v0.1_<digest8>.yaml
      extraction_rules/
        extraction_rules_v0.1_<digest8>.yaml
  ir/
    evidence.jsonl                # L1 证据层（一行一条 UTF-8 JSON）
    statements.jsonl              # L2 陈述层（含 GeneralStatement 与 RequirementStatement）
    concepts.jsonl                # L3 概念层（已挂载概念）
    unclassified.jsonl            # 待归类清单（挂不上骨架的候选）
    elements.jsonl                # L4 本体元素层
    manifest.json                 # 各 JSONL 文件行数、SHA-256、关联配置版本与上游文档清单
  reviews/
    review_records.jsonl          # 【独立持久化】人工审核追加日志，重跑绝不覆盖
    exports/                      # 导出供审核的表格文件（CSV/XLSX）及批次元数据
    imports/                      # 人工回传的已审表格归档（保留原始文件用于审计）
  compiled/
    <build_or_release_id>/
      ontology.ttl                # v1 正式编译输出（仅含审核通过元素，TTL 仅挂证据引用）
      compile_manifest.json       # 编译输入摘要、元素计数、过滤统计、TTL SHA-256 与往返校验结果
    preview/
      <preview_run_id>/
        ontology.preview.ttl      # 【仅调试】手动开启 --include-draft-preview 时的草稿预览输出，严禁进正式发布
```

### 4.2 JSONL 读写工程规范

1. **编码与格式**：严格 UTF-8（无 BOM），`\n` 换行，每行单条紧凑合法 JSON（`model_dump_json()`），确保按行流式读取与 `git diff`/脚本检查友好。
2. **原子写盘**：沿用 `pearlside/src/evidence_pipeline/source.py` 机制，全量重写时写至同目录 `.tmp` 临时文件并 `flush + fsync` 后执行 `os.replace()`；`reviews/review_records.jsonl` 采用受文件锁保护的追加写（append + flush），禁止截断覆盖。
3. **写前校验门禁**：
   - 每条记录必须通过对应 Pydantic 模型严格校验；
   - 同文件内主键 `id` 严禁重复（按 `id` 幂等覆盖更新仅允许在显式 `upsert` 方法中针对同次构建执行，且不触碰 `reviews/`）；
   - 写 `Statement` / `Concept` / `UnclassifiedItem` / `OntologyElement` 前强制验证 `evidence_ids` 全部存在于 `evidence.jsonl`（**无证据不入库**）。

### 4.3 统一仓储接口（Repository Protocol）

业务模块（`O1–O10` 及编译器）**禁止直接拼接 JSONL 路径或直接调用 `open()`**，必须仅依赖 `OntologyIRRepository` 抽象协议。后续需要替换存储为 SQLite / PostgreSQL 时，仅需新增数据库实现类并切换注入：

```python
class OntologyIRRepository(Protocol):
    # --- L1 Evidence ---
    def put_evidences(self, items: Iterable[Evidence]) -> int: ...
    def get_evidence(self, evidence_id: str) -> Evidence | None: ...
    def iter_evidences(self, *, document_sha256: str | None = None) -> Iterator[Evidence]: ...
    def has_evidences(self, evidence_ids: Iterable[str]) -> bool: ...

    # --- L2 Statement ---
    def put_statements(self, items: Iterable[Statement]) -> int: ...
    def iter_statements(
        self, *, statement_type: str | None = None, extraction_status: str | None = None
    ) -> Iterator[Statement]: ...

    # --- L3 Concept & Unclassified ---
    def put_concepts(self, items: Iterable[Concept]) -> int: ...
    def iter_concepts(self, *, skeleton_anchor_id: str | None = None) -> Iterator[Concept]: ...
    def put_unclassified(self, items: Iterable[UnclassifiedItem]) -> int: ...
    def iter_unclassified(self) -> Iterator[UnclassifiedItem]: ...

    # --- L4 OntologyElement (自动合入独立审核投影) ---
    def put_elements(self, items: Iterable[OntologyElement]) -> int: ...
    def iter_elements(
        self, *, only_approved: bool = False, element_type: str | None = None
    ) -> Iterator[OntologyElement]: ...

    # --- 独立审核记录（严禁被流水线清空） ---
    def append_reviews(self, records: Iterable[ReviewRecord]) -> int: ...
    def latest_review(self, target_type: str, target_id: str) -> ReviewRecord | None: ...
    def iter_reviews(self, *, target_type: str | None = None) -> Iterator[ReviewRecord]: ...

    # --- 配置版本库 ---
    def save_config(self, kind: Literal["scope", "skeleton", "extraction_rules"], version: str, data: BaseModel) -> str: ...
    def load_config(self, kind: Literal["scope", "skeleton", "extraction_rules"], version: str) -> BaseModel: ...
```

### 4.4 与 S3 `builds.sqlite` 的职责边界

- **S3（`builds.sqlite`）**继续承接任务队列、三模式状态机（`full` / `guided` / `module`）、失败重试与 LLM 调用计数（`calls` 表）；但不再把完整中间数据塞入 `builds.snapshot`，仅记录本次运行绑定的 `project_root` 相对引用、配置版本摘要（`scope_digest` / `skeleton_digest` / `rules_digest`）及 `ir/manifest.json` 哈希。
- **S2** 专注数据模型、不可变配置版本、独立审核账本与确定性编译，完全无进程调度耦合，可被 CLI、脚本或 S3 Worker 独立调用。

---

## 五、表格审核导出与回写接口【已定】

v1 **不做前端审核界面**，由 S2 `tabular_review.py` 提供统一的表格导出与回写能力：**默认导出 `.xlsx`（引入轻量 `openpyxl` 依赖，支持多 Sheet、冻结只读列与枚举下拉校验），同时支持 UTF-8-SIG `.csv`**（便于纯文本/Git 核查与脚本处理），服务于 **O2 顶层骨架确认** 与 **O4/O5/O6 概念及待归类审核**：

### 5.1 表格导出规范

1. **列分区约定**：
   - **只读标识与证据列**（表头加 `[只读]` 标记并锁定校验）：`target_id`、`target_content_digest`、`source_doc`、`section_path`、`quote_preview`、`evidence_ids`；
   - **可编辑审核列**：`decision`（枚举下拉：`approved` / `edited` / `rejected` / `deferred`）、`edited_label`、`edited_definition`、`edited_aliases`、`edited_skeleton_anchor`、`reviewer`、`reason`。
2. **标准 Sheet 集合**：
   - **骨架审核工作簿**（供 O2 使用）：`top_classes`（顶层类）、`backbone_relations`（骨干关系）、`scope_documents`（起草/留存/排除文档分层）；
   - **概念审核工作簿**（供 O4/O5/O6 使用）：`concepts`（已挂载候选概念）、`unclassified_backlog`（待归类清单，支持人工决定“保留待归类 / 改挂顶层类 / 提议扩充骨架”）。

### 5.2 表格回写与校验规则

回写工具执行严格事务式校验（任一阻断性错误中止写回并输出行级错误报告）：
1. **ID 不可篡改**：若表格中已有条目的 `target_id` 与导出记录不匹配，报错拒绝；仅当人工新增顶层类/骨干关系时允许留空 `target_id`，由程序按确定性规则生成新 ID；
2. **必填与枚举检查**：`decision` 必须为合法枚举；选 `edited` 时至少修改一项业务字段；选 `rejected` 时建议填写 `reason`；
3. **领域规则校验**：回写骨架时强制校验已确认顶层类数量在 **8–10 个**范围内、骨干关系的定义域/值域均指向有效顶层类；
4. **双写落盘**：
   - 审核结论追加写入独立 `reviews/review_records.jsonl`（`source_channel="table_import"`）；
   - 经人工修改的骨架或边界配置生成**新版本不可变 YAML**（如 `skeleton_v0.1.yaml → skeleton_v0.2.yaml`）并登记摘要，原版本文件永不覆写；
   - 原始回传表格归档至 `reviews/imports/` 备查。

---

## 六、编译器规范（v1 仅编译 TTL）【已定】

### 6.1 编译范围、正式门禁与调试预览模式

v1 编译器目标收敛为单一标准格式 **`ontology.ttl`（RDF/Turtle）**。正式编译必须全部通过以下三条门禁：

1. **审核门禁（正式编译只含审核通过的元素）**：
   - 正式编译仅从 `OntologyIRRepository.iter_elements(only_approved=True)` 拉取元素；
   - 仅 `review_status in {"approved", "edited", "frozen"}` 的元素进入编译图；`draft`、`pending_review`、`rejected`、`stale_review` 元素一律排除，并在 `compile_manifest.json` 中记录排除清单与数量；
   - 若审核通过的元素引用了**未审核通过的父节点、定义域或值域**（悬空依赖），编译器**报错阻断**（`DanglingUnapprovedDependencyError`），绝不静默生成残缺图。
2. **证据门禁**：
   - 所有进入编译的元素必须满足 `len(evidence_ids) >= 1`，且全部 `evidence_id` 在 `EvidenceStore` 中可解析。
3. **图结构前置检查**（复用 `src/ontology/validation/graph.py` 逻辑）：
   - 类继承关系（`rdfs:subClassOf`）通过 `TopologicalSorter` 校验无环；
   - 数据属性值域严格限定于 7 种已支持的 XSD 类型（`xsd:string` / `xsd:integer` / `xsd:decimal` / `xsd:boolean` / `xsd:date` / `xsd:dateTime` / `xsd:anyURI`）；
   - 基数限制非负且 `min <= max`。

**调试草稿预览模式（`--include-draft-preview`）【已定】**：
- 仅供开发与建模调试阶段手动显式开启，默认关闭；
- 开启后允许将 `draft` / `pending_review` 元素纳入预览图（仍强制执行“无证据不入库”与无环/XSD 结构校验，`rejected` 元素仍不导出）；
- 产物固定写入独立目录 `compiled/preview/<preview_run_id>/ontology.preview.ttl`，本体头强制写入 `ont:isDraftPreview "true"^^xsd:boolean`，**严禁写入正式编译目录或参与 O10 发布**。

### 6.2 底层序列化引擎与 IR → TTL 映射

沿用现有仓库已固定依赖 **`pyoxigraph==0.5.14`**（参考 `src/ontology/export/graph.py` 与 `pyproject.toml`），不引入额外重型依赖。

1. **命名空间与 IRI 约定【已定】**：
   - 标准前缀：`rdf:`、`rdfs:`、`owl:`、`xsd:`、`skos:`；
   - 项目命名空间：`ont:` 固定映射到 **`urn:ontology:<project_slug>:`**（避免硬编码旧 v1 的 `urn:o4:` / `urn:o7:`）；
   - 元素 IRI 固定由程序确定性 ID 映射：**`urn:ontology:<project_slug>:<id>`**（即 `ont:<element.id>`，如 `urn:ontology:<项目>:el-cls-<16hex>`），确保中文标签修订不破坏 IRI 稳定性。
2. **核心三元组映射表**：

| S2 IR 对象 / 字段 | 编译生成的 RDF/Turtle 三元组 |
| --- | --- |
| 本体头元数据 | `<urn:ontology:<project_slug>:ontology-<16hex>> rdf:type owl:Ontology ; owl:versionInfo "<version>" ; ont:skeletonDigest "<digest>" ; ont:rulesDigest "<digest>" .` |
| `ClassElement` | `<iri> rdf:type owl:Class ; rdfs:label "<label>"@zh ; skos:definition "<definition>"@zh ; skos:altLabel "<alias>"@zh ; rdfs:subClassOf <parent_iri> ; owl:disjointWith <other_iri> .` |
| `ObjectPropertyElement` | `<iri> rdf:type owl:ObjectProperty ; rdfs:label "<label>"@zh ; skos:definition "<definition>"@zh ; rdfs:domain <dom_iri> ; rdfs:range <rng_iri> ; owl:inverseOf <inv_iri> .`（特征按需附加 `owl:SymmetricProperty` / `owl:TransitiveProperty` / `owl:FunctionalProperty`） |
| `DatatypePropertyElement` | `<iri> rdf:type owl:DatatypeProperty ; rdfs:label "<label>"@zh ; skos:definition "<definition>"@zh ; rdfs:domain <dom_iri> ; rdfs:range <xsd:...> .` |
| `AxiomElement`（基数约束） | 沿用 `export/graph.py` 模式生成确定性 `owl:Restriction` 节点与 `owl:onProperty` / `owl:minCardinality` / `owl:maxCardinality`（`xsd:nonNegativeInteger`） |
| 证据溯源绑定【已定】 | **TTL 只挂证据引用**：每个已编译元素附带 `ont:hasEvidence <urn:ontology:<project_slug>:ev-<16hex>>`（`ont:hasEvidence` 声明为 `owl:AnnotationProperty`）；**不在 TTL 中内嵌页码、`bbox` 坐标、`span` 或原文大 JSON**，全部页码与版面坐标统一留在证据文件 `ir/evidence.jsonl` 中按 `evidence_id` 回查，保持 TTL 简洁可读。 |

3. **确定性与防损坏保障**（沿用 `src/ontology/export/__init__.py`）：
   - 三元组按字典序确定性排序后序列化，保证相同输入字节级（或图同构级）可复现；
   - 写盘前执行内存 `pyoxigraph.parse(..., format=RdfFormat.TURTLE)` 往返解析核对，确认解析后的默认图三元组集合与编译前完全一致；
   - 通过临时目录原子替换落盘，并在 `compile_manifest.json` 中记录输出文件字节数与 SHA-256。

### 6.3 v1 明确非目标（后续阶段承接）

- **SHACL（`shapes.ttl`）与业务规则（`rules.json`）**：留到 **O7（规范性要求与约束建模）** 完成后扩展编译器；S2 `RequirementStatement` 已预留比较符、量值、单位、条件、强弱词、例外等全部字段支撑 O7 无损翻译；
- **OWL（RDF/XML）与 JSON-LD 多格式发布包**：留到 **O10（人工审核、版本冻结与发布）**，底层 `pyoxigraph` 已原生支持，无需重构；
- **LinkML Schema 导出**：v1 不引入。

---

## 七、基于真实业务语料的验收标准（禁止模拟样例）

严格遵守真实业务语料验收原则：**禁止构造任何人工模拟样例替代验收**，不得将历史讨论中举过的示意类名、条款或数值写入验收用例。验收依托工作区已有真实工程文档及其真实 MinerU / Docling 解析结果（如 `pearlside` 已验证的 4+1 份真实钻爆法隧道二次衬砌工程文档归档与解析产物，或经 M1–M7 放行的真实标准与案例文档）。

| 验收项 | 真实语料执行方式 | 通过判据 |
| --- | --- | --- |
| **V-S2-01 证据落地与无证据拦截** | 从真实解析结果（同时包含 MinerU PDF 与 Docling DOCX 两类真实文档）导入 `Evidence`，并尝试写入一条缺失或伪造 `evidence_id` 的 `Statement` / `OntologyElement` | 合法记录 100% 校验通过且 `source_text[span[0]:span[1]] == quote` 全部匹配；缺失/伪造证据的写入 100% 触发 `EvidenceIntegrityError` 被阻断，JSONL 文件保持原子完好。 |
| **V-S2-02 要求类陈述结构化保真** | 从真实地方标准/技术指南的正文要求条款与参数/检验表中抽取 `RequirementStatement` 并入库 | 对象、参数/行为、比较符、数值、单位、条件、强弱词、例外、可选检验方法/检验频率、证据 ID 均通过 Pydantic 校验；数值与强弱词未在原文中出现的条目自动标为 `needs_review`；多参数表格行已按参数拆分为原子陈述。 |
| **V-S2-03 ID 确定性与审核记录防覆盖** | 对同一批真实文档运行生成两遍中间层 JSONL；在两遍之间写入人工 `ReviewRecord`（含 `approved`、`edited`、`rejected`） | 相同输入两次生成的 16 位哈希 ID 完全一致；重跑后 `reviews/review_records.jsonl` 字节与条数完好未覆盖；内容未变项保持原审核态，人为改动某元素定义模拟上游变更后该项自动投影为 `stale_review` 且历史审核记录留存。 |
| **V-S2-04 表格审核导出与回写闭环** | 将基于真实语料生成的骨架/概念导出为 `.xlsx`（及 `.csv`）审核表格，由人工在表格中做批准、修改与驳回操作后执行回写 | 合法编辑成功回写为升版 YAML + 追加 `review_records.jsonl`；故意篡改只读 `target_id` 或使顶层类超出 8–10 个时回写被拦截并报出精确行号与原因。 |
| **V-S2-05 仅编译审核通过元素到 TTL（及预览隔离）** | 准备混合包含 `approved`、`edited`、`pending_review`、`rejected` 状态的真实语料 `OntologyElement` 集合，分别执行正式编译与 `--include-draft-preview` 调试编译 | 正式输出的 `ontology.ttl` 仅包含 `approved` 与 `edited`（应用修订后）元素，`pending_review` 与 `rejected` 0 条泄露；TTL 内仅挂 `ont:hasEvidence` 证据引用且不内嵌 `bbox`/页码，按 ID 可回查 `ir/evidence.jsonl` 至真实原件页码/bbox 或 Docling 节点；经 `pyoxigraph` 往返解析三元组 100% 一致；若 `approved` 元素依赖未审父类则阻断；预览编译仅输出至 `compiled/preview/` 且不污染正式目录。 |

---

## 八、已确认设计决策归档

S2 全部待确认项均已由用户确认定稿（无剩余阻塞决策）：

| 编号 | 设计事项 | 状态 | 定稿结论 |
| --- | --- | --- | --- |
| Q-S2-01 | 四层模型与 `RequirementStatement` 字段划分 | **已定** | 采用 `Evidence → Statement → Concept → OntologyElement` 四层模型；`RequirementStatement` 单独建模，并将**检验方法（`inspection_method`）与检验频率（`inspection_frequency`）作为可选字段单独列出**。 |
| Q-S2-02 | Schema 校验工具 | **已定** | 只用 **Pydantic v2**，不引入 LinkML。 |
| Q-S2-03 | 程序生成 ID 与 IRI 规范 | **已定** | ID 由程序确定性生成并取 **16 位 SHA-256 哈希**；IRI 固定使用 **`urn:ontology:<project_slug>:<id>`**。 |
| Q-S2-04 | TTL 证据溯源粒度 | **已定** | TTL **只挂证据引用**（`ont:hasEvidence`），页码与 `bbox`/`span` 坐标全部留在证据文件（`ir/evidence.jsonl`）。 |
| Q-S2-05 | 编译准入、目标格式与调试预览 | **已定** | v1 只编译 TTL（SHACL 留到 O7）；正式编译只含审核通过的元素，调试可手动开启 `--include-draft-preview` 草稿预览（独立输出目录，不进正式发布）。 |
| Q-S2-06 | 表格审核文件格式 | **已定** | 默认导出 **`.xlsx`**（引入 `openpyxl` 依赖），同时支持 **`.csv`**。 |
