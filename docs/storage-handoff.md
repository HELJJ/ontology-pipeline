# 230 审核和索引阻断项复验 · v1.2

当前交接以此节为准，旧版命令仅作历史记录。全量测试运行提交 0b64c8360de8c20812067514459ad6a02eea8c92，后续仅补证据导出脚本和文档。最终包内 REVISION 标明交付 SHA。原分支 storage-phase01-230，原试迁代码 storage-ff55 和原目录 data/ontology-data、data/backups/storage-phase01 不参与写入。所有下述相对路径以 10.13.14.230 的 /code/ontology-pipeline 为基准。

## 独立复验

代码在 storage-1174，专用 .venv，Python 3.10，复用系统依赖。已在 t117 下物理复制 ontology-data、backups，legacy 只读。不要把包内报告解压到数据根。验证时位于代码根，使用下列命令。第一个测试只改临时副本，第二个需要约 1.4 GB 临时空间。

```sh
cd /code/ontology-pipeline/storage-1174
git rev-parse HEAD
git status -sb
.venv/bin/python -B -m scripts.check_storage_safety -v
.venv/bin/python -B -m scripts.check_storage -v
.venv/bin/python -B -m scripts.migrate_storage --dry-run
.venv/bin/python -B -m scripts.verify_migration
.venv/bin/python -B -m scripts.storage_evidence
```

需要在该隔离副本重跑时，运行 `.venv/bin/python -B -m scripts.check_storage_idempotence`。先 verify，再 apply，比较源、隔离根、备份每个文件的 SHA256、mtime_ns 和 inode。独立重建命令为 `.venv/bin/python -B -m scripts.rebuild_indexes`，会撤下隔离根当前四表并重发。校验失败先检查 t117/ontology-data/publication.json 与异常，恢复可信输入后重新执行重建及 verify。保留 .withdrawn-*，不可直接改回旧代。原始读取链从未切换，回退时停用新命令即可。

## 对照证据

- 修复前在 21bddb7 的独立 checkout 用只读参考脚本 negative.py 复现，损坏 heads 派生字段仍通过，14 号外层 7 内层 6 重复 seq 6 被写入，两份 policy_digest 全零样本仍各发布 3、9 块，14 号重建报错后仍能读取旧 82 行本体。
- 修复后 full.log 记录六组负向恢复测试及四组既有检查。逐项破坏 gate、quality、issue_count、printed、issues、waiver.released 均拒绝。evidence.json 给出 6 个重算状态摘要，覆盖 26 事件、3 个准备 BLOB 校验、2 次作业 BLOB 投影，41 号豁免 released 为 RAG 59 和 CQ 55。101 号恢复 20 处 overlay、17 项 printed。只比较派生状态，不再调用解析器生成新的 M7。
- 14 号重复序号、内外版本、批次、动作、证据、命令基版本与结果冲突均在写入前拒绝，两个日志和 manifest 的 inode、mtime_ns、内容不变。69 号缺绑定或旧值拒绝。两份真实末事件均能按原顺序补回。离线增量仅允许审核转换和当前契约支持的补丁，不新增豁免、重算任务或结构补丁。跨文件写入不承诺断电事务，备份与主日志不一致时停写，需按证据人工核对后恢复。
- 10 号与 docx-proc 分别篡改策略摘要和块 ID 后重签外层文件清单，四次均阻断。独立脚本 audit230.py 和 policy.py 只在输入流替换输出、备份根为 t117 对应路径，未改审计工作区。independent.log 报告 135+2+3 批 S4 完整复算无差异，核对 12 个裁剪图缓存及两清单。按已有缓存核实图像身份，未重跑 OCR、MinerU、LLM。
- 14 号内容失配、写第三张表时中断、同代另一张表损坏均触发停读。恢复后重新发布 82 行。41 号切回基线撤下旧代，重建后由 20 块变为 0。正式读取只可通过带同代校验的接口，本次没有线上切读。直接持有的旧文件句柄或已返回内存快照无法远程撤销。
- 138 原件、131 目录、143 批次，5,510 项复制逐项对账。四表顺序为 registry 131、queue 124、RAG 583、本体 313，SHA256 同旧版。严格 151、降级 432。3、41、101 仍须重核，3 和 41 共 49 块仅按独立 S4 降级准入，本体排除全部失配、降级和 DOCX。34 份 242 缺陷、4 未决、5 封面、6 阻断零误放。41 题文本覆盖 40、证据 Top5 为 38、同源 Top5 为 39，MRR@5 为 0.450 和 0.5530303。
- 幂等复验 28,052 个文件无差异，其中包含额外的 4 张撤下表和 1 份发布凭据。原试迁 6,627 个文件和 132 个备份与隔离副本逐一同摘要，物理独立。复验报告保留于 t117/ontology-data/reports/phase01-63cbf3694a。独立核验依赖现有隔离副本与只读源，包中不含文档正文、数据库、OCR、向量数据或原件。未验 Windows、在线消费者和异机恢复。完整树摘要校验适合本次离线规模。

<details>
<summary>旧版交接，仅供核对历史，不在原目录执行</summary>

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

</details>
