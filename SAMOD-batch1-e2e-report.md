# SAMOD 首批 5 题最小本体构建与端到端验证报告（O4–O9）

> **产物定性**：`experimental / samod_batch1`（试验版；版本 `0.1.0-experimental-samod-batch1`）
> **代码基线**：`fab0a2f`（分支 `samod-5cq-e2e`）
> **上游输入**：`O3-samod-5cq-report.md` + `runs/evidence_pipeline/o3_trial_v4/`（仅只读消费）+ O2 v0.8 骨架/规则（`skeleton_v0.8_9c3a4971.yaml` / `extraction_rules_v0.8_ec3b6e4d.yaml` / `scope_v0.8_4da192f8.yaml`）
> **独立产物目录**：`runs/evidence_pipeline/samod_batch1/`
> **硬约束审计**：零外部大模型调用（`llm_calls_made = 0`）、零盲测集混入（`blind_test_used = false`，全部 `eval_partition = dev_check`、`source_grade = core`）、零模拟数据、零厂商型号实例；O3 历史缓存 `o3_trial_v1 / v2 / v3 / v3_rerun / v4` 全量 SHA-256 摘要零变化；未干扰运行中的 8546 线上服务。

---

## 一、核心结论总览

| 验收维度 | 实测结果 | 关键量化指标 |
|---|---|---|
| **O4 查询骨架与模式设计** | **通过（5/5）** | 5 题 O4 结构化查询骨架全部引用确定性 `elem_id`（`el-cls-*`/`el-op-*`/`el-dp-*`）与中间节点 `cnd-*` |
| **最小本体（TBox）** | **通过** | 23 个最小领域类 + 13 条对象属性 + 18 条数据属性，全部锚定 O2 v0.8 顶层骨架（`sk-cls-*`/`sk-rel-*`），编译导出 `ontology.ttl` / `ontology.owl` / `ontology.jsonld`（**911 条三元组**，三格式往返完全一致） |
| **真实实例（ABox）与溯源** | **通过** | 35 个真实个体（含 6 个规范要求中间节点、3 个适用工况节点、3 个量值限值节点）+ 96 条断言 + 6 条 L1 物理证据（5 条主条款 + 1 条文档范围 `ev-05300b45e81c7aee`），100% 保留页码、块路径、`bbox` 与逐字字符偏移 |
| **SAMOD 模型测试（Model Test）** | **5/5 通过** | 继承无环、零悬空 `elem_id`、O2 骨架闭合且无“其他”类、中间节点结构合规、三格式 RDF 往返一致 |
| **SAMOD 数据测试（Data Test）** | **6/6 通过** | 定义域/值域/XSD 全过、100% 原文偏移一致、零厂商型号实例、零盲测混入与 O3 历史零篡改、`A101` 精确 2 支无笛卡尔积、跨条款共享实体 `防水板` 双溯源闭合 |
| **SAMOD 查询测试（Query Test）** | **7/7 通过（CQ 5/5）** | 基于 `pyoxigraph` 执行真实 W3C SPARQL 1.1 查询，**5/5 查出结果与预期答案逐字一致**，且 `A101` 反向隔离探针证明零串入黄土/小半径例外分支 |
| **8546 工作台展示对接** | **契约与实测双通过** | 输出兼容 `/api/v1/ontology/builds/{key}/report` 与 `GraphStudio` 的标准载荷，通过 Python 契约校验 + Node.js v24 直跑 8546 前端 `model.ts`（`scopedReport` / `concepts`）与 `instancePanorama.ts`（桌面/窄屏双模式全景渲染）实测 |

---

## 二、5 题 O4 查询骨架与最小本体设计总览

### 2.1 锁定 5 题 O4 查询骨架总表（全部引用 `elem_id` 与中间节点）

所有 5 题均源自真实标准《公路隧道二次衬砌施工质量控制指南》（`DB61/T 1770—2023`，`document_sha256 = cc4aa4ac5046...`，`result_sha256 = 18b563eceed5...`，`release_version = 5`）：

