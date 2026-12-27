# O2 引用闭环和审核提醒复核 · v0.6

基线 a2b8738，依据 O2-independent-review-a2b8738.md 和规格 §3、V-O2-01。仅对四份指定解析归档做工程自查，未读取 DB63、混合正文或外部标准。A/B/C/D 对应 cc4aa4ac、4e083948、1b6a1e6d、63b9166c。B440 即 4e083948-440。

[旧批次](../data/o2-signals/index.json) 与 [新批次](../data/o2-references/index.json) 分开保留。新批次 [Lite](../data/o2-references/o1_lite.trial.json)、[原文](../data/o2-references/ir/evidence.jsonl)、[引用逐处明细](../data/o2-references/reference_audit.jsonl)、[引用汇总](../data/o2-references/reference_summary.json)、[待核清单](../data/o2-references/review_notices.jsonl) 在 dagon 本机，未将真实语料入库。

## 引用判读和前后证据

按清单中的标准号建库内键，去编号内空白，统一年份连接符，保留分册、年份以及是否注年。同号同版可闭环，同号不同版分列，同号缺年份无法定版时列 unknown。missing 只证明四份指定归档未收录该编号或版次。更大库的覆盖情况、引用内容和现行性一律未知。来源章节和 fact_status 独立保留，书目、前言和案例不提升为规范性引用文件。

|证据|旧批次|新批次|
|---|---|---|
|B440 /pages/35/blocks/0，ev-ee9aae1415de11c5|DB62/T 4970-2024 误入缺失|与 B002 的 DB62/T 4970—2024 同键 DB62/T4970-2024，self，in_corpus 为真。B426、429、431、434、437、439 的竖线后四位年份也与封面相符，保留解析依据。|
|A002 /pages/0/blocks/1|DB61 被拆为地区号加序号|fragment，缺序号，排除。A004 的 DB 61/T 1770—2023 为自身标识。|
|B023、B047|JGJ46 和 JGJ 46 分列缺失|原文两处保留，缺失键 JGJ46 仅一项。正文无题名时仅从同文档唯一同键的规范性引用条目补题名，记录 title_source_unit_id。|
|A027–029、B023–026|七处真实引用|原号、题名、单元和章节均保留。JTG/T 3660 与 D 中 JTG/T 3660-2020 分列。A093/095 的 JTG F80/1 仍是检查依据。|
|A129–132|部分书目未覆盖|A130 的 TB 10753-2010、A132 的 Q/CR 9604-2015 单列 bibliography。A130 并列 J 1149-2011、A129/131 无号书目保留待核。|
|D020、046 等|仅按号命中|两处只有判定标准题名，列 unknown。D047、072、099 的条例和 B052 三个项目文件排除。|

在 737 单元上另查大写字母与数字组合、书名号、参考文献和规范性引用区，复核带编号、残号、并列号和仅题名候选。ICS/CCS 分类、钢筋牌号、材料、里程及无指名的“按规范”等不当作外标号。测试用独立前缀扫描核对编号起点，并逐条校验原文区间、章节来源、定位、题名来源及归属。

48 个单元共 52 处候选。9 处自身标识、7 处排除、5 处未知均不进入外标缺失。其余 31 处完整外标按来源分为规范性引用 7、技术要求 7、检验验收 2、前言 2、书目 2、案例 11。A/B/C/D 各 11/9/0/11 处，分文档去重 6/5/0/4 键，跨文档共 12 键。未知和排除的 in_corpus 为 null，正式 citations 仅含能判定布尔值的外标。逐处明细的 span 从零开始，右端不含。有限编号语法和题名关联不能证明全语料召回，未核图像、OCR 或条款真伪。

## 从待审位置到四张表

v0.5 的 modality_summary 有三处待审，路由未标记，审核证据 review 为空。v0.6 在 [路由](../data/o2-references/routes.jsonl) 标 needs_review，并把单元提醒写入 [筛查](../data/o2-references/screening.jsonl)、[证据索引](../data/o2-references/evidence_index.csv)、[审核证据](../data/o2-references/review_evidence.csv) 的 review、unit_notices，以及 [工作簿](../data/o2-references/reviews/exports/fca03ab83369452f8b5a34c1747815ca/review.xlsx) 和 [CSV 四表](../data/o2-references/reviews/exports/0c57ad0746e949aface7a5ae039db812) 只读 details 中的 review_notices。引用候选另列 reference_candidates。按 target_id 关联，单元提醒带位置及上下文，示例提醒另带 binding_id。提醒纳入审核摘要，导入时不写入业务配置。

