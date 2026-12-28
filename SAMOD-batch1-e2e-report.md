# SAMOD 首批 5 题最小本体构建与端到端验证报告（O4–O9，P1 修复复验版）

> **产物定性**：`experimental / samod_batch1`（试验版；版本 `0.1.0-experimental-samod-batch1`；**本版完成独立审计 `task_a1b3aeb131fe` 全部 P1 及相关 P2 缺陷修复，留待独立复验**）
> **代码基线**：`fab0a2f` → `c4b556b` → 本次修复提交（分支 `samod-5cq-e2e`）
> **上游输入**：`O3-samod-5cq-report.md` + `runs/evidence_pipeline/o3_trial_v4/`（仅只读消费）+ O2 v0.8 骨架/规则（`skeleton_v0.8_9c3a4971.yaml` / `extraction_rules_v0.8_ec3b6e4d.yaml` / `scope_v0.8_4da192f8.yaml`）
> **独立产物目录**：`runs/evidence_pipeline/samod_batch1/`
> **硬约束审计**：零外部大模型调用（`llm_calls_made = 0`）、零独立业务盲测集读取与混入（`blind_test_used = false`，全部 `eval_partition = dev_check`、`source_grade = core`）、零模拟数据、零厂商型号实例；O3 历史缓存 `o3_trial_v1 / v2 / v3 / v3_rerun / v4` 执行前后 SHA-256 树摘要零变化；未连接或修改线上 8546 服务。

---

## 一、核心结论总览

| 验收维度 | 实测结果 | 关键量化指标 |
|---|---|---|
| **O4 查询骨架与模式设计** | **通过（5/5）** | 5 题 O4 结构化查询骨架全部引用确定性 `elem_id`（`el-cls-*`/`el-op-*`/`el-dp-*`）与归属一致的中间节点 `cnd-*` |
| **最小本体（TBox）** | **通过** | 23 个最小领域类（23/23 直接锚定 O2 v0.8 `sk-cls-*`）+ 13 条对象属性（9 条直接锚定 `sk-rel-*`，4 条为 O4/O7 无直接骨架锚扩展关系）+ 18 条数据属性（经定义域间接关联），编译导出 `ontology.ttl` / `ontology.owl` / `ontology.jsonld`（**911 条三元组**，三格式解析集合完全相等） |
| **真实实例（ABox）与溯源** | **通过** | 35 个真实个体（含规范/要求/工况/量值等建模节点，非 35 件物理实物）+ 96 条断言 + 6 条 L1 物理证据（5 条主条款 + 1 条文档范围 `ev-05300b45e81c7aee`），100% 保留页码、块路径、`bbox` 与逐字字符偏移 |
| **SAMOD 模型测试（Model Test）** | **5/5 通过** | 继承无环、零悬空 `elem_id` 且中间节点归属严格核验、O2 骨架闭合且无“其他”类、中间节点结构合规、三格式 RDF 集合往返全同 |
| **SAMOD 数据测试（Data Test）** | **6/6 通过** | 定义域/值域/XSD 全过、100% 原文偏移与 `bbox` 核验一致、零厂商型号实例、零盲测混入与 O3 历史零篡改、条件节点↔ABox 要求/工况/限值/优先边跨层完全一致、跨条款共享实体 `防水板` 双溯源闭合 |
| **SAMOD 查询测试（Query Test）** | **7/7 通过（CQ 5/5）** | 基于 `pyoxigraph` 执行真实 W3C SPARQL 1.1 查询，**5/5 按实际绑定动态还原答案且与预期逐字一致**；逐行核验材料与示例配对、全部情态等级、`A112` 非隔离工况与 `A101` 隔离特例数值 `<= 9.0 m` 及 `priorityOver` |
| **8546 工作台展示对接** | **离线契约与实测双通过** | 完整传递三支柱总判至 `build.status`、`reports.validation`、`reports.blocked` 与导出门禁（任一支柱失败时 8546 必报 `invalid / failed` 并阻断导出）；通过 Python 契约校验 + Node.js v24 直跑 8546 前端 `model.ts` 与 `instancePanorama.ts` |

