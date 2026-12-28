# SAMOD 首批 5 题最小本体构建与端到端验证报告（O4–O9，第四轮离线修复版）

> **产物定性**：`experimental / samod_batch1`（试验版；版本 `0.1.0-experimental-samod-batch1`；**本版针对 a5389-7442 的 P1 和两项 P2 完成离线修复，待独立复验及前端补丁集成**）
> **代码基线**：`fab0a2f` → `c4b556b` → `16f46f6` → `f2503fc` → `5389da1` → 本次修复提交（分支 `samod-assertion-fix`）
> **上游输入**：`O3-samod-5cq-report.md` + `runs/evidence_pipeline/o3_trial_v4/`（仅只读消费）+ O2 v0.8 骨架/规则（`skeleton_v0.8_9c3a4971.yaml` / `extraction_rules_v0.8_ec3b6e4d.yaml` / `scope_v0.8_4da192f8.yaml`）
> **独立产物目录**：`runs/evidence_pipeline/samod_batch1/`
> **硬约束审计**：零外部大模型调用（`llm_calls_made = 0`）、零独立业务盲测集读取与混入（`blind_test_used = false`，全部 `eval_partition = dev_check`、`source_grade = core`）、零模拟数据、零厂商型号实例；O3 历史缓存 `o3_trial_v1 / v2 / v3 / v3_rerun / v4` 执行前后 SHA-256 树摘要零变化；未连接或修改线上 8546 服务；不裁定待定业务口径。

---

## 一、核心结论总览

| 验收维度 | 实测结果 | 关键量化指标 |
|---|---|---|
| **O4 查询骨架与模式设计** | **通过（5/5）** | 5 题 O4 结构化查询骨架全部引用确定性 `elem_id` 与归属一致的中间节点 `cnd-*` |
| **最小本体（TBox）** | **通过** | 23 类（23/23 直接锚定 O2 v0.8 `sk-cls-*`）+ 13 条对象属性（9 条直接锚定 `sk-rel-*`，4 条 O4/O7 扩展关系）+ 18 条数据属性，编译导出 `ontology.ttl` / `ontology.owl` / `ontology.jsonld`（**911 条三元组**，三格式解析集合全同） |
| **真实实例（ABox）与断言级溯源** | **通过** | 35 个真实个体 + 96 条断言 + 6 条 L1 物理证据；原始值逐字核对，派生值按来源角色、情态或工况分别核对；条件节点所属 `req`/`OperatingCondition`/`QuantityLimit` 及断言严格包含于该分支 `cn.provenance.span`，所有断言均须匹配独立原文规则的指定切片与证据集合 |
| **SAMOD 模型测试（Model Test）** | **5/5 通过** | 继承无环、零悬空 `elem_id` 与中间节点归属核验、O2 骨架闭合且无“其他”类、中间节点结构合规、三格式 RDF 集合往返全同 |
| **SAMOD 数据测试（Data Test）** | **6/6 通过** | 定义域/值域/XSD 全过；断言 `evidence_ids`、条号/页码/块路径/`bbox`、断言级摘录字面量落地、分支区间包含、主体/参数/工况/限值/优先边跨层完全一致 |
| **SAMOD 查询测试（Query Test）** | **7/7 通过（CQ 5/5）** | 统一 `verify_cq_provenance()` 作为单题溯源唯一真相源，驱动逐题 `QT-*`、`executed_queries.passed`、`cq_passed_count` 与 `QT-PROVENANCE` 严格同步；单题错页/错摘录/错框仅使受影响 CQ 失败而不误伤其余 4 题 |
| **8546 展示对接与 CLI 导出门禁** | **离线契约与实测双通过** | `reports.queries_executed` 精确等于通过题数；单题溯源失败时受影响 CQ 在 8546 报 `unanswered`、`answer=""`、`answers=[]`、`selection` 写明未通过，其余 4 题保持 `answered`；CLI 失败非零退出（exit 1），空目录不建 `compiled/`，已有成功目录三份正式 RDF SHA-256 逐字节不变 |

---

## 第四轮离线复验修复（基线 5389da1）

### 原文与判定

按 O3-samod-5cq-report.md 锁定下表五题。对照 DB61/T 1770—2023 归档 PDF、MinerU 原块和 normalized 文本、O3 v4 的 all、cq_registry、expected_answers、two_hop_traces。五题均为 core / dev_check / usable / no_gap。PDF 全页及框外扩 3 pt 去空白核对均命中。页从 1 计，块和字符从 0 计，区间左闭右开。A024 第 5 页第 4 块只限定适用范围。未判断时效或业务歧义。

| 题 | 条款、页/块、区间 | 原文核验要点 | 断言数 | 查询行数 |
|---|---|---|---:|---:|
| A112 | 7.2.9，12/12 [17,41) | 软管口与浇筑面垂直距离宜控制在 2.2 m 以内 | 22 | 1 |
| A111 | 7.2.8，12/11 [6,35) | 拱墙混凝土配合比设计宜同时加入硅粉等掺和料及减水剂等外加剂 | 12 | 2 |
| A045 | 4.4，6/2 [13,37) | 宜采用全液压自动行走、满足分仓布料的整体衬砌台车 | 10 | 2 |
| A101 | 7.2.1，11/7 [6,29) | 拱墙衬砌模板台车的长度一般为 9 m～12 m。另以 [30,65) 隔离特殊工况 | 38 | 1 |
| A057 | 5.2.5，7/2 [13,27) | 应防止划伤、刺破、烧伤防水板。钢筋安装过程的防范替代题 | 14 | 3 |

