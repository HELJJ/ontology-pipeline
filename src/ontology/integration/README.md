# O8 本体工作台

基线 1fa90bb。沿用 U7 的 FastAPI、文档队列、解析审核、PDF 双栏页与 Vue 路由。应用只适用于受控的本地单用户环境。工作台信任本机操作者，未增加多用户身份认证。不要把 API、构建库或暂存目录暴露给其他用户。

## 演示路线

1. 进入 /ontology 或从已批准的解析审核页点击“发起本体构建”。表内门禁数量来自 M7，待审核行不可选。“去审核”打开原审核页。浏览器不执行自动批准。
2. 默认目标为版本导出。独立术语只要求 terms，独立能力问题只使用 RAG 与 CQ 双放行的单元。其余目标由 O1 从术语阶段顺序执行。可组合多份当前结果，每份都须提供有效材料。勾选结果和构建历史相互独立。
3. QA 7b181bb8… v2 缺术语放行。选择独立能力问题后发起构建。默认没有外发策略，构建停在等待配置，模型调用为零。双放行检索或 /rag 可本地查找“爆破作业”，点击命中查看单元所有来源，再点页码核对 U7 的高亮框。历史任务可在构建版本中切换。
4. 术语按 O2 本地规则分类。能力问题显示 O3 分类、答案类型、原文锚点、关联术语及草稿模型尝试。O6 独立问题诊断只展示证据匹配，图谱可回答性仍未验证。概念树以首次遍历到的父级展示，结构与实例图可按节点聚焦、筛选三元组，节点和关系分别打开证据。验证详情保留原始检查结果。无产物时提示当前阶段。

## 接口与存储

公共前缀为 /api/v1/ontology/builds。请求模式见 apps/workbench-api/openapi.json。

| 方法 | 路径后缀 | 行为 |
|---|---|---|
| GET | 空 | 版本列表、进度、已完成阶段、当前处理器、外发策略是否配置和本工作台按阶段及模型累计的尝试次数 |
| POST | 空 | 只接受 target 和 documents，各项为 document_sha256、result_sha256、version。按 O1 复核材料后返回 202，同构建幂等 |
| POST | /{key}/resume | 传 attempt，限同配置且 waiting 或 failed。禁止覆盖活跃阶段 |
| GET | /{key}/report | 复验当前 results 和 materials，返回已提交产物、证据、分类与问题报告，排除导出 URI |
| POST | /{key}/search | 传 query，按该版本就地建立 CQIndex，使用离线 BM25，返回块数、命中和已核对引用 |
| GET | /{key}/files/{name} | 限 ontology.owl、ontology.ttl、ontology.jsonld。检查完整阶段、验证通过、业务验收、O7 verify_export、发布前 results 一致，直接返回已验字节 |

WB_HOME/ontology 下的 builds.sqlite 独立于 WB_DB，worker.sqlite 的独占写事务限制同时只有一个调度器。启动时接管中断的 running 并标记 failed，避免自动重复计费，兼容的 queued 自动调度。失败或等待可经原版本重新领取，恢复前仍复验。配置变化应重提新构建。drafts 和 exports 分开私有暂存，只允许通过复验接口读取。撤回后不再授权，磁盘留存和清理由部署方按归档策略管理。历史状态或已打开页面不代表后续读取权限。

## O9 装配

集成从 9e2033a 合入 O6 0b353c9（含 80bb37f）、O8 51a0fa4，再合入 O6 162d5e3（含 681db75）。按 apps/workbench-api/requirements.txt 安装。主程序默认没有策略或验收授权。以下为受信任宿主在 FastAPI lifespan 启动前的配置入口。

~~~python
from main import app
from src.ontology.cq import Scope
from src.ontology.integration import Policy, workbench_factory

def configure(scope_json, permit, client, limit, accepted_digest, queries,
              policy_version, project_revision):
    scope = Scope.model_validate_json(scope_json)
    app.state.ontology_factory = workbench_factory(
        policy=Policy(policy_version, scope, permit, limit, client),
        accepted_digest=accepted_digest,
        queries=queries,
        revision=project_revision,
    )
