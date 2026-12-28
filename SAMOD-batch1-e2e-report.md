# SAMOD 首批 5 题最小本体构建与端到端验证报告（O4–O9，第三轮复验修复版）

> **产物定性**：`experimental / samod_batch1`（试验版；版本 `0.1.0-experimental-samod-batch1`；**本版完成第三轮独立复验 `recheck-f250-6f18` 两项 P1 及 `missing` P2 修复，连同前两轮全部回归通过，留待独立复验**）
> **代码基线**：`fab0a2f` → `c4b556b` → `16f46f6` → `f2503fc` → 本次修复提交（分支 `samod-5cq-e2e`）
> **上游输入**：`O3-samod-5cq-report.md` + `runs/evidence_pipeline/o3_trial_v4/`（仅只读消费）+ O2 v0.8 骨架/规则（`skeleton_v0.8_9c3a4971.yaml` / `extraction_rules_v0.8_ec3b6e4d.yaml` / `scope_v0.8_4da192f8.yaml`）
> **独立产物目录**：`runs/evidence_pipeline/samod_batch1/`
> **硬约束审计**：零外部大模型调用（`llm_calls_made = 0`）、零独立业务盲测集读取与混入（`blind_test_used = false`，全部 `eval_partition = dev_check`、`source_grade = core`）、零模拟数据、零厂商型号实例；O3 历史缓存 `o3_trial_v1 / v2 / v3 / v3_rerun / v4` 执行前后 SHA-256 树摘要零变化；未连接或修改线上 8546 服务；不裁定待定业务口径。

---

## 一、核心结论总览

| 验收维度 | 实测结果 | 关键量化指标 |
|---|---|---|
| **O4 查询骨架与模式设计** | **通过（5/5）** | 5 题 O4 结构化查询骨架全部引用确定性 `elem_id` 与归属一致的中间节点 `cnd-*` |
| **最小本体（TBox）** | **通过** | 23 类（23/23 直接锚定 O2 v0.8 `sk-cls-*`）+ 13 条对象属性（9 条直接锚定 `sk-rel-*`，4 条 O4/O7 扩展关系）+ 18 条数据属性，编译导出 `ontology.ttl` / `ontology.owl` / `ontology.jsonld`（**911 条三元组**，三格式解析集合全同） |
| **真实实例（ABox）与断言级溯源** | **通过** | 35 个真实个体 + 96 条断言 + 6 条 L1 物理证据；数据断言区间严格包含于主体实例区间且字面量必须落地于**该断言自身 `quote_excerpt`**；条件节点所属 `req`/`OperatingCondition`/`QuantityLimit` 及断言严格包含于该分支 `cn.provenance.span`，对象断言区间须与主体或客体区间相交 |
| **SAMOD 模型测试（Model Test）** | **5/5 通过** | 继承无环、零悬空 `elem_id` 与中间节点归属核验、O2 骨架闭合且无“其他”类、中间节点结构合规、三格式 RDF 集合往返全同 |
| **SAMOD 数据测试（Data Test）** | **6/6 通过** | 定义域/值域/XSD 全过；断言 `evidence_ids`、条号/页码/块路径/`bbox`、断言级摘录字面量落地、分支区间包含、主体/参数/工况/限值/优先边跨层完全一致 |
| **SAMOD 查询测试（Query Test）** | **7/7 通过（CQ 5/5）** | 统一 `verify_cq_provenance()` 作为单题溯源唯一真相源，驱动逐题 `QT-*`、`executed_queries.passed`、`cq_passed_count` 与 `QT-PROVENANCE` 严格同步；单题错页/错摘录/错框仅使受影响 CQ 失败而不误伤其余 4 题 |
| **8546 展示对接与 CLI 导出门禁** | **离线契约与实测双通过** | `reports.queries_executed` 精确等于通过题数；单题溯源失败时受影响 CQ 在 8546 报 `unanswered`、`answer=""`、`answers=[]`、`selection` 写明未通过，其余 4 题保持 `answered`；CLI 失败非零退出（exit 1），空目录不建 `compiled/`，已有成功目录三份正式 RDF SHA-256 逐字节不变 |

