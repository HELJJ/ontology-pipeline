# SAMOD 首批五题接入 8546 自测交接

2026-12-28 已更新首点聚焦及窄屏显示，线上自测通过，待独立复验。入口 [公路隧道二次衬砌施工质量控制指南 v5](http://127.0.0.1:8546/ontology?doc=cc4aa4ac5046f7225314e9d6d65b7c16b2e4bb31057dd08fa4204b924551b79d)，亦可在本体构建中点该文档“查看成果 · SAMOD”。默认能力问题，查询汇总可展开每题的 SPARQL、答案、返回行及 PDF 跳转。

## 首点与窄屏修复交接（2026-12-28）

独立验收 C:\OntologyWorkbench\audit-febd47\report.md 第 4、5 项复查。当前代码由 da12e2fd2e949c013732edbdec822f7e4bde2261 和 ee1f5f084080575af7c925a037776f6912a3e618 交付，沿用原载荷、文档和权限。当前前端入口 index-DEug1zzU.js，图组件 Studio-B9NRk212.js、Studio-MERX6UBo.css。下文“首版”记录用于追溯，复建请使用当前提交的完整补丁，不能在旧补丁上重复应用。

**复现与修复**　证据根目录 F 为 C:\OntologyWorkbench\focus-dd665。隔离端口 20671 的旧版复现见 repro.log 和 repro 子目录。首点防水板后详情挤占画布，ResizeObserver 再次适配全景，390 宽首条记录仅约 11×2 px。目录长标题不换行把页面撑至 466 px。现在根据图容器宽度决定布局，详情展开完成后重新定位选中卡。窄屏默认纵向滚动浏览全部实例，类型和原文依据内联，点按增大卡宽及字号。超高卡片可在卡内滚动，底部“返回全景”恢复列表。宽屏保留完整关系全景和原缩放控件。目录标题换行。变更限于 GraphStudio.vue，六文件补丁重放见 F/final/compare.log。

**真实 U7**　按相邻 feat-ontology-integration 的 src/ontology/integration/README.md 找到既有 data/o8/browser/docs.json。其隔离副本 F/u7.json 的 SHA256 与原件均为 1f1b3afcd775b8e62249454e03e98ecfe41e12ea266df261904c360d7d59d973。设置 O8_DOCS 为该副本后运行 node --test contract.test.mjs src/ontology/*.test.mjs，18 过 0 跳，见 u7-final.log。覆盖 7b181bb8 v2 approved、7 个双放行单元、术语及导出限制，c4d032c8 历史 pending 拦截。现网状态另见 gates.log，钻机 v6 approved、82 双放行，指南 55，两待审、一审核中、两质检失败均阻断。未回写任何样本。

**浏览器与回归证据**　最终版只看 F/final 下截图和日志。Chrome 无头、同源 GET，20671 隔离库及本体 API，文档和 PDF 只读本机 8546。运行 scripts/check_samod_focus.cjs，参数为端口。四个宽度均用 844 高，directory、fresh-card 分别检查首次进入后点目录和点图卡，switch-card、switch-directory 检查切到钻机再切回的首点，last-directory 检查末卡。每例等 750 ms 后测量，校验选中标题、属性、证据抽屉、返回全景及页面宽度。截图为 端口-宽度-场景-before/after.png，320 另有 last-directory-end.png。测量单位为 CSS px。

|宽度|首卡宽度变化|默认卡片及属性行|页面宽度|
|---|---|---|---|
|1500|48.3 → 503.7|35 / 101|1500|
|420|331.2 → 368|35 / 171|420|
|390|304.2 → 338|35 / 171|390|
|320|241.2 → 268|35 / 171|320|

- 两种环境各 20 例通过，中心偏差均小于 1 px，目录始终包含 35 实例 171 行。窄屏标题 17 → 20 px。见 iso-focus.log、live-focus.log。live-tabs.log、iso-tabs.log 还检查搜索“钢筋安装”后再选末卡，320 宽中心偏差 0.17 px。测试为桌面 Chrome 模拟视口，未做手机真机触控验收。
- F/final 下 iso-ui.log、live-regression.log、live-tabs.log 与各页签 txt 覆盖五题 SPARQL 和答案、PDF 五页框、钻机原 9 题、八页签切换、软管检索、文档库、任务和 RAG。F 下 count.log 为 169 份 SSR 计数零错，graphs.log 为三图各 911，35 实例、96 断言、185 关联，返回行数均 1/2/2/1/3。download.log 和 search.log 仅在隔离副本测试授权摘要注入、换行、破损拒绝与普通检索，未发起线上授权。
- F/final 下 deploy.log、post.log 核对 14 表完整性及摘要、文档队列、两原报告、试验版本和下载。三构建各三格式均 409，事项 66 保持原状。dry.log 为最终版静态副本回滚演练，恢复 404 个文件及摘要。仅有构建包大小警告。未改业务数据或授权，未触碰盲测、历史提取或外发。

**回滚顺序**　较早候选版本经追加 320 宽末卡测试发现卡高 380.5 px 超出 324.3 px 画布，中心偏差 28 px，已在线撤回并恢复原 404 文件。最终版采用独立备份 F/backup-final-6178a43，保留原静态树 dist、old.json、release.json。更新仅新增 18 个资源，原子替换 index.html，未重启进程。回滚前确认无并发或后续发布，先留存现场；若摘要不符须先人工比对。以下命令只撤回本次前端修复，恢复首版 SAMOD。只有确需撤回整个 SAMOD 功能且已恢复首版时，才适用文末首版回滚步骤。

~~~powershell
Set-Location C:\OntologyWorkbench\focus-dd665
& C:\OntologyWorkbench\wb-upload\env\Scripts\python.exe -B -X utf8 final_release.py verify
# 仅需撤回修复时运行
& C:\OntologyWorkbench\wb-upload\env\Scripts\python.exe -B -X utf8 final_release.py rollback
~~~

## 首版版本与来源

- 本分支 samod-8546-integration。离线基线 3295f5a0df29c2a2503f3c672db0d17444470848，交接依据为根目录 SAMOD-batch1-e2e-report.md、O3-samod-5cq-report.md 及 C:\Users\Administrator\AppData\Roaming\orca\agent-session-attachments\c0eae3e6-260c-42ab-8aa0-eb976d670de1\report.md。仅消费 runs/evidence_pipeline/samod_batch1 下 workbench_8546/workbench_8546_payload.json、abox 和 compiled 产物。未重跑历史提取、未接触盲测。
- 应用代码提交 f26450c5676311d421b29baeeb2deb56886de4b5。完整增量在 scripts/samod_batch1_8546.patch，针对独立前端树 1789769d4d047b09efab5c6ebb24aff6abe0c940。重建时在该版本的干净 Git 工作树根目录 git apply 补丁，将上述载荷复制到 apps/workbench-api/samod_batch1/ 下，在 apps/workbench-web 使用锁文件依赖执行 npm run build。此补丁已包含原计数修复，勿叠加旧补丁。未改变相邻工作树。
- 实际为 C:\OntologyWorkbench\server.py 启动 wb-upload，127.0.0.1:8546，原 PID 50100，现 34616。原 ontology_api.py 与 1789769 同 blob fe1b3145cfaca8d528c677961755a07b1a736299，原 dist 全部 296 个基线文件与重建一致，另有 90 个保留文件。沿用本机已有隔离草稿和依赖，经核对修改后重新构建及验证。现入口 index-BUKM3ymb.js，Studio-CbcnLtmO.js，服务端 ontology_api.py SHA256 6d1a3171e610e40f0e0f49995439032aca7bad8426faa140a9afc827e2da7f07。补丁在独立 Git 副本重放，六源文件统一 LF 后与构建输入相同。
- 试验版 0.1.0-experimental-samod-batch1，构建标识 a577af1a913fd8ec86ef78426920fb0f72848c068a23635ea8bb8a84ec8be602。载荷 LF SHA256 82ef7b7ba864d30bb557e986240ae5fb716e30a5f5d0bb157fe58e8d986e0cb2。仅在 /api/v1/ontology/builds 的 experiment 暴露，原 builds 两项不变。报告要求唯一匹配的 revision，文档摘要见入口，结果 18b563eceed509142688858bf57a894a5bfedf07e0c6d70eee6b4e17f0a2aba3，版本 5。每次读取核验当前放行和 6 单元的文本、物理页、块及框。试验检索限这六个双放行单元的原文子串，普通检索逻辑保持。展示离线验收结果，不提供任意 SPARQL 执行、构建记录写入或审批。原工作台另有构建控制，未触发。

## 首版自测证据

证据根目录 W 为 C:\OntologyWorkbench\samod-8546-3295。含本地资料与备份，勿外发。隔离副本 19746 以 SQLite 在线备份及独立 API 运行，浏览器文档和 PDF 通过本机原服务 GET，已停止隔离服务。先隔离通过再切换。19746-*.png、8546-*.png 各十张。browser.log、regression.log 记录线上两轮 Chrome，脚本 scripts/check_samod_8546.cjs 只准本机 GET，需 Chrome 和可解析的 playwright-core，在证据目录运行会写截图。

- A112、A111、A045、A101、A057 返回 1、2、2、1、3 行。逐题核对答案、查询、返回行及新窗口实际 PDF 选框，对应页/块为 12/12、12/11、6/2、11/7、7/2。三图各 911 条、35 实例、96 断言、185 关联，graphs.py 与 graphs.log 可复验。
- 八页签、软管检索、点击实例聚焦和属性来源、切换矿用炮孔钻机再切回、文档库、任务、RAG 已测。23 术语、5 CQ、372 TBox、171 ABox 展示行。宽屏 35 卡 101 属性，窄屏 35 卡 171 行含内联类型等。窄屏总览缩放较小，可点击聚焦或下滚查看默认展开的 35 实例 171 行完整目录。
- old.render 和 fixed2.render 使用临时目录 audit99f16/render.cjs 与 169 份诊断。尝试数错误从 163 降至 0。build3.log 构建通过，有包体积警告。node2.log 17 过 1 跳，历史 U7 用例未配置 O8_DOCS，其预期待审状态与现 v6 已审不符。
- download-final.log 隔离临时副本注入摘要匹配函数测试 HTTP 成功路径，未写审批。TTL/OWL 检出含 687/1017 个 CRLF，原字节被拒，转 LF 后三份响应同图，任一文件损坏三种均拒。线上仅部署载荷，未接业务授权提供方或 RDF 文件，下载按钮禁用，三种请求均 409。

|格式|LF 字节|SHA256|
|---|---:|---|
|TTL|38988|23cd81ad19d74357282bdc1092eb0f241b9d14b0d48e0081c1fa6a16cb011bdf|
|OWL|76135|31f237696b7ed2b9151edcc61649695a93633ca39cf492d59860ec2e1051469c|
|JSON-LD|94228|d7eb8b25ab1b8f433d56483626ade4d7e0d992197357db1482d94bcec7b98bc7|

- deploy.log、post.log、compare.log、before.json、after.json 记录前后文档队列及两原报告摘要相同，14 表内容相同。事项 66 矿用炮孔钻机 v6 保留原 approved 文档状态，e1668b570 验证构建未导出，058822c50 未业务验收，两者三格式均 409。没有代审批、外发、迁移或改动历史缓存。未测会改变状态的流程。
- 标准时效未知，M7 WARNING，A101 仅一般工况，特殊工况、“及”和台车粒度仍待业务裁定。A057 是强制防范替代题。O3 总体 13/20 未变。

## 首版回滚

W 下 backup-f26450c 保存原 dist、ontology_api.py、两库一致性备份、db.json 及 release.json。只替换 API 文件和 index.html，新增 18 个静态资源、一个模块及一个载荷。原 385 个非入口静态文件逐一核对保留。回滚前确认没有运行中工作、后续部署或他人变动，先保留现状。PowerShell 在 W 下执行下列命令。verify 依赖切换时的数据快照，若后续业务变化需人工区分。rollback 校验文件摘要，使用 control.py 停启，恢复两个入口并仅移除清单中的新增文件，不还原数据库。若检测到文件冲突则停下人工比对，勿覆盖新改动。回滚脚本未在线实跑。

~~~powershell
Set-Location C:\OntologyWorkbench\samod-8546-3295
& C:\OntologyWorkbench\wb-upload\env\Scripts\python.exe -B -X utf8 release.py verify
# 仅需撤回时运行下一条
& C:\OntologyWorkbench\wb-upload\env\Scripts\python.exe -B -X utf8 release.py rollback
~~~
