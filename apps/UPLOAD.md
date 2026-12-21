# U0 并行开发基线

父提交 55239cd，和 feat/integration 的共同祖先为 38792f9。核对至 03a816f，M1–M7 仅 processing/quality_gate.py 把校验快照抽到 _verified_snapshot，read_verified 签名、返回值及工作台用的 fingerprint、inspect_units 均兼容。未合并 RAG 代码。U7 合并更新后重跑实样。

## 共享边界

以下相对 apps/workbench-api 和 apps/workbench-web/src。U1–U6 从同一 U0 提交分支，分别提交实现与自己的测试。只改表内文件。公共 main.py、ledger.py、migration.sql、samples.py、models.py、upload.py、reading.py、openapi.json、src/schema.ts、contract.ts、main.ts、App.vue、依赖与锁文件留给 U7 统一调整。目录名不能遮蔽 Python 标准库。

|任务|独占文件|实现与接线|
|---|---|---|
|U1 资产|asset_store.py、asset_store_*、test_assets*.py|AssetStore(ledger, storage) 实现 upload.Assets。写 assets、batches、batch_items。按 PDF 字节 SHA-256 全库去重，原名只作展示，临时文件验证后原子入库。重复文件保留批次位置并返回原 ID。拒收逐项记录，禁止把服务器路径发给浏览器。|
|U2 引擎|mineru_engine.py、mineru_engine_*、test_engine*.py|MinerUEngine(storage) 实现 upload.Parser。decide 离线，auto 和 mineru 均整份 PDF。submit 返回远端 ID，recover 只查已有提交，cancel 返回是否确认。collect 写入 staging 下以 document_id 命名的 M3 目录，包含 record.json、result.zip、raw，使用 normalize 验证 M4，返回 NormalizedResult。不得自行提交数据库或拼页。|
|U3 调度|parse_scheduler.py、parse_scheduler_*、test_scheduler*.py|ParseScheduler(ledger, storage, assets, engine) 实现 upload.Tasks。独占 parse_tasks、attempts，写候选用 Ledger.add_candidate。只消费显式创建的任务，不自动重跑试验文档。|
|U4 文档库|library/**|替换 Library.vue。用 contract.ts 的 apiRoot、pdfBatch(File[])、API、paths。先 POST /batches，再对所选唯一成功 ID 分别 POST /tasks，带 batch_id。展示逐件结果，重复默认不重跑。|
|U5 任务|tasks/**|替换 Tasks.vue。路由 /tasks?batch_id=…&document_id=…，查询 /tasks、/tasks/{task_id}，按 revision 发 actions。显示远端状态、尝试与错误，卸载时停止轮询。|
|U6 版本|version_store.py、version_store_*、test_versions*.py、versions/**|VersionStore(ledger, storage, reviews) 实现 upload.Versions。替换 Versions.vue，路由名 versions，params 为 documentId、可选 digest。复用现有 Reading 数据形态，按摘要取预览与图片。负责候选选择、激活事务和重启恢复当前审核映射。|

服务方法为同步方法，参数顺序、返回模型见 upload.py。测试可在 TestClient 上下文内设置 app.state.assets、tasks、versions 后调用真实路由，结束还原，避免跨用例污染。未装配返回 501，U0 不含上传业务、远程提交和调度实现。GET /engines 的 selectable 仅指路由支持。Docling 只保留旧对照，选择参数直接 422。HTTPException 使用 detail 字符串，404 未找到、409 冲突、413 超限、422 输入无效，日志和错误不含凭据或本机绝对路径。所有路径前缀 /api/v1。前端只读沿用 workbench.ts 的 writable，禁止在只读模式提交。

## 持久化与发布

- 仅一个进程。Ledger.transaction() 开启外键与 BEGIN IMMEDIATE。网络、解包和验证在事务外完成。原库 user_version=0 到 1 原子迁移，保留 heads、events、jobs，用原 batch 的后半段给旧事件补摘要。未来版本拒开。试验导入只读 M1 中已有 M3 的 PDF，缺失或错误逐件隔离。数据库中 assets.pdf_path、candidates.archive_path 为绝对路径，后者指 M3 目录。新资产建议放 storage/pdf/<document_id>.pdf，结果放 storage/results/<result_sha256>/<document_id>/。原有试验目录永不写入。
- U3 先写 queued 与序列化 route，单文档最多一个非终态。提交前保存 attempt.number（从 1 起）及唯一 request_key，收到 remote_id 立即持久化。重启有 ID 续查，无 ID 且提交不明只按 request_key 找回，无法确认时暴露恢复失败，禁止盲重投。retry 仅终态失败或取消时新增尝试，recover 续原尝试，cancel 需区分请求与远端确认。每次变更递增 revision，旧 revision 返回 409。完成时核对仍为该尝试且未取消，原子落目录后同事务调用 ledger.add_candidate(db, document_id, result_sha256, archive, task_id)，写任务成功及摘要。相同摘要复用已有候选，不改原目录、审核头或 active_results。中断遗留目录核验后再复用。
- U6 用 document_id 和 result_sha256 定位候选，结果摘要是 result.zip 的 SHA-256。M3/M4 可读即可预览。没有质检时 quality、gate、gate_version 可空，不能伪造通过。人工状态单列。非当前、不可读、质检失败或缺失、门禁过期、各用途非 pass 时相应 released 必须清空。审核通过不改变 terms、rag、cq 判定。
- 激活请求 result_sha256 指目标，base_result_sha256 与 base_version 指旧头，首次为 null 和 0。在 ledger.transaction 内比较 active_results 和对应 heads 的修订号，无头按 0。在 activations 表记录操作者和原因。激活后刷新 reviews[document_id]，没有完整审核证据就从 reviews 移除。旧结果不删除。U6 提供 restore() 在启动时按当前头重建映射。U7 将新结果的 reading/rebuild 来源接到 candidates.archive_path，保留旧试验来源回退。写修订、审核和重算必须同时带 result_sha256 与 base_version。原 jobs 只做 M5–M7 重算，与远程解析分开。

## U7 接线与验收

1. main.lifespan 在 ledger.register、ledger.recover 之后按表中构造器装配 assets、engine、versions、tasks 到 app.state。传入同一个 app.state.reviews 字典。先 versions.restore() 后 tasks.recover()，finally 调 tasks.close()。协调激活与审核读取的并发快照。新增持久字段由 U7 统一做下一版迁移，禁止各分支自行改共享 DDL。
2. 运行副本 control.py 未纳入本仓库。仅在另建的隔离副本替换六份断言、固定 S01–S06 枚举及强制 WB_BENCH 检查。就绪检查改为 GET /api/v1/documents?limit=1 返回 200 且 total 为非负整数、items 为数组，允许 0 和任意数量。六份及页数断言留在显式回归模式。核对启动、重启与打包脚本均复制 migration.sql、新模块、前端 dist，传递独立 WB_HOME、WB_DB、WB_API_PORT。禁止对现运行副本、8546 或原库执行升级。备份与回滚应成套切换代码、库和文件目录。
3. 每次测试新建独立绝对路径 WB_HOME，移除继承的 WB_DB 或显式指向该目录内新文件。默认库 data/workbench/ledger.sqlite3，单独传 WB_DB 时文件根为同名 .files。空库不设 WB_TRIALS、WB_BENCH。导入时 WB_TRIALS 指向含 m1.json 的目录或其上级，WB_BENCH 仅用于对照。Vite 代理读 WB_API_PORT，uvicorn 也显式传同一 --port，只监听回环，前端另选空闲端口。
4. API 目录安装 requirements.txt，python main.py，python -m pytest -q。Web 目录 npm ci，npm run types，npm test，npm run build。WB_TEST_PDF 可指向实样做表单检查。生成的 openapi.json 与 src/schema.ts 必须无漂移。分别测空库、纯 MinerU、六份旧对照、坏件隔离与迁移重启。U7 增加同批/跨批去重、远端恢复、取消竞态、双校验冲突、历史预览和门禁回归。未获授权不得提交远端解析。
