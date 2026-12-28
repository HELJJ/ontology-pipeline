# SAMOD 首批 5 题最小本体构建与端到端验证报告（O4–O9，第二轮复验修复版）

> **产物定性**：`experimental / samod_batch1`（试验版；版本 `0.1.0-experimental-samod-batch1`；**本版完成两轮独立审计 `task_a1b3aeb131fe` 与 `verify16f-b792` 全部 P1 及相关 P2 缺陷修复，留待独立复验**）
> **代码基线**：`fab0a2f` → `c4b556b` → `16f46f6` → 本次修复提交（分支 `samod-5cq-e2e`）
> **上游输入**：`O3-samod-5cq-report.md` + `runs/evidence_pipeline/o3_trial_v4/`（仅只读消费）+ O2 v0.8 骨架/规则（`skeleton_v0.8_9c3a4971.yaml` / `extraction_rules_v0.8_ec3b6e4d.yaml` / `scope_v0.8_4da192f8.yaml`）
> **独立产物目录**：`runs/evidence_pipeline/samod_batch1/`
> **硬约束审计**：零外部大模型调用（`llm_calls_made = 0`）、零独立业务盲测集读取与混入（`blind_test_used = false`，全部 `eval_partition = dev_check`、`source_grade = core`）、零模拟数据、零厂商型号实例；O3 历史缓存 `o3_trial_v1 / v2 / v3 / v3_rerun / v4` 执行前后 SHA-256 树摘要零变化；未连接或修改线上 8546 服务；不裁定待定业务口径。

---

## 一、核心结论总览

| 验收维度 | 实测结果 | 关键量化指标 |
|---|---|---|
| **O4 查询骨架与模式设计** | **通过（5/5）** | 5 题 O4 结构化查询骨架全部引用确定性 `elem_id` 与归属一致的中间节点 `cnd-*` |
| **最小本体（TBox）** | **通过** | 23 类（23/23 直接锚定 O2 v0.8 `sk-cls-*`）+ 13 条对象属性（9 条直接锚定 `sk-rel-*`，4 条 O4/O7 扩展关系）+ 18 条数据属性（经定义域关联），编译导出 `ontology.ttl` / `ontology.owl` / `ontology.jsonld`（**911 条三元组**，三格式解析集合全同） |
| **真实实例（ABox）与溯源** | **通过** | 35 个真实个体（含规范/要求/工况/量值等建模节点，非 35 件物理实物）+ 96 条断言 + 6 条 L1 物理证据（5 条主条款 + 1 条文档范围 `ev-05300b45e81c7aee`），100% 通过物证归属、条号/页码/块路径/`bbox` 及原文子串逐字校验 |
| **SAMOD 模型测试（Model Test）** | **5/5 通过** | 继承无环、零悬空 `elem_id` 且中间节点归属核验、O2 骨架闭合且无“其他”类、中间节点结构合规、三格式 RDF 集合往返全同 |
| **SAMOD 数据测试（Data Test）** | **6/6 通过** | 定义域/值域/XSD 全过；断言 `evidence_ids == (provenance.evidence_id,)` 且归属主体/客体证据集合、条号/页码/块路径/`bbox` 及源码字面落地全过；条件节点↔ABox 主体/参数（唯一性与身份）/工况/限值/优先边跨层完全一致 |
| **SAMOD 查询测试（Query Test）** | **7/7 通过（CQ 5/5）** | 基于 `pyoxigraph` 执行真实 W3C SPARQL 1.1 查询，**5/5 按实际绑定动态还原答案且与预期逐字一致**；`A111` 结合原文独立校验示例归属，`A101` 隔离探针校验两支共用同一长度参数、数值限值与优先边；失败时文案与状态严格对应，不再输出误导性正面措辞 |
| **8546 展示对接与 CLI 导出门禁** | **离线契约与实测双通过** | `reports.queries_executed` 绑定实际通过题数（失败时显示 `4/5` 且清空失败题 `answer`/`answers` 与正面命中说明）；任一支柱失败时 8546 报 `invalid/failed`、`export` 为空并阻断导出；CLI 先在内存完成全量校验，失败时非零退出（exit 1）、诊断隔离至 `failed_diagnostics/`，绝不新发或覆盖正式 `compiled/ontology.{ttl,owl,jsonld}` |