~~~

Scope 须含核准主题与最小许可片段、对应的完整 Citation。O3 在执行时按当前放行材料核对原文与 BM25 命中。O4 和 O5 的完整提示须分别获准，CQ 片段许可不自动延伸。permit(context, prompt) 仅返回 True 时允许继续。必须显式提供 O0 LLMClient，缺客户端或预算为零即拒绝，不会回退到环境凭据。按模型尝试记次，O3 主备与 O4/O5 共享单构建预算。O2 默认纯本地。不要记录提示、凭据或许可内容。

queries 为经确认的 O6 Query 元组，纳入配置摘要。构建、报告、导出、验收统一判定同构建阶段及逐题查询情况。缺图、未确认计划、查询未覆盖全部 CQ 或实际查询为零均为 unverified。O6 有 error 时为 failed。已执行但无显式命中的 missing_evidence 单列警告，计入执行次数，不计为回答。O1 在验证阶段遇未验时保存报告并停在 invalid，原因是 validation unverified，更新计划后应创建新构建。独立 CQ 成功仅表示问题生成完成。

业务验收方独立核查后才可记录 integration.acceptance_digest(build_id, outputs)，它绑定构建及全部六阶段产物。accepted_digest(build_id) 只读查询当前有效的验收记录，不可临时根据待下载产物自行签发。未配置、查询异常、撤销或摘要不符均拒绝下载。通过后仍须 O7 复验文件和当前放行。直接使用 Workbench 时保留原始 accept(build_id, outputs) 接口，只有 True 放行。

其他本地处理器可通过 plugins(service) 返回 stage 到 O1 Handler 的映射，需在 revision 中显式更新项目和插件版本，不可绕过外发策略、记账或下载复验。实现默认把源码摘要、模型、检索方式、授权范围、查询计划、目录和依赖版本纳入配置摘要。没有直接模式降级或在线检索。

## 离线验证

在已合入处理器的树中，从根目录运行。O1_QA_LEDGER 指向已关闭且合并 WAL 的 U7 QA wb-upload/demo.sqlite，O3_QA_ROOT 指向已关闭的 Ontology-O3-QA/v1，RAG_TRIAL_ROOT 指向 trial_ad209/recheck，O8_CHROME 指向本机 Chrome。浏览器脚本另需 playwright，使用临时库和随机回环端口，读取历史构建与待审档案，阻止页面向其他站点请求。运行前清除其他 WB_* 服务环境变量。

~~~powershell
python -B -m pytest -q tests/test_ontology_real.py tests/test_ontology_inputs_real.py
Push-Location apps/workbench-api
python -B -m pytest -q test_ontology.py test_contract.py
Pop-Location
Push-Location apps/workbench-web
npm ci
npm run build
Pop-Location
python -B apps/workbench-web/ontology_smoke.py
$env:O8_DOCS=(Resolve-Path data/o8/browser/docs.json).Path
Push-Location apps/workbench-web
node --test contract.test.mjs src/ontology/model.test.mjs
Pop-Location
~~~

O8 独立树只提交集成层，验证时将其他分支指定提交的处理器归档解包到忽略目录，测试进程临时加入 src.ontology 包搜索路径。未改处理器。O1 与真实输入 13 通过，O8 接口和冻结契约 6 通过，缺六份配对夹具的既有 2 项跳过。前端契约与门禁 5 通过，构建通过，有 PDF 包大小提示。Chrome 截图仅保留在本地 data/o8/browser 下的 gates.png、cq.png、search.png、sources.png、pdf.png。使用已有 O3 7fb22275… 直接模式成功记录核验 1 道问题及 2 个原文框。新建任务检索 7 个双放行单元、5 个块，回跳第 1 页、块索引 8。c4d032c8… 待审被拒。未调用外部模型、TEI 或 Qdrant。

待 O9 获得真实批准的术语材料、核准的外发范围及业务验收后，再验证付费调用与回退计数、完整 TBox/ABox 图、验证错误阻断、三格式下载和损坏拦截。当前无这些业务产物，不把历史独立问题当作全链路验证通过。

