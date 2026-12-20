# M7 语义质量闸门设计与离线验收

基线为 19752f9。旧 [M7 说明](M7.md) 仍适用于原始 Document 检查。现在流水线对 structured.json 同时执行语义闸门，读取端按用途独立验收。所有“放行”只指允许读取相应 M6 单元，未写入术语库、索引或 CQ 库。

## 用法

在工作树根目录运行。沿用 M6_SEMANTIC.md 的两份授权 M2 结果和独立回执，M1 只扫描 E:\ontology\知识库文档。这里复用相邻集成工作树的 Python 环境和基准工作树的本地解析包。

~~~powershell
$env:PYTHONUTF8='1'
$py='../feat-integration/.venv/Scripts/python.exe'
$env:M5_BENCHMARK=(Resolve-Path ../parser-benchmark/data/benchmark).Path
foreach ($mode in 'legacy','v2') {
    & $py -m scripts.run_step1_parse offline --cleaner-mode $mode
    if ($LASTEXITCODE) { throw $mode }
}
& $py -m unittest discover -s tests -v
& ../feat-integration/.venv/Scripts/ruff.exe check .
& ../feat-integration/.venv/Scripts/ruff.exe format --check .
~~~

在 data/acceptance 下共用 m3，legacy 的 m5 至 m7 位于根下，V2 位于 v2 下，各自的 offline.json 包含用途结论和数量。以下示例对标准单独复验，输出到独立目录。

~~~powershell
$key='c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33'
& $py -m src.step1_ingest.processing.quality_checker "data/acceptance/v2/m6/$key/structured.json" --doc-dir "data/acceptance/m3/$key" --output-dir "data/outputs/m7/v2/$key" --cleaner-mode v2 --purpose cq
~~~

CLI 默认从同目录取 semantic_units.json，可传 --semantic-units。--purpose 可选 terms、rag、cq，放行返回 0，阻断返回 1，待审返回 2。未指定用途时，文档失败或高风险返回 1，单一用途无可读内容不影响其他用途。流水线执行成功不能代替用途判定。M4/M5 单文件检查仍可独立使用。无法解析 Document 时只有原有 FAILED 报告，禁止读取。

~~~python
from src.step1_ingest.processing.semantic_units import read_units

units = read_units(m6_dir, m7_dir / "quality_report.json", "rag")
~~~

传入 Path。标准布局自动发现 m3，其他位置用 doc_dir 指向对应的 M3 摘要目录。读取时重验归档、重跑清洗和分组，并核对整份报告、模式、文档和语义旁文件。错配、失效或缺证据抛异常。用途未放行返回空列表，调用方应查阅 reasons。旧版无模式 M6 配旧报告时也须从真实归档复算，按 legacy、v2 顺序匹配完整结构，旧字段须全部相符。两种清洗结果完全相同时，旧文件无法证明历史模式。新流水线在 M6 旁文件和报告同时绑定模式，跨模式传入同一标准的报告也会被拒绝。

## 判定与追溯

