# O6 质量报告 · 2026-12-21

**结论为部分验证。** 从 `0b353c9` 保存的报告继续核查，O3 v1 构建 `7fb2227569e4…` 仅提交了 1 条 CQ。其原文引用已复核。实际图查询执行 0 条，回答 0 题，唯一 CQ 保持 `unverified / no_graph`。完整构建标识、版本、引用单元及逐项依赖见 [quality_report.json](quality_report.json)。

## 输入和证据复核

按 O3 构建库快照内的请求，只读重读 U7 QA 账本的 v2 文档。O1 核验放行记录和块级来源后返回 7 个单元，重算构建标识与快照及历史报告一致。CQ 和 RAG 各获准使用这 7 个单元，Terms 放行数为 0。

已提交的 CQ 输出与同一构建目录的 `questions.json` 一致。逐项核对 `cq.json` 中的问题、来源索引及完整引用后，使用暂存的原文锚点重跑 `audit_questions`，结果与历史记录一致。命中 1 个放行单元，该单元有 2 条来源记录，分别对应物理页 1 和 2。该检查确认问题的来源，尚无图上答案。

## 逐项验收

| 项目 | 本次结果 | 待验内容与依赖 |
|---|---|---|
| 结构 | 未验 | 需同一构建已提交的 Terms、CQ、TBox、ABox。逐项查类与属性声明、术语到类的映射、CQ 覆盖、类层级环和实例类型。 |
| 约束 | 未验 | 需 TBox 的属性及限制声明和配套 ABox。核对定义域、对象属性值域、数据类型与字面值，并按继承关系检查最小及最大基数。 |
| 断言证据 | TBox、ABox 各核查 0 条 | 需实际断言及与构建匹配的放行账本。逐条回查引用与用途，核对 CQ 覆盖声明的证据并集，并回查实例标签及数据属性值的原文依据。 |
| 实际 CQ 图查询 | 1 题未验，执行 0 条 | 需通过上述核验的同构建图及经确认的 CQ 三元组查询计划。届时对 ABox 执行匹配，逐题记录命中断言及证据。 |

O3 v1 快照的已完成阶段和输出都只有 CQ。只读检查 O8 测试构建库为 0 条构建，演示库有 1 条构建、0 个已提交输出。O2、O4、O5 工作区也未检出名为 `builds.sqlite`、`terms.json`、`tbox.json` 或 `abox.json` 的产物。机器报告中已提交条目的空值表示缺少阶段产物。恢复验收首先需要在正式流程中取得 Terms 用途放行，并提供同一构建的四个前序阶段产物。

## 本地复核与测试

构建库取自 `%LOCALAPPDATA%/Ontology-O3-QA/v1/builds.sqlite`，放行账本取自 `feat-upload-integration/.u7/qa/wb-upload/demo.sqlite`。本次复核离线完成，无外发或代审。

设置 `O1_QA_LEDGER` 为上述账本、`RAG_TRIAL_ROOT` 为 `E:/trial_ad209/recheck`，运行 `python -m pytest -q tests/test_ontology_real.py tests/test_ontology_inputs_real.py`，13 项全部通过。撤回和损坏回归在临时副本执行。O6 模块通过 `ruff check src/ontology/validation`。这些测试覆盖输入、放行与构建回归，图验收状态见上表。
