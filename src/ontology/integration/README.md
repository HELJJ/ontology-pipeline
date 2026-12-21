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

合入处理器后按 apps/workbench-api/requirements.txt 安装。已对照 65f20ef、790d4c6、4c47e33、ea20fbc、453e074、8522c42，另验证集成修订 9e2033a（含 1b3e111）及 O6 80bb37f。启用模型时建议使用含 1b3e111 的成套处理器与显式 O0 客户端。配置示例中的回调由受信任部署方提供，默认均未设置。

~~~python
from functools import partial
from main import app
from src.ontology.integration import Policy, Workbench

def configure(scope, permit, client, limit, accept, queries, policy_version, project_revision):
    app.state.ontology_factory = partial(
        Workbench,
        policy=Policy(policy_version, scope, permit, limit, client),
        accept=accept,
        queries=queries,
        revision=project_revision,
    )
~~~

在 FastAPI lifespan 启动前配置。scope 为 O3 Scope，绑定核准主题及最小授权片段。permit(context, prompt) 在本地核对该次完整提示、版本、用途与发往 AISJ 的权限，只有 True 放行。O3 主备、O4 和 O5 调用前均用 SQLite 事务记次，每个构建共享 limit，失败也计尝试。平台不提供 token 用量。计数只包含通过本工作台发起的调用，历史 O3 草稿记录单列。O2 分类默认不外发。queries 为已核准的 O6 Query 元组。accept(build_id, outputs) 必须按精确版本和产物核实业务验收，只有 True 允许下载。不要在日志中输出提示、证据、许可内容或凭据。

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
