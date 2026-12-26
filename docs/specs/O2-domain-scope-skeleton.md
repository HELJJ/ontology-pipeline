# O2 详细规格：领域边界、顶层骨架与抽取规则（v1.0 已定）

> **文档状态**：详细规格已定稿（v1.0，核心设计决策全部确认；仅新增留存验证标准文档待用户选定候选后补走解析与质检）
> **文档路径**：`docs/specs/O2-domain-scope-skeleton.md`
> **上位基线**：`docs/ontology-builder-architecture.md`（v2.0 基线）
> **关联底座规格**：`docs/specs/S2-ir-compiler.md`
> **对照基线分支（只读核查）**：
> - `feat/ontology-contract`（`f07075e`）
> - `feat/ontology-integration`（`efc3575`）
> - `feat-ontology-v2-plan`（`628b843`）
> - `select-o1-o4-pilot`（工作区 `pearlside`，基线 `b607c79` + 工作区实跑代码 `src/evidence_pipeline/` 与 `runs/evidence_pipeline/`）
> **适用范围**：定义 O2 的上游输入契约（`O1-Lite v0.1`）、领域定界与文档分层策略、8–10 顶层类骨架与骨干关系规范、首版 3+1 抽取规则、三份 YAML 配置 Schema、表格审核回写流程及真实语料验收标准；不修改业务代码。

---

## 一、文档定位与决策基线

在 v2 双轨建模路线（“顶层小骨架约束 + 按文档结构定向/开放抽取 + CQ 划范围/查漏/验收”）中，**O2 是从全量轻量摸底（`O1-Lite`）迈向规则化深度抽取（`O1-Deep`）与骨架挂载（`O4`）的核心控制门禁**。O2 的产出经人工表格审核确认并由 S2 固化版本后，才允许驱动下游大规模抽取，从而避免纯 LLM 自由发散导致的类层级漂移与跨文档口径冲突。

### 1.1 决策状态总览

以下 O2 核心设计决策均已由用户确认定稿：

| 编号 | 设计项 | 状态 | 规格约定 |
| --- | --- | --- | --- |
| D-O2-01 | 顶层骨架粒度 | **【已定】** | O2 **只定 8–10 个顶层类和骨干关系**，细分子类一律留给 **O6**。 |
| D-O2-02 | 首版抽取规则范围 | **【已定】** | 首版规则只覆盖**标准规范的三类内容**（① 术语、② 正文要求条款、③ 参数或检验表），加 **一条开放抽取兜底**；**挂不上的内容不强行归类，全部进入待归类清单**。 |
| D-O2-03 | 人工审核与回写形式 | **【已定】** | 骨架与边界配置 v1 **默认导出 `.xlsx`（加 `openpyxl`）同时支持 `.csv` 表格审核**，人工改完后校验并**写回 YAML 配置**（审核记录独立存入 S2，重跑不覆盖），v1 **不做审核界面**。 |
| D-O2-04 | 上游输入 `O1-Lite v0.1` | **【已定】** | **8 项摸底范围冻结**：文档类型、版本与重复、章节目录与功能区、表头清单、术语与高频词、解析质量体检、引用标准关系、条件和例外信号。 |
| D-O2-05 | 三份 YAML 配置与版本管理 | **【已定】** | `scope.yaml`、`skeleton.yaml`、`extraction_rules.yaml` **分别独立管理版本**；显式区分**起草用文档（Drafting）**与**留存验证文档（Holdout）**，并**另加一份没试跑过的真实标准文档专作验证，不参与起草**。 |
| D-O2-06 | 3+1 路由顺序与混合条款 | **【已定】** | 路由顺序固定为 **参数或检验表（R3）→ 术语（R1）→ 正文要求条款（R2）→ 开放兜底（R4）**；混合条款允许**同时命中术语和要求**。 |
| D-O2-07 | 质检未通过 PDF（`4970`）处置 | **【已定】** | 《公路隧道机械化施工技术指南》（`DB62/T 4970—2024`）因 M7 质检未通过，**首轮只用于试跑并标明风险，不正式发布**。 |
| D-O2-08 | 未做质检 Word 文档准入 | **【已定】** | 没做过 M5–M7 质检的 Word（`.docx`）文档**允许试跑（标为 `m7_status: UNCHECKED`），正式发布前必须补质检**。 |

---

## 二、与现有实现逐项对照

### 2.1 现有仓库与 `pearlside` 试跑实现核查

经对照核查，`feat/ontology-contract`、`feat/ontology-integration`、`feat-ontology-v2-plan` 及 `pearlside` 中与 O2 相关的实现和痛点如下：

