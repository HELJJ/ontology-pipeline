# Phase 3 单机工作台切换手册

**状态为隔离演练，生产禁行。** 在独立复验签字、指定 U7/O3 资料、剩余基准、全部消费端稳定运行证明、代理时限、恢复目标、维护窗口和负责人齐备前，保留 8546 原状。本文所有路径均为示例。每个原生命令都必须检查退出码，遇到非零立即停下，保留现场。不得对线上目录直接执行迁移、校验注入或试运行。

## 数据边界

- 旧实例在 C:\OntologyWorkbench，server.py 使用 wb-upload 下的 demo.sqlite、storage、trials、bench、应用及静态资源，默认 127.0.0.1:8546。旧启动器不了解新租约，必须由负责人在窗口独立禁止旧实例自启动、其他审核写入口和批处理。新版本只能使用同一台本地磁盘上的唯一根和单个服务进程。禁用多机、网络盘、重解析点和硬链接。
- 新根名以 workbench- 开头，含 wb、ontology-data、backups 和 release。wb 存工作台证据、构建作业、解析、M1/M3、准备材料、SAMOD 及物理原件。ontology-data/docs 存按摘要校验的原件、运行和审核投影，incoming 留存新上传，indexes 按已发布代读取。operations/workbench.sqlite 负责作业、回执、候选和活动选择，并索引审核事件。operations/journal/seed.json 固化首次接管的全部事件，之后每次审核先原子落一个连续序号、前序摘要、原文、头和可恢复作业的不可覆盖条目，再提交 SQLite 索引。审核历史从日志读，O1 与索引读取核对日志、数据库和已发布代。旧 demo.sqlite 不参与 v2 或受控回退。
- ledger.pending 阻断旧代，review.pending 记录投影追加意图。仅自动补齐相同前缀的尾部，禁止人工改序号、重写事件或删除 pending。审核和活动变更后需发布，未发布时检索与严格材料须拒绝。所有审核经唯一 API 提交。受控 legacy 回退保留新程序、原件位置与日志屏障，账本为 wb/rollback.sqlite。不得启动旧二进制或仅改环境变量回退。
- 备份覆盖 wb、ontology-data、backups、release、phase3.json。外部依赖另由部署负责人保管，包括 Python 基础解释器、系统 ACL、DPAPI 当前用户配置、模型和远端作业凭据。不得把密钥加入复验包。需在两个独立故障域各保留一份，演练同机双目录仅验证逐份恢复。备份前将发布代码、依赖、控制脚本、配置、静态资源置于 release。临时上传目录应先清空在途工作，运行日志按现场要求单独保留。

## 准备及停写追平

使用已验收提交和匹配前端构建。下例为 PowerShell 7，同一控制台执行，先将变量替换为批准值。每项成功后再继续。

```powershell
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$R='E:\workbench-approved'
$env:WB_PHASE3_ROOT=$R
$env:ONTOLOGY_DATA_ROOT=Join-Path $R 'ontology-data'
$env:WB_API_PORT='8546'
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$A='F:\approved-window-1'
$B='G:\approved-window-1'
$old='C:\OntologyWorkbench\wb-upload'
$release=Join-Path $R 'release'
New-Item -ItemType Directory -Path $release
Push-Location apps/workbench-web
npm ci
npm run build
Pop-Location
./apps/runtime/stage.ps1 -Destination "$release/wb-upload"
Copy-Item apps/runtime/server.py,apps/runtime/control.py $release
$py="$release/wb-upload/env/Scripts/python.exe"
Set-Location "$release/wb-upload"
& $py -B -m scripts.phase3_inventory "$old/demo.sqlite" --originals 'E:\ontology\知识库文档' --store "$R/ontology-data"
```

提前把经校验的冻结 ontology-data 和对应独立 backups 复制到空新根，不可复用其他验收根。核对新根仅服务账号及备份负责人可访问。盘点额外材料时保留权限拒绝、别名和临时文件记录。比对 SQLite 及构建输出，拒绝未知增量。旧工作台在窗口内先阻断入口，等待上传、后台解析、审核、重算、构建和重建全部结束。仅在另行批准的实际窗口使用旧 control.py --stop，检查 8546 无监听、旧进程和外部写者确已退出。先留原部署两份可还原快照。遇到 WAL、SHM、热回滚日志或未完成任务不得直接复制主文件。

在停写后用最终时点工作台替换预演副本。仅复制至全新 wb，绝不覆盖先前切换根。确认旧 SAMOD 资源及来源摘要，缺项直接停止。以下复制必须在上述停写之后执行。

