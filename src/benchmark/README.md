# 真实文档串行解析基准

在仓库根目录执行。实测环境为 Python 3.13.15、httpx 0.29.0、PyMuPDF 1.28.2、python-docx 1.2.0、openpyxl 3.1.5。原件按文件名从本机知识库读取，不随代码分发。清单在 scripts/run_parser_benchmark.py。默认输出 data/benchmark/，只在本地保存。

~~~powershell
python -m pip install httpx pymupdf python-docx openpyxl
python -m src.benchmark.inventory
python scripts/run_parser_benchmark.py --skip-existing
python scripts/audit_parser_benchmark.py
~~~

仅复算本地指标时用 --eval-only。指定 --only-samples 加清单中的完整 ID 或 --only-engines 加 mineru、docling、deepdoc、native_office 可缩小范围。离线审计要求清单全部运行完毕，复查原件哈希、产物存在性、字符计数、Docling JSON 一致性并生成 audit.json。跨机器复制后需重建 meta.json 中的绝对路径。

每次只启动一个运行器。禁用代理和跳转。MinerU 默认尝试同级 feat-mineru-parser 工作树的 data/parsed/mineru/<sha256>/record.json，核对原件哈希后才读取缓存。指定 --mineru-cache 到不存在的路径可禁用。切换引擎配置、版本或原件时使用新的 --out-dir 并同步指定盘点 --output。超时先确认前一服务完成，避免叠加请求。

eval_metrics.json 的二元字符重合率衡量与文本层的接近程度。扫描件、错码字体、公式、Markdown 标记和表格序列化都会影响该指标。核对渲染页和原生单元格后，按样本完整 ID/引擎名提供七项人工分给 evaluator.score_review，依次为文本、顺序、层级、表格、语义、溯源、集成。0 缺失，1 严重缺损，2 需重组或复核，3 局部修复，4 抽点可直接使用。性能由实测秒数计算。人工结论与摘录仅存放在忽略目录内，不自动套用于新结果。
