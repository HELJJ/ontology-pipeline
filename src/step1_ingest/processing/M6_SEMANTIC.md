# M6 语义单元使用与离线验收

基线为 feat/cleaner-v2 的 e650699。M6 CLI 继续输出 Document 1.0 的 structured.json 和原 structure_review.json，另写 semantic_units.json。旧 build_structure、analyze 和 M7 输入保持原样。语义分组只在旁文件中发生，原块、原始页码候选、公式和上游冲突均保留。

## 运行与读取

在工作树根目录用项目虚拟环境执行。离线集成入口依赖已有授权原件、M2 目录和独立回执。以下复制仅适用于本树还没有本地验收数据的情况。

~~~powershell
$py = '.venv/Scripts/python.exe'
$env:PYTHONUTF8 = '1'
if (!(Test-Path data/acceptance)) {
    New-Item -ItemType Directory data/acceptance
    Copy-Item ../feat-integration/data/acceptance/*.receipt.json data/acceptance/
}
if (!(Test-Path data/parsed/mineru)) { Copy-Item -Recurse ../feat-integration/data/parsed/mineru data/parsed/ }
& $py -m scripts.run_step1_parse offline --cleaner-mode v2
if ($LASTEXITCODE) { throw 'v2 failed' }
& $py -m scripts.run_step1_parse offline --cleaner-mode legacy
if ($LASTEXITCODE) { throw 'legacy failed' }
~~~

两次运行可交换顺序。M1 至 M4 与回执共用。两种清洗都从同一份 M4 重新开始，M6 和 M7 仅读本模式的上一步产物。显式 --cleaner-mode 优先，省略时读取项目 cleaner.mode，默认 legacy。每次离线运行均复核原件摘要、回执与 ZIP，只重写对应模式的下游产物。汇总含 cleaner_mode 和各文档的 rag_units。

|清洗模式|M5 至 M7 目录|离线汇总|
|---|---|---|
|legacy|data/acceptance/m5、m6、m7|data/acceptance/offline.json|
|v2|data/acceptance/v2/m5、m6、m7|data/acceptance/v2/offline.json|

升级前的平铺 V2 可由 cleaning_log.json 的 cleaner_version 识别，未自动搬迁。若需保留旧 V2，先备份旧平铺结果。旧结构层缺少 semantic_units.json 时请重跑对应模式。单独从已有清洗结果重建时可运行以下命令。须逐份分目录，任一步非零退出都停止读取，多个文件不保证原子更新。

~~~powershell
$mode = 'v2'
$root = if ($mode -eq 'legacy') { 'data/acceptance' } else { 'data/acceptance/v2' }
Get-ChildItem "$root/m5/*/cleaned.json" | ForEach-Object {
    $key = $_.Directory.Name
    $out = "data/outputs/review/$mode/$key"
    & $py -m src.step1_ingest.processing.structure_builder $_.FullName --output-dir "$out/m6"
    if ($LASTEXITCODE) { throw $key }
    & $py -m src.step1_ingest.processing.quality_checker "$out/m6/structured.json" --doc-dir "data/acceptance/m3/$key" --output-dir "$out/m7"
    if ($LASTEXITCODE) { throw $key }
}
~~~

~~~python
from pathlib import Path
from src.step1_ingest.processing.semantic_units import read_units

root = Path("data/acceptance/v2")  # legacy 使用 data/acceptance
for m6 in (root / "m6").iterdir():
    if not m6.is_dir():
        continue
    report = root / "m7" / m6.name / "quality_report.json"
    for purpose in ("terms", "rag", "cq"):
        for unit in read_units(m6, report, purpose):
            print(unit["id"], unit["number"], unit["text"])
            print([(s["physical_page"], s["block"]) for s in unit["sources"]])
~~~