---

## 二、第二轮独立复验（`verify16f-b792`）阻断项与 P2 修复前后对照

对照 `C:\Users\Administrator\AppData\Local\Temp\verify16f-b792\report.md` 及同目录 `recheck.py`、`more.py`、`fail.mjs`，本次先复现全部阻断项，再以通用跨层/原文规则修复（零反例硬编码），并固化为独立回归测试：

| 编号 | 缺陷类别 | 复现反例 | 修复前（`16f46f6`） | 修复后（本次提交） | 对应回归测试 |
|---|---|---|---|---|---|
| 1 | **P1 特例参数串题** | 将 `A101` 特例 `constrainsParameter` 换为 `A112` `软管口与浇筑面垂直距离` | `overall=True`，三柱、5/5、8546 全绿并可导出 | `overall=False`，触发 `DT-02` + `DT-05` + `QT-A101-ISOLATION` 三重失败 | `test_p1_regression_a101_special_parameter_replace_delete_and_double` |
| 2 | **P1 特例参数丢失 / 多挂** | 删除 `A101` 特例 `constrainsParameter`；或向其额外多挂 `A112` 参数 | 均 `overall=True`（假绿） | 删除触发 `DT-05` + `QT-A101-ISOLATION` 失败；多挂触发 `DT-02` + `DT-05` + `QT-A101-ISOLATION` 失败 | 同上 |
| 3 | **P1 断言错引物证（`onlyId` / `citeBoth`）** | 单改 `A112` 数值 `2.2` 的 `evidence_ids` 为 `A101`；或同时改 `evidence_ids` 与 `provenance` 为 `A101` | 均 `overall=True` 并导出（8546 接受错引） | 均触发 `DT-02` 失败（强制 `asrt.evidence_ids == (provenance.evidence_id,)` 且必须属于主体/客体自身证据集合） | `test_p1_regression_evidence_ownership_and_source_grounding` |
| 4 | **P2 错条号 / 错页 / 错摘录** | 改首断言 `clause_no="4.4"`；改 `A112` 骨架页码为 `1` 或摘录为 `"错误"` | 均 `overall=True`（假绿） | `wrongclause` 触发 `DT-02` 失败；`qpage`/`qquote` 触发 `DT-02` + `QT-PROVENANCE` 失败 | 同上 |
| 5 | **P2 同源篡改（`syncRadius` / `joint`）** | 同步改 `A101` 特例节点与图条件为 `900 m`（违背原文 `1200 m`）；同步互换 `A111` 图与预期示例 | 均 `overall=True`（假绿） | `syncRadius` 触发 `DT-02` + `QT-A101-ISOLATION` 失败（独立核对真实 `ev.source_text`）；`joint` 触发 `QT-A111` 失败（独立核对 `repRaw in matLabel` 且落地原文） | 同上 |
| 6 | **P1 失败展示仍报命中** | 删除 `A112` `numericValue`（0 行命中）或 `swap`（示例互换） | `QT-A112`/`QT-PROVENANCE` 仍写“精确命中”“全部 5 题”；8546 仍报 `queries_executed=5`、正向 `selection` 及完整 `answer` | 失败检查 `detail` 准确陈述失败原因；8546 `queries_executed=4`（`queries_attempted=5`），失败题 `status="unanswered"`、`answer=""`、`answers=[]`、`selection` 明确写“查询验证未通过” | `test_p1_regression_failure_display_and_workbench_hit_counts` |
| 7 | **P1 失败仍覆盖正式 RDF** | 空目录执行失败 CLI；或已有成功目录再次执行失败 CLI（移除 `priorityOver`） | 空目录仍写出 910 条正式三格式；已有目录三份正式 RDF 被失败版覆盖 | 空目录不创建 `compiled/`、诊断写 `failed_diagnostics/`、CLI 退出码 `1`；已有成功目录重跑失败时三份正式 RDF SHA-256 **逐字节不变**、诊断隔离写 `failed_diagnostics/` | `test_p1_regression_cli_failure_blocks_export_and_preserves_existing_rdf` |