| 现有文件 / 能力 | 所在分支 | 现状分析 | 处置结论 |
| --- | --- | --- | --- |
| `configs/scope.json`、`src/step2_cq/scope_loader.py` | `main` / `feat-ontology-v2-plan` | 早期占位模板，无章节规则、无文档分层、无骨架与抽取规则。 | **弃用替换**（升级为 `scope.yaml` + `skeleton.yaml` + `extraction_rules.yaml`） |
| `src/ontology/cq/__init__.py` 中的 `Scope` 模型 | `feat/ontology-integration` / `v2-plan` | 仅定义单次 CQ 外发调用的 `topic` 和最多 10 条 `cleared` 原文片段白名单，不承担领域边界、骨架与抽取规则职责。 | **保留原位（供 O3/外发策略复用）**，不作为 O2 领域边界模型 |
| `src/ontology/terms/inventory.py` 的硬编码 6 类后缀分类 | `feat/ontology-integration` / `v2-plan` | 写死 5 个电力向类别 + “其他”垃圾桶类，仅靠词尾匹配，不具备跨工程领域扩展性，且违背“不强行归入其他类”原则。 | **不沿用**（改由 O2 版本化 `skeleton.yaml` 与 O4 挂载/待归类机制取代） |
| `pearlside/configs/project_brief.json` | `select-o1-o4-pilot`（`pearlside`） | 定义业务主题 `theme`、应用场景 `application`、用户核心业务问题 `questions`、建模粒度 `granularity`。 | **沿用并规范化**（作为 O2 人类业务输入之一，纳入 `scope.yaml` 来源） |
| `pearlside/configs/evidence.json` / `evidence_five.json` 与 `src/evidence_pipeline/selection.py` | `select-o1-o4-pilot`（`pearlside`） | 已实现：原件 SHA-256 去重、文档体裁标注、正式术语章与表头识别、显式简称抽取、排除章节正则、章节级边际词覆盖率选种。 | **改造升级**（吸收其去重/术语/表头/别名启发式规则进入 `O1-Lite`，但**修正纯词频选种缺陷**，新增功能区保底与留存验证文档隔离） |
| `pearlside/src/evidence_pipeline/model.py`（通用 6 标签抽取 Prompt） | `select-o1-o4-pilot`（`pearlside`） | 对所有内容块使用单一 Prompt 抽取自由三元组 + `qualifiers: {}`，未区分术语/要求条款/参数检验表/开放抽取。 | **改造替换**（升级为 O2 `extraction_rules.yaml` 3+1 分路由抽取规则） |
| 顶层小骨架起草、表格审核导出/回写、YAML 配置版本化 | 全部现有分支缺失 | 现有分支均无此模块。 | **全新建设**（落位于 `src/ontology/scope/`，配置存储与表格工具复调 S2） |

### 2.2 `pearlside` 真实语料试跑暴露的关键问题（O2 必须解决）

核查 `pearlside/runs/evidence_pipeline/review.md` 与真实运行产物（`documents.json`、`domain_scope.json`、`profile.json`），以下 5 类真实问题直接驱动本规格设计：

1. **纯词频选种导致关键检验章节漏选**：实跑报告明确记录，`5.5 质量检测` 因新增核心词计数为零被纯词频边际覆盖率算法排除，说明“词频覆盖率高 ≠ 业务核心章节覆盖完整”。→ **本规格对策**：O2 引入 `O1-Lite` 的**章节功能区分类**，对术语区、正文要求区、参数/检验表区实行功能区保底纳入，不再单靠新增核心词数一票否决。
2. **解析质量参差不齐（M7 状态与空页/续表告警）**：实跑的 5 份真实文档中，`公路隧道二次衬砌施工质量控制指南.pdf`（`DB61/T 1770—2023`）为 MinerU M7=`WARNING`（含空页 `[1]`），`4970-2024-公路隧道机械化施工技术指南.pdf`（`DB62/T 4970—2024`）为 MinerU M7=`FAILED`（含空页 `[1, 34]` 及 `continued_table`/`unverified_continued_table`/`continuation_unverified`/`section_parent`/`unresolved_boundary` 等 7 项门禁原因），另有 3 份 `.docx` 经 Docling 解析（`M7=null`）。→ **本规格对策**：`O1-Lite` 必须输出完整的**解析质量体检**；O2 在选择起草用文档时明确记录 M7 状态、空页与续表风险，对未过门禁文档必须走显式人工确认/豁免或标为解析受限，绝不静默混入正式发布。
3. **表格结构复杂（跨页续表、纯 `<td>` 多层表头与表注）**：`source.py` 指出仅凭 `<thead>`/`<th>`/`rowspan` 会漏识纯 `<td>` 多层标题，且表注（`注：`）必须附着回对应表格。→ **本规格对策**：`O1-Lite` 输出**表头清单与纯 `<td>` 风险告警**，O2 规则类 C（参数/检验表）显式配置表头带保留、续表关联与表注附着策略。
4. **标准现行性未知与案例事实混用风险**：真实文档中标准现行性均为 `currency: "unknown"`，且事故案例汇编存在单次违规做法被模型泛化为通用规定的风险（如实跑复核中指出案例违规操作不可转为通用规范）。→ **本规格对策**：`O1-Lite` 显式输出版本与现行性状态（无证明一律标 `unknown`）及引用标准关系；O2 在 `scope.yaml` 与 `extraction_rules.yaml` 中硬隔离“标准规范”与“案例汇编/工序说明”的抽取规则与事实可信度标记。
5. **未划分留存验证文档**：`pearlside` 在 4 份基线上调参后仅新增 1 份同类案例文档测试接入，复核报告直言“不构成跨体裁泛化验证”。→ **本规格对策**：O2 强制要求在 `scope.yaml` 中预先划分**起草用文档**与**留存验证文档**，验证留出文档在不改规则前提下的复用率。

### 2.3 目标代码目录落位

承接 `docs/ontology-builder-architecture.md` 第四章规划：

```text
configs/ontology/
  skeletons/                  # S2 托管的 skeleton.yaml 不可变版本
  extraction_rules/           # S2 托管的 extraction_rules.yaml 不可变版本
  scopes/                     # S2 托管的 scope.yaml 不可变版本

src/ontology/scope/           # O2 模块目录
  __init__.py
  o1_lite_contract.py         # O1-Lite v0.1 输入契约（Pydantic 校验模型）
  boundary.py                 # 领域边界定界、文档去重/版本核查与起草/留存集划分
  skeleton_drafter.py         # 8–10 顶层类与骨干关系草案起草器
  rules_drafter.py            # 3+1 首版抽取规则草案生成器
  review_bridge.py            # 调用 S2 tabular_review 完成表格审核导出与 YAML 回写
```

---

## 三、上游输入契约：`O1-Lite v0.1`【已定・范围冻结】