| 题号 / 条款 | CQ ID | 类别与覆盖状态 | 绑定的中间节点 `node_id` / `elem_id` | O4 引用目标 `elem_id` 数 | 物理定位（页 / 块 / 答案偏移） |
|---|---|---|---|---:|---|
| **`A112`** §7.2.9 | `cq-9ca41c51bd5a258b` | ① 数值限值（直接覆盖） | `cnd-f5a2c215f26194ec` → `el-req-657d62cd5ea1bd34` | 9 | p12 `/pages/11/blocks/12` `[17, 41)` |
| **`A111`** §7.2.8 | `cq-65e09a25df01ed95` | ② 材料（直接覆盖） | `cnd-a95bf553ce85470f` → `el-req-8b2f5962e6a25bce` | 9 | p12 `/pages/11/blocks/11` `[6, 35)` |
| **`A045`** §4.4 | `cq-14a8fbe88f2942d9` | ③ 设备（直接覆盖） | `cnd-296eb80c8693c4c7` → `el-req-9852719f1da04ffa` | 8 | p6 `/pages/5/blocks/2` `[13, 37)` |
| **`A101`** §7.2.1 | `cq-e5c74a8fd695bdcc` | ④ 多条件工况（一般分支，隔离特例） | 分支 1（一般）：`cnd-2fbe84617ff7bb24` → `el-req-dae354fd38a13331`<br>分支 2（隔离特例）：`cnd-38c32992bfec713c` → `el-req-78ca21d4d5156b18` | 14 | p11 `/pages/10/blocks/7` `[6, 29)`（特例 `[30, 65)` 隔离） |
| **`A057`** §5.2.5 | `cq-3def0de2167ae3d2` | ⑤ 强制性防风险约束（缺严格禁止词替代） | `cnd-6326f7011c417776` → `el-req-905107031c783e03` | 9 | p7 `/pages/6/blocks/2` `[13, 27)` |

### 2.2 最小本体（TBox）与 O2 v0.8 顶层骨架映射

命名空间固定为 `ont: = urn:ontology:tunnel-secondary-lining:`（对齐 S2 D-S2-06/07）；全部 IRI 由确定性 16 位哈希生成（改中文标签不漂移 IRI），TTL 仅挂 `ont:hasEvidence <urn:ontology:tunnel-secondary-lining:ev-...>` 证据引用，完整物理页码、`bbox` 与字符偏移沉淀在 `ir/evidence.jsonl`：

- **锚定 O2 v0.8 顶层类（复用 8/9 顶层类，未用到的 `检验活动` 不空造子类）**：
  - `依据`（`sk-cls-66d4e1bbacfa6b3a`）→ `规范条款`（`NormativeClause`）
  - `要求`（`sk-cls-042efde3dc3b8b17`）→ `规范要求`（`NormativeRequirement`，中间节点基类）及其 4 个特化子类：`参数限值要求`、`配比组成要求`、`设备选用要求`、`强制防范要求`；以及 `适用工况`（`OperatingCondition`）
  - `指标`（`sk-cls-967aead5161ccb7b`）→ `控制指标`（`ControlParameter`）、`量值限值`（`QuantityLimit`，承载比较符/数值/上下限/单位）
  - `工序`（`sk-cls-f1760729fdc00dc8`）→ `施工工序` → `混凝土配合比设计工序`、`混凝土浇筑工序`、`钢筋安装工序`
  - `设备`（`sk-cls-b79264b70c2a44c5`）→ `施工设备` → `衬砌台车`、`输送软管`；以及 `设备功能特征`（`EquipmentCapability`，遵守 O2 规则 `equipment_capability: never_permission`）
  - `材料`（`sk-cls-54ec4ddaf6235b37`）→ `施工材料` → `掺和料`、`外加剂`（与 `施工设备` 互斥）
  - `构件`（`sk-cls-c436ab931a0bd0db`）→ `工程构件` → `防水板`（跨条款共享：`A057` §5.2.5 与 `A112` §7.2.9 均关联同一实体）
  - `质量偏差`（`sk-cls-435808c64f98aecf`）→ `施工损害风险`（`DamageHazard`：`划伤`、`刺破`、`烧伤`、`混凝土拌合物直接冲击防水板`）
