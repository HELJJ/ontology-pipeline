# Phase 2 隔离复验及任务 131 交接

基线 14cc42519f6fce6028559038848b52d04145a78a。分支 storage-phase2-integrate，功能提交 f2166b19dd99bc040e00be5dd21c4126f5067ac9，交付提交见包内 REVISION。以下命令在 10.13.14.230 执行。代码、环境和日志在 /code/ontology-pipeline/p2-53e，数据副本在同级 p2-e，两个目录都为本任务创建。首次副本 p2-53e/ontology-data 的最长路径 181，超过上限 180，已保留现场并改用 p2-e 实测 179，未放宽校验。p2-e 的文档树、发布凭据、报告和备份合计 6,768 文件与 t251 内容逐个相同且 inode 独立。data/legacy、data/ontology-data、旧备份和旧工作区未写入。没有启动或更改线上服务、提交外部模型请求、写正式向量库或合并代码。

## 实际版本和差异

- 本机监听进程指向 C:/OntologyWorkbench/server.py 和 wb-upload。重建基于图谱分支 1789769、结构修订 e122101 和 204c437 的完整六文件补丁。重建点 4369a3f 的 API 部署 Python 文件按文本对照全部相同。保留 b721a17 系列的 v2 清洗、M7、S4、标题上下文及切片约束，保留 1789769 的按文档检索过滤，兼容历史构建不含 rag_context 的摘要。没有把 0c1c053 未核验的 OCR、TrialUnit 或 S2 IR 数据混入。图谱和 SAMOD 五题为真实既有成果，不使用模拟响应。
- 只读对照本机和冻结库，demo.sqlite 文件摘要不同，12 张表逐行内容一致，builds.sqlite 两张表也一致。26 个事件、6 个审核头、8 个资产、9 个候选、8 个活动指针和 2 个激活，2 个构建、16 个调用。storage 98 个非 SQLite 文件同路径同摘要，额外一个运行中的 worker.sqlite-journal。知识库 168 个文件中 167 个与同步清单同文件名同摘要，另一个为 Office 临时文件 ~$标准、规范1.docx。没有发现新增业务记录。SAMOD 固定载荷和前端图谱是部署代码及额外只读展示资产，已在独立镜像接入，不应作为新本体发布。上述比较只代表本次检查时刻。
- 镜像 wb 使用本机只读复制的 trials、bench 和 SAMOD，工作流库和 storage 来自 230 同步副本。只在镜像改写 Windows 路径、导出 URI 和 m1 引用，保留候选不可变触发器。为旧版对照测试补入 trial_ad209/recheck 同 SHA 六份 m5、m6、m7。U7 样本取自 focus-dd665/u7.json，SHA256 为 1f1b3afcd775b8e62249454e03e98ecfe41e12ea266df261904c360d7d59d973。

## 独立复验

按顺序执行，避免锁等待和工作台 worker.sqlite 争用。预留至少 3 GB 临时空间。不要对 p2-e 主副本执行 ingest、publish 或人工审核。测试写操作仅发生于自动创建的副本，Web 构建写隔离代码目录的忽略路径，镜像测试会打开独立工作流库及本体进程锁。复验人可另从 Git bundle 在同机 checkout，复用同级 p2-53e 环境及 p2-e 镜像，前端依赖需复用隔离 node_modules 或 npm ci。

```sh
set -eu
cd /code/ontology-pipeline/p2-53e
export PATH="$PWD/env/bin:$PWD/tools/node_modules/.bin:$PATH"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/browser" PYTHONDONTWRITEBYTECODE=1
D=/code/ontology-pipeline/p2-e
export ONTOLOGY_DATA_ROOT="$D/ontology-data"
unset STORAGE_READ_MODE WB_DB WB_HOME WB_TRIALS WB_BENCH
cd code
git status -sb
git rev-parse HEAD
python -m scripts.verify_migration
python -m scripts.check_storage_safety -v
python -m scripts.check_storage -v
python -m scripts.check_storage_revision -v
python -m scripts.check_phase2
python -m scripts.check_phase2_parse
python -m scripts.check_phase2_write
python -m scripts.check_phase2_lock
python -m pytest -q -p no:cacheprovider tests
(
  cd apps/workbench-api
  export WB_TRIALS="$D/wb/trials" WB_BENCH="$D/wb/bench"
  export WB_TEST_PDF="$(find "$D/ontology-data/docs" -name '93b3b366*.pdf' -print -quit)"
  export WB_TEST_ARCHIVE="$(find /code/ontology-pipeline/data/legacy/night_20261221/m3 -name '93b3b366*' -print -quit)"
  python -m pytest -q -p no:cacheprovider
)
(
  cd apps/workbench-web
  npm run build
  O8_DOCS="$D/u7.json" node --test contract.test.mjs src/ontology/*.test.mjs
)
for mode in legacy dual_verify v2
do
  STORAGE_READ_MODE=$mode python -m scripts.check_mirror
done
STORAGE_READ_MODE=v2 python -m scripts.check_phase2_browser
git status -sb
```

## 分段证据