O2 不直接解析原始 PDF/DOCX，而是消费 **`O1-Lite v0.1` 全量轻量摸底包**（加上用户提供的项目业务简报 `project_brief`）。`O1-Lite v0.1` 以本地确定性解析、规则匹配与统计为主（低成本、全量扫描、不依赖 RAG 召回截断），必须提供以下 **8 项核心信息**：

| 序号 | 输入维度 | 字段键名 | 数据内容与生成口径 | 对 O2 的核心决策支撑 |
| --- | --- | --- | --- | --- |
| **1** | **文档类型** | `document_types` | 每份文档的 `document_sha256`、文件名、识别类型（`standard_gb` / `standard_industry` / `standard_local` / `standard_enterprise` / `technical_guide` / `process_doc` / `case_collection` / `paper` / `patent` / `other`）、体裁标签、识别依据（标题/标准号/结构特征）与置信度 | 决定文档走标准规范三类定向规则还是开放抽取兜底，并支撑起草集与留存集的体裁配比。 |
| **2** | **版本与重复** | `versions_and_duplicates` | 原件 `document_sha256` 精确去重分组、近似重复/同标题不同版本检测、提取的标准号与发布年份、替代关系文本线索、现行状态（`active` / `superseded` / `unknown`——**无权威依据不得推定为 `active`**） | 剔除重复与已废止旧版（或降权留存），在 `scope.yaml` 中阻断重复语料污染。 |
| **3** | **章节目录与功能区** | `sections_and_zones` | 每份文档完整章节树（`section_id`、`section_path`、`level`、页码范围、单元数、字符数、表格数）及初步功能区分类：`front_matter`（封面/前言/目录）、`scope`（范围）、`normative_refs`（规范性引用文件）、`terms_definitions`（术语和定义）、`technical_requirements`（正文技术要求）、`parameter_table`（参数/指标表区）、`inspection_acceptance`（质量检验/验收区）、`process_procedure`（工序流程区）、`case_record`（案例记录区）、`appendix`（附录）、`other` | 支撑章节级纳入/排除规则、克服纯词频漏选检验章问题，并直接驱动 O2 的 3+1 抽取规则路由。 |
| **4** | **表头清单** | `table_headers` | 全库每个表格的 `unit_id`、`section_path`、表题 `caption`、提取的表头行/列名列表、表注附着状态（是否有 `注：`）、跨页续表标志、结构风险标志（如 `no_th_only_td` 纯 `<td>` 无表头标签、`merged_cells_complex`） | 支撑 O2 识别高频核心参数与检验指标，指导规则类 C 配置表头/表注预处理策略与人工抽检重点。 |
| **5** | **术语与高频词** | `terms_and_keywords` | ① 正式术语章词条清单（中文名、英文名/别名、原文定义、位置）；② 正文显式别名映射（如“以下简称”）；③ 全库及分文档词频/文档频次（TF/DF）高频词与表头高频词（附停用词过滤前后统计） | 为起草 8–10 个顶层类提供语料实证底座，并为 O2 评估起草文档对全量语料的覆盖率提供分母。 |
| **6** | **解析质量体检** | `parse_quality` | 每份文档的解析引擎（`mineru` / `docling`）、`result_sha256`、M7 状态（`PASS`/`WARNING`/`FAILED`/`UNCHECKED`）、各用途门禁告警原因（`gate_reasons`）、空页列表 `empty_pages`、未核验续表/边界数、图片与公式块统计、是否具备人工豁免记录 | 指导 O2 评估文档可用性：高质量放行文档优先入选起草集；存在 `FAILED` 或续表告警的文档显式标红，决定修复后再入库、降级为留存观察或附豁免试跑。 |
| **7** | **引用标准关系** | `normative_references` | 每份文档“规范性引用文件”章节及正文提取的外部引用标准号列表（`ref_code`、`ref_title`、`source_unit_id`），以及库内闭环检查（`in_corpus: bool`、`missing_from_corpus` 列表） | 帮助 O2 识别领域上游基础标准缺口（决定是否需要补充文档入库）及术语/限值跨标准引用边界。 |
| **8** | **条件和例外信号** | `condition_exception_signals` | ① 强弱词分布统计（`必须`/`严禁`/`不得`/`应`/`不应`/`宜`/`不宜`/`可` 的频次与所在章节）；② 条件引导信号分布（如“当…时”“在…条件下”“适用于”“按…划分”等）；③ 例外引导信号分布（如“除…外”“不适用于”“下列情况除外”等）及样例单元索引 | 量化规范性条款密度，验证 `RequirementStatement` 槽位（强弱词、条件、例外）的真实语料覆盖需求，辅助配置规则类 B 的触发阈值。 |

> **契约版本要求**：`O1-Lite v0.1` 顶层须包含 `schema_version: "0.1"`、`generated_at`、`corpus_digest` 与上述 8 个必填字段；O2 启动前通过 Pydantic 严格校验，缺任一字段即报错中止。

---

## 四、O2 核心设计规范

### 4.1 领域边界定义与文档分层（起草用文档 vs 留存验证文档）【已定】

1. **领域边界定界**：
   - 结合 `project_brief`（业务主题、应用场景、核心业务问题、粒度要求）与 `O1-Lite v0.1` 报告，明确：
     - `in_scope`：纳入建模的核心工程领域对象、工序阶段、质量/技术规范范围；
     - `out_of_scope`：明确排除的主题、过细粒度（如具体厂商型号实例、行政管理流程等）与非目标章节（封面、目录、前言、参考文献等）；
     - `fact_policy`：明确标准规范条款（`normative_source`）、工序说明（`process_source`）与事故案例（`case_pending_verification`）的建模与引用口径，**严禁将案例中的违规做法或单次事故参数当作通用规范**。