- **对象属性（13 条）与数据属性（18 条）**：
  - 核心骨干关系对齐 O2 v0.8 `sk-rel-*`：`规定`、`约束工序`、`适用设备`、`限定参数`、`推荐采用设备`、`具备功能特征`、`同时加入材料`、`防范损害风险`、`保护构件`；
  - 多工况中间节点关系：`绑定适用工况`（`hasOperatingCondition`）、`绑定量值限值`（`hasQuantityLimit`）、`优先覆盖`（`priorityOver`）；
  - 数据属性严格限定在 S2 允许的 7 种 XSD 数据类型内（本批实际使用 `xsd:string`、`xsd:decimal`、`xsd:boolean`），且所有比较符/数值/单位属性的定义域硬限定于 `QuantityLimit`，禁止把限值扁平挂回设备或参数节点。

### 2.3 多工况中间节点防错设计（以 `A101` §7.2.1 为核心实证）

`DB61/T 1770—2023` §7.2.1 原文同时包含一般工况与特殊例外工况：
> `7.2.1 拱墙衬砌模板台车的长度一般为 9 m～12 m，黄土隧道及平曲线半径小于 1200 m 的隧道台车长度不应大于 9 m。`

本轮采用 **要求中间节点 + 工况节点 + 量值节点** 三元拆分，彻底阻断二元三元组导致的条件丢失与笛卡尔积：
1. **分支 1（一般工况，`cnd-2fbe84617ff7bb24` / `el-req-dae354fd38a13331`）**：绑定 `conditionKind="general"`、`isQuarantinedException=false`、`conditionLogicStatus="SINGLE"` 与 `QuantityLimit(range_closed, min=9, max=12, unit="m")`，作为 CQ `A101` 的唯一查询目标；
2. **分支 2（隔离例外边界，`cnd-38c32992bfec713c` / `el-req-78ca21d4d5156b18`）**：绑定 `conditionKind="special_isolated"`、`isQuarantinedException=true`、`conditionLogicStatus="AMBIGUOUS_PENDING"` 与 `QuantityLimit(<=, value=9, unit="m")`，并通过 `priorityOver` 指向分支 1，同时不挂接 `cq-e5c74a8fd695bdcc`；
3. **验证效果**：限定一般工况查询精确返回 1 行 `9 m～12 m`，零泄露 `黄土隧道` / `平曲线半径` / `1200 m` / `<= 9 m`；不限工况探针返回精确 2 支独立节点（绝非 `2 工况 × 2 限值 = 4 行` 的笛卡尔积）。

---

## 三、SAMOD 三项自动化测试结果表

测试脚本：`tests/test_samod_batch1.py`（核心逻辑位于 `src/ontology/samod_batch1/tests_runner.py`），CLI 复现命令：`python -X utf8 -m scripts.run_samod_batch1`。

### 3.1 模型测试（Model Test：5/5 通过）

| 检查项 | 结果 | 实测内容与核心指标 |
|---|---|---|
| `MT-01` | **PASS** | 23 个 TBox 类继承层级 `TopologicalSorter` 校验无环，父类与互斥引用 0 悬空 |
| `MT-02` | **PASS** | 13 条对象属性、18 条数据属性及 5 题 O4 查询骨架的全部 `elem_id` 与 `cnd-*` 引用 0 孤立、0 未定义 |
| `MT-03` | **PASS** | 全部类与骨干关系合法锚定真实 `skeleton_v0.8_9c3a4971.yaml`，无“其他/杂项”兜底类 |
| `MT-04` | **PASS** | 中间节点结构合规，全部数值/比较符/单位数据属性严格归属 `QuantityLimit`，无越界扁平挂载 |
| `MT-05` | **PASS** | `ontology.ttl` / `ontology.owl` / `ontology.jsonld` 经 `pyoxigraph` 往返解析均为 **911 条三元组**，且本体头显式标注 `releaseStage="experimental"`、`batchTag="samod_batch1"` |

### 3.2 数据测试（Data Test：6/6 通过）

