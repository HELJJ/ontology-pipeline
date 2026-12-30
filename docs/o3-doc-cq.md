> 历史说明。此分支已移除规则出题及旧锁版命令，请使用 [O3 V1.0 复验说明](o3-codex-v1.md)。

# O3 文档驱动 CQ 开发交接

## 第四轮独立验收修复（基于 e67c270）

本轮仅诊断，以下旧章节按历史版本保留。230 的 /tmp/cory5.0oJZlZFI/archive 包含源码、O2 v0.8 送审包和锁定的 e67c270 诊断 checked.json（SHA256 ed91967a519e1cb54e162f2dae73d1672eccbbc572a78039d14c3873ce071e7f）。先生成再对照，无模型调用。独立分诊文件仅供事后比对。

- 发现规则识别条件后紧接操作动词的指令，以及分类引句与连续列表。机械化 6.2.1 的声明与各项罗马编号按 NFKC 校验顺序，答案保留原字形、一般包括、或、等。质量指南 6.2.2 和 7.2.11 保留清底对象、拆模防损、管线孔穿线铁丝和端头封堵。质量指南原件文字层核对零基页/块 8/4、11/14 和 7/2。机械化扫描页无文字层，已目视核对原件零基页 8 块 5–8 的引句与三类设备。
- final-diff.json 按 e67c270 **当时的顺序**列出 259 条 changes，按原件、解析哈希、单元和原跨度一一对应。26–43 的表 3 检测时机由紧邻、同表号、带检查时序的引句作为 inspection_timing 引证与答案限定，保留原单元格。83–94 的表 8、9 每组按所属单元只挂一次，组内两片原定位保留。其余 229 条比较字段未变。所有旧状态不变，prior_gaps 的 42 笔均在，无新增。additional 的 3 条均待审。合计 262 条（四源顺序 103、118、5、36），229 待审、27 阻断、6 歧义。
- ready_coverage 279 单元中 95 全块触及、31 部分、153 未触及。541 个跨度触及 228，未触及 313，图表 43 块不变。triage-after.json 对照验收 188 个单元，仅 U28、31、56、94 恢复，27 个 review 仍需业务裁定，6 个 upstream 仍受阻，其余 151 个上下文保留。命中不代表放行。
- 25 项真实测试。Ruff 0.17.8 从 151e37f 与当前提交分别导出全部跟踪 Python 文件和 pyproject.toml，基线配置、隔离 py310 均为交集 76、新增 0、消除 0。未改规则或无关旧文件。循环闭包改为单元内局部作用域。直接传字典代替私有快照现报 TypeError，仍先检查混入标签。
- 正式预检退出 2。四源审核、严格 manifest、同版本工作台发布与 O1 SQLite、O2 冻结和 config_set_version 均未就绪。图示、续表、外部标准等原依赖无新增授权。未测正式正向、O4 导入、碰撞、权限与回滚。未发布。

在 230 的 archive 内复验。verify.py 只作原件文字层及验收分诊对照，依赖原验收目录和既有 PyMuPDF 环境，扫描页按上述位置目视复查。

```sh
umask 077
mkdir replay && cp -r src scripts tests checked.json O2-review-v0.8.zip verify.py replay/ && cd replay
export O3_ARCHIVE=$PWD/O2-review-v0.8.zip O3_DATA=/code/ontology-pipeline/data/ontology-data O3_PRIOR=$PWD/checked.json
python3 -B -m unittest discover -s tests -p test_o3_real.py -v
python3 -B -m scripts.o3_audit "$O3_DATA" "$O3_ARCHIVE" final.json
python3 -B -m scripts.o3_regression checked.json final.json final-diff.json
python3 -B verify.py
sha256sum -c ../SHA256SUMS
python3 -B -m scripts.o3_preflight "$O3_DATA" --ledger "$O3_DATA/ledger.json" > preflight.json
test $? -eq 2
```

在本机仓库根目录用 Git Bash 重算 Ruff，compare.py 取自复验包，复制到新临时目录。按相对路径、规则、行列、消息作多重集差。

