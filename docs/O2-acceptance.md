# O2 四文档试跑与验收

> 本页保留 f89a171 的 v0.1 历史记录。当前复审入口、命令和遗留项见 [v0.2 返工报告](O2-rework.md)。

基线 `8eb25e4`，已通过 git merge-base 确认包含规格 `42d7451`。输出为 v0.1 草稿，仅供审核。当前目录的 `data/o2-trial/` 是本次交付目录，原文、审核批次与生成文件按仓库惯例留在本地，随代码提交本报告与复现入口。没有冻结 O1-Lite、代填审核结论、调用下游业务流程或放行。

## 审阅顺序

1. [索引](../data/o2-trial/index.json) 列出实际处理的四份文档 SHA、配置摘要、阻断项和两个独立审核批次。先看 [逐文档统计](../data/o2-trial/coverage.json) 与 [可筛选的单元证据索引](../data/o2-trial/evidence_index.csv)。
2. S2 [范围](../data/o2-trial/configs/versions/scope/scope_v0.1_d4a5c56e.yaml)、[骨架](../data/o2-trial/configs/versions/skeleton/skeleton_v0.1_aaba2ccf.yaml)、[规则](../data/o2-trial/configs/versions/extraction_rules/extraction_rules_v0.1_29da5fee.yaml) 各自版本化。按 [XLSX](../data/o2-trial/reviews/exports/c5fa944480b24afa9659136a406fe4b8/review.xlsx) 或 [CSV 目录](../data/o2-trial/reviews/exports/daf40671d2644cb79867262521668b99/) 的四张表审阅文档、类、关系、规则。批次二选一，保留 batch.json 与只读列。仅在真实人工完成后才可由审核人调用 `src.ontology.scope.review_bridge.apply_human_review(root,path)`，root 为试跑目录，path 为该批次原路径。S2 校验并追加独立记录、生成不可变版本。试跑限制继续有效。
3. `grounding.jsonl` 按 target 对应类或关系 ID，含命中词与 evidence_id。`routes.jsonl` 记录每个单元的章节、选入理由、规则与事实口径。按 evidence_id 关联 `ir/evidence.jsonl` 的 id，或用 `JsonlRepository(root).get_evidence(id)` 取全文、半开区间、结果摘要、PDF 页块与 bbox 或 Docling self_ref。Word 无可靠页码，不补造。原始试跑输入见 `o1_lite.trial.json`。

## 覆盖和准入

|文档|M7 与准入|章节路径|单元|保底|上下文|排除|R3 表|R1 术语|R2 要求|R4 开放|
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|公路隧道二次衬砌施工质量控制指南|WARNING，空页 1，按规格 §7.1 v5 豁免保留 formal_eligible|33|132|98|3|31|13|11|50|27|
|4970-2024 公路隧道机械化施工技术指南|FAILED，trial_only|94|440|414|3|23|16|18|282|102|
|钻爆法相关工序|UNCHECKED，trial_only|11|60|0|58|2|0|0|0|58|
|钻爆法隧道施工二次衬砌典型事故案例|UNCHECKED，trial_only|25|105|0|104|1|0|0|0|104|

737 个单元逐一核对解析归档，680 个纳入、57 个排除，681 次规则命中。数字是单元路由数，含标题与上下文，不能作为已抽取事实数或准确率。全部文档现行性 unknown。4970 空页 1、34，完整保存七类 RAG/CQ 告警，包括续表未核验和章节边界。S2 FAILED 证据所需 waiver_ref 明示仅凭 §7.1 试跑，正式豁免为空。两份 Word 发布前须补 M5–M7。准入按文档独立判断，整组禁止正式发布。

|抽查位置|证据|核验结果|
|---|---|---|
|cc4aa4ac-069，/pages/7/blocks/3|ev-fc7850fe54c92ad3|5.5 质量检测的 067–069 全部保底，表 3 命中 R3，保留检查频率和方法列|
|4e083948-287，/pages/21/blocks/2|ev-1b1bccb2ad26cd83|台车简称与选型要求共享证据，唯一 R1+R2 双命中。031 的“可分为”只走 R1|
|1b6a1e6d-055，#/texts/76|ev-6561c18c4aea2e69|台车与浇筑工序，R4，process_source|
|63b9166c-011，#/texts/10|ev-5e56508758efad29|案例工程信息，R4，case_pending_verification。全篇 105 个证据均保留此标记|