---

## 二、审计 P1 / P2 反例修复前后对照证据

对照独立审计报告 `C:\Users\Administrator\AppData\Local\Temp\audit-a1b3aeb131fe\report.md` 及 `mutate.py`，本次先完整复现全部反例，再修复并写入独立回归测试（`tests/test_samod_batch1.py`）：

| 编号 | 缺陷类别 | 复现反例（内存变异 ABox / 骨架并重编 RDF） | 修复前（`c4b556b`） | 修复后（本次提交） | 对应回归测试 |
|---|---|---|---|---|---|
| 1 | **P1-1 失败被展示为通过** | 删除 `A101` 特例 `priorityOver` 边 | 总判 `False`（仅 `QT-A101-ISOLATION`），但 8546 载荷仍报 `build.status=succeeded`、`reports.validation=passed`、契约校验通过 | 总判 `False`（`DT-05` + `QT-A101-ISOLATION`）；8546 报 `build.status=invalid`、`reports.validation=failed`、`export_blocked=True`、`err_findings=2`，`export` 阶段清空且契约校验拒绝篡改为 `passed` | `test_p1_regression_delete_priority_over_fails_and_blocks_8546` |
| 2 | **P1-2 材料示例互换** | 互换 `A111` 两类材料的 `representativeExampleRaw`（`硅粉等` ↔ `减水剂等`） | `overall=True`（假绿，拆集合校验且硬编码答案主体） | `overall=False`，`QT-A111` 失败（逐行核验 `(matLabel, repRaw)` 精确配对并按绑定动态还原） | `test_p1_regression_material_example_swap_and_modality_mutations` |
| 3 | **P1-2 情态错误（A111）** | `A111` `modalityLevel` 改为 `required` | `overall=True`（假绿） | `overall=False`，`DT-05` + `QT-A111` 双失败 | 同上 |
| 4 | **P1-2 情态错误（A045）** | `A045` `modalityLevel` 改为 `required` | `overall=True`（假绿） | `overall=False`，`DT-05` + `QT-A045` 双失败 | 同上 |
| 5 | **P1-2 情态错误（A101）** | `A101` 一般工况 `modalityLevel` 改为 `required` | `overall=True`（假绿，原 SPARQL 未投影 `?mod`） | `overall=False`，`DT-05` + `QT-A101` 双失败（SPARQL 已投影 `?mod` 并核验） | 同上 |
| 6 | **P1-3 特例数值改 99** | `A101` 隔离特例 `numericValue` 从 `9` 改为 `99.0`（保留 `valueRaw` 不变） | `overall=True`（假绿） | `overall=False`，`DT-05` + `QT-A101-ISOLATION` 双失败（跨层比对 + 探针校验精确数值） | `test_p1_regression_a101_special_99_and_a112_isolated_condition_attach` |
| 7 | **P1-3 跨工况错挂隔离节点** | `A112` `hasOperatingCondition` 改指 `A101` 隔离特例工况 | `overall=True`（假绿，原 `A112` 查询未读工况） | `overall=False`，`DT-05` + `QT-A112` + `QT-PROVENANCE` 三重失败 | 同上 |
| 8 | **P2 错框 `bbox`** | 首条断言 `provenance.bbox` 改为 `(0, 0, 1, 1)` | `overall=True`（假绿） | `overall=False`，`DT-02` 失败（已核验 `bbox`、`unit_id`、`section_path`） | `test_p2_regression_bad_bbox_bad_node_bad_gold_and_empty_provenance` |
| 9 | **P2 错误中间节点** | `A112` 查询骨架 `intermediate_node_ids` 替换为 `A111` 节点 | `overall=True`（假绿） | `overall=False`，`MT-02` 失败（已核验节点 `unit_id`/`clause_no`/`cq_id` 归属） | 同上 |
| 10 | **P2 错误预期结构 / 空行溯源** | 篡改 `A112` `expected_structured_result` 比较符为 `>`；或删 `A112` 数值致空行 | 篡改预期 `overall=True`；空行时 `QT-PROVENANCE` 仍过 | 篡改预期触发 `QT-A112` 失败；空行触发 `QT-A112` + `QT-PROVENANCE` 同时失败（溯源仅由实际命中行解析） | 同上 |