2. **起草用文档 vs 留存验证文档强制划分**：
   - O2 必须将去重后的可用语料划分为三类角色，写入 `scope.yaml`：
     - **`drafting`（起草用文档）**：用于起草 8–10 个顶层类、骨干关系与首版 3+1 抽取规则；
     - **`holdout`（留存验证文档）**：**完全隔离于 O2 骨架起草与规则调参过程**，仅在首版规则经人工审核冻结后送入下游流水线，专门检验骨架挂载率、待归类比例与规则复用率；
     - **`excluded`（排除文档）**：重复文档、已废止旧版、超出领域边界或解析严重损毁不可用的文档（每份必写 `exclude_reason`）。
   - **起草集选择原则**（修补 `pearlside` 纯词频选种缺陷）：
     1. **质量与发布资格隔离【已定】**：优先选择 `parse_quality` 中 M7 通过（`PASS` / `WARNING`）的文档；对 M7=`FAILED` 文档（如 `4970`）及尚未做过 M5–M7 质检的 Word（`.docx`）文档，均须在 `scope.yaml` 显式标记 `release_eligibility: "trial_only"` 与 `quality_risk_note`——**允许首轮试跑，但严禁进入正式冻结发布（Word 文档须在正式发布前补齐质检）**；
     2. **体裁与功能区双覆盖**：起草集须至少覆盖标准规范（含术语区、正文要求条款区、参数/检验表区）；同时**必须另加一份未参与过历史试跑的真实标准文档专作 `holdout` 留存验证（绝不参与起草）**，确保跨标准规则复用率得到客观检验；
     3. **章节保底规则**：在入选文档内部，除 `front_matter` 等显式排除区外，`terms_definitions`、`inspection_acceptance`、`parameter_table` 与主题相关的 `technical_requirements` **实行功能区保底纳入**，避免重要检验章因新增核心词数为零被误删。

---

### 4.2 顶层小骨架规范（8–10 个顶层类 + 骨干关系）【已确认】

1. **刚性规模边界**：
   - 顶层类数量严格限定为 **8–10 个**（Pydantic 校验 `8 <= len(top_classes) <= 10`）；
   - O2 **只定顶层类和跨顶层类的骨干关系**，**细分子类全部留给 O6（TBox 构建）**，禁止在 O2 提前展开多层细分类树。
2. **借鉴行业上层本体片段（不整套导入）**：
   - 起草时可参考 **IOF（工业本体基础）**、**DiCon（数字建造本体）**、**QUDT（量值与单位）** 中经工程验证的抽象切分维度（例如区分物理对象/构件、材料、设备机具、施工/检验过程、参数/量值、规范要求、缺陷/风险、参与角色、信息/标准文档等抽象视角），并可在 `reference_fragment` 字段注明借鉴来源；
   - **严禁整套导入**庞杂的外部上层本体文件或公理体系。
3. **由真实语料驱动起草，禁止预设模拟类名**：
   - 本规格**不硬编码任何领域示意类名作为最终骨架**；具体 8–10 个顶层类的命名、边界定义（`includes` / `excludes`）与骨干关系必须由 O2 依据当前项目的真实 `O1-Lite v0.1` 产物（正式术语、高频词、表头清单、章节功能区与条件信号）起草草案，再经领域专家表格审核确认后固化进 `skeleton.yaml`。
4. **单类与骨干关系质量约束**：
   - 每个顶层类必须具备：程序生成 `id`（`sk-cls-<16位哈希>`）、中文规范名 `label`、清晰的边界定义 `definition`、明确的正反例界定说明 `inclusion_criteria` / `exclusion_criteria`（文字规则说明，非模拟样例）、关联的真实 `O1-Lite` 依据统计；
   - **禁止设立“其他 / 杂项 / Other”兜底顶层类**；
   - 每条骨干关系必须具备：程序生成 `id`（`sk-rel-<16位哈希>`）、关系名 `label`、合法的 `domain_class_ids` 与 `range_class_ids`（必须指向本版本已定义的顶层类 ID）、语义方向说明 `definition`、可选基数提示与逆关系提示。
5. **不强行归类与待归类清单（Unclassified Backlog）联动**：
   - 在 `skeleton.yaml` 中显式配置 `unclassified_policy`：凡 O4 阶段挂载置信度低于阈值、同时落入多个顶层类存在歧义、或与 8–10 个顶层类边界均不匹配的候选概念与关系，**一律禁止硬塞**，必须路由至 S2 `unclassified.jsonl`；定期汇总高频待归类项驱动骨架升版（`v0.1 → v0.2`）。

---

### 4.3 首版抽取规则规范（三类标准内容 + 开放抽取兜底）【已确认】

首版 `extraction_rules.yaml` 聚焦工程标准规范最核心、信息密度最高的三类结构化内容，辅以一条开放抽取兜底规则，形成清晰的 **3 + 1 分路由规则体系**：