---

## 二、第三轮复验（`recheck-f250-6f18`）两项 P1 与 P2 修复前后对照

对照 `C:\Users\Administrator\AppData\Local\Temp\recheck-f250-6f18\report.md` 及同目录 `variants.py`、`views.mjs`、`cli_test.py`，本次先复现全部阻断项，再以通用区间包含与统一逐题溯源机制修复（零反例硬编码）：

| 编号 | 缺陷类别 | 复现反例 | 修复前（`f2503fc`） | 修复后（本次提交） | 对应回归测试 |
|---|---|---|---|---|---|
| 1 | **P1-1 同条无关分句错引（`sameClause`）** | `A112` 数值 `2.2` 的 `provenance` 改为同块 `[6, 16)` `"输送管端部宜连接软管"` | `overall=True`，5/5、8546 全绿，CLI 退出 0 并落盘正式产物 | `overall=False`，触发 `DT-02`（区间越出主体 + `"2.2"` 不在摘录）+ `DT-05`（区间越出分支）；CLI 退出 `1`，空目录不建 `compiled/`，已有成功目录三份 RDF SHA-256 不变 | `test_p1_regression_same_clause_other_span_and_same_branch_provenance` |
| 2 | **P1-1 借用参数名区间（`otherSpan`）** | `A112` 数值 `2.2` 借用参数名 `[17, 28)` `"软管口与浇筑面垂直距离"` | `overall=True`（假绿） | `overall=False`，触发 `DT-02`（区间越出量值实例 + `"2.2"` 不在摘录） | 同上 |
| 3 | **P1-1 同条跨分支借区间（`sameBranch`）** | `A101` 特例上限 `9` 借用一般支 `[21, 29)` `"9 m～12 m"` | `overall=True`（假绿，因两支均含数字 `9`） | `overall=False`，触发 `DT-02` + `DT-05`（`[21, 29)` 严格越出特例量值 `[57, 65)` 与特例分支 `[30, 65)`） | 同上 |
| 4 | **P1-2 溯源失败未归属逐题（`qpage` / `qquote` / `qbox`）** | 单改 `A112` 查询骨架页码至 `1`、摘录为 `"错误"` 或 `bbox` 为全页 | `QT-PROVENANCE` 报 `A112` 失败，但 `cq_pass_ratio` 仍为 `5/5`，8546 `queries_executed=5`、`A112` 仍 `answered` 且显示完整答案与“查询命中并核验原文溯源” | `overall=False`、`cq_pass_ratio="4/5"`、触发 `DT-02` + `QT-A112` + `QT-PROVENANCE`；8546 `queries_executed=4`（`queries_attempted=5`），仅 `A112` 报 `unanswered`/`answer=""`/`answers=[]`/“查询验证未通过”，其余 4 题保持 `answered` 零误伤 | `test_p1_regression_per_cq_provenance_attribution_no_collateral_damage` |
| 5 | **P2 缺失骨架诊断路径（`missing`）** | 删除 `A112` 整个查询骨架（仅剩 4 题） | `validate_workbench_8546_payload` 抛 `ValueError` | 正常生成 `invalid / failed / blocked` 诊断载荷并通过契约自洽校验 | 同上 |

### 保留的全部历轮回归（均继续通过）
- **第一轮 10 例**：`priority`、`swap`、`modal111`、`modal045`、`modal101`、`special99`、`attach`、`badbbox`、`badnode`、`badgold`；
- **第二轮 7 组**：`A101` 特例参数替换/删除/多挂、`onlyId`/`citeBoth`/`wrongclause`/`syncRadius`/`joint`、失败展示文案与计数、CLI 失败空目录不发布与已有三格式 RDF SHA-256 不变。

---

## 三、测试执行、跳过项与三格式 RDF 摘要

