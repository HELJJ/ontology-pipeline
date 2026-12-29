# O1 PDF 审核与独立复验

## 当前材料仅供预审

打开 index.html，按物理页码回查 original.pdf。review.json 提供候选 run、结果和原件摘要、全部单元 ID、历史事件原文与解码、版本、原因、状态和依赖。diff.json 逐项列出上一候选到本候选的 ID、定位及原文字形变化。审核包不连活库，未登记的候选审核修订为 null，实时状态以受控服务读出的 cut 为准。

- 旧 17–20 为整篇审核，21 为豁免。历史 55 项都须复核，不能继承豁免。逐项核身份、标准版本及效力、章节、适用范围、语义条件、例外、引用和阅读顺序。核表格全列、比较符、单位、跨行、续表、表注和脚注。68 的表 2 第 3 行弯引号和第 6 行全角点已按 PDF 还原。核对 diff.json 的 Unicode 码点位置，页文本偏移针对去空白后的整页。
- 52、75、104 分别与 53、78、105 的图 1、2、3 联审。111 即 7.2.3，须查图 4/5、112/113 图块、113 图例 1–11 和 114 同名题注。没有直接引用，不能仅凭相邻关系推断。114 属游离图题，只能拒绝或留待复核，留待复核时整组不放行。图块仅作证据。
- 49、60、97、101 分别依赖 32 的引用版本规则及 33–35 对应外标，后两项还要联核附录 D。缺经授权的外标版本、效力和定位依据时拒绝或暂缓，不得抽取外标要求。
- 原 133/136 合为新 133。核 14 页引句、表 10 的 1–6 和 15 页续表的 7–8，尤其第 2 项前三列跨行、右两列对应关系及第 3 项的全角冒号。必须单独确认或拒绝。机器 CQ pass 不产生任何人工决定。

## 受控入口与角色

以下均为运维说明，不能代替部署、选版、审核或发布授权。Windows 端安装工作台依赖和 pywin32。使用受保护的代码、解释器、环境和工作目录，专用非交互服务账号运行 python -B -m scripts.o1 serve，客户端只调用同模块的子命令。客户端进程不打开 SQLite。服务使用拒绝远程连接的单实例本机命名管道，客户端校验所有者，服务端读取 Windows 令牌 SID，拒绝管理员组成员及服务自身代审。令牌不用于代理文件操作。禁止共用账号。旧工作台对登记为 O1 管控的来源拒绝直接激活或提交，其他来源流程保留。

管理员预先在 C:/ProgramData/OntologyPipeline/O1/authority.json 登记 root（规范化 v2 数据根绝对路径）、service_sid、sources 和 references。文件及父目录由 SYSTEM 或 Administrators 持有，其他人只能读取。sources 的键为获权原件摘要，值用 derive、register、activate、transition、status、decide、inherit、sample、restore、resolve、publish 分列实名 SID 数组。选版、整篇审核、逐项审核、继承、抽查、退回解阻、恢复和发布互斥。恢复人员须对整个台账有权限。references 按原件摘要、外标代号索引审核过的外部版本及证据记录。修改后重启服务重新分配管道 ACL。未配权限时拒绝。

工作台目录、数据根、docs、operations、正式库、备份和发布目录仅服务账号、SYSTEM 和本机管理员可访问。检查 ACL 继承，禁止审核者直写 SQLite、日志、源文件、代码和配置。服务端要求规范 v2 绑定、完整四索引与新鲜度校验。命令按需通过已有 Ledger 和 VersionStore 写入。运维人员按既有流程在派生、登记、选版和整篇审核后核投影及重建四索引，确认服务内存状态刷新。禁止用迁移库冒充工作台。

## 实名操作

在项目根运行 python -m scripts.o1 子命令。PowerShell 的 $source、$rid、$result 分别取审核包的 source、run、result。$uid 为当前单元 ID，$old 为历史基线 ID，$basis 为本次核验事实和理由。逐条执行，仅在获授权并已核验原件后使用相应操作。禁止批量生成决定。