## O9 离线集成记录

在本树 data/o9 使用已关闭的 U7 QA 账本、配套 PDF 和归档、O3 v1 及 c4d032c8… 真实试验副本。仅重定位副本路径，保留版本和审核记录。运行上面的命令时使用 npm ci --offline --no-audit，并将首项测试改为以下命令。

~~~powershell
python -B -m pytest -q -rs (Get-ChildItem tests/test_ontology*.py).FullName tests/test_llm_client.py
~~~

本体及 O0 离线协议 53 通过、7 个子测试通过、4 跳过。API 和契约 6 通过、2 跳过。前端 5 通过，构建有 PDF 分包大小提示。Chrome 使用随机回环端口，历史 CQ 7fb22275… 的两个来源框可见，页面标明实际查询 0 条、未验证。新建 CQ 等待配置，零调用。两项构建的三种文件均返回 409。7 个双放行单元命中 5 个块，回跳 v2 第 1 页块索引 8。待审样本不得构建，已批准 v2 没有术语放行。

已检查三种 RDF 编解码和标准词汇图差异。尚缺真实 Terms、TBox、ABox 和通过 O6 的构建，另缺六份配对契约夹具。没有执行外发、代审或解析。待获得真实放行、模型授权及经确认的查询计划后，另验实际计费、图查询、无计划重验和错误阻断。可对已完成 O6 且等待导出的真实构建副本设置 O7_BUILD_ID、O7_BUILD_DB、O7_LEDGER 后运行 tests/test_ontology_export.py 的 test_committed_validation，检查无计划拦截、三格式回读、无验收拒绝与文件损坏。正式下载另需有效业务验收记录。

## 单次、单文档抽取与逐题核查

入口在 `integration/single.py`，只供受信任的本地宿主显式调用。没有 HTTP 授权入口、常驻轮询或自动续跑。本次只核对《矿用炮孔钻机》原件 c4d032c8…、结果 ed15c425…，当前工作台没有该版本的批准记录。M7 为 WARNING，术语 9、RAG 114、CQ 82 为机器质检计数。禁止从这些计数推定允许外发。

1. 从当前工作台查询活动结果和人工批准版本，构造精确 Revision。用 `single.released(ledger, revision)` 重查原件、归档、审批链和各用途。ledger 只读指向当前权威账本，不能用未同步的旧副本判断撤回。复测待审与撤回只在隔离副本进行。
2. 从放行原文选必要的 CQ Scope 和实例抽取单元 ID。只选本次允许的文字，不得包含图片、原件、文件路径或其他文档。主题须见于放行文字，片段同时核对 RAG、CQ、文本和原文。O2 本地读取全部术语，O3 使用本地 BM25，O4 只读同构建术语和问题，O5 限定明确选择的 CQ 原文单元和衍生词汇关系。标准中没有明确个体时应报告缺少实例，不得补造。
3. 仅在本次批准范围内显式调用 `single.extract_once(root, ledger, revision, scope, source_ids, grant=grant, client_factory=...)`。root 为全新私有目录。grant 为本次授权唯一的私有 .active 路径，另存同名 .consumed，保留后者，禁止换路径复用授权。两个文件仅存构建 ID。撤回时移除 .active，后续尝试将被拒绝，已发出的请求无法追回。客户端工厂仅在放行核准后执行，须返回 O0 LLMClient，端点固定 AISJ，自带中等思考配置。每次调用前核对当前放行、逐字提示、阶段与领取次数，计数时再次核对活动标记。预算是 O3 主备各一次、O4 一次及每个 O5 批次一次。计数代表发起尝试，不等同于账单。返回构建状态和分阶段模型计数，结束即失效。
4. 四阶段提交后在同一构建等待验证，后续均离线。用 `Builds(root / "builds.sqlite", ledger)` 打开，`integration.plans.worksheet(jobs, key)` 枚举全部 CQ、引用单元和候选模式。逐题核对原文及图谱后填写 Decision，给出选择依据。定义可查有覆盖声明的类定义，具体实例或关系查 ABox。候选不自动确认，未能确定查询的题保留 query=None 和原因。用工作表的 build_id 与 graph_digest 构造 Plan，调用 `integration.plans.finish(jobs, plan)`。缺题、重复、跨构建或图摘要变化均拒绝。计划在运行前写入私有 plans 目录。验证报告逐题保存实际查询、匹配三元组及证据，仅接受与问题有共同引用的断言。已查无证据记 missing_evidence，未执行记 unverified 并阻断导出。
5. O7 只在 O6 通过后暂存并复验，业务验收仍独立。对导出后的真实副本检验三种文件内容和损坏时的拒绝，不在正式目录做破坏性检查。无业务验收不得下载。