### 保留的第一轮十例回归（10/10 全部继续通过）

- `priority`（删 `A101` `priorityOver` → `DT-05` + `QT-A101-ISOLATION` 失败，8546 `invalid/failed/blocked`）
- `swap`（互换 `A111` 示例 → `QT-A111` 失败）
- `modal111` / `modal045` / `modal101`（情态改错 → `DT-05` + 对应 `QT-*` 失败）
- `special99`（`A101` 特例数值改 `99` → `DT-05` + `QT-A101-ISOLATION` 失败）
- `attach`（`A112` 错挂 `A101` 隔离工况 → `DT-05` + `QT-A112` + `QT-PROVENANCE` 失败）
- `badbbox`（错框 → `DT-02` 失败）、`badnode`（错中间节点 → `MT-02` 失败）、`badgold`（错预期比较符 → `QT-A112` 失败）

---

## 三、5 题 O4 骨架与最小本体摘要

五题均来自《公路隧道二次衬砌施工质量控制指南》（`DB61/T 1770—2023`，`cc4aa4ac5046...` v5，`18b563eceed5...`），命名空间 `urn:ontology:tunnel-secondary-lining:`：

| 题号 / 条款 | CQ ID | 类别 | 中间节点 `node_id` → `elem_id` | 物理定位与答案偏移 |
|---|---|---|---|---|
| **`A112`** §7.2.9 | `cq-9ca41c51bd5a258b` | 数值限值 | `cnd-f5a2c215f26194ec` → `el-req-657d62cd5ea1bd34` | p12 `/pages/11/blocks/12` `[17, 41)` |
| **`A111`** §7.2.8 | `cq-65e09a25df01ed95` | 材料 | `cnd-a95bf553ce85470f` → `el-req-8b2f5962e6a25bce` | p12 `/pages/11/blocks/11` `[6, 35)` |
| **`A045`** §4.4 | `cq-14a8fbe88f2942d9` | 设备 | `cnd-296eb80c8693c4c7` → `el-req-9852719f1da04ffa` | p6 `/pages/5/blocks/2` `[13, 37)` |
| **`A101`** §7.2.1 | `cq-e5c74a8fd695bdcc` | 多条件工况（一般分支，特例隔离） | 一般：`cnd-2fbe84617ff7bb24` → `el-req-dae354fd38a13331`<br>隔离特例：`cnd-38c32992bfec713c` → `el-req-78ca21d4d5156b18` | p11 `/pages/10/blocks/7` `[6, 29)`（特例 `[30, 65)` 隔离） |
| **`A057`** §5.2.5 | `cq-3def0de2167ae3d2` | 强制防范约束（缺严格禁止词替代） | `cnd-6326f7011c417776` → `el-req-905107031c783e03` | p7 `/pages/6/blocks/2` `[13, 27)` |

- **TBox 锚定区分**：23/23 类直接锚定 O2 v0.8 `sk-cls-*`；13 条对象属性中 9 条直接锚定 `sk-rel-*`，4 条（`hasOperatingCondition`、`hasQuantityLimit`、`priorityOver`、`endangersComponent`）为无直接骨架锚的 O4/O7 扩展关系；18 条数据属性经定义域关联对应类。
- **三格式 RDF 导出摘要（911 条三元组，集合全同）**：
  - `ontology.ttl` SHA-256：`23cd81ad19d74357282bdc1092eb0f241b9d14b0d48e0081c1fa6a16cb011bdf`
  - `ontology.owl` SHA-256：`31f237696b7ed2b9151edcc61649695a93633ca39cf492d59860ec2e1051469c`
  - `ontology.jsonld` SHA-256：`d7eb8b25ab1b8f433d56483626ade4d7e0d992197357db1482d94bcec7b98bc7`

