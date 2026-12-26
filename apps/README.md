# 中文工作台 · 契约 2.0.0

新增接口和并行开发边界见 [U0 接线说明](UPLOAD.md)。

基于 feat/integration 的 38792f9。参考 [qOntology 中文说明](https://github.com/qiantongtech/qOntology/blob/develop/README.zh-CN.md) 中的[项目概览](https://github.com/qiantongtech/qOntology/blob/develop/.gitee/system/projectOverview.png)，采用深色侧栏、白色模块栏、蓝色激活项、浅灰底指标卡及紧凑表格。未引入其素材。

## 本机运行

从仓库根目录启动。使用独立 Python 3.12+ 环境、Node 24 和 npm。只绑定回环地址，服务无鉴权，仅供受信本机。WB_TRIALS 指向试验资料根目录，留空时不导入。WB_BENCH 为可选对照目录。示例按 Orca 同级工作树布局。

~~~powershell
$env:WB_TRIALS=(Resolve-Path ../feat-integration/data).Path
$env:WB_BENCH=(Resolve-Path ../parser-benchmark/data/benchmark).Path
$env:WB_DB=Join-Path $env:TEMP 'workbench-demo.sqlite3'
Set-Location apps/workbench-api
python -m pip install -r requirements.txt
python -m pytest -q
python -m uvicorn main:app --host 127.0.0.1 --port 8030
~~~

另开终端从仓库根目录执行。浏览器打开 Vite 打印的本地地址。只用相对 /api 路径。

~~~powershell
$env:VITE_WB_WRITABLE='1'
Set-Location apps/workbench-web
npm ci
npm run build
npm run dev
~~~

两端均用 Ctrl+C 停止。仅启动一个 API 进程，不使用 reload。演示和验收应使用不同的 WB_DB 绝对路径。数据库含原文、审计及派生结果，存放在仓库外。前端默认只读，写入开关不提供鉴权。

自动冒烟需预先在 web 目录 npm ci，在 API 目录安装 playwright==1.66.1 和本机 Chrome。保留上述环境变量，释放 8030 和 5178，执行 python smoke.py。脚本使用独立临时库并自行启停两端，验证六条队列、首份 PDF 画布、双向选块、翻页和预留模块，无截图落盘。在运行脚本的终端也设置 VITE_WB_WRITABLE=1 时，额外检查双窗口冲突、同页保稿、手动合并和刷新。无数据时 pytest 只测契约与数据库，真实用例跳过，不能算实样通过。

## 离线样本与核验

samples.load() 默认 v2，load("legacy") 读旧清洗模式。依赖 WB_TRIALS 下 acceptance、m7-expansion 的 m1.json、m3/<摘要>/raw 双 JSON、各自 m5～m7 及 v2/m5～m7。M1 记录的本机 PDF 路径须仍可读。按清单登记完整归档，WB_BENCH/runs 下的对照只作补充。不递归扫描原件。不要提交数据、环境配置、回执或截图。

读取时逐份验证 PDF SHA-256、M5 清洗日志与结果、M6 结构与单元、M7 报告的文档及结果摘要一致性和 source_verified。比对 M3 与横评 MinerU 两份 JSON 解析后的值均相等。Docling 按同组文件名、格式和页数关联，没有独立 SHA-256 证明。以下均为已有产物的实测统计。清洗日志按 legacy/v2，问题按 v2 警告/失败，用途依次为术语、RAG、CQ。

|样本|页|MinerU 块|Docling 定位|M5 日志|M6 单元|M7 问题|用途|
|---|---:|---:|---:|---:|---:|---:|---|
|S01 双栏|4|93|118|16/93|84|14/0|阻断、放行、放行|
|S02 双栏表格|6|137|178|27/137|126|10/6|全阻断|
|S03 国标|13|324|357|32/324|186|12/0|全放行|
|S04 地标|16|163|278|29/163|145|7/0|放行、复核、复核|
|S05 扫描件|16|185|222|30/185|152|4/3|全阻断|
|S06 报告|12|107|192|26/107|106|2/0|阻断、复核、复核|

两模式单元数及用途决策逐份一致。旧模式仅 S01 警告数不同，为 23。日志条数不等于改动数。S04 第 2 页和 S05 第 2、4、15 页的 middle_json 缺少 blocks，保留空页。S05 的 MinerU 表为 7 张，Docling 为 8 张，其余五份两端表数相同。Docling 统计 texts、tables、pictures 的 prov 条目，不比较文本准确率，不把表格单元当独立块。67 页均无旋转，M6 与 PDF 页宽高差均小于 0.5 pt。测试覆盖全部页及定位边界，浏览器抽查六份首页及 S01 翻页、缩放和手动旋转，未逐框验证视觉精度或原生旋转、裁剪页。

## 接口与不变量

以 workbench-api/openapi.json 为准。API 目录运行 python main.py，再到 web 运行 npm run types 同步 src/schema.ts。未协调版本升级时两份文件应无差异。组件协议见 src/contract.ts。

- GET /api/v1/documents 按文件名 q、人工 review 筛选，offset 从 0 开始，limit 默认 20 最大 100。返回 items 和筛选后的 total。以下路径均相对 /api/v1/documents/{document_id}，ID 是原件 SHA-256，result_sha256 锁定解析批次。每份只展示一套 v2 基线，初始人工状态 pending，版本 0，没有已发生的审核事件。
- GET 文档详情、/pdf 原件流（200、Range 206、越界 416）、/pages/{physical_page}、/issues 和 /audit。未知资源 404，参数错误 422。页码和 PDF.js getPage 从 1 起，page_idx 从 0 起，printed 仅供显示。bbox 是左上原点、向右向下、相对整页的 [左,上,右,下]，乘渲染 CSS 宽高定位，勿再乘设备像素比。空框不画。MinerU 已归一化。Docling page_no 从 1 起，横向除页宽，BOTTOMLEFT 的上下分别取 1−t/h、1−b/h，TOPLEFT 直接除高。边界裁至 [0,1]，退化框置空。
- MinerU id/path 是 structured_content 的 /pages/i/blocks/j，middle_path 单独指向只读证据，本批按页、块、index、bbox 核对。问题 ID 在 gate_version 内有效，多处证据保留 subpath。Docling 以 self_ref 与 prov 序号独立定位，无 middle_path，只读，不与 MinerU 按序拼接。内容始终按文本展示，表格 HTML 不直接注入页面。
- POST /patches 只向 structured_content 叠加修订，原件、middle_json、原始 structured_content 和历史派生物不变。按文档原子比较 result_sha256 与 base_version，审核和重算也必须携带两者。一个请求一批字段替换，禁止改 ID、框和证据，excluded 代替物理删除。成功版本加一，回到 in_review。POST /review 从 pending 或 changes_requested 进入 in_review，再到 approved 或 changes_requested，重新打开回 in_review。审核也递增版本，无内容变化时有效 gate_version 同步推进。冲突 409 返回 current_version，同页重新读取保留本地草稿，请核对差异并人工合并。审计按时间追加版本、操作者、原因、原值、命令与任务 ID，actor 在正式部署须由服务端核实。
- POST /recompute 只针对该版本单文档，从修订层重建 M5～M7，202 返回 Job，GET /jobs/{job_id} 查询。只发布仍匹配当前版本的完整成功结果，过期标 superseded，失败保留旧报告。gate_version 与 version 不同则问题及门禁已过期，禁止放行。人工 approved 不覆盖任何 M7 决策。逐用途判断 pass 并仅使用 released 单元，review 和 block 不放行。groups 是对应 M7 报告中的组编号。
- 本机 SQLite 保存修订和任务。重启后中断任务标记失败，可重新提交。轮询断开时点击“重新查询任务”。过期时前端暂停审核通过，人工状态与 M7 用途决策独立。
- 回滚用 GET /audit 取目标 patch 事件的 before 数组，按新版本的 edits 提交 POST /patches，注明操作人及原因。多批次应从最新一批逆序操作，每次核对当前版本和变动字段，避免覆盖其他人的修订。最后重新计算 M5～M7。回滚产生新的审计记录，历史版本不会被删除。
