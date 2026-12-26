# 构建模式隔离验收 · 2026-12-21

在 feat/ontology-integration 的 99410ff 基线上，保留工作台已上线的文档库本体入口和 V6 原构建证据面板。修改前重建 dist 与 8546 无差异，服务端计划涉及的原文件与基线逐行核对。只读访问 /library、/ontology、/rag 和 /api/v1/ontology/builds 均为 200。原 V6 报告为 passed，536 个三元组、10 个已执行查询。这是部署前的基线。

## 行为

- 默认完整构建在明确授权后依次提取术语、提炼 CQ、结构建模、实例抽取、验证。分阶段构建先在本地提取术语，后续每次确认只执行一个阶段，外发前再次授权。指定模块构建仅支持本地术语或独立 CQ。均不自动导出。
- 新任务使用 POST /api/v1/ontology/plans，重复 operation 返回原任务。同模式、范围与版本的活动任务会阻止重复启动。继续与重试走 /plans/{key}/continue，校验 attempt、配置、当前版本与放行范围。进程中断后需手动恢复，已完成阶段与调用记录保留。外发累计上限 12 次，旧任务继续沿用原接口和限制。
- 仅接收原本机 8546 同源请求。后端获取加密凭据，浏览器只传单次授权。没有修改凭据、审核、M7 决策或下载许可。

## 离线验证

本机 C:\OntologyWorkbench\modes-ba85 存放隔离副本和截图 full、consent、guided、resumed、module、failed、validation（PNG）。未提交业务数据。O8_PLAN_FIXTURE 指向此目录，提供 SQLite 备份 demo.sqlite、builds.sqlite、V6 草稿 cq.json 和文档摘要 docs.json。归档由放行读取器只读校验。构建输出写入 pytest 临时目录。O8_BROWSER 指向 Chrome 可执行文件，使用独立无头实例，拦截全部页面请求并路由至本地 dist 和 TestClient。

在仓库根设置 PYTHONPATH，进入 apps/workbench-api 运行 python -m pytest test_contract.py test_ontology.py test_plans.py。5 项通过，7 项因旧版配对样本或 QA 账本未配置跳过。界面执行取消授权、暂停、刷新、继续、独立 CQ、故障、授权重试和验证拦截。服务测试还覆盖双提交、重复确认、服务重建、队列中断、超限、无授权和下载拒绝。

CQ 使用真实草稿中与当前证据匹配的定义问题，建模与实例使用离线模拟响应，真实处理器完成编译与验证。两条五阶段路径均止于未验证，未放宽导出门禁。未测试实际外发或正式业务质量。前端 npm run build 通过，Vite 提示大分块。npm test 通过 2 项，model.test.mjs 通过 4 项，1 项旧 QA 样本跳过。

## 部署交接

按协调决定由 M7 优先上线。收到明确提交和完成交接后，先比对最新运行副本，合并 M7 并重新生成 OpenAPI 和 TS 类型，验证人工豁免、撤销与构建范围，再串行备份、增量切换和核对入口及历史报告。本次隔离验收期间未切换 8546。