| 检查项 | 结果 | 实测内容与核心指标 |
|---|---|---|
| `DT-01` | **PASS** | 35 个 ABox 实例类型、96 条断言定义域/值域（含类继承闭包）及 XSD 词法校验 0 错误 |
| `DT-02` | **PASS** | 全部 TBox/ABox/中间节点 100% 绑定 `ir/evidence.jsonl` 有效证据，每条 `ProvenanceRef` 均满足 `source_text[span] == quote_excerpt` 且页码/块路径/`bbox` 一致 |
| `DT-03` | **PASS** | 扫描全部非条款实例的主名与别名，严守不建厂商型号实例规则（0 违规；并附正则反向单测确认可拦截 `中铁装备重工股份有限公司`、`TZ-1200型衬砌台车` 等样例） |
| `DT-04` | **PASS** | 零独立业务盲测集混入（仅 5 道 `dev_check` + `core` 题）、零外部 LLM 调用；O3 5 套历史目录（`v1..v4` 及 `v3_rerun`）执行前后 SHA-256 摘要完全一致 |
| `DT-05` | **PASS** | `A101` 精确拆分 2 支 `ConditionBindingNode`（一般 9–12 m 与隔离特例 `<= 9 m`），无笛卡尔积且 `priorityOver` 闭合 |
| `DT-06` | **PASS** | 跨条款共享构件 `防水板`（`el-ins-21ca0f80fc627bdb`）同时精确溯源至 §5.2.5（`ev-3750a4131b6b35d3`）与 §7.2.9（`ev-ec5c7f4e4a80193b`） |

### 3.3 查询测试（Query Test：7/7 通过，5/5 CQ 精确命中）

在全新 `pyoxigraph.Store` 中加载 `runs/evidence_pipeline/samod_batch1/compiled/ontology.ttl` 并执行真实 SPARQL 1.1 查询：

| 检查项 | 原题 | SPARQL 实测命中结果 | 预期答案一致性 & 原文回溯 | 结果 |
|---|---|---|---|---|
| `QT-A112` | 软管口与浇筑面垂直距离宜控制在多少以内？ | `comparator="<="`、`comparatorRaw="以内"`、`numericValue=2.2`、`unit="m"`、`modalityRaw="宜"` → 还原：`软管口与浇筑面垂直距离宜控制在 2.2 m 以内` | 逐字一致；回溯 `ev-ec5c7f4e4a80193b`（§7.2.9 p12） | **PASS** |
| `QT-A111` | 拱墙混凝土配合比设计宜同时加入什么？ | 2 行材料：`硅粉等掺和料`（`硅粉等`）、`减水剂等外加剂`（`减水剂等`）+ `simultaneous_co_addition` + `宜` → 还原：`拱墙混凝土配合比设计宜同时加入硅粉等掺和料及减水剂等外加剂` | 逐字一致；回溯 `ev-6b8dd7ee50c9ab73`（§7.2.8 p12） | **PASS** |
| `QT-A045` | 二次衬砌混凝土施工宜采用什么？ | `整体衬砌台车` + 2 项能力（`全液压自动行走`、`满足分仓布料`）+ `宜` → 还原：`宜采用全液压自动行走、满足分仓布料的整体衬砌台车` | 逐字一致；回溯 `ev-e049941b6937ff40`（§4.4 p6） | **PASS** |
| `QT-A101` | 拱墙衬砌模板台车的长度一般为多少？ | 1 行一般工况：`conditionKind="general"`、`minValue=9`、`maxValue=12`、`unit="m"`、`modalityRaw="一般为"` → 还原：`拱墙衬砌模板台车的长度一般为 9 m～12 m`（零特例串入） | 逐字一致；回溯 `ev-225070e5228f1dfe`（§7.2.1 p11） | **PASS** |
| `QT-A057` | 钢筋安装过程中应防止什么？ | 3 项损害（`划伤`、`刺破`、`烧伤`）+ 保护构件 `防水板` + `required / 应 / preventive_mandatory` → 还原：`应防止划伤、刺破、烧伤防水板` | 逐字一致；回溯 `ev-3750a4131b6b35d3`（§5.2.5 p7） | **PASS** |
| `QT-A101-ISOLATION` | *（反向边界隔离探针）* | 不限工况查询 `拱墙衬砌模板台车` 精确返回 2 支独立节点（`general: 9 m～12 m` 与 `special_isolated: 不应大于 9 m, AMBIGUOUS_PENDING, priorityOver -> general`） | 零笛卡尔积、零跨分支错配 | **PASS** |
| `QT-PROVENANCE` | *（5 题证据 IRI 回溯）* | 全部 5 题查询返回的 `ont:hasEvidence` IRI 均在 `ir/evidence.jsonl` 解析到真实物理页码与块路径，且预期答案逐字存在于 `source_text` | 5/5 证据闭环 | **PASS** |

---

## 四、8546 工作台展示对接与验证情况