```sh
d=$(mktemp -d)
cp /path/to/compare.py "$d/"
for v in 151e37f HEAD; do
  mkdir "$d/$v"
  git archive "$v" '*.py' pyproject.toml | tar -xf - -C "$d/$v"
  (cd "$d/$v"
   python -m ruff check --no-cache --config ../151e37f/pyproject.toml --output-format=json --output-file="../$v.json" .
   python -m ruff check --no-cache --isolated --target-version py310 --output-format=json --output-file="../$v-iso.json" .)
done
(cd "$d" && python compare.py)
```

## 第三轮独立验收修复（基于 d4126e9）

230 隔离目录 /tmp/cory4.gM09NEOu。以下为四源离线诊断，后续章节是历史记录。未调用外部模型，未读取盲集，未修改审核或发布状态。按当前文档发现候选后再比对旧快照。final-diff.json 的 changes 按原序号列出前后完整证据与变化，additional 列出新增，prior_gaps 和 additional_gaps 分列存量与新增缺口。235 条逐项保留，47 条证据更新，其中 12 条旧序号 183–194 因续表失配转阻断。新增 24 条（18 待审，6 阻断）。原 19 笔缺口仍在，新增 23 笔（续表组 5、关联答案 12、图 5–9 引用 5、JTG F90 引用 1），合计 42 笔，组与答案分层计数。

|来源|候选|待 O2|依赖阻断|歧义|ready 各块均有命中 / 部分 / 未命中|
|---|---:|---:|---:|---:|---:|
|质量指南|101|92|9|0|38 / 8 / 13|
|4970|117|93|18|6|12 / 24 / 78|
|工序|5|5|0|0|5 / 0 / 21|
|案例|36|36|0|0|36 / 0 / 44|

final.json 的 ready_coverage 按单元、原块跨度、候选 ID、状态、缺因反查 279 单元的 541 个跨度。110 个 clause 单元中 39 个各块均命中、23 个部分命中、48 个未命中。命中包括上下文和已阻断候选，不代表整段语义覆盖。范围外、标题路径不足、无支持谓词、未绑定图题等见 parts.reason。例如质量指南 6.2.2、7.2.11 仍有未建模指令。补充发现规则处理逗号后约束、范围、从属项和图表引用。核对质量指南 6.2.10 的 HRB400 及 20、500、250、300 mm，7.2.1 的 9–12 m 与黄土或曲线半径小于 1200 m 时的 9 m 限制，7.2.2 的 10 mm、2 m，7.2.10 的两侧 1.0 m 与同侧 0.5 m，保留条件和原文。与旧第 162 条分列。

media_inventory 按源版本记录 14 个图块及 29 个表块。12 个附着图题可定位，质量指南图 4、图 5 游离，禁止按相邻位置配图。8 条图依赖均阻断，仅可查题注、引用和位置。表块中 23 个 ready 对应 21 个表单元，另 6 块未准入。跨页检查页序、边界、归属、重复表头、行序及与合并结果的一致性。质量指南表 8、9 通过，表 10 与 4970 表 A.1–A.4 无可靠闭合，须先完成上游跨页复核。

在 230 的本次源码 archive 目录执行以下命令。新建私有子目录以避免覆盖旧件。checked.json 为固定 SHA 的 d4126e9 诊断，O2 压缩包为原送审输入，均仅留 230。

```sh
umask 077
mkdir replay && cp -r src scripts tests checked.json O2-review-v0.8.zip replay/ && cd replay
export O3_ARCHIVE=$PWD/O2-review-v0.8.zip O3_DATA=/code/ontology-pipeline/data/ontology-data O3_PRIOR=$PWD/checked.json
python3 -B -m unittest discover -s tests -p test_o3_real.py -v
python3 -B -m scripts.o3_audit "$O3_DATA" "$O3_ARCHIVE" final.json
python3 -B -m scripts.o3_regression checked.json final.json final-diff.json
sha256sum -c ../SHA256SUMS
python3 -B -m scripts.o3_preflight "$O3_DATA" --ledger "$O3_DATA/ledger.json" > preflight.json
test $? -eq 2
```