---

## 三、5 题 O4 查询骨架与最小本体设计总览

### 3.1 锁定 5 题 O4 查询骨架总表（全部引用 `elem_id` 与中间节点）

所有 5 题均源自真实标准《公路隧道二次衬砌施工质量控制指南》（`DB61/T 1770—2023`，`document_sha256 = cc4aa4ac5046...`，`result_sha256 = 18b563eceed5...`，`release_version = 5`）：

| 题号 / 条款 | CQ ID | 类别与覆盖状态 | 绑定的中间节点 `node_id` / `elem_id` | 物理定位（页 / 块 / 答案偏移） |
|---|---|---|---|---|
| **`A112`** §7.2.9 | `cq-9ca41c51bd5a258b` | ① 数值限值（直接覆盖） | `cnd-f5a2c215f26194ec` → `el-req-657d62cd5ea1bd34` | p12 `/pages/11/blocks/12` `[17, 41)` |
| **`A111`** §7.2.8 | `cq-65e09a25df01ed95` | ② 材料（直接覆盖） | `cnd-a95bf553ce85470f` → `el-req-8b2f5962e6a25bce` | p12 `/pages/11/blocks/11` `[6, 35)` |
| **`A045`** §4.4 | `cq-14a8fbe88f2942d9` | ③ 设备（直接覆盖） | `cnd-296eb80c8693c4c7` → `el-req-9852719f1da04ffa` | p6 `/pages/5/blocks/2` `[13, 37)` |
| **`A101`** §7.2.1 | `cq-e5c74a8fd695bdcc` | ④ 多条件工况（一般分支，隔离特例） | 分支 1（一般）：`cnd-2fbe84617ff7bb24` → `el-req-dae354fd38a13331`<br>分支 2（隔离特例）：`cnd-38c32992bfec713c` → `el-req-78ca21d4d5156b18` | p11 `/pages/10/blocks/7` `[6, 29)`（特例 `[30, 65)` 隔离） |
| **`A057`** §5.2.5 | `cq-3def0de2167ae3d2` | ⑤ 强制性防风险约束（缺严格禁止词替代） | `cnd-6326f7011c417776` → `el-req-905107031c783e03` | p7 `/pages/6/blocks/2` `[13, 27)` |

### 3.2 最小本体（TBox）与 O2 v0.8 顶层骨架映射

命名空间固定为 `ont: = urn:ontology:tunnel-secondary-lining:`；全部 IRI 由确定性 16 位哈希生成，TTL 仅挂 `ont:hasEvidence <urn:ontology:tunnel-secondary-lining:ev-...>` 证据引用，完整物理页码、`bbox` 与字符偏移沉淀在 `ir/evidence.jsonl`：