1. verify_migration-e.log 对账 135 PDF、3 DOCX，131 目录、143 批次、28,233 单元、11,978 ready。四表为 131、124、583、313。严格 151，降级 432。34 份缺陷、242 项、4 未决、5 封面及 6 阻断无泄漏。索引摘要见该日志。check_storage-e.log 含空目录重建、失败记录及指针冲突，check_storage_safety-e.log 含六组负例，check_storage_revision-e.log 含五组重算和新进程复查。
2. P2.1、P2.2 的 check_phase2-e.log 使用两份真实 PDF 和测试版号验证双向换版、同 SHA 去重、重跑和 Docling 配对。输出严格 49、13 块。三个 OOXML 文件降级 9、16、16 块，本体为零。parse-bound.log 使用真实 119 号，通过 HTTP 上传、M1、任务调度、M3 校验、准备队列、M7、入库、重跑、重启，唯一批次 bf72ab0448416。只替换提交、轮询、收取三个网络动作，使用已存在的真实 MinerU 结果。Docling 是比对证据，不作为 M3 或独立准入。DOCX 走 scripts.phase2 ingest，原工作台上传仍限 PDF。未调用远端 OCR 或新算 MinerU。
3. P2.3 的 write-bound.log 在完整物理副本向 14 号提交排除 /pages/2/blocks/3，版本 6→7，seq 27。重复请求冲突，预热检索和旧报告立即拒读，重建后 RAG 及本体均为零。后台重算后在测试副本批准到 v8，恢复 49 块及 81 行，旧报告继续拒读。10 号、DOCX 和伪造重算包见存储检查。parse-bound.log 还验证旧模式新增审核后重启 v2 只投影一次且撤回旧代。
4. P2.4 的 check_phase2-e.log 经实际 ManifestIndex 对两种字段逐题比对 41 题排序、分值、原文和证据。覆盖 40，纯文本证据前五 38、同源前五 39，末 11 题 MRR 0.450，含标题 0.5530303。GET /api/v1/retrieval?q=钻机 仅在 dual_verify 或 v2 读已发布切块，返回分层及来源。缓存以 Linux 全树文件身份及时间戳重验，变化时必须重新通过发布校验。没有验证跨机缓存、向量召回或服务吞吐。
5. P2.5 的 legacy-release.log、dual_verify-release.log、v2-release.log 对照八份文档、原件、两份 82 材料的报告及五题。六份注册样本和两份准备 BLOB 用新归档重新装配比对。browser-e.log 使用隔离回环随机端口跑真实 Chromium，五题行数 1/2/2/1/3，对应 PDF 第 12/12/6/11/7 页及框，检查 35 实例、171 目录行、检索和切换。两份构建仍按原权限核验，实验预览不赋予导出和建模资格。验证未覆盖为每种设备或真实远程用户做交互测试。
6. tests-release.log 为仓内 pytest 80 通过、101 跳过和 14 个子测试通过。api-release.log 为 69 通过、13 跳过，node-e.log 为 18 通过、0 跳过。构建成功，有分包体积提示。跳过包括缺独立样本、Windows DPAPI、需授权的模型和向量服务等。未声称覆盖所有可选集成环境。

离线全量复核与镜像并行时，旧锁顺序会在等待发布锁时占住 SQLite 读事务，空闲解析线程出现 task=None 等待告警。f2166b1 改为先等待发布锁再打开 SQLite 读事务。lock-release.log 在独立 SQLite 副本上验证读方等待期间可立即取得独占事务，解锁后仍得到 82 条材料。该检查不代表生产并发压测。另一次在 Chromium 镜像尚未退出时启动第二个工作台，原有 worker.sqlite 独占租约按预期拒绝了第二实例，已改为单实例顺序复验。

## 切换约束与恢复

- STORAGE_READ_MODE 缺省 legacy。dual_verify 对照新读，仍返回旧材料并记录差异。v2 没有旧结果回退，O1 先保留活动审核和原件证据核验，再按同代 ontology_manifest、chunk_manifest、批准版本、单元和来源取交集。3、41、101 仍需重核，既有独立 S4 资格不能扩大。41 的 SAMOD 仅允许固定摘要、修订和已核准原文匹配的只读实验。不能用这五题替代严格清单。
- 工作台 SQLite 仍持有事务、审核命令、作业 BLOB 和活动选择。每次命令只提交一次，JSONL 是带独立备份的派生投影。不能同时将离线 append_review 和工作台当成两个事件写入口。非 legacy 提交前标记 ledger.pending 并撤代，提交后顺序投影，投影异常保留停读。旧库增量进入 v2 时先核对事件前缀并撤代。存在 pending 时禁止重建。核对基线、主日志、备份、活动批次后可在停写的单独副本设置 WB_DB 与 ONTOLOGY_DATA_ROOT，执行 python -m scripts.phase2 reconcile。前缀冲突须恢复可信副本，不能覆盖历史日志。完成重算、审核及核验后，由操作者显式运行 python -m scripts.phase2 publish。写入后至重建前，整个快照不可读。重算不受支持时保持隔离，不手工恢复旧索引。已交付的内存快照无法追溯撤销。
- 提交的防护只允许 /code/ontology-pipeline/p2-*/ontology-data 及同根工作台副本。没有把 Windows 8546 指向新目录，不能直接把此 Linux 路径配置粘贴到生产。下一步由协调者启动独立复验，验收通过后继续任务 131。切换前明确服务落点和锁语义，核对维护窗口增量及双备，校验静态资源、SAMOD 固定包、准备 BLOB、活动指针、导出 URI 和四表，完成浏览器及拒读验证。保留可恢复的旧服务和旧读配置。若存在未同步审核、审核覆盖丢失或来源漂移，先停写、恢复一致证据再决定回退。不得仅切环境变量来掩盖脏代。任务 131 负责正式切换、回滚演练和观察，当前未执行。