23 项真实回归通过。预检退出 2，正式产物为零。四源均缺当前严格 O1 审核、manifest 和有效登记绑定，仍需正式工作台根、v2 SQLite 和发布记录、基准格式与结果版本一致性复核、O2 冻结词典及统一 config_set_version。外部标准依赖未扩检，不断言全库缺失。图意、未准入续表、正式正向出题、O4 联调、发布冲突、权限及回滚未验证。

## 第二轮独立验收修复（基于 59c07b0）

下文旧轮次数据保留作基线。本轮见 230 的 /tmp/cory3.FGJS1KKi，验收意见来自 /tmp/opah2.tXDrVtdU/run/acceptance-59c07b0.md。正式仍阻断，仅用四份当前真实解析及同一历史送审包做隔离诊断，无模型调用。先独立运行 discover，再单独读取锁定 SHA 的上版诊断作比对。checked-changes.json 按原件 SHA、结果 SHA、单元 ID、原始跨度逐一对应，包含旧序号、完整前后题答、引证、去向及缺口。235 项无漏项、无新增替换，证据全部更新，31 项题型变化，26 项预期答案字段变化，9 项转阻断。

|四源顺序|候选|待 O2 复审|依赖阻断|同问待裁|
|---|---:|---:|---:|---:|
|质量指南|94|85|9|0|
|4970 机械化指南|100|94|0|6|
|工序|5|5|0|0|
|事故案例|36|36|0|0|
|合计|235|220|9|6|

- 原 #133、135、139、140、144、147、149、152、153、158、161、163、169、171、172、175、177、180、181 取同一 ready 单元的完整子列表，逐项存跨度、块和父序号。80 条正文加 1 个子标题，#163 含 3 项从属条目。#135、161、171、180 跨页。缺项、结构断裂、非同版或无终止证据进缺口。#157 切掉粘连的下一小标题，#165 拆分同块两项并留存兄弟项，#196 改问时机。
- #6、7、11、44、75、98 的数字均为引用编号。#98 定位同源 6.3.7 表 6 完整原表，不推断合并格对应行别。其余五题因缺标准正文或图示阻断。#58、59、70、71 互引频率、方法邻格并保留附录 D 关联，四题均因检查依据未核阻断。标准的第二跳仅限授权文件名；同文图表使用同版 ready 块，缺图不跨用隔离材料。13 条数值题保留量纲、比较或范围及原句条件，含 #145 否定语气，#138 系数无量纲。
- 正式与诊断共用 chapter，按已验哈希的 structured_content 和 M6 section_path 绑定章节坐标。复核 #147、148、200–235 共 38 条标题依赖及 #195、199 分节。标题仅提供上下文。#100–105 两组三行同问同答各保留三个位置和互指 ID，适用类型均源于同一合并格，不分配独立类型。设备类型、附录工况表题加入依赖。当前表格 885 格中 204 格有跨度交集，不能据此认定全列覆盖。
- checked.json 的 current_gaps 有 19 笔，含 9 道题的 14 笔依赖问题（10 次未决引用及 4 次检查依据未核），4 个缺 section_path 的独立单元和表 A.2 一笔覆盖待核。该表当前仅到序号 3，未引用未准入续表。歧义六题另列。不得将待复审数量当成合格数。
- 正式门禁补查原文隐含转引。reference 需 reference_body 原文和对应标准；明确时效另需 currency_as_of 判定日、有效日期范围和原文对该标准明确表述“现行”或“已被替代”。validate_o4 要求非空草案和独立摘要绑定的 config，按原绑定复核问题、答案、坐标、依赖及重算五维键。真实四源仍无合法 O1 工作台、严格放行或冻结 O2，未测正式正向、真实五维同键、升降版、时效正例、O4 导入及查询。无新专家评分或原件逐页复审。

### 本轮复现