- quality_report.json 保留原 status、counts、issues 和 source_verified。gate.version 为 1.0，document_digest、semantic_digest 为规范化 JSON 摘要。gate.raw 收录原 M7 事件、重放 M5 的小数间距记录、M6 接续及单元待核原因、M7 新发现。计数含已核清的提示。detail 保留上游事件和规则，locations 提供原块摘要、零基页块、框和路径。片段位置以 detail.evidence 为准。文档级错误可无块位置。
- 分文档、分模式聚合，groups.members 为 raw 的零基下标。按问题类别和有序来源定位，合并同一块的小数提示、同一页上游邻文集合、同一缺失父节的后代及同一接续两端。只有唯一对应的续表才附加单元待核原因。不同片段、不同目标、共享一端的跳页不按相似文字或邻近页合并。组取最高风险，保留所有成员、位置、单元及用途并集。raw_count、group_count、risk_counts 分别为原始数、组数和组级分布。
- 高风险阻断。归档缺失、证据失败、重建不符及来源覆盖异常影响全篇。完整投影比对包括来源片段、公式、跨度、章节链、转页关系、术语及定义和读取串。另用 M4 原始块按同一组重绘，统一空白、范围号、平方米和立方米及单位后文献上标，核全文、数字和单位符号序列、否定和条件词序列。文字失真、空单元、定义不完整阻断关联用途。
- 中风险待审。父节缺失、接续未证实、条件或数值尾部悬空、未解的小数间距等保留复核依据。无配对转页标记影响全篇。低风险仅提示，包括版面异常、已验证接续、已隔离邻文。汇总全篇风险前先按用途匹配，任一关联中高风险均停止该用途整批读取。
- gate.purposes 下每项提供 decision、reasons、关联中高风险 groups、候选单元 scope 和实放 released。terms 限明确术语，rag 含正文、摘要、术语、条款、表和规范性引用，cq 排除单独的规范性引用。只释放 ready，零个可用单元以 no_ready_units 阻断。checked_units 是命中各检查模式的单元数，英文和表标签也能命中数值单位模式。

## 双模式验收

|文档与模式|旧 WARNING|原始 → 聚合|术语摸底|RAG|CQ|
|---|---:|---:|---|---|---|
|隧洞施工论文 legacy|23|42 → 25|阻断 0|放行 35|放行 35|
|隧洞施工论文 v2|14|43 → 25|阻断 0|放行 35|放行 35|
|矿用炮孔钻机标准 legacy|12|19 → 12|放行 9|放行 114|放行 82|
|矿用炮孔钻机标准 v2|12|19 → 12|放行 9|放行 114|放行 82|

全部聚合组为低风险。V2 修复部分小数空白，M5 仍保留处理依据。论文没有完整定义型术语。物理页 3 块 18 指向页 4 块 3 的邻文冲突与指向块 9 的复接分别留组，78、84 页双向核验，11 块邻文未放行。两处印刷跳页不合并。标准页 5 块 17 与页 6 块 1 的续表有三条记录归一，核对重复表头和 1 至 25 行。3.5 定义跨页仍在同一术语。

复跑 M6 的真实读取断言，包括论文 0.3 m/s、100～200 m、面积范围，标准功率分档与灭火介质质量、井下不得直接排放和净化要求、露天区别、85 dB(A) 条件、250 mm 与双人要求及停机单人例外。两文分别有 33、108 个单元命中数字或单位模式，20、79 个命中否定或条件模式。抽查未发现这些内容被误拦或截断。交叉使用两种模式、缺旁文件、不给归档均未放行。

## 真实扩样与边界

复用 physical_samples 的 M1 清单和物理版面实包，双模式清洗、分组，调用 inspect_units 检查。没有独立 M3 归档，source_unchecked 阻断三用途，未伪造通过凭证。

|样本|页 / 块|legacy 原始 / v2 原始 → 组|高 / 中 / 低|核查|
|---|---|---|---|---|
|S02 双栏论文|6 / 137|75 / 76 → 34|13 / 14 / 7|末页孤立上接，3.2 至 3.5 的缺父节分四组，V2 页 4 块 11 小数提示与待审合并取中|
|S04 地方标准|16 / 163|17 / 17 → 8|2 / 4 / 2|表 8、9 有接续依据，表 10 待审，封面分类号被当正文导致两项父节待审，存在误拦|
|S05 扫描标准|16 / 185|20 / 20 → 10|5 / 4 / 1|两处续表各自待审，未跨表合并|
|S06 技术报告|12 / 107|13 / 13 → 5|1 / 3 / 1|5.1、5.2 缺父节分组，枢纽段接续保留|

没有仅中风险且归档齐全的实包，未验证最终 review 的 CLI 返回 2。扩样还出现空页或空片段，可能源于封面或扫描件。没有逐字 OCR 金标，无法识别解析前就已丢失的否定词、错字或单位，空白归一可能掩盖数字间隔问题。复杂跨表、多重跳转、非显式定义仍需人工核对。以上仅为给定版本的文本完整性验收。