source_lock.py 固定六个已核物理块、原文和词表身份。grounding.py 独立声明分句内的主语、谓词、宾语或带类型的值、引文角色和分支。校验时不读取待验图来生成期望事实，不依赖行号。每项事实须唯一，引用与原文切片、页框、条号、标准号、路径、证据编号完全一致。实体按本条款对照，条件节点按主证据及 A024 范围证据对照。全局检查和逐题检查共用错误归属。更换标准、词表、版本或允许其他切片时需重新逐项审定。

- P1 在基线用 cliobj.py 注入 29←30、57←74、90←91，三次均退出 0、5/5 且正式发布。修后连同 18←16、61←59、74←57、10←16，在空目录和已有目录分别实跑，共 14 次均退出 1、4/5、禁止发布。空目录仅有 failed_diagnostics 的四个 JSON，已有 16 份正式文件 SHA-256 不变。原 borrow.py 的九种错引及五题关键断言改页均只失败当题。行号仅标识基线实验。
- 覆盖 13 种对象谓词的 37 条边、18 种数据谓词的 59 条字面值。每条与 30 个不同的断言引用逐一组合，2784 个异引被拒，96 个相同引用通过。另逐条测试证据编号空、替换、前混、后混、重复共 480 项，整条删除及空引用各 96 项，主语、谓词、宾语或值替换共 288 项。每条另取同条款异引跑三柱及 8546，均仅当题失败。还覆盖原文和全部从属引用同步改标准号、共享实例缺单侧证据、节点漏引混引及整块缺失。
- 等价范围包括断言和骨架重排、共享防水板的两组证据重排、SPARQL 前置注释、完整物理引用相同。A101 两支共用设备和参数，不能互借规定分句、条件或限值。A112 设备边需整条上下文，A045 推荐设备边需完整要求，风险边按各自风险词定位。更宽或更窄的引文即使包含相同数字也不自动视作等价。
- P2 按锁定清单保留五题。缺任一骨架显示 4/5，实际尝试 4。任一题有可归属的溯源错误则 4/5，实际尝试 5。失败题保留诊断行，清空 rendered_answer、answer 和 answers，标为 unanswered。原 30 项隔离检查均通过，另覆盖标准号、章节路径、断言页码等。诊断材料取锁定原文对照，缺证据的断言不伪造引用。单独破坏 OWL 时五个 TTL 主问仍可命中，MT-05 失败且禁止导出。
- 8546 在相邻 Graph Studio 工作树 1789769 的临时副本应用 scripts/samod_batch1_8546.patch。旧字段 queries_executed 保留命中语义，补丁将命中和尝试分别绑定 queries_passed 和 queries_attempted，旧载荷保留回退。103 份载荷通过模型和 Vue 查询区离线服务端渲染检查。主仓此分支不含该前端源码，补丁待前端分支应用，未应用时旧模板仍把命中数写成实际查询数。未验浏览器交互、线上服务、下载或权限。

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
| **SAMOD Batch 1 CLI** | `python -X utf8 -m scripts.run_samod_batch1 --out-dir $out` | **通过**：Model `5/5`、Data `6/6`、Query `7/7`（CQ `5/5`）、`formal_published=true`、8546 契约通过、911 条三元组 | 无 |
| **SAMOD 专项 pytest** | `python -m pytest -v -rs tests/test_samod_batch1.py` | **18/18 通过**（覆盖五题正例、历轮全部 P1/P2 回归、新增同条/跨分支区间与单题溯源归因、CLI 空目录与已有目录哈希保护、8546 TS 离线实测及 O3 历史零篡改） | **0 跳过** |
| **全库 pytest** | `python -m pytest -v -rs` | **29 通过，0 失败，28 跳过** | 28 条旧 O3 测试（`candidate` 7、`candidate_v4` 3、`offline_review` 3、`queue` 8、`retest` 2、`round3`/`round3_rerun`/`round4`/`samod_5cq`/`trial` 各 1）因干净工作树缺本地未追踪历史缓存（逐项原因见交接包 tests.log）按原守卫 `SKIPPED` |
| **Ruff 静态检查** | `python -m ruff check --no-cache .` | **All checks passed!**（0 错误） | 无 |
| **8546 前端 Node 测试** | `node --test .../model.test.mjs .../instancePanorama.test.mjs` | **15 通过，0 失败，1 跳过** | `model.test.mjs` 的 `real U7 approval and pending gates` 缺环境变量 `O8_DOCS` 跳过 |
| **8546 前端离线实测** | `test_workbench_8546_payload_and_graph_studio_contract`（Node.js v24 直跑 `model.ts` + `instancePanorama.ts`） | **通过**：`scopedReport=true`、`concepts=23`；桌面模式 35 张卡、18 类型枢纽、6 证据枢纽、70 线；窄屏模式 35 张卡、类型与证据内联、独立枢纽与连线为 0 | 仅离线模块级实测，未启动浏览器或线上服务 |

- **三格式 RDF 导出摘要（CLI 新生成文件字节，检出文件受换行影响，统一 LF 后 16 份文件全同。911 条三元组，集合全同，O3 五轮历史缓存零变化）**：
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

在本仓根目录、已具备离线依赖和相邻开发缓存的 PowerShell 中运行。

```powershell
$out = Join-Path $env:TEMP ("samod-" + [guid]::NewGuid())
python -X utf8 -m scripts.run_samod_batch1 --out-dir $out
python -m pytest -v -rs
python -m ruff check --no-cache .
```