在 230 新建权限 0700 的独立目录，解出该提交代码，并将同一授权包与上版 verified.json（SHA 见旧轮次）复制到该目录。输出文件不得已存在。18 项通过，预检返回 2。

    umask 077
    export O3_ARCHIVE="$PWD/O2-review-v0.8.zip" O3_PRIOR="$PWD/verified.json"
    export O3_DATA=/code/ontology-pipeline/data/ontology-data
    python3 -B -m scripts.o3_preflight "$O3_DATA" --ledger "$O3_DATA/ledger.json" || test $? = 2
    python3 -B -m unittest discover -s tests -p test_o3_real.py -v
    python3 -B -m scripts.o3_audit "$O3_DATA" "$O3_ARCHIVE" checked.json
    python3 -B -m scripts.o3_regression "$O3_PRIOR" checked.json checked-changes.json
    sha256sum checked.json checked-changes.json

checked.json 为 696eaf9362e96bc9a42ebfa3fa8471928faeec020eadf2dbe8ed718e75c78d88，checked-changes.json 为 6c2c4642053712fea00ddd834118f9be58f8e485380a13fb57d277014ec59c68。含原文的诊断文件仅留 230 私有目录。

## 基线和差距

2026-12-29 从 HELJJ/ontology-pipeline fetch 后，远端 samod-8546-integration 位于 204c4370407a759656f5fa543a74c5bf7b2e471b。git merge-base --is-ancestor 151e37f 204c437 返回 1，共同祖先 b607c79。远端当时没有包含迁移的分支。经协调者授权，本分支直接从本地 storage-phase3-cutover 的 151e37fb0b21470231d404e92298b1bb3c9521a1 创建。git merge-base --is-ancestor 6bf9e6a5274906ff82592edc85fdaf8268b7038c 151e37f 返回 0。未合并 SAMOD。推送前检查了相对远端的 65 个本地提交，300 个新增历史 blob，未见原件、台账、数据库、数据包或密钥。存储交接文档含既有内部路径。

定稿依据为 2026-12-29 stage3a-decisions 与 o4-v1-baseline。该存储树无所指的 docs/reviews/O1-O9-v1-implementation-review.md，未据此猜测附录字段。只读核对 204c437 的 O3-two-round-diagnosis、O3-v4-offline-fix-report、O3-round4-report、O3-samod-5cq-report。v1、v2、v3 补跑合并、v4 分别为 14、12、8、13 / 20，未达到 16 / 20。五题是定向选样，禁止类不足。原 src/ontology/cq 处理器以授权摘录生成 Questions，未提供五维绑定、完整依赖证据与扩检覆盖。保留旧路径供历史回归，新接口不调用旧模型、向量服务或任何外部 API。下列定位数不代表业务题质量。

## 2026-12-29 独立验收修复复测

修复起点 2f0c390，独立验收记录位于 230 的 /tmp/opah.aavBfeuT/git/acceptance.md。仅在 /tmp/cory.SkB50m0w 运行。未修改审核记录或上游，未调用大模型、向量库、线上服务或读取盲题。仅使用四个原件及其实际解析和许可的 O2 包，不再扩查其他 127 个题名或其他文档。硬性结论为 **四源正式准入阻断，未产出 O4 可用题**。235 条当前候选和 100 条历史定位分别记录，二者不能相加。当前出题使用确定性规则，不依赖旧题或旧绑定。没有经过专家逐题语义核查，不能计算 16 / 20 门槛。

|来源|O2 → 当前解析前缀|M6 总数 / ready / 来源跨度|旧证据 / 绑定|当前候选 / 涉及单元|待修|
|---|---|---|---|---|---|
|公路隧道二次衬砌施工质量控制指南.pdf|18b563eceed5 → 91f55bed127e|145 / 59 / 76|132 / 66|94 / 39|repair，boundary，需复检；旧版豁免不可继承|
|4970-2024-公路隧道机械化施工技术指南.pdf|19b693dccadb → 6a80262fddef|258 / 114 / 359|440 / 34|100 / 28|repair，边界、续表和章节层级，需复检；6 条同问歧义|
|钻爆法相关工序.docx|813dc200d683 → 94c7af0ea653|35 / 26 / 26|60 / 0|5 / 5|docx，未分页、章节父节点；仅作工序说明|
|钻爆法隧道施工二次衬砌典型事故案例.docx|66c345834da4 → 1ea17b6f21ce|105 / 80 / 80|105 / 0|36 / 36|docx，未分页；16 条风险、20 条整改，仅限案例待核|

