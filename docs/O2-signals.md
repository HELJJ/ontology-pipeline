# O2 第四轮复核材料 · v0.5

基于 ab53957 和 O2-independent-review-ab53957.md，重点复核 V-O2-01。仅使用原锁定的四份归档。A、B、C、D 分别对应 cc4aa4ac、4e083948、1b6a1e6d、63b9166c，短号如 A123 指 cc4aa4ac-123。未读取 DB63 或混合正文。

[旧批次](../data/o2-screened/index.json) 原样保留。[新批次](../data/o2-signals/index.json)、[逐处明细](../data/o2-signals/modality_audit.jsonl)、[计数与差异](../data/o2-signals/modality_summary.json)、[Lite](../data/o2-signals/o1_lite.trial.json)、[筛查](../data/o2-signals/screening.jsonl)、[证据](../data/o2-signals/ir/evidence.jsonl) 保存在 dagon 本机。代码和本文入库，真实语料产物在本机按下文复跑。

## 逐字核对

逐个遍历 132+440+60+105 个单元的 quote，包括排除项和表格。先独立枚举每个“应”，检查左右文和词界。modality_audit.readings 用本批已核词组和相邻字记录判读，不调用生产匹配器，也不参与起草。随后将 ab53957 与本轮匹配结果按位置对齐。否定和复合词只计一次。明细的 span 是从零开始、右端不含的单字位置，context 标出锚点，section、locator、evidence_id 和 fact_status 可查原文及来源身份。before、after 为空表示未计入，expected 为本轮工程判读。以 anchor 等于“应”筛出 373 行。

|文档|含应单元|应字|单字信号旧→新|不应|应当旧→新|词内排除|
|---|---:|---:|---:|---:|---:|---:|
|A|27|59|45→46|11|0→0|2|
|B|201|277|237→239|24|0→0|14|
|C|3|3|0→0|0|0→0|3|
|D|17|34|28→27|2|3→4|1|
|合计|248|373|310→312|37|3→4|20|

312 个单字信号含 311 处单用和 1 处待审。37 个“不应”不重复算“应”，“应不低于”保留“应”。词内排除为相应 7、对应 3、适应 3、供应 3、感应 1，以及 C001 应用最广泛、C035 围岩应力释放、D053 应急处置各 1。C 工序与 D 案例只保留来源语境，信号不转为标准义务。

## 九处差异与扩查

|单元和锚点起始位置|原文片段|旧→新及理由|
|---|---|---|
|A123 459，/pages/13/blocks/1|施工前应对纵向施工缝进行凿毛处理|单元单字 4→5。“对”引出处理对象，后接“进行”。|
|B313 10，/pages/23/blocks/1|过程中应对称浇筑|3→4。“对称”修饰浇筑。|
|B208 12，/pages/16/blocks/11|间隙应用喷射混凝土填充密实|0→1。“用”引出材料，后接填充。|
|D047 26|施工单位应当对管理人员和作业人员进行|应→应当。优先消耗完整复合词，避免后缀过滤回退。|
|B048 20|因地制宜|宜→排除，固定词组。|
|B096 37、B254 20|适宜的开挖方法、适宜的焊接温度|宜→排除，形容词。|
|B149 36|禁止人员进入|漏计→禁止，与同单元“严禁”各计一次。|
|D063 278|不得不停止通行|不得→排除，叙述被迫停行。|

扩查逐字覆盖宜 80、可 49，另枚举必须 5、严禁 8、不得 18、禁止 1。新计宜 69、不宜 8、可 15、方可 10、必须 5、严禁 8、不得 17、禁止 1。排除 24 处“可”涉及可靠、可能、可分为、可控、必不可少、属性和能力描述等。另查看“需、允许、不能”等，允许偏差和许可应分辨，B143 不能纠偏与 B216 不能一次松开的语义不同，未一律新增强度词。

合计 304 个单元、534 个位置，旧版漏计 4、误计 4、错词 1。修复后按本批判读无剩余差异，486 个信号、48 个排除。两批 Lite 逐文档和单元的词频与筛查对应，旧正则也逐单元复现旧筛查。总信号数恰好不变，故必须核位置。待审项按保留信号检查，不能据此推断全量语义准确率。

## 关联产物和验证

- B279 “若有松动”、B122 “有条件的”、B337 “台车作业行走时”补入条件线索，阶段另列 stage。A031、B028 保留 R1，术语引句状态改为 none。B297 按 matches 分别标注 [7,8) 工作窗处已分离、[53,55) 管路预留位置待审。单元级 handling 仍是概括，其他类别可能包含多处不同语义。
- 与上批比较，737 条证据、覆盖统计、100 条绑定和 907 条 grounding 字节相同，选择与路由未变。保底 211、上下文 278、排除 248。两条术语引句外无其他 statement_status 变化。
- 新建及落盘重载 Lite 复算 scope、skeleton、extraction_rules 指纹一致，前缀 fae7cef9、6cdf8780、b813a68b。两路径绑定、grounding、筛查、逐处明细及汇总相同。Lite 摘要 91b271a5。完整摘要见索引。
- [审核工作簿](../data/o2-signals/reviews/exports/477b38c8486447f0a1eeed291194e181/review.xlsx) 与 [CSV](../data/o2-signals/reviews/exports/1162d32d267f48b686eba2c9691ddca1) 四表按非空目标核对 ID、摘要，4+9+20+4 条，决策和审核人留空。[审核证据](../data/o2-signals/review_evidence.csv) 2203 条唯一记录。旧批实际审核记录 0 条，prior_reviews.jsonl 为空，未继承或写入决定。
- 33 项测试通过，含前七项、表 8、5.5、B293、位置与对象、审核导出、临时目录回写保护、双路径及字节重放。Ruff 通过。复跑需新建输出路径，示例如下。

~~~powershell
python -m src.ontology.scope ../pearlside/runs/evidence_pipeline/evidence_five data/o2-signals-replay --previous data/o2-screened --as-of 2026-12-27T11:26:33.335220+00:00
python -m pytest -q tests/test_o2_real.py tests/test_o2_units.py --tb=short
python -m ruff check src/ontology/scope tests/test_o2_real.py tests/test_o2_units.py
~~~

## 待审与阻断

B393 “应，及时清洗”标点异常和 B397 两处“可焊接”的能力或许可待审。有限动作词、窗口和词内排除可能漏掉新句式，也可能把实词后的动作误接。独立判读只适用于锁定四份，未验证 OCR、外标和现行性。沿用[前轮待决事项](O2-screened.md)，包括 A069、A101、A118、A126、养护与拆模边界、B291/298、B293 并列范围及案例核原。

trial_input_unfrozen。A WARNING，B FAILED，C/D UNCHECKED。四项阻断仍为 unfrozen_input、expert_review_pending、trial_only_sources、no_holdout。非空留存隔离、真实授权回写和冻结后复用仍未验证。未代签、冻结、启动下游、推送、合并或部署。