1. 运维窗口执行 derive $source $previousRun 和 register $source $rid，前者从原迁移修复版派生，后者核父候选、归档、修复审计、OCR 缓存及全文 M4–7，准备 ready 并纳入服务管控。原版不改。登记已有活动 baseline 只做验证及管控。派生候选不供 RAG 索引出块。
2. 选版人员执行 activate $source $result --base $baseResult --version $baseVersion --reason $basis。整篇审核人员按实际修订号执行 transition $source $result in_review --version $version --reason $basis，完成复核后按实际判断选 approved 或 changes_requested。审核头、活动版、存储指针、事件和索引错版时拒绝。修改正文、跨版退回、overlay、未消解 patch 或当前豁免保持阻断，需新修复和复审。
3. 执行 status $source 查看当前截点、旧新证据、依赖、事件依据、已准入及排除。每次写入用最新 token，冲突先刷新核对。整篇审核通过后才能确认文档身份与当前单位。文档身份确认涵盖标准效力和全文阅读顺序。下列命令是相互独立的操作入口。

~~~powershell
python -m scripts.o1 status $source
python -m scripts.o1 decide $source document identity --reason $basis --token $token
python -m scripts.o1 decide $source $uid reanchor --old-unit $old --reason $basis --token $token
python -m scripts.o1 decide $source $uid confirm --reason $basis --token $token
python -m scripts.o1 decide $source $uid confirm --evidence $receipt --reason $basis --token $token
python -m scripts.o1 decide $source $uid reject --reason $basis --token $token
python -m scripts.o1 decide $source $uid revoke --reason $basis --token $token
~~~

reanchor 只记录证据对应。历史项确认前必须先重锚，新项单独决定。拒绝、确认及重锚都可追加撤销，撤销不复活先前决定。document 也可拒绝和撤销。依据不充分则暂停或拒绝。

有依赖的单元需提交单行 JSON 字符串 $receipt，digest 取 review.json 对应依赖的 digest，targets 按顺序列出全部关联单元 ID。finding 对直接图引用为 bound，对 7.2.3 按证据选 bound 或 independent，且须附 figures（键 4、5 分别对应已核图块 ID）、legend_for（4、5 或 both）和 basis。外标为 edition_verified，references 按依赖列出的外标代码完整提供与独立登记一致的记录，每条含 edition、effective_on、approval、locator、evidence_sha256 和 appendices，涉及附录 D 时键 D 必须给出实际定位。无真实登记不能确认。人工对外部效力及引用范围负责，程序核对登记和证据摘要，不联网认定现行有效性。

## 普通批准继承与抽查

仅直接父版有明确单元普通确认且身份、原件、标准版本、审核头、证据定位、原文和语境均可复算时进入候选。要求旧新门禁通过，单点同文唯一，不接受旧豁免、继承再继承、图或外标依赖、强制单列项、撤销拒绝、拆并、上下文变化和证据不完整。status 的 inheritance 列出理由。授权人员执行 inherit $source --token $token，由服务逐项计算、追加并记录两版、原事件、策略及依据，不接受手填继承清单。空计划拒绝。

按角色分层，每类对截点和 ID 计算稳定摘要，取最小值对应项。status 的 samples 列出抽查项。独立抽查人员执行 sample $source $uid pass 或 fail，再附 --reason $basis --token $token。抽查未完阻断，异常暂停同类全部继承，重新逐一重锚、确认或拒绝，不以再次抽查覆盖异常。指南无普通批准，本链正向须另用有真实历史决定的授权对象验证。

## 保全与恢复

预先建立三个私有目录，主日志位于数据根 operations/o1-log，独立备份位于工作台目录 backups/o1-log，高水位记录位于工作台同级 o1-checkpoints- 加工作台目录名。高水位目录应使用独立保全介质并保护历史记录，禁止与库一起回滚。每次追加先校验前缀，再写三处不可重用的序号文件，最后提交 SQLite 和投影摘要。高水位记录包含全局计数、链摘要及各来源末序号与摘要。正常启动与新鲜度检查不自动接受旧前缀。

三处目录下各有 managed 子目录，单独按登记次序追加原件摘要，截点记录序号、摘要和前缀链。第一次登记即保全，包括没有任何逐项事件的来源。不得改删、重排或从旧库自动补造登记。旧库已有未保全登记时保持停服，须由管理员独立核定历史与可信登记后再安排迁移。事件来源必须已登记。旧入口提交和激活、启动、账本投影与新鲜度都校验该登记。缺登记或任意不一致时先隔离，禁止改用旧入口。

发现回退时停服、保全现场，在 stopped.json 维护屏障内由获权人员调用 restore $source。仅允许备份与独立截点可核对、数据库为严格前缀的显式恢复。主记录缺失可从对应备份恢复。高水位、备份或历史冲突时停止，不能删尾或以 SQLite 重建可信起点。三份写入尚未齐全时保留现场，不得凭单份推定成功。备份及独立截点完整、主记录缺失时允许补回主记录。三份齐全而 SQLite 未提交时只允许显式恢复旧前缀。解除维护前复验登记、事件、projected_ledger 和四索引，必要时由管理员通过 bind_ledger 重新协调并按原流程发布索引，再恢复服务。所有信任介质同时被特权人员回滚超出本地校验能力。