四源 M6 共 543 个单元。ready 分项相加为 **279**，验收文档总数 285 有误。对 541 个非空来源跨度核对原件 SHA、当前结果 SHA、页块路径、物理页或 DOCX 解析页、bbox 和单元字符跨度。不能据此宣称原件语义已核准。两份 DOCX 有当前解析，旧包使用不同 Docling 结果，当前 runs 找不到该旧版本，旧绑定为 0，旧流程只转写 bindings 导致无题。现由 discover 直接读取当前 ready 的章节、条文、正文与表格，在正文和依赖上记录原始跨度。历史 100 条在当前库中 77 条唯一命中 ready、7 条唯一命中 review、16 条不唯一，全部禁止自动重绑。

### 逐项处理和边界

- 产题与重问。src/ontology/o3_discovery.py 以当前单元独立发现条文、禁令、限值、表格、资料性附录、工序、案例风险及整改候选。正式路径只对 O1 材料发现未覆盖内容，候选须经 O2 核定后升版重算。隔离诊断可用未准入的 ready 单元，永不进入建模集。100 条历史定位只在 historical_drafts 中，以功能和载荷区分原同问的台车两分支，共 100 个不同问句。572 个历史 PDF 块可定位，699 条旧证据未引用。现行性均 unknown。
- 表格与附录。保留完整单元和原块，不预删备注、脚注。按 rowspan 和 colspan 还原逻辑列位置，主引、依赖、扩检表与注释地址分别统计。附录 A 取真实设备名称列和两级作业线，不把“主要机械”当设备，不把资料性配置当强制要求。12 条资料性候选；同文重复的表 6 配置有 6 条标记 ambiguous_question，不补造工况。当前 21 张表 885 物理格中 202 格与候选或上下文跨度相交。旧 29 表 1581 格中 30 格与主引相交，1551 格未引，2 张有脚注。独立验证脚注命中不连带覆盖其它格。无真实备注列正例，交集不等于语义覆盖。
- 防误拦。只对实体、词典和问题目标检查粒度，保留完整原文。先识别标准编号和已见钢筋牌号。JTG/T 3660 两处、JGJ 107 一处和全部 100 条旧原句通过回归。真实公司名称和设备“50型(柴、电)”与标准同列仍拦截。
- 检索。五处标准引用按当前文献题名及另外三份授权题名查找，均 not_in_seeds 后 search_incomplete，未断言全库缺失。四源旧证据内还复测跨文命中、缺池和完整 737 条集合的无共现分支。正式路径读取同一 publication 快照的登记、严格清单、隔离队列，检索 source_text 和原块 content、captions、footnotes、notes，结束复验整代与审核材料。只有无隔离、登记和单元集合完整时才可能返回 not_found_in_corpus，仅指指定快照和检索词无字面命中。检索不能授予依赖资格。
- 隔离。建模配置仅接受独立 owner 私有目录 modeling 下唯一指定文件 o3.json，不遍历其它文件，拒绝链接、可写或多硬链接文件、非独立批准摘要及混入标签。真实送审包摘要元数据含隔离标签，实际触发整批拒绝，未打开其引用。只处理上游已物理分开的建模集，O3 不拆读混合题库。部署须用无盲集读取权限的独立账号和挂载，应用层路径限制不替代系统 ACL。
- 正式依赖与 O4 分流。正式 cqs 仅含可供 O4 建模的 draft，碰撞或同问移入 adjudication，未决、缺口、未覆盖单元、漏题候选分别记录。validate_o4 复查版本、摘要、五维键、题型、单元与引文坐标，拒收诊断数据。碰撞全保留，原文不一致保守标冲突。无冻结词典，未伪造同键正例、版本批准或 O4 联调结果。

## 正式接口和仍需提供的输入