## 本地开发预览

在工作树根目录运行 `python -X utf8 -m scripts.preview_ontology_inputs <归档根目录> <原件SHA256> <结果SHA256> <检索词>`。归档根目录含 m3、v2/m6 与 v2/m7。输出含原文，只保留在本地私有目录。预览核对 M7 放行与归档，提取有依据的术语，并在 RAG 与 CQ 双放行单元内检索，返回页码及块路径。无需人工审核，不写工作台账本，不创建正式构建，不发起模型请求。正式流程仍使用 O1。

## 2026-12-21 v6 构建断点

实时账本与审计一致。最新批准为北京时间 13:48:10，v6，gate_version 6，M7 WARNING，术语 9、RAG 114、CQ 82，双放行 82。此前 v0 待审的记录仅描述当时的检查。此次通过 O1 绑定唯一构建 058822c500b08f703c376f9416cc10f3ad75aa972835a6263dc88d5cfdf21e5d。机内私有目录 data/o9/drill-v6 包含 builds.sqlite、scope.json、retrieval.json、status.json、补充计数决定、截图和 report.html。不要提交该目录。

- O2 已提交 9 个术语。O3 本地 BM25 索引为 80 块，逐片段核对 9 个术语和 1 段限值，实际发送范围共 676 个原文字符。per_excerpt 模式仅在主题未覆盖时补检选定片段，任一引用未命中即停止。O5 同一引用优先使用已选片段，额外核对引文边界。本次未调用 O4、O5。
- CQ 阶段失败，attempt 3。主模型 2 次、备选 1 次，全部未获有效响应。最后一次远端在 HTTP 响应前断开。中转是否计费未知。当前未激活外发授权，原累计次数必须保留，不能以新建任务、删除 consumed 或重置计数方式续跑。补充尝试限额只适用于本次构建，累计最多 8 次，非全局调整。先由中转确认可用性和已有请求处理情况，再决定是否在同一键下恢复。
- 离线比对 7fb22275 的历史提示，已匹配原摘要。O0 代码相同，非流式 POST、medium、严格结构化响应、trust_env=False。历史提示 647 字节，按默认 4096 上限重建请求体约 1679 字节，实际超时及上限无记录。本次提示 2329 字节，重建请求体 3407 字节，输出上限 8192，超时 160 秒。现有证据无法定位到某个参数或代理。
- local-check 下保留的是独立规则核查，未通过 O1 提交。9 道定义问题和 1 道限值列表问题均有直接引用，五个实例表示适用条件明确的限值条目。临时图共 528 个 RDF 三元组，三格式内存回读与截断拒绝通过。正式 CQ、TBox、ABox、O6、O7 与业务验收仍未完成，正式下载被拦截。

双击 report.html 可查核对表。也可从集成树根目录使用已构建的工作台前端启动只读演示。它从已有构建库做临时快照，实时复验原账本，证据仅从本机 8546 指定文档读取。除本地检索外禁止写请求，不接受外发配置。演示地址为 http://127.0.0.1:18746/ontology，结束按 Ctrl+C。

~~~powershell
.venv/Scripts/python.exe -B -X utf8 -m scripts.demo_ontology data/o9/drill-v6 C:/OntologyWorkbench/wb-upload/demo.sqlite 058822c500b08f703c376f9416cc10f3ad75aa972835a6263dc88d5cfdf21e5d --port 18746
~~~