- **23 个领域类（23/23 直接锚定 O2 v0.8 顶层类，复用 8/9 顶层类，未使用的 `检验活动` 不空造子类）**：
  - `依据`（`sk-cls-66d4e1bbacfa6b3a`）→ `规范条款`
  - `要求`（`sk-cls-042efde3dc3b8b17`）→ `规范要求`（中间节点基类）及其 4 个特化子类（`参数限值要求`、`配比组成要求`、`设备选用要求`、`强制防范要求`）与 `适用工况`
  - `指标`（`sk-cls-967aead5161ccb7b`）→ `控制指标`、`量值限值`（`QuantityLimit`）
  - `工序`（`sk-cls-f1760729fdc00dc8`）→ `施工工序` → `混凝土配合比设计工序`、`混凝土浇筑工序`、`钢筋安装工序`
  - `设备`（`sk-cls-b79264b70c2a44c5`）→ `施工设备` → `衬砌台车`、`输送软管`；以及 `设备功能特征`（`EquipmentCapability`）
  - `材料`（`sk-cls-54ec4ddaf6235b37`）→ `施工材料` → `掺和料`、`外加剂`（与 `施工设备` 互斥）
  - `构件`（`sk-cls-c436ab931a0bd0db`）→ `工程构件` → `防水板`（跨条款共享：`A057` §5.2.5 与 `A112` §7.2.9）
  - `质量偏差`（`sk-cls-435808c64f98aecf`）→ `施工损害风险`
- **13 条对象属性（区分直接锚定与扩展）**：
  - **9 条直接锚定 O2 v0.8 `sk-rel-*`**：`规定`、`约束工序`、`适用设备`、`限定参数`、`推荐采用设备`、`具备功能特征`、`同时加入材料`、`防范损害风险`、`保护构件`；
  - **4 条 O4/O7 建模扩展关系（无直接 `sk-rel-*` 锚）**：`绑定适用工况`（`hasOperatingCondition`）、`绑定量值限值`（`hasQuantityLimit`）、`优先覆盖`（`priorityOver`）、`危害受保护构件`（`endangersComponent`）。
- **18 条数据属性**：严格限定于 S2 允许的 7 种 XSD 数据类型内（本批使用 `xsd:string`、`xsd:decimal`、`xsd:boolean`），经定义域间接关联对应类；全部数值/比较符/单位属性定义域硬限定于 `QuantityLimit`。
- **多工况中间节点机制（`A101` §7.2.1）**：一般工况（`cnd-2fbe84617ff7bb24`，`9 m～12 m`，`isQuarantinedException=false`）与特殊例外分支（`cnd-38c32992bfec713c`，`不应大于 9 m`，`isQuarantinedException=true`，`conditionLogicStatus="AMBIGUOUS_PENDING"`，`priorityOver` 指向一般工况）严格分挂独立 `OperatingCondition` 与 `QuantityLimit`，不发生笛卡尔积，且不预判“及”字的并/交集语义。

---

## 四、测试执行、跳过项与 8546 离线实测记录

### 4.1 自动化检验实测结果（含明确跳过项）

| 工具 / 套件 | 命令 | 结果 | 跳过项与原因 |
|---|---|---|---|
| **SAMOD Batch 1 CLI** | `python -X utf8 -m scripts.run_samod_batch1` | **通过**：Model `5/5`、Data `6/6`、Query `7/7`（CQ `5/5`）、8546 契约通过、911 条三元组 | 无跳过 |
| **SAMOD 专项 pytest** | `python -m pytest -v -rs tests/test_samod_batch1.py` | **9/9 通过**（含 Model/Data/Query 三支柱 + 4 组 P1/P2 变异回归 + 8546 TS 实测 + CLI 端到端与历史缓存零篡改） | **0 跳过** |
| **全库 pytest** | `python -m pytest -v -rs` | **20 通过，0 失败，28 跳过** | 28 条旧 O3 测试因干净工作树未复制未追踪的本地历史目录（`o3_trial_v1..v4` 位于只读兄弟目录 `pearlside`）按原守卫条件 `SKIPPED`（未将跳过计入通过） |
| **Ruff 静态检查** | `python -m ruff check --no-cache .` | **All checks passed!**（0 错误） | 无 |
| **8546 前端 Node 单元测试** | `node --test .../model.test.mjs .../instancePanorama.test.mjs` | **15 通过，0 失败，1 跳过** | `model.test.mjs` 的 `real U7 approval and pending gates` 因未设置环境变量 `O8_DOCS` 跳过 |
| **8546 前端 GraphStudio 实测** | `test_workbench_8546_payload_and_graph_studio_contract`（Node.js v24 直跑 `model.ts` + `instancePanorama.ts`） | **通过**：`scopedReport=true`、`concepts(tbox)=23`；桌面模式（`narrow=false`）35 张卡、18 个类型枢纽、6 个证据枢纽、70 条连线；窄屏模式（`narrow=true`）35 张卡、类型与证据内嵌、独立枢纽与连线为 0 | 无跳过（仅离线函数级实测，未启动浏览器） |