## 四层提炼及边界

按规格 §4.2 将四层解释为语义分组，S2 仅保存 9 个平级顶层类，细分留给 O6。提炼过程从已选证据、正式术语及表头，到词项聚合、类边界，再到关系共现。项目专用词表和定义模板位于 skeleton_drafter.py，按真实命中单元数选代表词，无支撑不生成。括号内数字为命中单元数，可重叠。配置的 supporting_term_count 统计去重命中词和正式术语，supporting_header_count 统计命中表头的表数。

|分组|候选类|待审边界|
|---|---|---|
|工程实体|隧道结构与衬砌构件 165、施工材料 146、施工机械与设备 153|区分成型结构、投入材料与临时机具|
|施工与检测|施工工序 135、质量检验活动 15|区分形成实体的动作与确认质量的方法|
|量值与约束|技术参数与指标 70、规范要求 70|区分量值与携带条件、例外、强弱词的条款|
|质量与溯源|质量缺陷与风险 41、标准与技术依据 44|区分异常状态与载有规定的文件，案例做法不得泛化|

八条骨干关系供审阅。施工工序使用设备、使用材料、作用于结构，检验活动核查指标，规范要求约束工序、限定参数，结构可能出现缺陷，标准规定要求。关系两端仅用标准同单元共现作线索，长表不同单元格和设备名称嵌套可能造成误配，不能据此断言因果或方向。待归类阈值 0.70，冲突、未匹配及低置信项留给 O4 待归类机制。

## 复现

在仓库根目录、具备项目与 dev 依赖的 Python 环境中运行。读取相邻 pearlside 存档、同级 raw 和清单指向的 MinerU result.zip，只写新目录。四项完整 SHA 和解析摘要见 src/ontology/scope/pilot.json。原件 SHA 来自历史清单，解析结果重新计算 SHA 并逐块校验。仅对白名单单元解码正文，未选归档不打开。

```powershell
$env:PYTHONUTF8 = '1'
$env:O2_PILOT = '../pearlside/runs/evidence_pipeline/evidence_five'
python -m src.ontology.scope $env:O2_PILOT data/o2-replay --as-of 2026-12-27T10:08:00.453639+00:00
python -m pytest -q tests/test_o2_real.py
python -m pytest -q -rs
python -m ruff check src/ontology/scope tests/test_o2_real.py
```

输出目录必须全新。复用时间戳可重现三份配置摘要、覆盖与证据索引，审核批次 ID 独立生成。语料摘要 `4bc056f8831e9e35cb668265f2e71588ced43a50e9b144be68205d67daa49da4`。5 项 O2 测试通过。全仓 70 通过、83 跳过、36 子测试通过，历史验收缓存、账本或服务等缺失项见本地 data/o2-regression.txt。新增代码 Ruff 通过。

## 验收与遗留

- V-O2-01 试跑范围通过。八项严格校验，8 个正式词条，29 张纯 td 表均需复核，7 个续表按表号关联。表头采用首行 rowspan 推定。历史记录缺未核验续表和边界精确数量，保留 null。词频为汉字二元组，近重复只按去数字文件名比对。该适配器锁定四份历史解析，不替代全库 O1-Lite。
- V-O2-02 通过。先按章节保底，表格在正文、检测与附录均可保底。为避免漏选，此轮对两份标准技术正文宽选，4970 的非二衬设备章节仍需专家收窄。
- V-O2-03 白名单隔离通过。DB63 和防排水案例均未参与 O2。holdout 为空，跨标准验证待办。
- V-O2-04/05 数量、闭环、证据、两种四表导出、空决策拒绝和重跑保护通过。真实专家审核回写仍待完成。
- V-O2-06 仅验证路由预览。R3 保留表头带、表注及续表策略，按指标拆分。R1 逐字定义，R2 保留原文量值与强弱词，R4 隔离案例和工序。冻结后的留存复用、原子陈述抽取和挂载待归类均未执行。
