# Phase 0–1 离线复验单

仅在 10.13.14.230 使用。隔离代码目录为 /code/ontology-pipeline/storage-ff55，分支 storage-phase01-230，运行实现 fd5869b52e6a5121c90594101a23c11c01c54686。共享 repo 仍为 b607c79。执行前确认工作目录及 Git SHA，勿在共享目录执行。Python 3.10.12，独立 .venv 复用系统包，PyMuPDF 1.28.2、openpyxl 3.1.5、pydantic 2.13.4、filelock 3.32.3。

## 只读复验与隔离测试

```sh
cd /code/ontology-pipeline/storage-ff55
git status -sb
git rev-parse HEAD
.venv/bin/python -m scripts.migrate_storage --dry-run
.venv/bin/python -m scripts.verify_migration
.venv/bin/python -m scripts.check_storage -v
```

verify 从同步清单、SQLite 只读快照、旧归档及固定 CSV 重新计算，逐文件对照新目录和备份，再从新索引跑 BM25。check 在 data 内独立临时副本验证锁、中断、失败记录、真实版本切换、文本失配及空目录重建，需约 1.4 GB 临时空间。检查锁在 data/.storage-phase01.lock。

## 已执行的写入命令

```sh
.venv/bin/python -m scripts.migrate_storage --apply
.venv/bin/python -m scripts.check_storage_idempotence
```

初次仅对空目标执行，认领文件 migration.json 绑定 sync_manifest.json。幂等脚本先 verify，再对相同批次重跑 apply，对比两根、备份下全部文件 SHA、mtime_ns、inode。存在差异立即停止，保留现场。需要恢复派生索引时单独运行 `.venv/bin/python -m scripts.rebuild_indexes`，再执行 verify。此操作会替换四个派生文件，不用于日常只读复验。

## 对账口径

相对 /code/ontology-pipeline/data 的输入 legacy 只读，输出 ontology-data，备份 backups/storage-phase01。输入清单 SHA256 为 63cbf3694acfde9d3e48eeeb8842f983ed5a328625c1525412e435f647e3d74e。七组目录按相对路径排序，逐行连接路径、大小和 SHA256（制表符分隔，LF 结束），核对目录摘要和 2 份 SQLite 校验结果。共 21,287 个清单内文件，不含清单本身。

查看 ontology-data/reports/phase01-63cbf3694a 下的 quality_summary.json、coverage.csv 和 regression.json。覆盖表每批一行，归属由 number、source_sha256、result_sha256 确定。验证目标为 138 原件、131 目录、143 批次，135 PDF 28,233 单元中 11,978 ready，3 DOCX 186 范围、132 准入、41 块。严格 7/345/151，降级原始 47/1016/435，去重 45/1013/432。四个索引按 registry、queue、chunk、ontology 顺序为 131、124、583、313 行。M7 的 CQ 许可范围与 RAG 许可范围不同。

26 个事件、6 个 heads、8 资产、9 候选、8 活动指针和 2 次激活原样保存在 ledger.json 及独立备份。事件按文档追加，补丁绑定原始页、框和文本 SHA。20 处 f554ea94 补丁及 cc4aa4ac 的有效豁免保留。3、41、101 的离线当前结果与审核所指版本不同，须重核。工作台的活动指针单独保全，不能用试迁 current 覆盖。旧库其他表及 BLOB 仍由同步快照保全。

34 份缺陷 242 项、39 号 4 项、5 份封面基线及 6 份 block 未误放。文本 BM25 的 41 题覆盖 40，证据 Top5 为 38，同源 Top5 为 39，末 11 题 MRR@5 为 0.450，含标题为 0.5530303。含标题证据 Top5 为 37，方案对此字段只考核 MRR。

## 回退与限制

未切读，回退只需停用独立命令，继续沿用旧读取链。保留新根、快照和备份供排查。禁止删除旧目录、合并代码、操作线上服务或向量库。试迁根锁定 Linux 路径。未做 Windows、8547、S2、P1/P2 或正式切读验收。没有从头重算带 BLOB 的工作台全部派生字段，按原字节保全 heads 并重放版本、审核、覆盖层及豁免关键字段。未重跑 MinerU、OCR、LLM，降级依据经同步清单核验的既有 S4 凭据。未证实的换版、重扫关系不得自动发布。