```powershell
New-Item -ItemType Directory "$R/wb","$R/wb/apps/workbench-api"
Copy-Item "$old/demo.sqlite" "$R/wb"
foreach($part in 'storage','trials','bench'){ Copy-Item "$old/$part" "$R/wb" -Recurse }
Copy-Item "$old/apps/workbench-api/samod_batch1" "$R/wb/apps/workbench-api" -Recurse
& $py -B -m scripts.phase3_relocate $old
& $py -B -m scripts.phase3_inventory "$old/demo.sqlite" --compare "$R/wb/demo.sqlite"
& $py -B -m scripts.phase3 freeze
& $py -B -m scripts.phase3 sync
& $py -B -m scripts.phase3 verify
& $py -B -m scripts.phase3 backup $A $B
```

freeze 的作用是占用维护租约检查是否存在新实例，落持久停写标记，审计作业与文件。它不会强停在线实例。sync 从最终账本核对事件前缀、补投影、撤销旧代并重建四表。核对水位、各表摘要、审核头、BLOB 和原件、双日志、发布状态及变更单。基线 131/124/583/313，新增数据必须逐项解释。对照校验输出时区分事件行摘要与 inventory 的逐行摘要算法。任何失败保持停写，保全前后副本，禁止覆盖或重发未知结果命令。

## 切换、放量和观察

```powershell
& $py -B -m scripts.phase3 switch $A $B
& $py -B -m scripts.phase3 verify
& $py -B -m scripts.phase3 resume
& $py -B "$release/control.py" --no-browser
```

switch 只接受当前同根同一时点两份不同备份，复制并校验 SQLite 后更新 phase3.json。resume 重读发布和投影通过后才撤销维护标记。保持外部入口关闭，核对 3 秒 /library、5 秒 /api/v1/documents?limit=1、两份报告、五题定位、原件、向量和检索、选择切换、审核及导出 URI。待代理超时预算覆盖实测冷报告和上传拥塞、无差异及无泄漏才放量。SQLite BUSY/LOCKED 返回 503，检查批次、版本、审核历史及 pending 后再决定是否重试。不得自动重放 POST。检查任务终态、事件连续与唯一性、审核头、发布代、时延和内存。单机维护重建需先停入口和新服务，再 freeze、sync、verify、resume、启动。观察 7–14 天，发现错代、丢写、误放、拒绝恢复异常或性能恶化立即关入口。

## 含切换后写入的回退与灾备

停止放量并排空写入，保留现有目录与故障证据。运行下列命令前确认 control.py 对应本实例和端口。若已停机跳过停止命令。恢复优先保证最新高水位，不能用旧快照覆盖已确认写入。

```powershell
& $py -B "$release/control.py" --stop
& $py -B -m scripts.phase3 freeze
& $py -B -m scripts.phase3 sync
$C='F:\approved-rollback-2'
$D='G:\approved-rollback-2'
& $py -B -m scripts.phase3 backup $C $D
& $py -B -m scripts.phase3 rollback $C $D
& $py -B -m scripts.phase3_inventory "$R/wb/rollback.sqlite" --compare "$R/ontology-data/operations/workbench.sqlite"
& $py -B -m scripts.phase3 verify
& $py -B -m scripts.phase3 resume
& $py -B "$release/control.py" --no-browser
```

比较全部表、原件和事件，确认最后一笔回执和审核版本、拒绝旧报告后才能恢复入口。再次切 v2 须从回退后的最新时点重新 freeze、sync、backup 和 switch，使用全新备份路径。

灾备恢复必须先保全事故根，使用原绝对路径的空根、独立环境及同版工具。先核验独立保存的 checks.json 摘要，运行 `python -B -m scripts.phase3 restore <单份备份目录>`，再 verify、resume 和受控启动。工具拒绝非空根。若存在尚未纳入备份的确认写入，先保全并核对最新运行库、日志、原件及构建后按最新一致副本回退。双盘同时损坏时无法从较旧备份找回之后的写入，必须人工处置，不可宣称零数据损失。

观察期结束并获得归档批准后，停止新实例，freeze、verify、`python -B -m scripts.phase3 archive`、resume、启动。archive 仅设置本根 wb/demo.sqlite 的只读标志并输出 SHA256，不更改旧线上目录、旧原件或共享 ACL。原部署及历史目录交由保管人按批准的独立归档流程封存。