## 退回、另版复核与解阻

1. 退回前先撤 230 的当前登记。每次登记、选版或整篇审核后按工作台要求完成投影和索引重建。获权人员通过 status $source --history-only 对照原始事件及 O1 台账，不生成操作令牌。完整 status $source 的 returns 按 return:原事件序号列出理由、版本、定位、阻断原因和闭合状态。真实退回一直保留，同版再次进入审核或批准仍为 same_run，不得发布。
2. 对同一原件按既有流程登记并选用另一个可复验的 repair。支持从原基线或同一基线下有退回记录的修复版转到另版。没有合格新修复时保持隔离，不能改 run 名或重复派生相同结果来消解。核对所有旧单元的页、框、原文摘要和新目标，合表分别追踪旧项。仅封面题头允许按精确修复审计核对改框，缺项或歧义为 incomplete_map。正文 patch、overlay、无关历史和不明来源不在此解阻权限内。
3. 退回之后必须在目标版重新完成 in_review 和 approved 两步整篇复核，不能沿用退回前审批。未完成显示 new_review_required。有退回历史时禁止继承，须重新核身份及阅读顺序，并对全部 CQ 放行项、历史映射项及强制项逐项重锚确认或拒绝。核对原退回理由是否已处理，不能用自动映射代替判断。
4. 独立 resolve 人员逐条核 status 返回的计划和实际修复证据。仅在问题确已解决且 receipt.decisions 非空时执行 python -B -m scripts.o1 resolve $source $ref --mapping $mapping --reason $basis --token $token。$ref 为 return: 加原序号，$mapping 取该项 receipt.mapping，$basis 记录实际复核依据。每次重新读取令牌。决定绑定修复版、旧事件、物理映射和本轮决定摘要。任何未闭合项阻断整篇。逐项决定改变使原解阻失效，获权决定人员也可用 decide $source $ref revoke --reason $basis --token $token 追加撤销。重新解阻须再复核。授权人员清单或审核截点变化需重新核验，发布和接收均独立重算。

## 发布与接收

收发双方使用 o1.pdf.3，旧快照不得沿用。两端共用 validate_evidence，解码完整 raw 和 middle 对象，重建 M6，检查所有 CQ 放行项的物理定位后重算映射。仅页码和块下标访问使用 pages 数组。另获发布授权后执行 publish $source --token $token。目录 operations/o1-releases 预先设为发布服务私有。暂存、验证文件句柄和卷文件 ID、封只读 ACL、复查后原子更名。未完成目录不分发。只读证据包内有全文，限制在验收服务和获权复核者范围。发布后发生撤销或新审前先撤除 230 登记，未做跨端自动同步。

230 管理员经独立受控通道核验后原子安装唯一当前记录到 /etc/ontology-pipeline/o1/原件摘要.json，由 root 管理且只读。使用 UTF-8、键排序、无多余空格、单个 LF。字段为 source、result、publisher、token、snapshot_id、manifest_sha256、o1_head、references_sha256、resolvers_sha256。核对独立外标登记、授权解阻人员 SID 排序数组的规范 JSON 摘要和日志末端，不得以包自证。目录名等于 snapshot_id，私有目录 0500、文件 0400，禁止链接和多余文件。安装相同解析与门禁依赖。执行 python -B -m scripts.o1 verify $source $directory，任何错误停止。消费端独立回放 M6、审核事件、头、历史覆盖、孤题、依赖、抽查和有效决定。下游只使用 consume 返回的准入单元和受控定位信息，禁止直接分发全包。

## 隔离复验

全新私有 workbench-o1 前缀目录仅复制 230 授权指南到 ontology-data/docs 下。按系统规范绝对路径设置 WB_PHASE3_ROOT、ONTOLOGY_DATA_ROOT、O1_GUIDE_COPY，STORAGE_READ_MODE 设 v2。安装项目依赖。勿对正式库或迁移根直接执行。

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

运行 python -B -m pytest tests/test_o1.py -q。两端分别比较上面三个值及原件、current、reviews 的前后摘要。python -B -m scripts.o1_review_pack "$env:O1_GUIDE_COPY" $csv $out --run $rid 生成复核包。$csv 为 guide55.csv，$out 为新私有目录。禁止向 Git 提交任何包、库或业务数据。