---

## 四、测试执行、跳过项与 8546 离线验证

| 工具 / 套件 | 命令 | 结果 | 跳过项与原因 |
|---|---|---|---|
| **SAMOD Batch 1 CLI** | `python -X utf8 -m scripts.run_samod_batch1` | **通过**：Model `5/5`、Data `6/6`、Query `7/7`（CQ `5/5`）、`formal_published=true`、8546 契约通过、911 条三元组 | 无 |
| **SAMOD 专项 pytest** | `python -m pytest -v -rs tests/test_samod_batch1.py` | **13/13 通过**（Model/Data/Query 三支柱 + 第一轮 10 例 + 第二轮新增 4 组 P1/P2 与 CLI 导出隔离回归 + 8546 TS 实测 + 历史零篡改） | **0 跳过** |
| **全库 pytest** | `python -m pytest -v -rs` | **24 通过，0 失败，28 跳过** | 28 条旧 O3 测试（`candidate` 7、`candidate_v4` 3、`offline_review` 3、`queue` 8、`retest` 2、`round3`/`round3_rerun`/`round4`/`samod_5cq`/`trial` 各 1）因干净工作树未复制本地未追踪历史缓存（位于只读 `pearlside`）按原守卫 `SKIPPED` |
| **Ruff 静态检查** | `python -m ruff check --no-cache .` | **All checks passed!**（0 错误） | 无 |
| **8546 前端 Node 单元测试** | `node --test .../model.test.mjs .../instancePanorama.test.mjs` | **15 通过，0 失败，1 跳过** | `model.test.mjs` 的 `real U7 approval and pending gates` 缺环境变量 `O8_DOCS` 跳过 |
| **8546 前端离线实测** | `test_workbench_8546_payload_and_graph_studio_contract`（Node.js v24 直跑 `model.ts` + `instancePanorama.ts`） | **通过**：`scopedReport=true`、`concepts=23`；桌面模式 35 张卡、18 类型枢纽、6 证据枢纽、70 线；窄屏模式 35 张卡、类型与证据内联、独立枢纽与连线为 0 | 仅离线模块级实测，未启动浏览器或线上服务 |

---

## 五、已知限制与待定事项（不粉饰）

1. **待业务裁定口径保持未裁定**：`A101` 特例“黄土隧道及平曲线半径小于 1200 m”中“及”字逻辑严格维持 `AMBIGUOUS_PENDING` 隔离状态，未作并/交集推断；`整体衬砌台车` 与 `拱墙衬砌模板台车` 粒度归并留待 O5 / 专家裁定；`A057` 为强制防范约束（`required + preventive_mandatory`），后续扩样须补采独立 `严禁/不得` 条文。
2. **试验批泛化边界**：本批 5 题为手工建模的 `experimental / samod_batch1` 闭环验证，5/5 回归通过不代表对未见新题具备自动建模泛化能力；O3 批量验收结论（13/20 < 16/20）保持不变；`A111` 组合约束的封闭校验需后续 O7/SHACL 承接。
3. **8546 线上与浏览器边界**：本轮未连接/修改线上 8546 服务，未在真实浏览器中验收首屏布局、防重叠、点击跳转 PDF 框或下载权限；Windows `core.autocrlf=true` 检出下 `compiled/ontology.{ttl,owl}` 会转为 CRLF，消费下载校验应以 LF 构建产物或实际响应字节为准；O2 骨架升版后需执行确定性 ID 映射迁移与全量回归。

---

## 六、复现命令

```bash
python -X utf8 -m scripts.run_samod_batch1
python -m pytest -v -rs
python -m ruff check --no-cache .
```
