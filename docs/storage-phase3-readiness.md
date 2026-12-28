# Phase 3 上线准备复核，2026-12-28

**仅通过隔离准备，维持生产原状。** 对照 E:/workbench-Q/audit/report.md。代码 6f70dbb138c5c705e1a7cc947ad28ed62df628fa，父版 0248231，历史对照 6bf9e6a。未改 8546、生产 ACL、原件、向量、共享工作区或合并。未纳入另外 13 PDF。所有带端口的模拟写入只在私有副本。最终独立复验应由另一人完成。

## 已落地的双备

- 目录 W 为 E:/wb131-safety-20261228，仅 Administrator 本人及 SYSTEM 完全控制。W/live 为未经重定位的快照，W/wb131.zip 与 10.13.14.230 上 /code/ontology-pipeline/backups/wb131-20261228-1949/production-01/wb131.zip 相同。230 目录 root 0700，文件 0400，SSH 传输，未覆盖旧备份。E 与 C 同盘，异机一份，未验证异地或独立供电。两端归档 SHA256 为 814f487ab98b11c9228b08944f03501e891ded5a0ac7ea5a5d48f658214c1dd4，清单 af6f556fb3c45685a665595110e9147bd6527880f5b9b883738ec6a27218e7a7。摘要须由独立保管人另存，文件权限不提供不可篡改性。
- 北京时间 19:52:03.737295，三库只读重叠事务 0.0378 秒，采集 7.849 秒。SQLite backup 复制已提交状态，拒绝不符的日志模式、未排空任务、事件缺号、非空租约表、意外数据库和常见密钥文件。复核 data_version 和外围文件内容。保留启动器、应用、env、试验、原件、构建、SAMOD 等共 3117 个文件，不搬活动锁和 SQLite 边车。原路径下的基础 CPython、用户凭据、模型端和 OS 没有随包复制。未做全机灾备。初次探测因公共 CA 包、Windows 扩展路径拒绝，未采用失败目录。最终工具另加大小写、链接、空父目录检查，复核 W/live 成功。两平台快照测试各 3 通过，含采集中提交、在途任务、密钥、篡改和不覆盖。
- 8 原件、9 候选、8 活动、6 头、3 批、2 作业、3 准备、2 succeeded。26 事件，摘要 5d15cb14cab13bf80bcc54993a8c5c2d6d0c04fca28d6e9bbf53de48164282d8。旧 23 事件备份不可替代。E 从 live 恢复 4.612 秒，230 用 SSH 回读后校验、空目录解包 1.342 秒、复核 2.021 秒。均在 Windows 同一账号独立目录做完整性、外键、原件和候选摘要验证，再将各自副本内路径及导出 URI 重绑定。38541、38542 分别从各自 env 启动，文档 8，两报告 82/82，SAMOD 6 材料，均 200。停后两库分别与快照比 12 表一致，再比生产仍一致。见 recheck/log 的 live-capture、archive、remote、local-restore、remote-restore、latest、probes、verify-final、host。恢复后已重定位的目录不得当原始备份。

## 运行与窗口

