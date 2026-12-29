# O1 指南审核与独立复验

## 审核人

打开同包 index.html，点击页码核对原件。左栏是历史批准所涉旧版，右栏是待选的新候选。review.json 中 old、previous_repair、current 分别指旧基线、迁移修复版和重建候选。每份材料必须与 workbench 当前 source、result、run 和审核版本一致。中间试验生成的包无效。

1. 核对原件、封面标准号、版本效力、章节与阅读顺序。第 14 页表 10 的第 2 项前三列跨两行，右两列按行对齐。核对第 3 项冒号和 15 页续表，确认两页原列、单位、比较符和注脚。原来两个待审单元现合为一项，须独立决定。另核规范性引用、图题对应关系和依赖，图依赖不能确认时拒绝相关单元。规范性引用不进 CQ。114 仅有游离图题，不能确认为条文，应拒绝或留待新版本复核。
2. 55 项均无可继承的普通批准。核对引句、范围、条件、例外、引用和上下文，七项表格原文变化、两项续表底层块变化，其他项目也须逐项核验。只可按原件作出新决定。无法唯一定位或证据不全时拒绝或留待审。若需修改正文，停止审核并走新修复流程。
3. 经授权人员在现有工作台按基版及修订号选择候选，核验全文并完成整篇审核后，才可在同一工作台主机使用以下命令。没有授权时到此为止。所有决定均写入该工作台的 SQLite，必须使用实名 Windows 账号，禁止代填和批量执行。

在项目根用工作台 Python 执行。PowerShell 变量 $source 取自 review.json 的 source。先读状态，$token 取当前 token。$uid 和 $old 分别取所审项的 current、old。$basis 必须逐次填写本次核验依据及结论。每条命令单独执行，写入后使用返回的新 token，冲突时刷新并重新核查。下面列出可选命令，不构成授权。

~~~powershell
python -m scripts.o1 status $source
python -m scripts.o1 decide $source document identity --reason $basis --token $token
python -m scripts.o1 decide $source $uid reanchor --old-unit $old --reason $basis --token $token
python -m scripts.o1 decide $source $uid confirm --reason $basis --token $token
python -m scripts.o1 decide $source $uid reject --reason $basis --token $token
python -m scripts.o1 decide $source $uid revoke --reason $basis --token $token
~~~

identity 确认文档身份、时效和全文顺序。reanchor 只记录旧新证据对应，不产生批准。历史项确认前必须先重锚。新增单元直接单独决定。reject 排除，revoke 撤销当前决定，撤销后历史项需再次重锚。document 也可拒绝或撤销。历史覆盖未闭合、身份未核实、整篇未批准、CQ 未过或实际交集为空均不发布。异版修改、退回及无法证明的跨版关系保持阻断。本版不自动继承普通批准，不接受 overlay 修订或带豁免的当前审核头。

## 独立复验

使用全新私有 workbench-o1 前缀目录，将 230 数据根中授权的单份指南目录完整复制到其 ontology-data/docs 下。不得直接以生产目录、迁移根或带审核库的工作台运行以下隔离复验。安装与工作台一致的 Python 依赖，重点为 pymupdf、pydantic、filelock、pytest，Windows 另需工作台 API 依赖。设置 WB_PHASE3_ROOT 为该绝对路径，ONTOLOGY_DATA_ROOT 为其 ontology-data 子目录，STORAGE_READ_MODE 为 v2，O1_GUIDE_COPY 为复制的单份指南绝对路径。

~~~python
from pathlib import Path
import os
from src.storage.fs_utils import ROOT, read, sha
from src.storage.o1_derive import derive
d = Path(os.environ["O1_GUIDE_COPY"])
assert ROOT.parent.name.startswith("workbench-o1") and d.parent == ROOT / "docs"
assert not (ROOT / "operations").exists()
rid = derive(d, read(d / "current.json")["run_id"])
print(rid, sha(d / "runs" / rid / "run.json"), sha(d / "runs" / rid / "quality/gate.json"))
~~~

运行 python -B -m pytest tests/test_o1.py -q。按平台跳过另一端专用用例。两端逐个比较上述三个值，原件和 current、reviews 在隔离重建前后应不变。用 python -B -m scripts.o1_review_pack "$env:O1_GUIDE_COPY" $csv $out --run $rid 生成复核包，$csv 为交接的 guide55.csv，$out 必须是新的受控目录。严禁把包、归档或数据库提交 Git。

## 工作台运维与发布边界

以下只供有独立操作授权的管理员执行。正式部署和 O1 发布均需另行授权。

- 使用已绑定的 v2 工作台，预先由管理员在 C:/ProgramData/OntologyPipeline/O1/authority.json 登记 root（规范化数据根字符串）、sources（以原件摘要为键，各值按 derive、register、status、decide、publish 分列 Windows SID 数组）。文件和父目录由 Administrators 或 SYSTEM 持有，其他主体只能读取。单独保护工作台 SQLite、日志、原件和 operations 目录，禁止审核人员绕过入口直接改库。没有外部登记时命令拒绝。
- 在经批准的维护窗口按 python -m scripts.o1 derive $source $previousRun 生成候选，随后按现有运维流程重建四索引。python -m scripts.o1 register $source $rid 校验归档及父候选，登记 ready，初始化只追加台账。操作会触发现有发布失效保护，按既有流程核对投影并重建四索引。登记不切版。由工作台选择、审核后再核快照一致性及四索引。新修复版永不供 RAG 索引出块。若登记已有活动 baseline，则只核实并初始化台账。
- 派生归档采用固定 ZIP 元数据，按排序写入无压缩成员。合并格仅支持页内连续两行、从首列开始的跨行组合，要求显式接续、同表号、同表头、行号严格连续、逐页列宽闭合、无表注且 PDF 文字逐页唯一回查。缺任一证据保持阻断。历史路径默认不启用此证明。
- 发布者独占 operations/o1-releases，文件系统应为本机 NTFS，父目录须限制写入。授权后 python -m scripts.o1 publish $source --token $token 在 SQLite 写事务和存储锁内核验，私有暂存、重查、封只读 ACL 后同卷更名。失败时 .staging- 目录不准分发。输出的登记信息通过独立受控通道交接，包内自报无效。回退或撤销先撤除消费端有效登记，再经授权重新指定版本。两端无自动同步。
- 在 230，管理员通过独立信任通道核准并原子安装唯一当前登记到 /etc/ontology-pipeline/o1/原件摘要.json。仅 root 管理，登记文件只读，用 UTF-8、键排序、无额外空格、单个 LF 结尾。字段为 source、result、publisher、token、snapshot_id、manifest_sha256。严禁从待验包自行生成。接收目录名必须等于 snapshot_id，验收服务专属目录 0500、各文件 0400，禁止链接和额外文件。python -m scripts.o1 verify $source $directory 验收，任何失败停止，不回退。
- 受控快照含原件和全文，仅允许证据验收服务和另行获权的全文复核人员接触。下游仅使用 src.ontology.o1_snapshot.consume 返回的获准单元和所引证据。不得将整个包或其排除条目交给建模进程。未接入 O2/O3 生成。