- B393 /pages/25/blocks/30 [10,11) “结束后应，及时清洗管路”，标点待核原。
- B397 /pages/25/blocks/34 [2,3) 和 [19,20) 两处“可焊接”，能力还是许可待专家判读。两单元仍为 R4 reference_only，无绑定。三处均进入 B 文档及 R4 两个关联目标，没有人为新增类或关系。
- 64 个单元共有 120 条独立提醒，强弱词 3、引用 5、示例 51、表结构 29、上下文 32。旧 needs_review 仅含 29 个表格，本批增加 35 个单元。表格风险仍按表格统计。审核证据共 2203 条唯一行，覆盖全部 737 单元。

|表|非空目标|关联提醒|关联引用候选|
|---|---:|---:|---:|
|scope_documents|4|120|52|
|top_classes|9|356|22|
|backbone_relations|20|370|24|
|extraction_rules_preview|4|112|30|

同一位置可供多个目标复核，表间不能累加为独立位置数。逐目标按证据集合核对提醒、引用和定位，Excel 与 CSV 非空行逐格相等，37 个目标全部匹配，决定和审核人留空。

## V-O2-01 八维自查

|维度|本批结果和限制|
|---|---|
|类型|A 地方标准、B 技术指南、C 工序、D 案例，均有判断依据与来源身份。|
|版本与重复|四份摘要不同，A 2023、B 2024，均 currency unknown。近重名规则未命中，未做跨库查重。|
|章节与功能区|各 33/94/11/25 组，共 737 单元，保底 211、上下文 278、排除 248，路由未变。|
|表头|A 13、B 16，29 表均有结构待核标记，7 处续表关联父表。|
|术语与词频|正式术语 3+5，保留定义位置、别名、文档词频、表头词频及语料 TF/DF。|
|解析风险|A WARNING、B FAILED 且空页 [1,34]、续表告警保留，C/D UNCHECKED。未核边界及续表数未推为零。|
|引用|见上表，完整编号和未知候选分开，限定四份清单。|
|强弱、条件与例外|[534 处逐字审计](../data/o2-references/modality_audit.jsonl) 和汇总与上批字节相同，486 信号、48 排除，含 373 个“应”字。条件 13/37/0/2，阶段另有 16 处，不重复加总。B143 如有偏差、B215 堵管和松开快速接头、B216 管路堵塞和松开连接螺母均补入。B020 除盾构和TBM外仍为例外。条件仅是线索，未判定所有时点的约束范围。|

## 重放、历史和剩余门禁

新建和落盘重载 Lite 均通过 Pydantic，三配置和索引摘要一致。Lite、scope、skeleton、extraction_rules 摘要前缀分别为 89b466f3、0fc45342、3b7e0fce、20144309。旧版 Lite 以原结构重载仍匹配 91b271a5。按新批索引时间重跑，19 个确定性文件逐字节相同。跨批证据、覆盖统计、边界提案、100 个示例、907 条 grounding 未变。强弱词、前轮七项、5.5、表 8、25 个检验方案、审核导出和临时回写保护等共 37 项测试通过，Ruff 通过。

~~~powershell
python -m src.ontology.scope ../pearlside/runs/evidence_pipeline/evidence_five data/o2-references-replay --previous data/o2-signals --as-of 2026-12-27T11:41:18.250493+00:00
python -m pytest -q tests/test_o2_real.py tests/test_o2_units.py --tb=short
python -m ruff check src/ontology/scope src/ontology/support/ir/tabular_review.py tests/test_o2_real.py tests/test_o2_units.py
~~~

两批实际审核记录均为零，prior_reviews.jsonl 为空。非空历史保护只在临时副本验证。V-O2-01 待独立复核，V-O2-02 仅定向回归，V-O2-03 缺非空留存验证，V-O2-04/05 缺真实授权记录、回写和版本重跑验证，V-O2-06 未启动。仍为 trial_input_unfrozen，保留 unfrozen_input、expert_review_pending、trial_only_sources、no_holdout，未验证外部发布拦截。

除上述三处强弱词和五处引用待核，专家仍需核 A069、A101、A118、A126、A119/122 与 B333/338 养护边界、B291/298 适用差异、B293 并列范围及案例采信。未代签、冻结、启动下游、推送、合并或部署。