| 规则编号 | 规则类别 | 路由匹配条件（依托 `O1-Lite` 功能区与信号） | 目标 S2 输出模型 | 关键抽取要求与防幻觉门禁 |
| --- | --- | --- | --- | --- |
| **R1** | **术语（Terminology）** | `zone == "terms_definitions"` 或正文含显式定义/简称模式（如“指……”“是指……”“以下简称”） | `GeneralStatement`（`kind="definition"`） | 抽取规范主术语、英文名/别名、原文定义；**强校验**：术语名与定义核心文本须在绑定 `Evidence.quote` 中逐字可回溯，禁止改写标准定义。 |
| **R2** | **正文要求条款（Normative Text Clauses）** | `zone in {"technical_requirements", "inspection_acceptance"}` 且 `unit_kind in {"paragraph", "clause", "list"}`，优先命中强弱词/条件/例外信号 | `RequirementStatement` | 按 9 要素（对象、参数/行为、比较符、数值、单位、条件、强弱词、例外、证据 ID）及可选的**检验方法/检验频率**结构化抽取；**强校验**：原文数值与强弱词零篡改，多参数条款拆分为多条原子陈述；保留标准条款号。 |
| **R3** | **参数或检验表（Parameter / Inspection Tables）** | `unit_kind == "table"` 且位于纳入章节（`parameter_table` / `inspection_acceptance` / `technical_requirements`） | `RequirementStatement`（逐行按参数拆分） | **表前处理**：保留完整表头带（`headers`）、自动附着紧随其后的表注（`注：`）、对跨页续表挂载主表表头；对 `O1-Lite` 标记的 `no_th_only_td` 纯 `<td>` 多层表头强制附加 `needs_review` 复核提示；每行按指标拆分为原子 `RequirementStatement`（含可选的**检验方法/检验频率**列），**禁止把多列指标拼成单条组合字符串**。 |
| **R4** | **开放抽取兜底（Open Extraction Fallback）** | 凡纳入范围（未命中 `excluded_zones`）但未匹配 R1–R3 的内容块（含非固定结构标准段落、工序说明、案例汇编、论文/专利等） | `GeneralStatement`（`kind="open_statement"`） | 围绕主体、谓词、客体及限定语抽取候选事实；若来源为案例汇编，强制标记 `fact_status="case_pending_verification"`，禁止提升为通用强制规范；**下游 O4 挂载时若挂不上 8–10 个顶层类，一律进入待归类清单（`unclassified.jsonl`），严禁强行归类**。 |

**路由优先级与混合条款双命中约定【已定】**：
- 单个语义单元按 **排除区过滤 → R3（参数或检验表）→ R1（术语）→ R2（正文要求条款）→ R4（开放抽取兜底）** 固定顺序路由；
- 针对既包含术语定义又包含技术要求的**混合条款**，显式开启 `allow_multi_match: [["R1_terminology", "R2_normative_clause"]]`，允许同时命中术语与要求两条规则，各自产出对应陈述并共享同一 `evidence_id`；其他规则间互斥。

---

## 五、三份核心 YAML 配置产物 Schema 规范【已定】

`scope.yaml`、`skeleton.yaml`、`extraction_rules.yaml` **分别独立管理版本**，均由 Pydantic v2 严格定义并校验，经 S2 `config_store.py` 托管不可变版本与 `config_digest`。以下模板均采用**元占位符（`<...>`）**说明字段结构，不含任何模拟业务语料。

### 5.1 `scope.yaml`（领域边界与文档分层配置）

```yaml
schema_version: "1.0"
config_kind: "scope"
version: "v0.1"
project_slug: "<项目英文短标识>"
o1_lite_digest: "<64位SHA256，绑定本次输入的O1-Lite v0.1摘要>"
created_at: "<UTC ISO-8601>"
review_status: "draft" # draft | approved | edited

domain:
  theme: "<来自 project_brief 的核心业务主题>"
  application: "<支撑的核心业务查询/核查场景>"
  granularity: "<建模粒度约定>"
  in_scope:
    - "<纳入范围的领域主题或业务对象说明>"
  out_of_scope:
    - "<明确排除的非目标内容或过细粒度>"
  fact_policy:
    standard_clause_status: "normative_source"
    process_doc_status: "process_source"
    case_doc_status: "case_pending_verification"
    unknown_currency_action: "mark_unknown_no_assumption" # 严禁无据推定现行

section_policy:
  excluded_zones:
    - "front_matter"
    - "normative_refs"
  guaranteed_zones: # 功能区保底，防止纯词频选种误排除
    - "terms_definitions"
    - "parameter_table"
    - "inspection_acceptance"
  exclude_title_patterns:
    - "<按项目确认的排除标题正则>"

documents:
  drafting: # 起草用文档：用于起草骨架与首版抽取规则
    - document_sha256: "<64位SHA256>"
      result_sha256: "<64位SHA256>"
      filename: "<真实文档名>"
      document_type: "<来自O1-Lite的文档类型枚举>"
      standard_code: "<标准号或null>"
      currency: "unknown" # active | superseded | unknown
      parser: "mineru" # mineru | docling
      m7_status: "WARNING" # PASS | WARNING | FAILED | UNCHECKED
      release_eligibility: "formal_eligible" # formal_eligible | trial_only（FAILED与UNCHECKED强制为trial_only）
      quality_risk_note: "<空页/续表/未做M7质检等真实体检提示或null>"
      selection_reason: "<入选起草集理由>"
  holdout: # 留存验证文档：严禁参与骨架起草与规则调参，专用于泛化复用率验收
    - document_sha256: "<64位SHA256>"
      result_sha256: "<64位SHA256>"
      filename: "<真实文档名>"
      document_type: "<文档类型枚举>"
      standard_code: "<标准号或null>"
      currency: "unknown"
      parser: "mineru"
      m7_status: "PASS"
      release_eligibility: "formal_eligible"
      holdout_purpose: "<验证未试跑标准规范的规则泛化复用率>"
  excluded: # 排除文档
    - document_sha256: "<64位SHA256>"
      filename: "<真实文档名>"
      exclude_reason: "<duplicate | superseded | out_of_scope | parse_broken>"
      detail: "<具体说明>"
```

### 5.2 `skeleton.yaml`（顶层小骨架配置）

