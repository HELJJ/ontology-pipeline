# O6 质量报告 · 2026-12-21

本次验收状态为部分验证。O3 v1 构建库仅提交 CQ 阶段。按其请求重读 U7 QA 账本后，7 个放行单元重算的构建 ID 与保存值一致，其中 terms 放行数为 0。逐题结果和完整摘要见 [quality_report.json](quality_report.json)。

| 验收项 | 本次实测 | 剩余条件 |
|---|---|---|
| 结构 | 未验证 | 需要同一构建提交的 Terms、CQ、TBox 和 ABox，才能核验声明、层级和实例类型 |
| 约束 | 未验证 | 需要实际属性声明、定义域、值域、基数及实例断言 |
| 证据 | 已核对 1 条已提交 CQ 和 O3 暂存响应的问题及引用。原文锚点命中 1 个单元，该单元包含物理页 1、2 的两条来源记录 | 断言证据须在 TBox、ABox 产出后逐条回查 |
| 实际 CQ 图查询 | 已执行 0 条，1 题状态为 unverified，原因是缺图 | 需要实际图和经确认的 CQ 三元组查询计划 |

核查使用本地 Ontology-O3-QA/v1 的 builds.sqlite、同一构建目录的 cq.json 和 U7 的 .u7/qa/wb-upload/demo.sqlite。两份 O8 测试及演示构建库也未提供已提交图。此次运行未调用外部模型。运行 tests/test_ontology_real.py 和 tests/test_ontology_inputs_real.py 共 13 项通过，覆盖 O1 放行及输入回归。O6 模块通过 Ruff 检查。