1. 先由 M6/M7 对上述问题完成重解析和质检，恢复真实章节、跨页表头、备注注释及坐标，按当前 SHA 重走审核。四份 registry 与 CQ 现均 review，当前批次审核事件、CQ released、严格本体清单均为 0。151e37f 的 storage/indexer 仅收 baseline，runtime 仅收 PDF。两 repair 需合规 baseline 重建或上游扩充契约，DOCX 还需上游支持对应解析格式、未经分页的证据和 O1 审核。不能改标签冒充 baseline。
2. 由工作台维护者提供同源、已发布的 Phase 3 workbench-* 根及其 ontology-data，明确 WB_PHASE3_ROOT、ONTOLOGY_DATA_ROOT 和 STORAGE_READ_MODE=v2。现有数据根缺 phase3.json、publication.json、审核 SQLite，ledger.json 不是审核库。未切入其它镜像。真实 v2 应使用 ontology-data/operations/workbench.sqlite。预检只诊断绑定，未替代 read_release；本次未运行合法正向 read_release。
3. O2 按四源新 SHA 和 O1 单元坐标重建证据、范围和词典，由专家核定。O2-review-v0.8.zip 的 scope、skeleton、extraction_rules 均 draft，缺 elem_id 和正式归一化配置。由独立发布流程产生同版整组不可变快照及批准摘要，按版本目录切换回退，O3 不写台账或代签。每版 modeling/o3.json 用 o3.canonical(config) 的 UTF-8 字节、无 BOM 或末尾换行，文件 0400，目录 0700 或 0500。批准 SHA-256 必须来自外部受控台账，不能由请求自签。调用 src.ontology.o3.build(ledger, modeling目录, approved_digest=批准摘要, root=本体数据根)，返回内存草案，不发布。
4. 适配字段沿用 dataset=modeling、review_status=frozen、config_set_version 和 versions 的 O2/O3/O4 等值。dictionary 按 object、metric、role、dimension、value、qualifier 六类和表面词检索。每项须 kind、label、elem_id、status=approved、level=concept，同名多 ID 或一 ID 多义阻断。sources 按原件 SHA 索引，含 filename、result_sha256、version（真实 O1 审核版本）、currency，seed_documents 定义种子；其余获准来源为本地扩检池。
5. bindings 需 id、document_sha256、source_version、unit_id、span、raw、status=approved、subject、parameter_or_action、value_role、conditions（维值对）、qualifiers、modality、exception、inspection 和 dependencies。适用范围须 scope 或明确 scope_status=not_applicable。每项依赖需 kind、value、terms、document_sha256、result_sha256、unit_id、span、quote，工况还需 dimension。注释用 annotation 三元组（块序号、字段、注序号）。inspection 明确 raw，转引通过 reference 指向另一文件的 standard_code，禁止同文自证。非 unknown 时效需 currency_evidence 所指单元、currency 依赖中对应的 subject_sha256、subject_result、标准编号及引文内 ISO 有效日期 valid_from 与 valid_until。未证转待定。
6. 获得上述真实产物后，另行复验五维碰撞、冻结组升降版、同源工作台正向读取、O4 消费和独立业务题质。既有工作台与 O2 均未修改。

## 230 复现

在新的私有目录检出本分支，拷贝已授权的 O2-review-v0.8.zip，SHA-256 为 a46083b0568369bc8292e4f83b17c94dcc5bcaed3f70e95a9b175491341e05e6。输出文件必须不存在。已有隔离目录 /tmp/cory.SkB50m0w 中可查看 tests.log、preflight.json 和 verified.json。

    umask 077
    export O3_ARCHIVE="$PWD/O2-review-v0.8.zip"
    export O3_DATA=/code/ontology-pipeline/data/ontology-data
    python3 -B -m scripts.o3_preflight "$O3_DATA" --ledger "$O3_DATA/ledger.json"
    # 当前根预期退出 2
    python3 -B -m unittest discover -s tests -p test_o3_real.py -v
    python3 -B -m scripts.o3_audit "$O3_DATA" "$O3_ARCHIVE" replay.json
    sha256sum replay.json

13 项通过，两次诊断逐字节相同，SHA-256 a802ed645398bf694b92d12c8291ed6cf59450191498ead34b119684df85e60c。环境变量和输入路径进入预检结果，另设根或 v2 环境会改变摘要。诊断输出只在 230 私有目录保留。