```yaml
schema_version: "1.0"
config_kind: "skeleton"
version: "v0.1"
scope_version: "v0.1"
scope_digest: "<64位SHA256>"
o1_lite_digest: "<64位SHA256>"
review_status: "draft"

constraints:
  min_top_classes: 8   # 【已确认】硬下限
  max_top_classes: 10  # 【已确认】硬上限
  forbid_misc_catchall_class: true # 禁止“其他/杂项”垃圾桶类
  subclasses_deferred_to: "O6"     # 【已确认】细分子类留给 O6

top_classes: # 严格 8–10 项，由真实 O1-Lite 语料起草并经人工表格审核确认
  - id: "sk-cls-<16位确定性哈希>"
    label: "<顶层类规范中文名>"
    english_label: "<可选英文标准名>"
    definition: "<清晰无歧义的顶层类定义>"
    inclusion_criteria: "<应归入本类的抽象范围说明>"
    exclusion_criteria: "<不应归入本类、易混淆边界说明>"
    reference_fragment: "<可选：借鉴的 IOF / DiCon / QUDT 抽象片段名，非整套导入>"
    corpus_grounding:
      supporting_term_count: 0
      supporting_header_count: 0
      supporting_doc_shas: ["<起草文档SHA256>"]

backbone_relations: # 仅定义跨顶层类的核心骨干关系
  - id: "sk-rel-<16位确定性哈希>"
    label: "<骨干关系中文名>"
    english_label: "<可选英文关系名>"
    domain_class_ids: ["sk-cls-<16位哈希>"]
    range_class_ids: ["sk-cls-<16位哈希>"]
    definition: "<关系方向与工程语义定义>"
    inverse_label: "<可选逆关系名>"
    cardinality_hint: "<可选基数提示，如 0..* / 1..*>"

unclassified_policy:
  enabled: true
  route_to: "unclassified.jsonl" # 【已确认】挂不上全部进待归类清单
  min_mount_confidence: 0.70
  review_trigger_min_frequency: 3
```

### 5.3 `extraction_rules.yaml`（首版 3+1 抽取规则配置）

```yaml
schema_version: "1.0"
config_kind: "extraction_rules"
version: "v0.1"
scope_version: "v0.1"
skeleton_version: "v0.1"
skeleton_digest: "<64位SHA256>"
review_status: "draft"

routing_order: ["R3_table", "R1_terminology", "R2_normative_clause", "R4_open_fallback"]
allow_multi_match:
  - ["R1_terminology", "R2_normative_clause"] # 【已定】混合条款允许同时命中术语与正文要求

rules:
  - id: "R1_terminology"
    category: "terminology" # 标准规范类①：术语
    enabled: true
    match:
      document_types: ["standard_gb", "standard_industry", "standard_local", "standard_enterprise", "technical_guide"]
      zones: ["terms_definitions"]
      fallback_regex_in_body: ["是指", "以下简称"]
    target_statement_type: "general"
    target_kind: "definition"
    prompt_template_version: "o1_deep_term_v1"
    validation:
      require_exact_quote: true
      require_label_in_quote: true

  - id: "R2_normative_clause"
    category: "normative_clause" # 标准规范类②：正文要求条款
    enabled: true
    match:
      document_types: ["standard_gb", "standard_industry", "standard_local", "standard_enterprise", "technical_guide"]
      zones: ["technical_requirements", "inspection_acceptance"]
      unit_kinds: ["paragraph", "clause", "list"]
      modality_signals_preferred: true
    target_statement_type: "requirement" # 输出 S2 RequirementStatement
    required_slots: ["subject", "comparator", "modality", "evidence_ids"]
    atomic_split_multi_params: true
    prompt_template_version: "o1_deep_req_clause_v1"
    validation:
      require_exact_quote: true
      require_numbers_in_quote: true
      require_modality_raw_in_quote: true

  - id: "R3_table"
    category: "parameter_or_inspection_table" # 标准规范类③：参数或检验表
    enabled: true
    match:
      document_types: ["standard_gb", "standard_industry", "standard_local", "standard_enterprise", "technical_guide"]
      unit_kinds: ["table"]
      exclude_zones: ["front_matter", "normative_refs"]
    preprocessing:
      retain_full_header_band: true
      attach_trailing_table_notes: true # 附着紧随表后的“注：”段落
      link_continued_tables: true
      flag_no_th_only_td_as_needs_review: true
    target_statement_type: "requirement"
    atomic_split_per_parameter_cell: true
    prompt_template_version: "o1_deep_table_v1"
    validation:
      require_exact_quote: true
      require_numbers_in_quote: true

  - id: "R4_open_fallback"
    category: "open_fallback" # 兜底：开放抽取
    enabled: true
    match:
      catch_all_in_scope: true # 兜底所有未命中 R1–R3 且未被排除的范围内单元
    target_statement_type: "general"
    target_kind: "open_statement"
    prompt_template_version: "o1_deep_open_v1"
    fact_status_by_doc_type:
      case_collection: "case_pending_verification"
      process_doc: "process_source"
      default: "reference_only"
    grounding_policy:
      on_unmatched_skeleton: "send_to_unclassified_backlog" # 不强行归类
    validation:
      require_exact_quote: true
```

---

## 六、人工表格审核与回写闭环（不做审核界面）【已确认】

O2 的核心人工门禁通过 **S2 表格导出/回写工具**落地，端到端流程如下：

