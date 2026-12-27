# O2 第二轮返工复审 · v0.3

> 本页保留 1ab0c5f 的历史结果。最新工程复审入口见 [v0.4 同类筛查报告](O2-screened.md)。

基于 ba72fca，按 O2-independent-review-ba72fca.md 检查。**仅供独立复审和专家议题讨论，仍未签审、冻结或放行。** [旧批次](../data/o2-rework/index.json) 与 [本次索引](../data/o2-recheck/index.json) 分目录保存。产物和原始证据按仓库惯例留在 dagon 本机，代码、测试和报告提交 Git。A、B、C、D 分别为 cc4aa4ac、4e083948、1b6a1e6d、63b9166c，A119 即 cc4aa4ac-119。

## 复审入口

- [XLSX](../data/o2-recheck/reviews/exports/ff5cc62c0ecd4a678c7b64c0ad407457/review.xlsx) 或 [CSV](../data/o2-recheck/reviews/exports/aec9418d40b5443380a32f246aeadd38/) 四表非空行逐格相同，文档、类、关系、规则分别 4、9、20、4 行，所有 decision 为空。保留 S2 原有只读列和批次格式。用首列 target_id 筛 [审核证据索引](../data/o2-recheck/review_evidence.csv)，2184 行覆盖全部 37 个目标，含单元、章节、依据、证据标识、预览及复核提示。真实审核时只能选一个批次。
- 通过 unit_id 查 [新路由](../data/o2-recheck/routes.jsonl) 和 [旧路由](../data/o2-rework/routes.jsonl)，通过 binding_id 查 [新预览](../data/o2-recheck/bindings.jsonl)、[新关系](../data/o2-recheck/grounding.jsonl)，用 unit_id 对照 [旧预览](../data/o2-rework/bindings.jsonl)、[旧关系](../data/o2-rework/grounding.jsonl)。预览 ID 含对象及分支，跨版按单元和原句比对。首个 evidence_id 对应 [原文](../data/o2-recheck/ir/evidence.jsonl) 的半开区间 span，父表标题在 subject_evidence_id 和 range_evidence_id，检验方法、阶段及抽样见 inspection。
- [人工角色先验](../data/o2-recheck/role_priors.json) 与 [术语和列名提案](../data/o2-recheck/boundary_proposals.jsonl) 分开。提案写明来源、归并建议和未映射原因。仍采用项目角色和句式词表，不能视作已验证的跨标准抽取器。

## 七项修复及同类复查

|反例|ba72fca|本轮实测|
|---|---|---|
|B062–064|章节整体排除|混合章节按正文对象和要求词复核。三段均保底 R2，拼装按仰拱栈桥和两种二衬台车分支，保留通行净空、拼装后模板光滑及接缝严密、警示标识。照明 ≤36 V 绑定自行式液压二衬台车，见 preview-de1d2239a6087ea0。原句保留并列对象，未把电缆槽台车扩入核心。|
|B287|仅关联 B288–292|同文同节兼容长短横线，到标题或非列表停止。关联 B288–298 共 11 项，未跨 B299。B293 验收后使用、296 模板厚度及窗口尺寸、297 平台宽度、298 无法浇筑饱满时预留注浆孔可查。B298 不再把“不可控”里的“可”当许可。|
|A093、095|把 JTG F80/1 当频率，把附录 D 当方法|引用格与附录格按同行合并保存为待核依据。频率和方法均为空，未推断外标内容，强度判据保留。见 preview-a7b0c7c8bcba7f05、preview-18ca3134fc625815。全批 25 份检验方案中仅此两份缺频率。|
|A119|两个时限欠共同起点，Lite 跨逗号串项|同分项共享 time_origin“拌和后的混凝土”。温暖干燥 1 h、低温湿润 2 h 分别见 preview-2b3b2d03cbc570e8、preview-ec6ce2c98b57757e。初凝后禁重新搅拌仍单列。Lite 条件识别止于分隔符。|
|A122|裂缝进入适用条件|按预防措施表的问题列记录 prevention_target，condition 为空，14 d 保留冲突复核，见 preview-e2dc69420de52ead。A123 不密贴后充填注浆仍为处置。|
|A127|两条续表检验缺对象边|从同文同表号 A126 的标题补“拱墙衬砌混凝土”，两项各补适用构件和检测对象。总宽度及中间偏差见 preview-abece03db80a59c7、preview-2dd400afab8bbe9a。25 份方案按绑定、物理行及车道逐一对齐，绑定检验、核查指标、检测对象由 25/25/23 变为 25/25/25。|
|Lite 重载|映射排序改变文档次序，三份摘要均漂移|边界固定按 pilot 文档顺序，术语遍历稳定排序。由四归档生成和直接重载交付目录 Lite 后重做边界、骨架、规则，摘要前缀同为 5ca8644b、615a628d、7ffa080f，预览及关系逐条一致。|

