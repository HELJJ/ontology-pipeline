# M1～M7 集成验收

从本工作树根目录运行。入口限定为 Windows 上的 `E:\ontology\知识库文档` 和两份已授权原件。原件只读，输出均在 Git 忽略的 `data/`。不需要其他工作树。M3～M7 模块说明中的跨树示例仅为开发记录。

M5 至 M7 的 legacy 结果和汇总保留在 data/acceptance 下，V2 在 data/acceptance/v2 下。两套结果共享原始回执和 M3、M4。请按清洗模式选择对应目录，详见 [语义单元读取与双模式验收](src/step1_ingest/processing/M6_SEMANTIC.md)。

## 首次运行

以下为 PowerShell 命令。使用有本地依赖缓存的 uv 和 Python 3.14。已有兼容环境可直接执行最后一条。只用项目中的 PDF 依赖、标准库 unittest 和 Ruff。

```powershell
uv venv --offline --python 3.14
uv pip install --offline --python .venv/Scripts/python.exe "pymupdf>=1.24.3" "httpx>=0.27" "pyyaml>=6" "python-dotenv>=1" "pydantic>=2.6" "ruff>=0.4"
$py = '.venv/Scripts/python.exe'
& $py -m scripts.run_step1_parse live
```

- 仅在有 230 内网解析授权时用 live。首轮使用空的 `data/parsed/mineru` 和 `data/acceptance`。M1 对全库递归预检，核对样本路径、SHA-256、页数和等级。止水带只走 M2 本地门禁，必须因 restricted 拒绝。M1 的 BLOCKED 单列保留，来源错误会中止。
- 先 GET 检查 230 的健康、API 和档位。按顺序只处理 4 页郭少军论文和 13 页 GB 21009 标准。M2 创建任务前重新预检并绑定白名单摘要，固定 `http://10.13.14.230:5002`，standard / auto / default，单任务预算 3600 秒。服务可能复用源文件缓存。内网明文 HTTP，无签名或独立第三方认证。
- 通过任务和文件两个 GET 接口核对原件名、大小、任务、文件 ID、状态、输出大小和 SHA-256。原件摘要由客户端预检和上传前校验，服务回执未提供原件签名。仅匹配的 ZIP 可交给 M3。M3 核对散文件、CRC、页序与资源，M4 从归档读双 JSON。M5 清洗 M4，M6 只接 M5，M7 检查 M6 并指定同一 M3 证据根。
- `data/parsed/mineru/<原件摘要>` 保存 M2。其余在 `data/acceptance`，包括 m1.json、每份原件的 *.receipt.json、m3 下含 raw 与 normalized 的摘要目录、m5、m6、m7 下的同名摘要目录。M7 的 quality_report.json 为逐项复核依据。WARNING 表示需要人工检查，FAILED 或未核验证据会中止。退出成功后查看对应模式的汇总 JSON，其中 seconds 按秒计，m2_action 标明新任务、续查或复用。

## 续查和重跑

```powershell
# 超时后仅 GET 续查及核实，不会 POST 或 PUT
& $py -m scripts.run_step1_parse resume
# 两份均已下载且已有服务回执时，全程离线
& $py -m scripts.run_step1_parse offline
```

每次都会重新做 M1。live 遇已有结果只核实，遇 .pending 自动仅续查。resume 在下一份尚未提交时会停止，此时可用 live 继续。若任务状态不明、仍要求上传或存在异常退出遗留的锁，先核实本机进程和服务端原任务，切勿删除凭据后重复投递。远端结果会过期，请保留本地回执和 ZIP。M3 重跑逐字节核对已有目录，差异即停止。M4～M7 成功重跑会重写派生文件，失败时不要使用旧文件。要独立复测新任务，先确认两份均已完结并单独保全两处输出及任务凭据。

## 本树回归

```powershell
& $py -m unittest discover -s tests -v
& $py -m ruff check .
& $py -m ruff format --check .
& $py -m compileall -q src scripts tests
```

使用干净环境，避免遗留的 M5_INPUT_ROOT、M6_INPUT、M6_CLEANED_INPUT、M7_REAL_ROOT、M7_M5_ROOT 和 M7_M6_ROOT 指向其他位置。测试只用真实数据，缺输入可能跳过。请同时核对通过数和跳过数。M4 的 ZIP 摘要按本次 M3 清单核对，交叉摘要拒绝测试使用本次两份服务回执。固定的页块分布、公式、邻文定位及告警数用于发现解析变化。若出现差异，保留当前产物供查证。