- 真实入口 C:/OntologyWorkbench/启动工作台.cmd → wb-upload/env/Scripts/python.exe -B control.py → uv 管理的 CPython 3.14.5 pythonw.exe -I -S -B server.py。Administrator 进程 34616 监听 127.0.0.1:8546，控制器打开 /library。曾见 Quark 40884 连接，默认 HTTP 应用 QuarkHTM。瞬时连接不能穷尽定时调用者。旧库 Authenticated Users 有修改、Users 有读取权限，必须在窗口内落实新根私有 ACL、隔离旧入口及旧写者。依赖用户目录基础解释器、应用 env、storage、trials、bench、SAMOD、前端 dist、可写 temp 和锁。用户 DPAPI 文件存在，仅查存在性，未解密。临时目录原测 test_deepseek_server_only 通过，历史模型 deepseek-v4-pro，未发真实模型调用。
- 正常默认浏览器由 os.startfile 打开 38546 的同源测试页。只回传状态、耗时毫秒和数量到临时回环接收器，无网络日志采集。按 browser.log 顺序，页面 62 ms，文档 98 ms，低于控制器直连 3/5 秒。新进程首份报告 11136 ms，第二份 2037 ms，SAMOD 335 ms，再读两份 3527/2083 ms。浏览器测试为同源 API 计时，未计入完整页面渲染。browser-load.log 用现有最大 PDF 8172775 字节做 5 路并发上传，125–422 ms 各 201，报告 5603/5920 ms 各 200。前端上传 600 秒、任务提交 60 秒，未见报告固定超时。只证实当前路径承受本次耗时，未确定代理上限或极端大文件。未试被拒的 Chrome 采集或 Windows 批量清理。测试页已停用，隔离端口均已关闭。
- 预置经前轮演练的 E:/workbench-131-c 的 ontology-data 和 backups 及 Q 发布副本到新根 E:/workbench-Z。用当前 runtime 和脚本。window.log 从请求 38541 停机起，0.653 秒停妥，复制并重定位和比对至 1.232 秒，freeze 至 1.824 秒，sync 用 21.115 秒，verify 后累计 23.784 秒，双目录备份至 52.447 秒。目标清单 9002 项，3693dcbc80b8f0b27c89c4f9d1906399490417cfd4461645910f69cfc2bea360。打包并送同一 230 私有父目录 target-01/target.zip，SHA256 d1739cdabf9370faf0f5a9f58b985d9ccb5223fc6401ff02f8287d02ed304c93，远程验哈希和解压测试后累计 92.024 秒。switch 至 102.171 秒，resume 至 110.324 秒，38546 健康至 **114.470 秒**。另在窗口外回读 10.048 秒，空根本机复制校验 7.605 秒，异机回读包解压校验 10.879 秒，均 9002 项一致。目标包为演练证据，绑定 Z，禁止用于生产。
- 新增 5 笔后停模拟服务，freeze、verify 成功，双本地新备 9011 项，rollback、resume 至健康 **50.843 秒**，从开始备份计，不含停机、外传、人工复核。原 3 批变 8 批，5 条 duplicate，仍 8 资产 26 事件，回退前后 12 表相同，报告和 SAMOD 均 200。见 back、receipts、after、post-*、target-restore。建议预留至少 15 分钟并另留回退时间，非承诺上限。上述计时不含真实排空、最终生产复采双备、人工审签或故障重试。

## 历史阻断的影响

1. 真实 f554ea94 原件、a5604e4b 结果、v1/v2 作业及事件来自已恢复库。case.py 仅重建定位索引 m1，未宣称找回旧验收目录，原始 JSON、命令及原件不改。在两版 apps/workbench-api 下设置 WB_STRUCTURE_CASE 和独立 WB_STRUCTURE_EXPORT 后运行 python -m pytest -q -p no:cacheprovider test_structure_revision.py。均 4 通过，含两项重算、审核和回撤原测。当前 v2 导出与原作业逐对象相等，规范摘要见 structure-equal。未借用旧版预期。
2. 230 的 /code/ontology-pipeline/p2-131s 使用独立 repo 和 base，分别按原测试执行。原 7b181bb8 / 09b08fc6 / v2 在现有闭库中无对应发布。同文档现存结果为 0fba949c，单元 381fb6b1 与原指定 24a20388 不同。前次归档扫描及本轮项目目录复查均未找到同版 O3 闭库、questions.json 和对应原响应。现生产候选中这份文档及 09b08fc6 均为零。两版 tests/test_ontology_cq.py 都是 2 通过 5 夹具错误，交集、组装、拒绝、撤权、原响应回放均在 read_release 被挡。两版 apps/workbench-api/test_ontology.py 均 2 通过 3 失败 2 跳过，approved 返回 409，interrupted 与 denied_prompt 在授权读取前提失败。跳过为 O3 与 Windows DPAPI。不可解读为原 8 项通过。
3. 另用同一真实 0fba 单头闭库，test_other.py 单独校验摘要、7 单元、双来源、原文和 5 检索块，调用已有四项 CQ 行为断言并验证 API 审批、恢复和拒绝，基线与新代码各 7 通过。未修改原测或权限。drafts.py 用原模型结构验证两份现役构建 10+9 题的文本、来源、映射与已保存输出逐题一致，SAMOD 归档 5/5。不能由此替代 O3 原响应重放。前次串行扩展、M5–M7 同版包缺口仍单列。

## 正式执行条件与命令顺序

以下为待独立验收和窗口批准后的操作。不得运行附件中的硬编码演练路径。使用全新短路径，脚本从已审提交根执行，Python 指向已校验兼容环境。先隔绝所有旧调用端、自动拉起和写者，排空任务及回执，再以原账户通过旧 control.py --stop 停服，核验进程、8546、边车与事务均释放。任何未解释差异保持关闭。部署根及备份父目录提前设私有 ACL，确保容量和远端权限。原服务完整保留。