| 工具 / 套件 | 命令 | 结果 | 跳过项与原因 |
|---|---|---|---|
| **SAMOD Batch 1 CLI** | `python -X utf8 -m scripts.run_samod_batch1` | **通过**：Model `5/5`、Data `6/6`、Query `7/7`（CQ `5/5`）、`formal_published=true`、8546 契约通过、911 条三元组 | 无 |
| **SAMOD 专项 pytest** | `python -m pytest -v -rs tests/test_samod_batch1.py` | **15/15 通过**（覆盖五题正例、历轮全部 P1/P2 回归、新增同条/跨分支区间与单题溯源归因、CLI 空目录与已有目录哈希保护、8546 TS 离线实测及 O3 历史零篡改） | **0 跳过** |
| **全库 pytest** | `python -m pytest -v -rs` | **26 通过，0 失败，28 跳过** | 28 条旧 O3 测试（`candidate` 7、`candidate_v4` 3、`offline_review` 3、`queue` 8、`retest` 2、`round3`/`round3_rerun`/`round4`/`samod_5cq`/`trial` 各 1）因干净工作树缺本地未追踪历史缓存（原件位于只读 `pearlside`）按原守卫 `SKIPPED` |
| **Ruff 静态检查** | `python -m ruff check --no-cache .` | **All checks passed!**（0 错误） | 无 |
| **8546 前端 Node 测试** | `node --test .../model.test.mjs .../instancePanorama.test.mjs` | **15 通过，0 失败，1 跳过** | `model.test.mjs` 的 `real U7 approval and pending gates` 缺环境变量 `O8_DOCS` 跳过 |
| **8546 前端离线实测** | `test_workbench_8546_payload_and_graph_studio_contract`（Node.js v24 直跑 `model.ts` + `instancePanorama.ts`） | **通过**：`scopedReport=true`、`concepts=23`；桌面模式 35 张卡、18 类型枢纽、6 证据枢纽、70 线；窄屏模式 35 张卡、类型与证据内联、独立枢纽与连线为 0 | 仅离线模块级实测，未启动浏览器或线上服务 |

- **三格式 RDF 导出摘要（911 条三元组，集合全同，O3 五轮历史缓存零变化）**：
  - `ontology.ttl` SHA-256：`23cd81ad19d74357282bdc1092eb0f241b9d14b0d48e0081c1fa6a16cb011bdf`
  - `ontology.owl` SHA-256：`31f237696b7ed2b9151edcc61649695a93633ca39cf492d59860ec2e1051469c`
  - `ontology.jsonld` SHA-256：`d7eb8b25ab1b8f433d56483626ade4d7e0d992197357db1482d94bcec7b98bc7`

---

## 四、已知限制与待定事项（不粉饰）

1. **待业务裁定口径保持未裁定**：`A101` 特例“黄土隧道及平曲线半径小于 1200 m”中“及”字逻辑维持 `AMBIGUOUS_PENDING` 隔离状态，未作并/交集推断；`整体衬砌台车` 与 `拱墙衬砌模板台车` 粒度留待 O5 / 专家裁定；`A057` 为强制防范约束（`required + preventive_mandatory`），后续扩样须补采独立 `严禁/不得` 条文。
2. **试验批泛化边界**：本批 5 题为手工建模的 `experimental / samod_batch1` 闭环验证，5/5 回归通过不代表对未见新题具备自动建模泛化能力；O3 批量验收结论（13/20 < 16/20）维持不变；`A111` 组合约束的封闭校验需后续 O7/SHACL 承接。
3. **8546 线上与浏览器边界**：本轮未连接/修改线上 8546 服务，未在真实浏览器中验收首屏布局、点击跳转 PDF 框或下载权限；Windows `core.autocrlf=true` 检出下 `compiled/ontology.{ttl,owl}` 会转为 CRLF，消费下载校验应以 LF 构建产物或实际响应字节为准；O2 骨架升版后需执行确定性 ID 映射迁移与全量回归。

---

## 五、复现命令

```bash
python -X utf8 -m scripts.run_samod_batch1
python -m pytest -v -rs
python -m ruff check --no-cache .
```