- 逐项对比全部 737 条路由。原 208 保底、271 上下文、258 排除，现 211、278、248。489 个单元有路由，唯一双命中 B287。除三条恢复为 R2，B075–077、351–352、363、403 由排除转接口参考。B113、118 保留 R3 和接口用途，B125 保留核心设备表。B269、300、327 纯流程图指引转 R4 无陈述。B089、100、105、129、142、348 仍排除。5.5 的 A067–069 均保底，依次为标题无陈述、浇筑前时点、表 3 六项，保护层非对称偏差、检查层级和备选方法回归通过。
- A047 去条号，A056 搭接方式、两项转引分开。A063 截面 1000 mm 与 50% 分离。A077 补整体弧形模板、整幅一次成形和禁止左右分幅。A080、083、087、118 增补错缝、振捣设备、振捣窗、定位和止水带。A101 保留台车定语和优先关系，A113 高差位置与语气分开。
- 表 8 主续保持关联。A119 新增入模温度、坍落度及墙低拱高、出料距离、振捣时间和换孔的压力与未出浓浆联合条件。拆模按不承载、强度达到 5 MPa 或设计要求、后方可拆模记录，未与禁令配对。三条养护 7、14、14 d 保留。A126 错台对象与 ±20 分开，A127 量值 20 与 mm 分开。A126 联合厚度判据、分阶段和车道抽样、阴性判据保持。
- B122 信息化功能与有条件的方量测量分开，B289 常用长度仍为参考，另记整体式模板和逐窗布料。B288 功能边带要求语气，不能证明实机状态。B291、298 分存宜加装和应配置。B333、338 保留喷淋养生及移动速度、距离、持续喷水时长。D089、091 的缺陷作为同句伴随，D101 返工处置与 D092 归因均限本案例待核，未向标准提升。
- [覆盖](../data/o2-recheck/coverage.json) 与索引显示预览由 20 单元 49 条增至 35 单元 96 条，关系由 19 种 221 条增至 20 种 339 条。仅为规则示例与候选支持记录，数量不能推算召回率或准确率。

## 复现与门禁

```powershell
$env:PYTHONUTF8 = '1'
python -m src.ontology.scope ../pearlside/runs/evidence_pipeline/evidence_five data/o2-v03-replay --as-of 2026-12-27T10:56:17.290895+00:00 --previous data/o2-rework
python -m pytest -q tests/test_o2_real.py tests/test_o2_units.py
python -m ruff check src/ontology/scope tests/test_o2_real.py tests/test_o2_units.py
```

22 项 O2 测试通过，Ruff 通过。包括四归档回放、落盘 Lite 单独重载、同类反例、空决策与临时回写保护、无表头续表的检验样例和错误父表拒绝。仅重跑指定四份解析，实际路径和摘要见 opened_archives，证据文件与上批逐字节相同。没有读取 DB63 或混合正文，没有运行全库、下游或真实签审。未核原图、OCR 和原标准现行性。无表头续表仅对已知父表且首格为序号的样例验证，复杂错位、非标准列表和全篇覆盖仍需复核。

专家待决包括 A069 断面间距原文、A101 范围并列、A126 方法冒号，A119、A122、B333/338 的不同养护场景，B291 和 B298 的配置差异，初支、防排水、仰拱填充、设备安全及参考附录的边界，铁路案例适用性、事件建模和因果处置采信。A 为 WARNING，B 为 FAILED，C、D 为 UNCHECKED，后三者仍仅限试跑。四份现行性 unknown。保留 unfrozen_input、expert_review_pending、trial_only_sources、no_holdout。实际非空留存隔离、人工回写和冻结后复用均未验收。