- 只将 read_units 返回的单元作为候选输入。terms 取有编号、双语名称及完整定义的组，term.names 保留别名。rag 取摘要、正文、条款、术语、表和规范性引用。cq 排除规范性引用。建议整单元及 sources 一起传递，列表保留换行，不把标题另拼一次，避免拆掉条件、例外和表注。此处没有写向量库或调用模型。
- 读取要求同源 M7 已核源、状态 PASS 或 WARNING、原件及结果摘要与页块数一致，且从 structured.json 重算的语义产物与旁文件相等。还会重算本地告警，逐条核对报告的证据、顺序、计数和状态。仅排除本地未传档案目录而产生的 source_unchecked，已保存的 M7 仍必须核源。若两份输出及告警完全相同，报告本身无法区分模式，须按上述目录配套使用。依赖可信的本地 M7 报告，无法抵御整套产物同时遭替换。WARNING 仍须查看具体告警。build_semantic_units(doc) 用于离线审计，直接遍历全部 units 会读到隔离内容。
- 版本 1.0 中 order 从 0 起，按首个来源排列，跨栏与转页沿用 M6 分区后的来源顺序。id 取原件摘要、结果摘要及有序块路径合并后的 SHA-256。同一解析结果且来源序列相同时跨清洗模式稳定，换 ZIP 或调整分组可能换 ID。section、section_path 指向原章节块，number 为最近编号，role 在语义层统一术语归属。标题和元数据等为 excluded，邻文及不确定单元为 review，原因在 review_reasons。
- sources.block 是 M4、M5、M6 共同的块路径。physical_page 从 1 起，evidence 的页块下标从 0 起。printed 是建议值，pages.candidates 保留原候选及依据，未获支持的数字不补写。source_text 是带题注、脚注和逻辑表头的拼读串，span 是此串的 Unicode 码点半开区间。text 是供消费的展示串，含范围、小数、型号、面积及引用上标处理。不要用 span 切 text。逐字原证回查 M4，同一来源的 formulas 保留片段路径及表内 HTML 偏移。HTML 和公式按数据处理，界面展示应转义。
- relations 以 previous/current 指向块，decision 为 join（接续或续表）、group（编号上下文或同号表）、review（不得据此跨块接续）。confidence 是规则等级，reasons 给出依据。原 M6 候选状态另保留。接续要求同区同节且版面和文本相符，列表项分行。转页还校验双向标记和候选页码。冲突进入邻文时，只有另获独立印证的转页才恢复前半句。表仅在同号、有续字、单表头一致、行号连续且行结构简单时去重。邻接同节的表号引用带入表内。低置信度章节、无配对上接、缺定义或不确定接续隔离。

## 实测

在 553f418 上复现了两项旧测试失败。test_saved_quality 固定按 legacy 断言论文有 23 条告警，V2 实际有 14 条。test_downstream 假定清洗前后质量报告相同，论文从 M4 的 22 条变为 V2 的 13 条。逐项对照后发现差异恰好是以下 9 处 decimal_spacing，下列页码取物理页，块号从零起算。

- 第 1 页块 7、14、15，第 2 页块 5、11、23，第 4 页块 3、6、11。每处均有已应用的小数空格修复。第 1 页块 11、第 2 页块 12 和第 4 页块 12 的小数空格告警仍在。
- 回归依照两份清洗日志识别模式，并从 M4 重放比对完整清洗结果、日志和结构。legacy 两份及 V2 标准仍要求清洗前后的整个报告相同。仅论文 V2 从原始报告扣除上述 9 条并核对每条变更依据。两种模式的结构阶段都只为论文增加一条 possible_neighbor，核对全部 11 块位置。保存的 M7 与核源重算报告必须完全一致。
- 两项失败源于旧测试依赖。另复现两个产品问题，先前两种模式互相覆盖，同一 ZIP 的不同告警报告还可交叉读取。现已隔离输出目录，并用实件回归断言第二次运行不改第一份下游文件、V2 论文拒绝误配 legacy 报告。

~~~powershell
$env:M5_BENCHMARK = '../parser-benchmark/data/benchmark'
& $py -m scripts.review_semantic_samples $env:M5_BENCHMARK data/acceptance
& $py -m unittest discover -s tests -v
& $py -m ruff check .
& $py -m ruff format --check .
~~~

逐种保存状态运行上述全量 unittest 和两项 Ruff。未设置覆盖验收目录的环境变量。每次均加载真实扩样。只保存某一模式时，另一模式的流水线也会在测试的临时目录独立运行。

|磁盘上的 M5 至 M7|通过|失败 / 错误 / 跳过|Ruff 检查及格式|
|---|---:|---|---|
|修复前已保存的平铺 V2|32|0 / 0 / 0|通过|
|仅 V2 子目录|32|0 / 0 / 0|通过|
|先 V2 后 legacy，二者共存|32|0 / 0 / 0|通过|
|先 legacy 后 V2，二者共存|32|0 / 0 / 0|通过|
|仅 legacy|32|0 / 0 / 0|通过|