### 4.2 O3 历史缓存零篡改与 RDF 导出摘要

- O3 5 套历史目录（`o3_trial_v1 / v2 / v3 / v3_rerun / v4`）在构建与测试前后 SHA-256 树摘要完全一致（`o3_history_immutability.unchanged = true`）。
- 本次更新后的三格式 RDF（均 911 条三元组，集合全同）：
  - `ontology.ttl` SHA-256：`23cd81ad19d74357282bdc1092eb0f241b9d14b0d48e0081c1fa6a16cb011bdf`
  - `ontology.owl` SHA-256：`31f237696b7ed2b9151edcc61649695a93633ca39cf492d59860ec2e1051469c`
  - `ontology.jsonld` SHA-256：`d7eb8b25ab1b8f433d56483626ade4d7e0d992197357db1482d94bcec7b98bc7`

---

## 五、真实建模限制与待裁定事项（不粉饰）

1. **严格禁止类（`严禁/不得/不应`）在 O3 锁定池内缺失**：`A057`（`应防止划伤、刺破、烧伤防水板`）为强制性负面防范约束（`required + preventive_mandatory`），而非严格禁止词条文；后续扩样须补采独立禁止条文。
2. **`A101` 特殊工况“及”字逻辑待业务裁定**：§7.2.1 次分句“黄土隧道及平曲线半径小于 1200 m 的隧道台车长度不应大于 9 m”中“及”字的并/交集语义尚未获业务专家裁定，本轮严格隔离为 `isQuarantinedException=true`、`conditionLogicStatus="AMBIGUOUS_PENDING"`，不据此做任何并/交集推导。
3. **跨条款设备术语粒度待 O5 / 专家裁定**：§4.4 `整体衬砌台车` 与 §7.2.1 `拱墙衬砌模板台车` 暂在 `LiningTrolley` 下保留为两个独立实例，不经审定不强行合并。
4. **`A111` 开放列举“等”与“同时加入”组合约束**：已通过 `(matLabel, repRaw)` 精确配对与 `coAdditionSemantics` 保留语义，但“缺一类即违规”的封闭/合取规则验证仍需后续 O7/SHACL（`shapes.ttl`）承接。
5. **固定 5 题回归的泛化边界**：本批 5 题为手工建模的试验样例（`experimental / samod_batch1`），5/5 回归通过证明这 5 题的 TBox/ABox/SPARQL/跨层校验闭环成立，不能外推为可自动建模未见新题；且 O3 批量验收结论（13/20 < 16/20）维持不变。
6. **8546 线上接入与浏览器验收未包含在本轮**：本轮未连接/修改线上 8546 服务，也未做真实浏览器首屏可读性、防重叠及点击跳转 PDF 页码框实测；另 `materials` 仍沿用 8546 整块引文粒度，`workbench_adapter` 中 `purposes`/`status` 为兼容现有 8546 结构的默认投影值，正式接入线上时需按真实审批账本字段与实际响应字节计算下载摘要（避免 Windows CRLF 换行差异）。
7. **O2 升版迁移说明**：当前确定性 ID 含骨架版本 `v0.8`，后续若 O2 骨架升版须执行显式 ID 映射迁移与全量回归，不可假定旧 ID 跨版本不变。

---

## 六、一键复现命令

```bash
python -X utf8 -m scripts.run_samod_batch1
python -m pytest -v -rs
python -m ruff check --no-cache .
```
