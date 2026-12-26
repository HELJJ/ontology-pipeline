# M3 离线原始归档

在本工作树根目录运行，Python 3.10+，仅用标准库。以下 PowerShell 命令逐份发布真实 M2 结果。输入为 M2 的扁平目录，目录名是原 PDF 的小写 SHA-256。

```powershell
$base = '..\feat-mineru-parser\data'
$review = "$base\outputs\m2\review\M2-review.md"
foreach ($doc in Get-ChildItem "$base\parsed\mineru" -Directory) {
    python -m src.step1_ingest.storage $doc.FullName --review $review --output data/outputs/m3
    if ($LASTEXITCODE) { throw $doc.Name }
}
```

成功时输出 JSON，含绝对路径 doc_dir、published 或 unchanged、文件数（不含清单）与各视图引用数。失败退出码 2。默认示例按当前 M2 复核表列匹配原件摘要、大小、页数、预检等级、任务与文件 ID、ZIP 大小及摘要。若没有该格式的表，可以用 `--zip-sha256` 替换 `--review`，此时调用方须独立确认该摘要和原件、任务的对应关系。程序不读取原 PDF，不联网，不从 ZIP 推断原件身份。

## 交接与版本

每个 `<output>/<原件 SHA256>/` 是一个 doc_dir。

- `record.json`、`result.zip` 保留 M2 原字节。
- `raw/middle_json.json` 用于证据定位，`raw/structured_content.json` 用于内容处理，`raw/markdown.md` 用于人工阅读。三者逐字节核对包外文件。图片相对路径以 `raw/` 为基准，保留 `images/` 子目录。
- `manifest.json` 版本 1 保存来源记录、各文件字节数与 SHA-256、包成员 CRC32 和三份引用列表。清单不自哈希。

每份在输出根同卷临时目录校验后整目录重命名发布。重跑逐字节检查记录、ZIP、清单和完整 raw 树，保留 normalized 等下游目录。遇缺失或差异报错，旧版本不动。新版本使用独立的 `--output` 根目录，保留旧根供原有证据回溯。使用受信的本地输出目录，避免多进程同时改写同一目标。

## 验证边界

记录上限 1 MiB，原件声明、ZIP 和单成员各 256 MiB，总展开 1 GiB，最多 10000 项。逐项读取校验 CRC，仅接受 stored/deflate、三个固定文件和 images 下的 WebP，限制 ASCII 路径与深度，拒绝特殊文件、加密、重复与大小写冲突。按当前 MinerU 格式检查完整页序、两个 JSON 的 image_path/image_source 和 Markdown 内联相对图链。未实现通用 Markdown、HTML 或图片解码器。

真实回归中论文 4 页 93 块、5 张图、2 条 Markdown 图链，标准 13 页 324 块、3 张图、0 条图链。另用本机 Pillow 完整解码 8 张图。交叉使用两份真实摘要、在临时副本中交换 Markdown 均触发拒绝。未构造恶意包。

联调使用本树 `data/outputs/m3-m4/<原件 SHA256>` 副本。在同级 feat-document-schema（05d336f）根目录使用其已有环境，设置 `$env:PYTHONPATH=(Resolve-Path .cache/m4).Path`，对每个绝对副本路径执行 `python -B -m src.step1_ingest.parsers.pdf.normalizer $docDir`。以 Document.model_validate_json 回读 normalized/document.json，与 normalize 结果一致。M4 两项真实测试均通过。将上例输出根改为 data/outputs/m3-m4 重跑，两份下游 JSON 摘要不变。
