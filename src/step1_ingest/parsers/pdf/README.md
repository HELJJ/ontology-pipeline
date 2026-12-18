# M1 本地 PDF 登记与预检

在仓库根目录使用 Python 3.10+，按项目声明安装依赖（`python -m pip install -e .`）。单独使用此模块只需要 PyMuPDF ≥ 1.24.3。程序只读原文，不调用 OCR、MinerU 或 LLM。

```powershell
python -m src.step1_ingest.parsers.pdf.preflight
python -m src.step1_ingest.parsers.pdf.preflight --help
```

不传路径时扫描 `data/raw/corpus` 和 `data/raw/seed` 下的 `spec`、`process`、`case`。也可在命令末尾传一个或多个真实文件或目录，替代默认输入。含空格的路径请加引号。递归扫描忽略扩展名大小写，跳过子级符号链接及 Windows 重解析点。按绝对路径稳定排序，根据路径中的 corpus 或 seed/子类确定来源，其余标记 external。

默认写入 Git 已忽略的 `data/outputs/step1_index/pdf_preflight.json`，重复运行替换同一份清单。用 `--output` 指定独立的本地 .json 文件可保留不同批次。报告含绝对路径，请保存在受控目录中，不提交或上传。标准输出打印 JSON 统计。退出码 0 表示执行完毕且没有阻塞项（包括空目录），1 表示报告已生成但存在来源错误或阻塞文档，2 表示参数、历史记录或报告写入错误。

## 如何读清单

- `documents` 按 1 MiB 分块计算的完整 SHA-256 去重。文档 ID 为 sha256 前缀加完整摘要。每份保留字节数、全部来源与类别、页数、加密标志和抽样证据。无法取得的属性为 null。路径重叠只计一次，内容相同的不同路径全部保留。
- `source_errors` 单列无法遍历、读取、稳定计算指纹的来源，标记 BLOCKED，不计入唯一文档数。已取得指纹但预检失败的文档保留在 documents 中，沿用 encrypted、damaged 或 read_error。
- `stats` 的 hashed_sources 和 by_category 按已登记来源统计，duplicate_sources 为来源数减唯一文档数。状态和决策按唯一文档统计，by_kind 只统计预检成功项。by_preflight_level 统计各等级份数，省略零项。known_pages_by_level 列出三个等级各自的已知页数。

## 预检等级与自动恢复

| preflight_level | 判定 | 后续处理 |
|---|---|---|
| PASS | 权限允许，页数有效，常规抽样完成，无自动恢复 | 进入增量判断 |
| WARNING | 打开或抽样时触发自动恢复，权限复核和全部页面验证通过 | 保留警告，进入同一增量判断 |
| BLOCKED | 密码、权限或可读性无法满足要求，页数无效，读取或验证失败 | 不送解析，查看 error 和 access_status |

PASS 和 WARNING 沿用 `preflight_status=success`，单独出现 WARNING 时退出码为 0。下游按 `needs_parse` 选择待解析文档，保留 preflight_level 供复核。WARNING 不代表已成功解析。

触发自动恢复后，程序核对页数为正且稳定，逐页加载、读取文字及图片信息、检查页面尺寸并在内存中以 36 dpi 灰度渲染。任一页抛错、渲染尺寸无效或验证中新出现 MuPDF 诊断信息即阻塞。扫描页或空白页没有字母数字也可通过。验证只检查技术可读性，不能保证符号、版式或语义准确。

`recovery` 为 null 表示未进入恢复验证。进入验证时记录触发阶段 stage、诊断原因 reason、分辨率 dpi、加载数 loaded、内容读取数 content_read、渲染数 rendered、未提取到字母数字的页数 pages_without_text、结论 verified，以及发生页级失败时的物理页码 failed_page。分类仍使用相同的抽样页。MuPDF 诊断缓冲区由进程共享，调用方应在同一进程内串行执行预检。程序不写回 PDF，也不保存页面图像或正文。

## 访问权限与可读性

保留原 JSON 结构和退出码。每份文档记录 `encrypted`（检测到加密）、`needs_password`（需要打开密码）、`extraction_allowed`（常规复制权限位），未知时为 null。仅开放辅助功能不足以允许常规提取。程序不尝试密码，不绕过限制，不另存 PDF。

| access_status | 处理 |
|---|---|
| allowed | 无需打开密码且允许提取，继续结构检查、抽样、分类及增量判断，包括满足条件的加密 PDF |
| password_required | 需要打开密码，阻塞，不检查正文 |
| restricted | 禁止常规提取，阻塞，不检查正文 |
| unknown | 无法确认权限或打开失败，阻塞，详见 error |

`read_status` 保留原有取值。sampled 表示已完成分类所需的抽样，failed 表示抽样或全页验证中断，not_checked 表示未进入抽样。是否放行仍以 preflight_status 为准。沿用的 encrypted 阻塞状态包括需密码和受限的加密文件，具体原因看 access_status。权限未知按 read_error 或实际结构错误记录。

CLI 输出和报告 stats 中的 encrypted_documents 统计检测到加密的总份数，encrypted_preflight_success 统计其中通过预检的份数。by_access_status 和 by_read_status 分别汇总访问条件和抽样读取结果。PDF 权限位不能替代业务授权，预检也无法保证外部解析服务接受加密文件。

## 初判与增量决策

均匀抽取最多 9 页，含首尾。samples 记录从 1 起算的页码、可提取字母数字及汉字数量、单张图片与页面相交的最大面积占比。字符数至少 30 且占比低于 60% 时判为 electronic。字符数不足 30 且占比至少 60% 时判为 scanned。其他页面为 uncertain。忽略不确定页后，两类并存为 mixed，仅有一类则采用该类，无明确证据为 uncertain。阈值未经业务校准，OCR 文字层、拼图、短页及未抽到的页面可能影响判断，抽样不能证明全文件完整。

可通过 `--records` 传入已有真实解析历史，采用 UTF-8 JSONL，每行一个对象，必须含字符串 parse_status。仅 success 且 sha256 为对应原文完整的 64 位十六进制摘要才作为成功凭据。没有历史时不推断已解析，预检清单不能充当解析历史。历史缺失必要字段或格式错误时停止并保留原报告。

`preflight_status` 独立于 `parse_status`。预检失败对应 blocked，成功且匹配历史成功摘要对应 already_parsed，其余成功文档对应 parse。仅 parse 的 needs_parse 为真。重复预检不会自行生成成功解析记录，同路径内容变化需按新摘要重新判断。
统计中的 known_pages 汇总所有唯一文档可读的页数，包括受阻文档。unknown_page_counts 统计缺失页数的文档数。preflight_success_pages 仅合计预检成功的唯一文档页数。