```text
[输入] O1-Lite v0.1 + project_brief
  │
  ▼
[步骤 1] O2 自动起草（仅使用 drafting 起草用文档，holdout 文档物理屏蔽）
  │  产出：scope_v0.1.yaml（draft）
  │       skeleton_v0.1.yaml（draft，8–10 顶层类 + 骨干关系）
  │       extraction_rules_v0.1.yaml（draft，3+1 规则）
  ▼
[步骤 2] 导出 O2 审核工作簿（.xlsx / .csv），包含 4 张表：
  │  - Sheet1: scope_documents（核对文档类型、M7 风险、drafting / holdout / excluded 分层）
  │  - Sheet2: top_classes（审阅/修订 8–10 顶层类名称、定义与边界）
  │  - Sheet3: backbone_relations（审阅/修订骨干关系及定义域/值域）
  │  - Sheet4: extraction_rules_preview（审阅 3+1 规则路由覆盖章节数与风险表清单）
  ▼
[步骤 3] 领域专家在表格软件中审核与修改（填写 decision / edited_* / reason）
  ▼
[步骤 4] 回写与门禁校验（调用 S2 tabular_review）
  │  校验：8–10 类数量约束、无“其他”类、关系域/值域闭环、holdout 与 drafting 零交集、
  │       无未决阻断项
  │  落盘：1) 审核记录追加至独立 reviews/review_records.jsonl（重跑不覆盖）
  │       2) 确认后的三份配置生成新不可变版本并更新 config_digest
  ▼
[放行] 下游 O1-Deep / O3 / O4 仅读取已审核通过且锁定摘要的 YAML 配置版本
```

**重跑保护说明**：当语料新增文档或调整 `O1-Lite` 需重跑 O2 草案起草时，O2 只生成新的草案版本并读取独立 `review_records.jsonl` 做差异标示，**绝不覆盖此前人工已确认的审核记录与已冻结 YAML 版本**。

---

## 七、基于真实业务语料的验收标准（禁止模拟样例）

验收严格基于**真实业务文档及其真实解析结果**，严禁造模拟样例，严禁将历史对话中举过的示意类名、条款和数值当作真实语料写入验收脚本或报告。

### 7.1 已有试跑语料角色与质检准入策略（基于 `pearlside` 实际已解析语料）

工作区 `pearlside` 已落盘核验的 5 份真实钻爆法隧道二次衬砌相关工程文档（数据取自真实运行产物 `runs/evidence_pipeline/evidence_five/documents.json`）在首轮中的处置与准入状态如下：

| 真实文档 | 体裁 / 标准号 | 解析引擎与真实 M7 状态 | 真实单元数 | 首轮角色与发布准入（已定） |
| --- | --- | --- | ---: | --- |
| `公路隧道二次衬砌施工质量控制指南.pdf`（`cc4aa4ac…`） | 地方标准 / `DB61/T 1770—2023` | MinerU，M7=`WARNING`（空页 `[1]`，已批准带豁免 v5） | 132 | `drafting`（起草用核心标准，覆盖术语、正文条款、参数/检验表） |
| `4970-2024-公路隧道机械化施工技术指南.pdf`（`4e083948…`） | 技术指南 / `DB62/T 4970—2024` | MinerU，M7=`FAILED`（空页 `[1, 34]` + 续表/边界告警） | 440 | `drafting`（**`trial_only`**：首轮仅用于试跑并显式标明质量风险，**不正式发布**） |
| `钻爆法相关工序.docx`（`1b6a1e6d…`） | 工序说明 | Docling，M7=`UNCHECKED`（未做 M5–M7 质检） | 60 | `drafting`（**`trial_only`**：允许试跑，**正式发布前必须补做质检**） |
| `钻爆法隧道施工二次衬砌典型事故案例.docx`（`63b9166c…`） | 案例汇编 | Docling，M7=`UNCHECKED`（未做 M5–M7 质检） | 105 | `drafting`（**`trial_only`**：允许试跑，标注案例待核验，**正式发布前补质检**） |
| `钻爆法隧道施工防排水典型事故案例.docx`（`05404d7e…`） | 案例汇编 | Docling，M7=`UNCHECKED`（未做 M5–M7 质检） | 105 | `holdout`（**`trial_only`**：案例类留存验证，**正式发布前补质检**） |

### 7.2 新增“未试跑真实标准文档”专作验证候选核查（只读核查结果）

经对 `E:\ontology\知识库文档` 全目录与工作台 `C:\OntologyWorkbench\wb-upload\demo.sqlite`（只读 `?mode=ro`）及全部解析试跑目录逐一比对 SHA-256 核查，结论如下：

1. **工作台现成已解析库状况**：当前工作台 `demo.sqlite` 中**没有**“已解析且 M7 质检通过、尚未参与试跑的二衬相关标准文档”（库中仅有的两份未试跑标准分别是与二衬无关的 `GB+21009-2007矿用炮孔钻机.pdf` 和仅限铁路防排水材料且 M7=`FAILED` 的 `铁路隧道防排水材料 第1部分：防水板和排水板.pdf`）。
2. **`E:\ontology\知识库文档` 中未试跑的二衬相关真实标准候选（均未入工作台、未解析、未做 M1–M7 质检）**：