比较每种模式下的 12 个 M5 至 M7 JSON 文件，交替重跑前后同模式各文件的 SHA-256 均一致。V2 新目录与修复前保存的平铺 V2 文件也逐一相同。汇总含耗时，不参与字节比较。

以 feat-integration 的 .cache/review417 为复核索引，使用本树重跑的真实 M4、M5、M6、M7 和读取接口验收。两种清洗模式各为 17 页、417 块、42 个公式，所有块各映射一次，逐个比对公式和块证据。每模式每份文件两次 CLI 语义输出字节相同，跨模式 ID 序列相同，论文的清洗串不同。

|材料|页 / 块 / 公式|terms / rag / cq|隔离 / 排除单元|M7 告警 legacy / v2|
|---|---|---|---|---|
|超长隧洞论文|4 / 93 / 23|0 / 35 / 35|11 / 38|23 / 14|
|矿用炮孔钻机标准|13 / 324 / 19|9 / 114 / 82|0 / 72|12 / 12|

- 论文实际读取不含 11 块邻文（含表）、上接和下转。物理页 3 块 18 到页 4 块 3 原冲突仍列 review，改由页 4 块 9 接成围岩变形。7 条接续逐组检查来源和文字，另 6 处为支洞、投标、AVH.160.132.4.10、100～200 m、掘进的关键、和工程实践。检查最小风速不小于 0.3 m/s，82、43 m² 和 94.95～113.53、51.76～59.81 m²，165 m 后的文献引用，Q4 的 1.5 和 Q5 表注 1.0 m。页码建议为空、77、78、84。
- 标准 3 处同句为噪声检测、行车制动器和人为启动，另有 2 处跨页列表、ISO 7096:1982 和 1 张续表。危险表仅一个表头，序号 1 至 25 按顺序各一次。术语 9/9，3.4 至 3.6 各两个名称，3.5 含下一页定义。页码为封面空、I、1 至 10、末页空，540 未入选。
- 逐项断言标准读取串。5.12.2 的额定功率 ≤50、>50 且 <200、≥200 kW，最低数量依次 1、1、2，介质质量下限 2、6、6 kg。井下内燃钻机不可直排且需净化，表内 CO ≤1 500×10⁻⁶、NOₓ ≤1 000×10⁻⁶，含 NO 占 90% 以上表注，与露天条件分开。司机室关闭门窗并开动空气调节与净化装置的 85 dB(A) 上限与 GB/T 13325 检测同读。炮孔直径不小于 250 mm 最少两名操作者，另核 6.4.5 维护双人要求及完全停机且启动开关无人能触及的单人例外。这些数值仅复核所给版本的转录，不作现行规范判定。

### 扩样与未解决项

额外 4 份 MinerU PDF 实包合计 50 页 592 块，复用 M1 摘要、物理版面和 ZIP 中的块，核对两个模式的分组和证据覆盖。无独立 M3 回执，未通过生产读取接口。Office 产物缺物理框，未虚构。

|样本|页 / 块|ready / review / excluded|抽查和限制|
|---|---|---|---|
|S02 双栏论文|6 / 137|26 / 42 / 58|防排水形式接续可读。末页仅上接 72 页，前页为 81，无对应下转，整页不入读取。上方可能有本篇英文摘要。误识标题“2 次进行”导致 3.2 至 3.5 缺父节，正确局部接续仍隔离。另有句号后显式接续待审。|
|S04 地方标准|16 / 163|61 / 2 / 82|3 组术语，表 8、9 合读。表 10 首列不能证实连续，隔离。|
|S05 扫描标准|16 / 185|52 / 4 / 96|厚度计与保持时间接续。两组续表未满足表头和序号条件。|
|S06 技术报告|12 / 107|54 / 9 / 43|枢纽段跨页接续。缺父节内容待核。|

未做全量字符、表格单元格或语义关系金标。多层表头保持原结构，图片须另查图源，条款内部缺失的列表线不推造。无导航的混排、多重转页、中文单语术语、复杂表及缺编号层级仍可能漏检或误分。规则没有推理阈值，也没有独立校验原件 OCR 的每个数字。结果仅支持受控验证，不能据此放行无人复核的批量入库。
