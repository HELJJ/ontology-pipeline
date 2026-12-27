# O2 四表风险计数复核 · v0.7

基线 be0e8de，依据 O2-independent-review-be0e8de.md。限定四份锁定归档 A/B/C/D（cc4aa4ac、4e083948、1b6a1e6d、63b9166c），未读 DB63 或混合正文。旧批次 v0.6 的文档级表数正确，但规则级把 R3 单元数充当风险表数，其他规则固定报零。该结论更正了 [旧报告](O2-references.md) 中对表格风险统计的概括。

[旧批次](../data/o2-references/index.json) 和 [新批次](../data/o2-coverage/index.json) 分目录保留。新 [Excel](../data/o2-coverage/reviews/exports/0725e57bf726404396c558ebd117d56b/review.xlsx)、[CSV](../data/o2-coverage/reviews/exports/f515b933dc564b2c984449de2d697265)、[审核证据](../data/o2-coverage/review_evidence.csv)、[逐处提醒](../data/o2-coverage/review_notices.jsonl)、[路由](../data/o2-coverage/routes.jsonl)、[文档统计](../data/o2-coverage/coverage.json) 仅在 dagon 本机。

## 错误与修正

extraction_rules_preview 第 5 行 R4_open_fallback 的只读 details 中，coverage.4e083948 从 176 单元、55 章节、0 张风险表改为 176、55、8。审核目标摘要 cf47aa650222 → 72029db6b68f，其余 36 个目标逐行相同。两种导出及各自 batch.json 已重建。原有提醒、引用与审核证据未改。

从“表结构待核”明细提取唯一主 evidence_id，与 Lite 按文档和 unit_id 标记的风险集合比对，若不符则停止生成。按完整文档摘要及规则筛选主证据，取交集计数。文档口径包括排除单元，规则口径只纳入分配给该规则的主单元。主表和续表各有独立证据。额外引用的表、同一表的多条绑定和其他类别提醒不增加数量。

|B 附录|主表与续表|归档页/块（从零开始）|
|---|---|---|
|A.1|B425、B427|27/5、28/0|
|A.2|B428、B430|28/1、29/1|
|A.3|B433、B435|30/1、31/1|
|A.4|B436、B438|31/2、32/0|

八个单元继续保留 context、reference_only、R4。B 的 16 个风险表单元分为 R3 三个、R4 八个、排除五个（B089、094、100、105、129）。A 的 13 个均在 R3。C、D 为零。全量 29 个，规则覆盖 24 个。

## 四表独立复核

新增 test_rule_coverage_from_archived_html 直接检查归档 source_text 的 table、th 标签与续表标记，按原文章节路径及路由重算四文档 × 四规则的单元数、章节数、风险表数，逐组反查逐条清单和文档覆盖统计。没有调用生产汇总或用提醒决定期望风险。该断言在旧交付的 R4 覆盖处失败，在新交付通过。八个编号和数值只作为回归预期。

按路由及 grounding 的主单元独立还原目标关联，双向对照 2203 行审核证据。对 37 个目标核验只读摘要、提醒和引用多重集、批次快照与 Excel、CSV 的非空行全部单元格。决定及审核人为空。120 条独立提醒和 52 处引用按目标重复关联，表间不可直接求和。

|表|目标数|提醒关联|引用关联|
|---|---:|---:|---:|
|scope_documents|4|120|52|
|top_classes|9|356|22|
|backbone_relations|20|370|24|
|extraction_rules_preview|4|112|30|

八条提醒只到文档表，来自上述五个排除表及 A129–131。B393、397 三处强弱词歧义仍到 B 文档及 R4。两批真实审核记录均为零，prior_reviews.jsonl 为空。临时测试验证已有目录拒绝覆盖、过期回写拒绝、旧版本及记录保护、新批不继承批准。

## 重放和边界

- 38 项测试通过，Ruff 通过。前轮 5.5、表 8、引用、强弱词、绑定和审核导出回归均保留。
- 跨批 737 单元证据及路由、覆盖、绑定、grounding、提醒、审核证据与引用明细字节一致。Lite 仅 generated_at 变化。两批分别用新建与重载 Lite 重算，摘要一致。新 Lite、scope、skeleton、extraction_rules 摘要前缀依次为 c45d991eedfa、fe5675704650、a471604d7fca、accfd536fc3b。
- 以旧批作 previous 在临时目录重跑，23 个确定性文件及两份 batch.json 字节一致，index 仅随机导出路径变化。复现请用未占用的输出目录。

~~~powershell
python -m src.ontology.scope ../pearlside/runs/evidence_pipeline/evidence_five data/o2-coverage-replay --previous data/o2-references --as-of 2026-12-27T11:52:51.228333+00:00
python -m pytest -q tests/test_o2_real.py tests/test_o2_units.py --tb=short
python -m ruff check --no-cache src/ontology/scope src/ontology/support/ir/tabular_review.py tests/test_o2_real.py tests/test_o2_units.py
~~~

本轮只修复汇总口径。B187、214、283、284 的“……时”条件信号漏检仍在，不能脱离通过栈桥语境解释限速。附录归属、B393、397、五处未知引用、A069、101、118、126、养护与拆模边界、B291/298、B293 对象和案例采信仍待专家核定。审核按目标记录，未验证逐条提醒的独立裁决。

状态 trial_input_unfrozen。保留 unfrozen_input、expert_review_pending、trial_only_sources、no_holdout。B/C/D 仅试跑，非空留存隔离、真实授权审核及回写重跑、冻结后复用、外部发布拦截仍未验证。未代签、冻结、启动下游、推送、合并或部署。