| 优先级 | 真实文件名（位于 `E:\ontology\知识库文档`） | 标准号 / 类型 | SHA-256 前缀 | 页数与 PDF 类型 | 解析与质检状态 | 与二衬相关性及作为专职验证文档评估 |
| --- | --- | --- | --- | --- | --- | --- |
| **首选推荐** | `寒区公路隧道二次衬砌混凝施工技术规范.pdf` | `DB63/T 1976—2021`（青海省地方标准） | `f554ea940c25` | 17 页，**文本型原生 PDF** | 未入工作台、未解析、未质检 | **高度匹配**：直接规定公路隧道二次衬砌混凝土施工的术语、材料要求、施工工艺与质量检验（且范围注明“其它地区可参照执行”），与 `DB61/T 1770—2023` 同体裁高可比、17 页体量适中，最适合补走 MinerU + M1–M7 后专作 `holdout` 验证文档（不参与起草）。 |
| **备选 1** | `《公路隧道施工技术规范》（JTGT3660—2020）.pdf`（注：目录含 `(1)`、`(2)` 两份字节完全相同的重复副本） | `JTG/T 3660—2020`（交通运输部行业标准） | `b93ffa77affb` | 246 页，**扫描件（无内嵌文本层）** | 未入工作台、未解析、未质检 | **权威但成本高**：第 9 章覆盖支护与衬砌，但全本 246 页涵盖隧道全工序且为扫描件，OCR 耗时与质检修复成本远高于 17 页原生 PDF；三份重复副本可用于验证 O1-Lite 去重。 |
| **备选 2** | `盾构法输水隧道现浇钢筋混凝土二次衬砌技术规程.pdf` | `DB42/T 2136—2023`（湖北省地方标准） | `53a708cae31e` | 31 页，**文本型原生 PDF** | 未入工作台、未解析、未质检 | **跨工法参考**：聚焦现浇钢筋混凝土二次衬砌且结构完整，但属盾构法输水隧道而非钻爆法公路隧道，更适合二阶段跨工法泛化验证。 |
| **关联配套（非二衬主体）** | `公路隧道防排水施工质量控制指南.pdf` | `DB61/T 1771—2023`（陕西省地方标准） | `1d653ae18f40` | 20 页，**文本型原生 PDF** | 未入工作台、未解析、未质检 | **上游衔接姊妹标准**：与 `DB61/T 1770—2023` 同省同日发布，主体为防排水而非二衬本身，含与二衬施工缝/沉降缝衔接及质量检测章节。 |

> **落地前置说明**：由于上述候选标准均尚未经过解析与质检，待用户拍板采用首选 `DB63/T 1976—2021`（或其他候选）后，需先由上游 MinerU + M1–M7 完成解析与质检放行，再以 `role: holdout` 登记入 `scope.yaml` 专作留存验证，绝不参与 O2 骨架与规则起草。

### 7.3 逐项验收指标

| 验收编号 | 验收维度 | 通过判据 |
| --- | --- | --- |
| **V-O2-01** | `O1-Lite v0.1` 8 项输入完备性 | 在上述真实文档解析产物上运行 `O1-Lite v0.1`，8 项字段 100% 通过 Pydantic 校验；能准确报出 `4970` 的 M7=`FAILED`/空页/续表告警、准确识别标准文档的术语区/表头/引用标准及强弱词/条件/例外信号、所有标准在无权威证明时 `currency == "unknown"`。 |
| **V-O2-02** | 功能区保底防漏选 | 验证此前 `pearlside` 中类似 `5.5 质量检测` 的质量检验与参数表章节被 `guaranteed_zones` 正确纳入，不再因纯词频边际增量为零被误排除。 |
| **V-O2-03** | 起草集与留存集严格隔离 | 校验 `drafting` 与 `holdout` 文档集合交集为空；O2 起草骨架与规则的日志审计证明未读取任何 `holdout` 文档正文。 |
| **V-O2-04** | 顶层骨架 8–10 类合规性 | 起草并经人工表格审核回写的 `skeleton.yaml` 满足：顶层类数量在 8–10 之间、无“其他/杂项”类、无 O6 级过细子类、骨干关系定义域/值域闭合、每类均可追溯至真实 `O1-Lite` 语料依据。 |
| **V-O2-05** | 表格审核与回写 YAML 闭环 | 导出 4 Sheet 审核表 → 人工真实编辑并填写审核结论 → 回写生成不可变 YAML 与独立 `review_records.jsonl`；重跑 O2 草案不覆盖人工审核记录。 |
| **V-O2-06** | 3+1 规则覆盖与留出文档复用 | 使用冻结后的 `extraction_rules.yaml` 驱动下游在 `drafting` 与 `holdout` 真实文档上试跑：标准规范的术语、正文要求条款、参数/检验表分别准确路由至 R1/R2/R3，非固定结构走 R4 兜底；挂不上骨架的候选 100% 进入 `unclassified.jsonl` 而非强行归类；案例文档陈述 100% 带 `case_pending_verification` 标记。 |

---

## 八、已确认设计决策归档与落地前置项

O2 全部核心设计决策已由用户确认定稿：

| 编号 | 设计事项 | 状态 | 定稿结论 |
| --- | --- | --- | --- |
| Q-O2-01 | `O1-Lite v0.1` 8 项摸底范围 | **已定** | 8 项契约范围冻结（文档类型、版本与重复、章节目录与功能区、表头清单、术语与高频词、解析质量体检、引用标准关系、条件和例外信号）。 |
| Q-O2-02 | 三份 YAML 拆分与版本管理 | **已定** | `scope.yaml`、`skeleton.yaml`、`extraction_rules.yaml` 分别独立管理版本。 |
| Q-O2-03 | `4970` 文档（M7=`FAILED`）处置 | **已定** | 首轮只用于试跑并标明风险（`release_eligibility: "trial_only"`），不正式发布。 |
| Q-O2-04 | 验证用标准文档策略 | **已定** | 另加一份没试跑过的真实标准文档专作 `holdout` 验证，不参与起草（候选清单及解析/质检现状见 7.2 节）。 |
| Q-O2-05 | 未做质检 Word 文档准入 | **已定** | 允许首轮试跑（`m7_status: UNCHECKED`、`release_eligibility: "trial_only"`），正式发布前必须补做质检。 |
| Q-O2-06 | 3+1 路由顺序与混合条款 | **已定** | 路由顺序固定为 **参数或检验表（R3）→ 术语（R1）→ 正文要求条款（R2）→ 开放兜底（R4）**，混合条款可同时命中术语与要求。 |

**唯一剩余实操前置项**：
- 请用户从 7.2 节候选清单中确认是否选定首选 **`寒区公路隧道二次衬砌混凝施工技术规范.pdf`（`DB63/T 1976—2021`，17 页文本型 PDF）** 并安排先走上游 MinerU 解析与 M1–M7 质检，以作为首轮专职 `holdout` 验证标准文档。