经只读核查当前正在运行的本机 8546 服务（`http://127.0.0.1:8546/api/v1/ontology/builds` 返回 200）及前端图谱工作台源码（`apps/workbench-web/src/ontology/{model.ts, Results.vue, GraphStudio.vue, instancePanorama.ts}`），确认 8546 消费 `Report` 载荷结构：
- `outputs` 按 6 阶段组织：`terms` / `cq` / `tbox` / `abox` / `validation` / `export`，每条记录携带可解析的 `evidence: [{release, unit_id}]`；
- `materials` 承载真实文档版本、章节路径、物理页码、块路径及 `bbox`，驱动右侧“证据追溯”抽屉；
- `GraphStudio` 实例图（`abox`）调用 `instancePanorama.ts` 的 `panorama()` **默认展示全部实例卡片及所有已有属性**，左侧聚合所属类型枢纽、右侧聚合原文页码枢纽，支持点击聚焦与回溯原文；概念树调用 `concepts(tbox)`，关系结构图按 `o4:coversCQ` / `rdf:type` 渲染。

本轮交付适配模块 `src/ontology/samod_batch1/workbench_adapter.py` 与落盘载荷 `runs/evidence_pipeline/samod_batch1/workbench_8546/`（`workbench_8546_payload.json`、`queries.json`、`contract_check.json`），完成两层自动化契约验证（全程未改动或重启线上 8546 服务）：
1. **Python 契约校验（`validate_workbench_8546_payload`）**：通过 — 6 阶段齐全、6 条 `materials` 全部含有效 `physical_page` 与 4 维 `bbox`、23 个 TBox 类（372 行三元组）、35 个 ABox 实例（171 行三元组，每个实例均具 `rdf:type`、`rdfs:label` 与完整属性断言）、5/5 查询命中且 `validation="passed"`；
2. **Node.js v24 实跑 8546 前端模块验证**：在 `tests/test_samod_batch1.py::test_workbench_8546_payload_and_graph_studio_contract` 中直接导入 8546 前端真实的 `model.ts` 与 `instancePanorama.ts` 执行：
   - `scopedReport(report, scope, false)` 返回 `true`（100% 证据引文闭环）；
   - `concepts(tbox)` 成功构造完整概念树（23 个概念节点）；
   - `panorama()` 在 `narrow=false`（桌面全景）与 `narrow=true`（窄屏模式）下均完整渲染 **35/35 张实例卡片**、全部属性字段、左侧类型枢纽与右侧原文页码枢纽，零报错。

---

## 五、本轮暴露的真实建模问题与边界限制（不粉饰）