~~~powershell
& $py -B -m scripts.phase3_snapshot capture C:/OntologyWorkbench $final
& $py -B -m scripts.phase3_snapshot verify $final
& $py -B -m scripts.phase3_snapshot restore $final $freshRestore
& $py -B -m scripts.phase3_inventory C:/OntologyWorkbench/wb-upload/demo.sqlite --compare "$final/wb-upload/demo.sqlite"
~~~

每步检查退出码。最终快照与 W/live 另比 12 表、事件前缀、头、两构建、SAMOD、原件和运行文件，保留全部新增批次、审核、作业及解析。禁止只按事件数追平。用全量最终副本替换预演输入，重新生成迁移投影。新 ZIP 文件用独占创建，SSH 远端 umask 077、新建唯一目录后才 scp，chmod 400，两端 SHA256、解压、verify 及两份隔离恢复均成功再继续。仅在副本执行 scripts.phase3_relocate.relocate_copy，先设下列根环境，传绝对 Path 指向副本 wb-upload 和原 wb-upload 字符串，严禁指向活库。正式目标 wb 从最终原路径快照复制 demo.sqlite、storage、trials、bench、apps/workbench-api/samod_batch1。检查新增目录和依赖。预置匹配版本的 release、ontology-data、backups。

~~~powershell
$env:WB_PHASE3_ROOT=$newRoot
$env:ONTOLOGY_DATA_ROOT="$newRoot\ontology-data"
& $py -B -m scripts.phase3_relocate C:/OntologyWorkbench/wb-upload
& $py -B -m scripts.phase3_inventory "$final/wb-upload/demo.sqlite" --compare "$newRoot/wb/demo.sqlite"
& $py -B -m scripts.phase3 freeze
& $py -B -m scripts.phase3 sync
& $py -B -m scripts.phase3 verify
& $py -B -m scripts.phase3 backup $a $b
~~~

按上法将目标备份复制到另一故障域并回读，按 checks.json 校验两份、保留空目录，确认目标绑定根，先验证恢复再切。仅本机两目录不满足放行。原根空目录恢复用 scripts.phase3 restore，未验证禁止 resume。

~~~powershell
& $py -B -m scripts.phase3 switch $a $b
& $py -B -m scripts.phase3 resume
$env:WB_API_PORT='8546'
& "$newRoot/release/wb-upload/env/Scripts/python.exe" -B "$newRoot/release/control.py" --no-browser
~~~

外部入口仍关闭，核验权限、文档、事件、向量检索、两报告、SAMOD、导出、终态和时限。503 先核回执及版本，不自动重放 POST。若出现错代、失写、权限异常、时限超标、旧结果放行或健康失败，立即关入口排空。未入新写且旧库未动时可恢复旧入口。有新写必须停新实例，保全最新日志和账本，重新 freeze、sync、verify、backup 到全新路径并完成异机校验，然后执行以下命令。

~~~powershell
& $py -B -m scripts.phase3 rollback $newA $newB
& $py -B -m scripts.phase3 resume
& "$newRoot/release/wb-upload/env/Scripts/python.exe" -B "$newRoot/release/control.py" --no-browser
~~~

检查 rollback.sqlite 与最新账本 12 表、事件、最后回执和文件一致后再开放。严禁回放陈旧 demo.sqlite 覆盖新增写。双源同时损坏或无法核实最新回执时维持关闭，按获批恢复点处置。观察 7–14 天后另批归档。

## 独立复验入口与待决项

W/recheck 下 SHA256SUMS、代码增量包、日志、复演脚本。代码包需已有 0248231。脚本为现场记录，仅审阅并在新私有空根、隔离端口适配复跑，尤其 window.py 会执行模拟停机和上传。浏览器仅能指向已确认的隔离服务。Linux 复验使用 O1_QA_LEDGER 指向 single-7b18.sqlite 的私有副本，RAG_TRIAL_ROOT 指向原试验材料，PYTHONPATH=.:apps/workbench-api，分别运行 python -m pytest -p no:cacheprovider -q -rsf 加上述两个原文件和独立 test_other.py，禁用真实外呼。未授权访问者不分发含业务数据的备份。

需用户或负责人确定维护与回退窗口、可接受 RPO/RTO、保管人及保留期、实际写者清单与服务账户、权限调整和模型实调范围，并提供或指定 09b08fc6/O3 及其他历史证据保管方。若无法补齐，只能由负责人决定是否另立新版本验收及处置历史准入项。正式切换前仍需独立复验、最终水位双备和授权窗口，本文不签发放行。
