# M2 单文件 MinerU 解析

在仓库根目录使用 Python 3.10+。项目已声明 PyMuPDF、httpx、PyYAML 和 python-dotenv，执行 `python -m pip install -e .` 即可。客户端无需安装 MinerU。

## 配置与运行

先用 `--check-only` 运行本地 M1。去掉该选项会把获准文件送到 230，限授权内网使用。环境变量优先于仓库根目录的 .env，须明确指定已核实的源地址，客户端只允许此地址。当前部署为 HTTP 明文、无鉴权，不读取或发送 PARSER_API_KEY。禁用环境代理和重定向，上传和下载链接必须与服务源和预期资源路径完全匹配。

```powershell
$pdf = 'E:\ontology\知识库文档\GB+21009-2007矿用炮孔钻机.pdf'
python -m src.step1_ingest.parser_client --check-only $pdf
$env:PARSER_MINERU_URL = 'http://10.13.14.230:5002'
python -m src.step1_ingest.parser_client $pdf
```

`configs/settings.yaml` 的 parser 下可调 timeout_seconds（单次远程流程的秒数预算，默认 300，轮询、请求及下载分块检查剩余时间）、max_concurrency（单个 MinerUClient 实例同时处理的文件数，默认 1，范围 1–16）、get_retries（单次 GET 的额外重试次数，默认 2，范围 0–5）。多线程调用请共享同一实例并传入 Path。M1 在进程内串行执行。独立 CLI 进程不共享并发配额。

## 任务与结果

仅支持单个 PDF。PASS 和 WARNING 放行，保留 recovery 详情。BLOCKED 在创建任务前拒绝。MinerU 4.4.6 的 POST /v1/tasks 使用 standard、auto 和 default，发送文件名、大小及 SHA-256。GET 查询任务，若仍需上传则重新核对内容摘要后 PUT 原始字节。服务可命中摘要缓存。轮询间隔从 1 秒渐增至 5 秒，要求任务和文件均 completed 才下载 ZIP。partial、failed、canceled 和异常响应均视为失败。

成功时输出 JSON，退出码 0。拒绝、远程失败、超时或已有结果退出 1。参数、配置、文件或响应格式异常可退出 2。结果位于已忽略的 `data/parsed/mineru/<sha256>/`。单文件、下载包及每份提取文件各限 256 MiB，ZIP 声明解压总量限 1 GiB。仅写固定文件名，非空 markdown.md、middle_json.json 和 structured_content.json 均检查后才整体发布目录。两份 JSON 必须含连续从零开始的页码、与 M1 一致的页数和非空文档内容块。record.json 保存任务号及预检信息。图片等附件保留在 result.zip，未独立解压。页数校验无法证明 OCR 或语义准确。

仅对 GET 传输失败及 HTTP 408、429、500、502、503、504 指数退避重试。POST 和 PUT 不自动重放。同摘要使用排他 .lock，提交前创建 .pending。超时或下载失败后用相同命令续查已有任务，仅当服务仍明确要求上传时才再次 PUT。已有成功目录拒绝覆盖。若 .pending 为空或损坏、任务失败或过期，请先在 230 核实状态，再决定是否移走该文件重新提交。异常退出遗留的 .lock 也应先确认没有运行中的进程再移走。退出客户端不会取消远端任务。

## 离线复核

运行 `python -m unittest tests.test_mineru_real -v` 可复核三份本地原件的 M1 判定及两份已有 ZIP 的页码、内容和落盘一致性。测试不联网，缺少真实原件或结果时显示 skipped。

## 超时后只续查

在 230 实测中，13 页 WARNING 服务端耗时约 748 秒，超过 120 秒和 300 秒的客户端预算。超时后同一摘要的 .pending 仍保留原任务号，最终通过 --resume-only 完成下载，两个 JSON 的页码均为 0–12。使用同一工作树和原 PDF，保留 .pending。以下命令重新做 M1，按 SHA-256 找到任务，只使用 GET 查询及下载。若无记录、文件已变更且无对应任务，或仍需上传，会停止。续查也受 timeout_seconds 限制。

```powershell
$env:PARSER_MINERU_URL = 'http://10.13.14.230:5002'
$pdf = 'E:\ontology\知识库文档\GB+21009-2007矿用炮孔钻机.pdf'
$sha = (Get-FileHash -LiteralPath $pdf -Algorithm SHA256).Hash.ToLowerInvariant()
(Get-Content -Raw "data/parsed/mineru/$sha.pending" | ConvertFrom-Json).task_id
python -m src.step1_ingest.parser_client --resume-only $pdf
```

成功后 .pending 被清理，可在同摘要目录 record.json 的 task_id 核对任务号。