1. **严格禁止类（`严禁/不得/不应`）在 O3 锁定池内缺失**：`A057`（`应防止划伤、刺破、烧伤防水板`）本质上是**强制性负面防范约束**（`modality="required"`, `polarity="preventive_mandatory"`），而非法律/规范语义上的严格禁止词（`严禁/不得`）。本轮在 TBox（`PreventiveRequirement`）和 `ConditionBindingNode` 均诚实标明，后续扩样必须补采独立禁止条文再验 `ProhibitionRequirement`。
2. **`A101` 特殊工况“及”字逻辑歧义尚未业务裁定**：§7.2.1 次分句“黄土隧道**及**平曲线半径小于 1200 m 的隧道台车长度不应大于 9 m”中，“及”字在工程上通常指两类适用场景的并集（OR：凡黄土隧道或小半径隧道均 ≤ 9 m），而非字面交集（AND）。本轮按保守口径将其隔离为 `isQuarantinedException=true`、`conditionLogicStatus="AMBIGUOUS_PENDING"`，防止在业务专家正式裁定前误推导。
3. **跨条款相似设备术语粒度待 O5 / 专家裁定**：§4.4（`A045`）使用`整体衬砌台车`，§7.2.1（`A101`）使用`拱墙衬砌模板台车`。二者在工程现场高度相关但条款作用域不同（总则 vs 拱墙衬砌）。本轮将二者共同归入 `LiningTrolley`（`衬砌台车`）类下作为两个独立实例保留原文表述，避免未经 O5 语义对齐与专家审定前强行合并导致作用域污染。
4. **`A111` 开放列举词“等”与“同时加入”组合约束的表达边界**：§7.2.8“宜同时加入硅粉**等**掺和料及减水剂**等**外加剂”同时包含两层细微语义——①“硅粉/减水剂”仅为代表样例而非封闭清单（已通过 `representativeExampleRaw` 保留“硅粉等”“减水剂等”）；②“同时加入”是面向两类材料集合的整体组合约束，单纯二元 RDF 三元组无法在 OWL DL 层面强验证“缺一类即违规”，需在后续 O7 编译为 SHACL（`shapes.ttl`）基数/合取规则。
5. **`A112` 原文复合分句的部分覆盖边界**：§7.2.9 原文实际包含三项关联知识——①“输送管端部宜连接软管”、②“软管口与浇筑面垂直距离宜控制在 2.2 m 以内”、③“防止混凝土拌合物直接冲击防水板”。本 CQ 严格覆盖第 ② 分句数值限值，本轮通过 `appliesToEquipment`（输送管端部软管）与 `protectsComponent`（防水板）保留了上下文衔接，但第 ① 分句本身未另起独立 CQ/要求节点，扩批时需按原子分句拆全。
6. **8546 线上服务双代契约落差与平滑接入点**：当前线上运行的 8546 后端仍基于 v1 6 阶段 SQLite `builds.sqlite`（`urn:o4:`/`urn:o5:`），而 v2 S2/O4–O9 采用 JSONL IR + `urn:ontology:<project_slug>:` + `el-cls/op/dp/req/ins-*`。本轮通过 `workbench_adapter.py` 证明了展示层零改动即可完全兼容渲染；待后续决定把 v2 产物正式接入 8546 线上服务时，只需在 8546 后端增加一个只读的 JSONL/payload 适配端点（不改动线上旧库）即可切换。
7. **工作树中既有 O3 历史测试跳过说明与 O2 升版同步机制**：本工作树为干净新建分支，未复制体量较大的未追踪历史目录 `o3_trial_v1..v4`（其原件位于只读兄弟工作区 `pearlside` 且已由本轮脚本完成 SHA-256 零篡改校验），因此 `pytest` 中 28 条依赖本地同目录历史缓存的旧 O3 测试按原逻辑 `SKIPPED`，其余 16 条（含全部 5 条新增 `test_samod_batch1.py` 端到端测试）**16/16 全部通过**，`ruff check .` 零告警。若后续 O2 v0.7/v0.8 专家审核调整顶层骨架或抽取规则，只需同步 `SK_CLS`/`SK_REL` 锚点配置并重跑 `python -X utf8 -m scripts.run_samod_batch1` 即可确定性重建全部产物。

---

## 六、交付物清单与复现命令

- **核心代码**：
  - `src/ontology/samod_batch1/models.py`（严格 Pydantic v2 Schema、16 位确定性 ID、O4 骨架与中间节点模型）
  - `src/ontology/samod_batch1/builder.py`（纯离线 O4–O8 构建与 `pyoxigraph` 三格式 RDF 编译）
  - `src/ontology/samod_batch1/tests_runner.py`（SAMOD Model / Data / Query 三项自动化测试引擎）
  - `src/ontology/samod_batch1/workbench_adapter.py`（8546 工作台 `Report` 适配器与契约校验器）
  - `scripts/run_samod_batch1.py`（一键端到端 CLI）
  - `tests/test_samod_batch1.py`（pytest 自动化套件，含 8546 前端 TS 模块 Node.js 实测）
- **独立运行产物（`runs/evidence_pipeline/samod_batch1/`）**：
  - `batch_metadata.json`、`ir/evidence.jsonl`
  - `o4/o4_query_skeletons.json`、`o4/condition_nodes.jsonl`
  - `tbox/{classes,object_properties,datatype_properties}.jsonl`
  - `abox/{instances,assertions}.jsonl`
  - `compiled/ontology.{ttl,owl,jsonld}`（TTL SHA-256：`d3b9b01745cbb63277fbd506d8af3d3602b6ab5bca544b51582c9b0a490115ef`）
  - `validation/samod_validation_report.json`
  - `workbench_8546/{workbench_8546_payload.json,queries.json,contract_check.json}`
- **一键离线复现与校验命令**：
  ```bash
  python -X utf8 -m scripts.run_samod_batch1
  python -m pytest -v
  python -m ruff check .
  ```
