# 存储架构改造 v1.3 · 审核变更与派生产物一致性

本节优先于 v1.2。仅在 230 的 /code/ontology-pipeline/storage-a251 和同级 t251 全量物理副本复验。旧 data/ontology-data、t117、各自备份与原代码不参与写入。data/legacy 只读。执行方法和证据见 [交接单](storage-handoff.md)。

## 发布约束

- 文件完整性和审核准入分开核对。按日志 seq 重放内外版本、结果、命令、旧值、坐标与补丁，投影审核状态和有效覆盖层。单纯比较原文、页框与摘要无法知道后续的排除决定。in_review、changes_requested、跨批次未能对齐的补丁或退改，以及缺少可信派生包的同批补丁，均不得贡献任何严格块、降级块或本体记录。旧 waiver、recompute 字样和再次重建均不能解除拦截。
- 采用整篇隔离。原本有输出的文档转入隔离队列，行数归零，needs_recheck 为真。无输出且原本已隔离的历史文档保持原冻结登记行，实际审核状态用 project_review 查询。避免把已失效的准入当作仍有效的 pass。其余文档继续可用。日志和备份仍然只追加，原件和 runs 保持不可变。
- 对当前主件基线 PDF，recompute_review 要求日志备份一致、版本一致、无跨批次冲突。将归档复制到临时 SHA 目录，以隔离 Python 进程调用仓内 apps/workbench-api/rebuild.py 的本地函数，按完整覆盖层重算 M4–M7。复用原有上下文、SectionChunker 或 P0、RAG 契约和 CQ 条件。检查报告、结构和单元摘要、证据、排除块和标题上下文。未改 RAG 与本体算法。
- 派生包只新建于 docs/<doc_id>/revisions/<key>.json。key 绑定不可变 run 元数据与截至最近补丁或退改的完整日志前缀。包内包括覆盖层、结构、清洗、单元、质检和切块。新补丁或退改改变 key，旧包保留但不能沿用。每次批准前、重建和读取有审核记录的文档时按原件重新计算并逐字节核对，禁止仅凭手填标记或外层文件摘要恢复。重算只生成证据，仍需有权审核者批准并显式重建。发布行附 revision_key 与 review_version。
- 发布入口统一从文档树生成四表，禁止注入旧表。publication.json 要求 review_schema=2。缺少该字段的旧代须在隔离副本重新生成。读取还会重新投影有日志文档的四表行，防止把旧代重新绑定到新日志。输入矛盾、派生包损坏或写入失败会停读。不可使用隐藏旧代或直接读裸文件绕过校验。

## 适用边界

DOCX、定向修复、候选、结构类补丁、跨结果冲突没有本阶段可验证的通用重算路径。发生影响准入的修订后继续隔离。未改动冻结批次中仅审核版本失配、无待处理补丁且有独立 S4 许可的历史降级口径。独立核验需要仓内工作台函数和锁定依赖。全量摘要与重复投影面向离线核对，未验并发在线性能、分布式事务或第三方已持有的快照。禁止据此切读。

---

# 存储架构改造 v1.2 · 审核与独立发布复验

2026-12-28。以下规则优先于 v1.1 和 v1.0。原试迁数据与代码原地保留。新版本代码在 230 的 /code/ontology-pipeline/storage-1174，固定写入其同级 t117/ontology-data 和 t117/backups/storage-phase01。只读源仍为 data/legacy。复验说明见 [交接单](storage-handoff.md)。

1. 迁移与校验必须从冻结资产、原始事件、M6/M7、preparations 和 jobs BLOB 重建六个完整状态。按源和结果双摘要选初态，按序校验补丁旧值、重算作业及覆盖层，重建问题位置、门禁、质量、印刷页和豁免 released。仅在旧结构缺 waiver 时等同 null。与 heads 全对象对比，有差异即阻断。该核验重放既有 M7 报告的工作台投影，不重新解析原件或调用线上工作台。
2. 离线新增审核限 review、patch。内外事件、命令、全局序号、基版本、证据和旧值必须在任何追加前共同通过，既有备份须与主日志一致。没有可验作业或豁免上下文的新增事件拒收。历史 recompute、waiver 保留并重放。原始历史可含旧结构补丁，新写不接受未经当前契约支持的结构命令。
3. 独立重建只读取 docs，使用原始 PDF 页文本、DOCX 段落和已校验的 OCR 缓存重算 review 级 S4 与完整 TrialChunk 导出。策略摘要、块 ID、顺序和入选单元必须一致。strict 路径核 released 序列及 RagChunk 导出，完整迁移另以固定对照和原加载器重打包。任何缺证或差异均不得发布。
4. 发布前先撤下旧 indexes 目录，保留在同根隐藏目录 .withdrawn-*。publication.json 标记 blocked。四表在临时目录生成，校验来源树前后摘要与全部表摘要，再写 ready 凭据并在同一文件系统原子改名。ready 与完整目录必须同时存在。切换 current 或追加审核前撤下旧代，后续需显式重建。离线读取用 JsonlBackend.iter_* 或 publication.snapshot，一次校验同代全部文件及 docs 来源。重建出错后恢复可信输入并完整重建，禁止直接恢复隐藏目录、手改凭据或绕过读取接口。
5. 只验证离线协作锁下的文件快照，不支持在线并发分发、撤销已交给外部的快照、跨文件事务或异地灾备。已有服务保持原读取链，禁止以本次通过为依据切读。

---

# 存储架构改造与存量迁移方案 v1.1 · 230 离线实施版

2026-12-28。此节替代 v1.0 中关于 Phase 0–1 的物理位置、硬链、命令和验收口径。下方折叠部分仅作历史设计记录，Windows 路径、硬链、删除、切读和服务操作均不适用于本次任务。独立复验见 [交接单](storage-handoff.md)。

## 代码与数据边界

本地仅代码，基于 b721a17 的 storage-phase01-230 经 Git/SSH 推送到 10.13.14.230 的 /code/ontology-pipeline/storage-ff55。plan-storage-migration 与 fix-m7-targeted-cq 在派发时同基线，方案来自附件。共享 /code/ontology-pipeline/repo 在 b607c79，未改动。测试及数据只在 230。禁止更改旧工作树、共享 checkout、8546、正式向量库、RAG 与本体逻辑。

- 以 /code/ontology-pipeline/data 为固定边界。legacy 只读，完整校验 sync_manifest.json 的目录摘要、计数、大小和 SQLite 快照。ontology-data 只接收物理副本，拒绝符号链接、硬链、未认领的非空根和同名异内容。backups/storage-phase01 与文档目录独立，但同机，不提供异地灾备。
- 原件以 SHA256 和扩展名保留。按既有逐页文本核验及主件映射归并 7 对，禁止仅凭同名归并。封面及已核实的题名、专利号、标准号、洞别里程日期参与初始命名。为满足绝对路径 180 字符限制，230 使用 53 字符上限，长名保留六位摘要。目录一经写入即冻结。新年份单独建档，按同一标准族的已确认版次连接 supersedes 与 superseded_by。首批未出现需连接的换版。后续增加新原件或调整谱系需另立增量批次，现有脚本只接受已冻结范围。
- 每个原件保留独立批次。run_id 为来源类别首字母加结果摘要前 12 位，碰撞即拒绝。parsed/_archive 保存验签输入，parsed/_intermediate 保存中间件，quality/m7_report.json 保留原质检，quality/gate.json 为对应重放凭据。run.json 记录逐文件摘要及来源。写入异常保留 failed 状态，验证前错误直接中止，候选缺完整准入证据记录 pending。禁止移动或覆盖已有批次，异常需另行排查。
- current.json 仅含 run_id，其他信息从已验签的 run.json 获取。默认主件，3、41 指向定向修复，三份上传候选不自动启用。工作台 active_results 与试迁指针分别保存。reviews.jsonl 按原事件序列只追加，版本与结构化内容摘要绑定，块编辑另绑定页码、坐标、原文摘要。非块级事件不虚构坐标。失配投影 needs_recheck，豁免不自动扩权。
- 采用全局 FileLock、同目录临时文件、fsync 和原子替换。指针单独原子发布。备份优先追加，主日志与备份分别校验。批次、备份与四张索引之间无跨文件事务，执行中不得接入在线消费者。断点重跑会对照已有字节，遇不可变差异立即终止。
- indexes 只从 docs 重建。严格切片由原 load_chunks、SectionChunker 复核，并逐块比固定对照。局部试切沿用 scripts/m7_repair_eval.py 对应 rebuild 与 regression，再核对新增试切。rebuild-new 的口径不同，未混用。RAG 仅严格或明确标记的局部降级。历史审核不为降级提供授权。本体仅接收严格、CQ 放行、证据完整、无审核失配的 PDF ready 单元。未分页 DOCX 即使含占位页码也不得用于本体。存在缺证或数据漂移时停止生成，原索引不得继续消费。

## 模块兼容性和退出条件

| 核查对象 | 本阶段处理 |
|---|---|
| M3、M4 与 M5–7 | 旧归一化仍依赖 SHA 目录名。严格回放直接读冻结归档，未让旧接口直接读取 parsed。保存原字节并对照归属和结果摘要。 |
| R1–R5、P1/P2 | 当前 b721a17 的 TrialChunk 与 0c1c053 的 TrialUnit、OCR 和 policy hints 有差别。原对象完整保留，未知契约禁止自动放行。未对接检索服务。 |
| 8546、O1–O9 | feat/ontology-integration 已在基线。src/ontology/release.py::read_release 仍使用 SQLite。1789769 的 Revision 需文档、结果和审核版本三元组，已保留映射。未修改消费者或执行切换。 |
| feat-s2-ir-storage | 8eb25e4 的 src/ontology/support/ir/repository.py 已定义 OntologyIRRepository。未将文档审核与 IR 审核混用，S2 对接待独立验收。 |

四项副本测试、全量离线双读、四表空目录重建和重跑一致性已通过。重跑前后共 28,047 个文件的内容、修改时间和 inode 一致。报告、实际验收数字和回退命令见交接单。Windows 长路径、在线审核派生字段完整重算、增量接入及消费者切换不在本次验收内。保持旧读取链，不授权进入上线阶段。

<details>
<summary>v1.0 历史设计与原始基线，以下操作不执行</summary>

# 存储架构改造与存量迁移方案（定稿版 v1.0）

> 文档状态：**定稿版 v1.0**（4 项关键决策已由主人拍板锁定，可直接进入 Phase 0 实施）
> 基线提交：`b721a17`（分支 `plan-storage-migration`，基于 `fix-m7-targeted-cq`）
> 定稿时间：2026-12-28
> 严格边界：本方案阶段未修改任何仓库业务代码、未改动任何存量目录 / `demo.sqlite` / 原件库、未重启或改动 8546 服务。

---

## 目录

1. [现有代码与存储现状盘点](#1-现有代码与存储现状盘点)
2. [现状 vs 目标架构差异（Gap 分析）与语义化 `doc_id` 规范](#2-现状-vs-目标架构差异gap-分析与语义化-doc_id-规范)
3. [代码兼容性改造方案](#3-代码兼容性改造方案)
4. [首期 135 份存量 PDF 与 3 份扩展 DOCX 无损迁移方案](#4-首期-135-份存量-pdf-与-3-份扩展-docx-无损迁移方案)
5. [风险清单与已锁定决策基线](#5-风险清单与已锁定决策基线)

---

## 1. 现有代码与存储现状盘点

### 1.1 物理存储盘点（磁盘分布、文件规模与命名约定）

经实盘核查，当前系统的原件、解析归档、质检报告、工作台审核库、RAG 切片及本体构建产物分散在 **E 盘 4 处、C 盘 `C:\OntologyWorkbench` 及各 Orca 工作树 `data/`** 中；同时系统磁盘余量差异显著：**C 盘仅余 4.40 GB**，E 盘余 **69.64 GB**，D 盘余 **106.88 GB**。

| 存储区域 | 实际物理路径 | 文件数 | 磁盘体积 | 命名与布局约定 | 核心职责与现状 |
|---|---|---:|---:|---|---|
| **原件知识库** | `E:\ontology\知识库文档\` | 168 | 494.40 MB | 扁平目录，原始中文/英文文件名，含 `(1)`/`(2)` 副本与 1 份 `~$标准、规范1.docx` 锁文件 | 160 PDF + 7 DOCX（含 1 临时锁文件）+ 1 XLSX；去重后 **156 份唯一 SHA256**（149 PDF + 6 DOCX + 1 XLSX）；其中首期纳入范围的 **135 PDF + 3 DOCX 共 323.25 MB** |
| **主仓库** | `E:\ontology 演示示例\ontology-pipeline`（`main` `b607c79`） | 905 | 14.92 MB | `data/{raw,parsed,outputs}` 仅含 `.gitkeep` 占位 | 代码基线仓库，实际数据未落盘于仓库内 |
| **存量归档根 A（夜跑 123 份）** | `E:\night_20261221\` | 4,669+ | ~1,004 MB | `m3/<sha256>/`（123 份，526.24 MB）、`v2/{m5,m6,m7}/<sha256>/`（738 文件，239.95 MB）、`m2/`（143 份，238.19 MB）、`m1.json`、`final-remaining.json` | 123 份 PDF 的正式 M3 归档与 V2 版 M5–M7 产物；另记录 13 份未完成 PDF（2 超时 + 1 中断 + 10 未受理 HTTP 503）及 1 份 M1 加密阻断 PDF |
| **存量归档根 B（复核 12 份）** | `E:\trial_ad209\recheck\` | 300+ | ~85 MB | `m3/<sha256>/`（12 份，47.10 MB）、`v2/{m5,m6,m7}/<sha256>/`（72 文件，16.20 MB），另残留旧版 `legacy` `m5/m6/m7`（6 份） | 12 份复核 PDF 的 M3 归档与 V2 产物；与根 A 合计构成 **135 份基线 PDF**（总语义单元 **28,233**，其中 `ready` **11,978**） |
| **人工专项复核产物** | `E:\ontology 演示示例\outputs\b029f24b\` | 13,590 | 942.21 MB | `交付/`、`复核版/{原件裁图,核对,页图,逐篇核查.xlsx}`、`work/` | 135 份文档逐项证据核查表（393 条映射、34 份真实缺陷 242 项、39 号表 83 四项未决）与 173 张裁图 |
| **RAG 历史交付包** | `E:\ontology 演示示例\exports\RAG切片交付包_v1.1_任务45_135份\` | 12 | 1.60 MB | `01_标准切片/{chunks,documents}.jsonl`、`02_人工查阅/{audit135,outside13}.jsonl`、`03_按文档拆分/<编号>_<名>_<sha8>.jsonl` | 仅含 4 篇严格 `pass` 文档的 72 切片交付快照 |
| **定点修复沙盒（方向 1）** | `...\fix-m7-targeted-cq\data\m7-repair-sandbox\` | 772 | 75.70 MB | `3/`、`41/`（派生 M3 + `1.png`/`1.json` + `crop_ocr.json`）、`docx/<sha256>/` & `docx-{proc,lining,drain}/`、`rebuild-new/r2-<n>.jsonl` | 2 份定向修复 PDF（3 号、41 号）与 3 份 OOXML DOCX 全链路 M4–M7 + R2 `TrialChunk` 试切产物 |
| **线上 8546 工作台** | `C:\OntologyWorkbench\wb-upload\`（由 `C:\OntologyWorkbench\server.py` 托管） | 250+ | ~83 MB | `demo.sqlite`（10.13 MB）、`storage/{pdf,results,mineru,ontology}/`（32.68 MB）、`trials/`（39.96 MB） | 线上唯一实时读写库：8 份 PDF 资产、9 份 candidate、8 份 active、**26 条审核事件**、6 份 `heads`、2 条 `activations`、2 次本体构建（`ontology/builds.sqlite` 282 KB） |
| **工作台历史快照与归档** | `C:\OntologyWorkbench\{archives,wb4fb,orca-w3-*,...}` | 100k+ | >4.0 GB | 各阶段备份副本与 `*.sqlite` 验收库 | 历史验收保全目录，非本次迁移数据源，严禁触碰 |

#### 1.1.1 存量原件 168 文件的全景对账与首期边界

`E:\ontology\知识库文档\`（168 文件）按首期锁定迁移范围划分如下：

```text
E:\ontology\知识库文档 (168 文件)
├── 忽略临时锁文件 (1): ~$标准、规范1.docx
└── 有效原件 (167 文件 → 按 SHA256 去重后 156 份唯一内容)
    ├── 【首期迁入】138 份已验收/已解析原件 (323.25 MB → 去重归并后 131 个语义化文档目录)
    │   ├── 135 份已入基线索引 PDF (data/m7-batch2/基线索引.csv, 编号 1..148)
    │   │   ├── E:\night_20261221 (123 份) + E:\trial_ad209\recheck (12 份)
    │   │   ├── M7 rag 门禁分布: pass=7, review=122, block=6
    │   │   ├── 内含 7 对「同文异哈希」重复 PDF → 归并入同一逻辑目录 (135 份 → 128 目录)
    │   │   ├── 其中 8 份已加载到线上 8546 wb-upload/demo.sqlite (6 试样 + 2 上传)
    │   │   └── 其中 2 份 (3号、41号) 在 m7-repair-sandbox 有派生修复版本
    │   └── 3 份已完成 OOXML 解析 + M4–M7 + R2 试切 DOCX (m7-repair-sandbox/docx → 3 目录)
    │       ├── 1b6a1e6debf4 钻爆法相关工序.docx (36段, 26范围/20准入单元, 9块)
    │       ├── 63b9166cbf18 钻爆法隧道施工二次衬砌典型事故案例.docx (105段, 80范围/56准入, 16块)
    │       └── 05404d7e38a6 钻爆法隧道施工防排水典型事故案例.docx (105段, 80范围/56准入, 16块)
    └── 【留待后续增量上传】18 份未入池/未解析文件 (首期不迁入)
        ├── 14 份未入 135 基线 PDF (1 加密阻断 + 2 超时 + 1 中断 + 10 未受理 HTTP 503)
        ├── 3 份未解析 DOCX (案例.docx, 初期支护事故案例.docx, 监控量测典型事故案例.docx)
        └── 1 份 XLSX (变形状态监测数据.xlsx)
```

#### 1.1.2 线上 8546 `wb-upload/demo.sqlite` 真实审核资产盘点

线上 `C:\OntologyWorkbench\wb-upload\demo.sqlite`（10.13 MB，`PRAGMA user_version = 2`）当前包含 12 张表，已沉淀不可丢失的人工审核/修订数据：

- `assets`（8 行）：6 份 `origin='trial'` + 2 份 `origin='upload'`（`4e083948` 3 号指南、`f554ea94` 寒区二衬规范），全部属于首期 135 基线。
- `candidates`（9 行）：其中 `4e083948` 有 2 个不同 `result_sha256`（`19b693dccadb` 与 `ac51369ba627`），档案存于 `storage/results/<result_sha256>/<doc_sha256>/`（使用 Windows 长路径前缀 `\\?\`）。
- `active_results`（8 行）与 `activations`（2 行）：记录当前生效 `result_sha256` 及切换历史。
- `heads`（6 行）与 `events`（26 行：`review=19, waiver=2, patch=3, recompute=2`）：
  - `f554ea940c25`（寒区公路隧道二衬规范）：含 **20 处有效人工块补丁（overlay）**（2026-12-26/27 两次 `patch` + 重算），已达 `quality=PASS, review=approved, version=3`。
  - `cc4aa4ac5046`（41 号二衬指南）：含 **1 项生效人工豁免（waiver）**，`quality=WARNING, review=approved, version=5`。
  - `c4d032c80fa6`（14 号矿用炮孔钻机）、`4e0839483c2a`、`e81c6da16710`、`2c5e3fc3ab0c`：各自保有审核状态转换与修订历史。
- `preparations`（3 行）、`jobs`（2 行）、`parse_tasks`（3 行）、`attempts`（3 行）、`batches`（3 行）、`batch_items`（3 行）：上传解析任务队列与本地 M5–M7 预备产物 BLOB。
- `storage/ontology/builds.sqlite`（282 KB）：`builds`（2 行）、`calls`（16 行），另在 `storage/ontology/{drafts,exports}/<build_id>/` 保存 CQ 草稿与 RDF/OWL/JSON-LD 导出件。

---

### 1.2 现有代码各子系统读写路径与并行分支核查

#### 1.2.1 主线工作区（`fix-m7-targeted-cq` `b721a17`）模块读写全景

| 子系统 | 核心文件 | 当前读取路径 / 接口 | 当前写入路径 / 接口 | 耦合痛点 |
|---|---|---|---|---|
| **M3 原始归档** | `src/step1_ingest/storage/__main__.py` | M2 扁平目录 `<m2>/<sha256>/{record.json,result.zip}` | `<output>/<sha256>/{record.json,result.zip,manifest.json,raw/{middle_json.json,structured_content.json,markdown.md,images/*.webp}}` | 目录名写死为原件 SHA256；无法按 `run_id` 保存同文档多次解析；Markdown 命名为 `markdown.md` 而非 `document.md` |
| **M4 PDF/DOCX 归一化** | `src/step1_ingest/parsers/pdf/normalizer.py`<br>`src/step1_ingest/parsers/word/normalizer.py` | 强制要求 `doc_dir.name == record["sha256"]`，读 `doc_dir/{record.json,result.zip,raw/middle_json.json,raw/structured_content.json}` | `doc_dir/normalized/document.json`；DOCX 写 `sandbox/<sha>/original.docx` + `raw/*.json` | 强绑定 `doc_dir.name == sha256` 与 `result.zip` 同目录，迁入 `runs/<run_id>/parsed/` 需解耦目录名断言 |
| **M5–M7 清洗/结构/质检** | `src/step1_ingest/processing/{text_cleaner,cleaner_v2,structure_builder,semantic_units,quality_checker,quality_gate}.py` | `quality_gate._verified_snapshot()` 默认用相对路径推导 `doc_dir = base/m3/<sha>`；`quality_checker._source()` 调用 `normalize(root)` | 离线脚本文本落盘到 `<root>/v2/{m5,m6,m7}/<sha>/*`；8546 将整包 JSON 作为 BLOB 存入 SQLite `preparations.artifacts` / `jobs.artifacts` | 离线目录树与线上 SQLite BLOB 两套完全割裂的持久化方式 |
| **离线 P0 局部试切与定点修复** | `src/step1_ingest/processing/{partial_gate,p0_gate}.py`<br>`scripts/m7_{inventory,replay,trial,local,p0,repair,repair_audit,repair_eval}.py` | 硬编码 `基线索引.csv`、`E:/ontology/知识库文档`、`r["归档根"]/v2/m6/<sha>`、`r["归档根"]/m3/<sha>` | `data/m7-batch2-sandbox/`、`data/m7-batch3-sandbox/`、`data/m7-repair-sandbox/`、`data/m7-repair/*.csv` | 使用数字编号 `1..148` 索引缓存文件（如 `replay/3.json`、`r2-41.jsonl`），脚本耦合绝对路径与工作区沙盒 |
| **R1–R5 RAG 切片与检索** | `src/step1_ingest/path_b_rag/{contracts,chunker,context,vector_store,retriever}.py`<br>`retrieval/{guard,provenance,fusion,query}.py` | `contracts.load_chunks(m6_dir, report_path, doc_dir)` 仅放行 `rag.decision == "pass"`；`vector_store.HybridIndex` 写本地 SQLite journal + 远程 Qdrant `10.13.14.230:6333` | 严格 `RagChunk` 写入 Qdrant；离线 `TrialChunk` 仅写局部 `*.jsonl`，未形成全库统一 `chunk_manifest.jsonl` | `RagChunk` 与 `TrialChunk` 物理路径割裂，缺乏按准入分级统一的切片清单入口 |
| **8546 工作台 API 与存储** | `apps/workbench-api/{main,asset_store,version_store,ledger,preparation,samples,rebuild,parse_scheduler,mineru_engine,ontology_api}.py` | 读 `WB_DB`（`demo.sqlite`）、`WB_HOME`（`storage/{pdf,results,mineru,ontology}`）、`WB_TRIALS`（`m1.json` + `m3/` + `v2/m5..m7/`） | 写 `demo.sqlite`（12 表）+ `storage/pdf/<sha>.pdf` + `storage/results/<result_sha>/<doc_sha>/` | SQLite 既当状态机又存数 MB 质检 BLOB；`events`/`heads` 按 `batch=doc_sha:result_sha` 孤立存储，切换 `result_sha256` 时旧审核无法跨版本追踪失配 |
| **O1–O9 本体构建流水线** | `src/ontology/{release,builds,contracts}.py`<br>`src/ontology/integration/{__init__,single,plans}.py`<br>`src/ontology/terms/rag.py`<br>`src/ontology/{tbox,abox,validation,export}/*` | **唯一入口 `src/ontology/release.py::read_release(ledger, request)`** 以 `mode=ro` 直连 SQLite 查 `active_results`/`candidates`/`assets`/`heads`/`events`/`jobs`/`preparations`，并回退读 `v2/m6|m7` | 写 `storage/ontology/builds.sqlite`（`builds` + `calls`）、`drafts/<build_id>/`、`plans/<build_id>.json`、`exports/<build_id>/ontology.{owl,ttl,jsonld}` | O1 直接绑定 SQLite 内部表结构（7 张表 JOIN + 重放 `events`），缺乏面向统一存储层的解耦契约 |

#### 1.2.2 并行分支读写差异核查

| 并行分支（工作树） | 领先/差异提交 | 涉及存储读写的新增/变更点 | 对目标存储架构的兼容要求 |
|---|---|---|---|
| **`fix-m7-batch3-p1` / `fix-m7-batch3-p2`**（`0c1c053`） | P1 列表组/表格扩面、P2 英文与扫描件双引擎核验 | `contracts.py` 新增 `TrialUnit` 与 `TRIAL_POLICY_HINTS = {"missing_section_parent"}`；新增 `p1_gate.py`/`p2_gate.py`/`p2_ocr.py`；输出 `data/m7-batch3/{p1,p2}/*.csv` 与扫描行框/坐标核验 | `units.jsonl` 需保留 `policy_hints` / `ocr_verification` 字段，并将扫描件裁图/行框证据归入 `runs/<run_id>/crops/`；`chunks.jsonl` 需兼容 `TrialUnit` |
| **`goatfish`（`feat-s2-ir-storage` `8eb25e4`）** | 本体构建 v2 S2 中间表示层与确定性 TTL 编译器 | 定义了 `OntologyIRRepository`（Protocol）与 `JsonlRepository`（`ir/{evidence,statements,concepts,unclassified,elements}.jsonl` + `reviews/review_records.jsonl` + `ir/manifest.json`）；使用 `FileLock` + 原子写 `atomic()` + Append-Only `fsync`；审核记录绑定 `target_content_digest`，内容变更自动标 `stale_review` | **极高复用价值**：① 其 `Protocol + JsonlRepository + FileLock + atomic` 架构可直接作为文档存储层 `src/storage/` 的第一阶段实现范式；② S2 的 L1 `Evidence` 改造后直接消费 `indexes/ontology_manifest.jsonl`，与 RAG 入口彻底物理隔离 |
| **`feat/ontology-integration`（`efc3575`）** | 已合入当前基线（与 `HEAD` 无领先提交） | 主线 `src/ontology/` 完整 O1–O9 实现，所有读取收口于 `src/ontology/release.py` | 只需在 O1 `release.py` 增加新存储层适配读取，即可让 O2–O9 零改动平滑过渡 |
| **`feat/ontology-graph-studio`（`1789769`）** | 交互式图谱与单文档版本投影 | 修改 `ontology_api.py`、`src/ontology/integration/__init__.py`、`src/ontology/terms/rag.py`，增加按 `revision=<doc_sha>:<result_sha>:<ver>` 过滤 `report` 和 `search` | 无新增磁盘落盘格式；改造时保证 `Revision` 契约仍提供 `(document_sha256, result_sha256, version)` 即可 |

---

## 2. 现状 vs 目标架构差异（Gap 分析）与语义化 `doc_id` 规范

### 2.1 语义化可读 `doc_id` 命名与安全规范（已锁定决策 1）

#### 现状 Gap
当前存在 4 套互不对齐的文档标识（`基线索引.csv` 数字编号 `1..148`、原始杂乱文件名、原件 64 位 SHA256、DOCX 别名 `docx-proc`）。直接用原件 SHA256 当目录名既不利于人工巡检，又把「物理文件版本」与「逻辑文档身份」混为一谈。

#### 确定性语义化 `doc_id` 生成规则（`src/storage/naming.py`）

将 **语义化逻辑目录名 `doc_id`**（`E:\ontology-data\docs\<doc_id>\`）与 **物理原件版本 `source_sha256`**（`original\<sha256>.pdf|docx`）解耦，建档时按以下 **4 级优先级** 确定性生成 `doc_id`：

1. **优先级 1 — 超前地质预报 / 工程分段监测报告**：
   - 识别特征：文件名含明确洞别与里程段/日期（如 `南绕城济南隧道超前地质预报右洞（K32+755~K32+785)2026-01-31.pdf`）。
   - 生成格式：`超前地质预报_{洞别}_{起止里程}_{日期}`（波浪号 `~` 归一为 `-`，**绝不从尾部截断里程与日期**）。
   - 示例：`超前地质预报_右洞_K32+755-K32+785_2026-01-31`。
2. **优先级 2 — 专利文献**：
   - 识别特征：封面第 1 页含 `(10)授权公告号` 或 `(10)申请公布号`（正则 `CN\d{8,10}[ABU]`）。
   - 生成格式：`{专利公布号}_{清洗后短标题}`（剔除文件名尾部 `_作者` 及 `[发明]`/`[实用新型]` 冗余标签）。
   - 示例：`CN114412537A_一种公路隧道钻爆法超长距离独头掘进施工通风净化系统`。
3. **优先级 3 — 国家 / 行业 / 地方标准规范**：
   - 识别特征：文件名或封面第 1 页（具 `ICS`/`CCS`/标准类别线索）含规范标准号（兼容 `GB`/`DL`/`NB`/`TB`/`JTG`/`JT`/`CJJ`/`CECS`/`DB\d{2,4}`，容忍 `+`、全角 `／`、长破折号 `—`、年份内 OCR 空格如 `2 02 5`、缺连字符如 `19302024`；显式排除 `TBM` 误匹配及 `XXXX` 草案占位符）。
   - 生成格式：`{规范化标准号}_{清洗后短标题}`，其中标准号中的 `/` 统一替换为 `-`（因 `/` 为非法路径符）；若文件名不含中文题名（如 `DB42T2013-2023FDIS.pdf`），自动从封面提取标准题名补齐。
   - 示例：`DB61-T-1770-2023_公路隧道二次衬砌施工质量控制指南`、`GB-6722-2014_爆破安全规程`、`DB42-T-2013-2023_城市道路隧道防排烟设计规程`。
4. **优先级 4 — 论文、事故案例、草案标准及扩展 DOCX（通用标题）**：
   - 识别特征：不命中上述 3 类的文档（含无正式编号的标准草案如 `PDF#43`、`DB 63/T XXXX-2021`）。
   - 生成格式：清洗后的规范标题（扩展 DOCX 统一加 `DOCX_` 前缀以与同名 PDF 区分，如 `DOCX_钻爆法相关工序`）。

#### 字符清洗、长度上限、防撞与不可变硬约束

| 安全维度 | 强制规范 | 工程目的 |
|---|---|---|
| **Unicode 与空白清洗** | 先做 `NFKC` 归一化；去除扩展名、副本后缀 ` (1)`/` (2)`、`[发明]`/`[实用新型]`；折叠中文汉字间误插空格（如 `爆 破安全规程` → `爆破安全规程`） | 消除全半角差异与文件名副本噪声 |
| **Windows 非法字符清洗** | 正则 `[\\/:*?"<>|\x00-\x1f]` 统一替换为 `-`；连续标点/空白/括号/引号/波浪号/顿号折叠为单个 `-`；首尾剥离 `.`、`-`、`_`、空格 | 100% 合法 NTFS/POSIX 目录名 |
| **Windows 保留设备名防护** | 命中 `^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$`（不区分大小写）时强制加 `doc_` 前缀 | 防止 Windows 句柄异常 |
| **最大长度硬上限** | `MAX_DOC_ID_LEN = 64` 字符；超过 64 字符时截取前 57 字符（剥离尾部连接符）并追加 `_{sha256(full_normalized_key)[:6]}` 6 位短指纹 | 严格控制完整路径远低于 Windows 260 字符 `MAX_PATH` 阈值（实测最长仅 164 字符） |
| **同名不同文档防撞** | 建档时若目标 `<doc_id>` 已存在且经比对并非同一逻辑文档（既非同原件 SHA256，也非已核验同文异哈希副本），确定性追加 `_{source_sha256[:6]}` 后缀 | 保证全库跨批次增量入库 **0 重名覆盖** |
| **建档后不可变原则** | `doc_id` 仅在首次入库时生成并写入 `manifest.json`；后续原件改名、标题勘误或重解析 **永不移动/重命名目录**，只更新 `manifest.json.title` 与 `legacy_aliases.filenames` | 保证所有外部引用、日志、`reviews.jsonl`、向量 payload 路径永久有效 |

#### 同版重扫 / 7 对同文异哈希重复 PDF 与跨年份实质换版处理

- **同版重扫 & 7 对同文异哈希重复 PDF**（`data/m7-batch3/重复核验.csv` 中的 `37/38, 45/46, 68/69, 96/97, 113/114, 124/125, 146/147`）：清洗尾缀 `(1)` 后天然映射到**同一个语义化 `doc_id` 目录**。两份不同 SHA256 的原件并存于 `docs/<doc_id>/original/<sha1>.pdf` 与 `<sha2>.pdf`，在 `manifest.json.originals[]` 中将无 `(1)` 主件标为 `is_primary: true`，副件标为 `is_primary: false, relation: "duplicate_text_diff_hash"`，各自保留历史 `runs/` 且 `current.json` 默认指向主件批次，彻底消除检索重复。
- **跨年份实质换版**（如未来引入 `GB 6722—2026` 替代现行 `GB 6722—2014`）：因标准号自带年份，两版天然分列 `GB-6722-2014_爆破安全规程/` 与 `GB-6722-2026_爆破安全规程/` 两个清晰可读的独立目录，旧版引用与审核历史零污染；同时在双方 `manifest.json` 中通过 `document_family: "GB-6722"`、`edition`、`supersedes` / `superseded_by` 建立双向换版谱系。

#### 135 份 PDF + 3 份 DOCX 实盘只读干跑校验结果

使用上述规则对首期全部 **138 份实盘文件**（135 份基线 PDF + 3 份 OOXML DOCX）执行全量只读干跑验证（零写入磁盘）：

- **总输入文件**：**138 份**（135 PDF + 3 DOCX）
- **生成唯一逻辑 `doc_id` 目录总数**：**131 个**（标准 18 个 + 专利 20 个 + 超前地质预报报告 19 个 + 论文/案例/通用 71 个 + 扩展 DOCX 3 个）
- **预期重复归并**：**7 对**（`重复核验.csv` 全部 7 对精确自动归并入各自同一目录）
- **非预期重名冲突数**：**0**
- **Windows 非法字符 / 保留设备名 / 尾随点空格命中数**：**0**
- **最长 `doc_id` 长度**：**64 字符**（最大 UTF-8 字节数 **128 字节**，远低于 NTFS 255 字符单组件上限）
- **最长完整 Windows 路径（在 `E:\ontology-data\` 下）**：
  - 原件路径最长 **164 字符**：`E:\ontology-data\docs\Advances-in-Civil-Engineering-2022-Huang-Research-and-Ana_da9bf4\original\83d0669b5a5f1f9048058818bff66f97737fc7e0bd7b923e0a5209ae0bb6647f.pdf`
  - 解析产物路径最长 **163 字符**：`E:\ontology-data\docs\Advances-in-Civil-Engineering-2022-Huang-Research-and-Ana_da9bf4\runs\run_20261221_mineru_19b693dc\parsed\_intermediate\structure_review.json`
  - 图片路径最长 **158 字符**：`E:\ontology-data\docs\Advances-in-Civil-Engineering-2022-Huang-Research-and-Ana_da9bf4\runs\run_20261221_mineru_19b693dc\parsed\images\page_1_equation_14.webp`
  - 全部路径距离 Windows 260 字符 `MAX_PATH` 仍有 **≥ 96 字符**安全余量，且叠加 `fs_utils.py` 的 `\\?\` 长路径兜底。

#### 代表性实盘映射样例表

| 类别 | 原编号/标识 | 原文件名 | 生成的语义化 `doc_id` | 长度 | 说明 |
|---|---|---|---|---:|---|
| 标准 | `PDF#3` | `4970-2024-公路隧道机械化施工技术指南.pdf` | `DB62-T-4970-2024_公路隧道机械化施工技术指南` | 30 | 从封面补齐完整省标前缀 `DB62/T` |
| 标准 | `PDF#11` | `DB42T2013-2023FDIS.pdf` | `DB42-T-2013-2023_城市道路隧道防排烟设计规程` | 30 | 从封面自动补全中文题名，告别晦涩文件名 |
| 标准 | `PDF#14` | `GB+21009-2007矿用炮孔钻机.pdf` | `GB-21009-2007_矿用炮孔钻机` | 20 | 清洗 `+` 号，标准号与题名无重复 |
| 标准 | `PDF#15` | `GB+6722-2014+爆 破安全规程.pdf` | `GB-6722-2014_爆破安全规程` | 19 | 自动折叠中文词内误空格 |
| 标准 | `PDF#41` | `公路隧道二次衬砌施工质量控制指南.pdf` | `DB61-T-1770-2023_公路隧道二次衬砌施工质量控制指南` | 33 | 文件名缺标准号，自动从封面提取 `DB61/T 1770-2023` |
| 标准 | `PDF#139` | `铁路隧道防排水材料 第1部分：防水板和排水板.pdf` | `TB-T-3360.1-2023_铁路隧道防排水材料第1部分-防水板和排水板` | 38 | 支持带分部号 `3360.1` 的铁道行业标准 |
| 专利 | `PDF#21` | `一种公路隧道钻爆法超长距离独头掘进施工通风净化系统_王岩.pdf` | `CN114412537A_一种公路隧道钻爆法超长距离独头掘进施工通风净化系统` | 38 | 提取封面 `(10)` 公布号，剔除冗余作者尾缀 |
| 专利 | `PDF#28` | `一种用于钻爆法隧道非接触式验孔方法、机器人及系统 [发明].pdf` | `CN117237445B_一种用于钻爆法隧道非接触式验孔方法-机器人及系统` | 37 | 剔除 `[发明]`，顿号清洗为 `-` |
| 报告 | `PDF#47` | `南绕城济南隧道超前地质预报右洞（K32+755~K32+785)2026-01-31.pdf` | `超前地质预报_右洞_K32+755-K32+785_2026-01-31` | 36 | 完整保留洞别、里程段与日期，19 份报告 0 碰撞 |
| 论文(中) | `PDF#130` | `超长隧洞钻爆法快速开挖施工关键技术研究_郭少军.pdf` | `超长隧洞钻爆法快速开挖施工关键技术研究_郭少军` | 23 | 清晰保留题目与第一作者 |
| 论文(英) | `PDF#4` | `Advances in Civil Engineering - 2022 - Huang - Research and Analysis on the Influence of Small Clear Distance Drilling and.pdf` | `Advances-in-Civil-Engineering-2022-Huang-Research-and-Ana_da9bf4` | 64 | 超 64 字符自动截断并附 6 位逻辑指纹防撞 |
| 事故案例 | `PDF#107` | `广西崇左盛天舜兴矿业有限公司1114较大爆破事故案例  国家煤矿安全监察局.pdf` | `广西崇左盛天舜兴矿业有限公司1114较大爆破事故案例国家煤矿安全监察局` | 35 | 合法安全，完整保留事故主体与编号 |
| 草案无号 | `PDF#43` | `公路隧道防排水工程施工质量检验评定.pdf` | `公路隧道防排水工程施工质量检验评定` | 17 | 封面为 `DB 63/T XXXX-2021` 占位草案，自动回退规范标题 |
| 扩展 DOCX | `docx-proc` | `钻爆法相关工序.docx` | `DOCX_钻爆法相关工序` | 12 | 统一 `DOCX_` 前缀，另两份为 `DOCX_钻爆法隧道施工二次衬砌典型事故案例`、`DOCX_钻爆法隧道施工防排水典型事故案例` |
| 重复归并(7对之一) | `PDF#37` + `PDF#38` | `不同工法条件下的水下隧道防水设计技术研究_冯欢欢 (1).pdf` 与无 `(1)` 主件 | `不同工法条件下的水下隧道防水设计技术研究_冯欢欢`（**合并同目录**） | 24 | `original/` 并存 `7ef120c6...pdf`（副）与 `1cae9366...pdf`（主）；其余 6 对（`45/46`, `68/69`, `96/97`, `113/114`, `124/125`, `146/147`）同规则归并 |

```json
// E:\ontology-data\docs\DB62-T-4970-2024_公路隧道机械化施工技术指南\manifest.json 示例
{
  "schema_version": "1.0",
  "doc_id": "DB62-T-4970-2024_公路隧道机械化施工技术指南",
  "title": "公路隧道机械化施工技术指南",
  "genre": "标准",
  "standard_code": "DB62/T 4970-2024",
  "document_family": "DB62/T 4970",
  "edition": "2024",
  "supersedes": null,
  "superseded_by": null,
  "originals": [
    {
      "sha256": "4e0839483c2a9df230ddf4dfcad362e7ee9e85ce66575b6a38ee4a401ce1e62a",
      "filename": "4970-2024-公路隧道机械化施工技术指南.pdf",
      "ext": ".pdf",
      "size_bytes": 8172775,
      "pages": 36,
      "source_origin": "E:\\ontology\\知识库文档\\4970-2024-公路隧道机械化施工技术指南.pdf",
      "added_at": "2026-12-21T06:27:00Z",
      "is_primary": true
    }
  ],
  "legacy_aliases": {
    "baseline_index": 3,
    "workbench_document_id": "4e0839483c2a9df230ddf4dfcad362e7ee9e85ce66575b6a38ee4a401ce1e62a",
    "duplicate_filenames": []
  },
  "created_at": "2026-12-28T00:00:00Z",
  "updated_at": "2026-12-28T00:00:00Z"
}
```

---

### 2.2 解析产物布局映射（PDF MinerU + 派生修复 + OOXML DOCX + 未来无法解析状态）

#### 现状 Gap
1. **目录与文件名差异**：旧 M3 产物位于 `<archive_root>/m3/<sha>/raw/`，Markdown 叫 `markdown.md`；目标结构要求统一落于 `docs/<doc_id>/runs/<run_id>/parsed/` 且 Markdown 叫 `document.md`。
2. **校验锚点依赖**：现有 `normalizer.normalize(doc_dir)` 和 `quality_checker._source()` 强依赖与 `raw/` 同级的 `record.json` 和 `result.zip` 做逐字节交叉验签，且强校验 `doc_dir.name == record["sha256"]`。
3. **DOCX 缺少 `document.md` 与 `images/`**：OOXML 归一化器只产出 `raw/middle_json.json`、`raw/structured_content.json`、`record.json`、`result.zip`，无 `document.md`。
4. **多批次与派生修复无统一归宿**：3 号/41 号派生修复件在 `m7-repair-sandbox/`，8546 上传的二次重解析在 `storage/results/<result_sha>/<doc_sha>/`。

#### 目标映射方案
每个解析批次拥有唯一不可变 `run_id`（格式：`run_<YYYYMMDD>_<engine>_<result_sha前8或随机8>`，固定 28 字符左右，如 `run_20261221_mineru_19b693dc`、`run_20261227_repair_a1b2c3d4`、`run_20261227_ooxml_e5f60718`）：

| 现状产物 | 目标路径（位于 `docs/<doc_id>/runs/<run_id>/`） | 转换/兼容处理说明 |
|---|---|---|
| `m3/<sha>/raw/middle_json.json` | `parsed/middle_json.json` | 原字节硬链/复制，零改动 |
| `m3/<sha>/raw/structured_content.json` | `parsed/structured_content.json` | 原字节硬链/复制，零改动 |
| `m3/<sha>/raw/markdown.md` | `parsed/document.md` | 原字节硬链/复制并重命名为 `document.md`；DOCX 由 `structured_content.json` 按块序确定性生成只读阅读版 `document.md` |
| `m3/<sha>/raw/images/*.webp` | `parsed/images/*.webp` | 原字节硬链/复制，保持相对路径 `images/...` 不变 |
| `m3/<sha>/{record.json,result.zip,manifest.json}` + `normalized/document.json` + `v2/m5,m6/{cleaned,cleaning_log,structured,structure_review}.json` | `parsed/_archive/{record.json,result.zip,m3_manifest.json}`<br>`parsed/_intermediate/{document.json,cleaned.json,cleaning_log.json,structured.json,structure_review.json}` | **关键无损设计**：保留 M3 `result.zip` 与 M4–M6 中间产物于 `parsed/` 内部子目录，确保 `quality_gate._verified_snapshot()` 与 `rebuild()` 100% 通过哈希复验，同时不污染目标顶层目录树 |
| `m7-repair-sandbox/{3,41}/{1.png,1.json,crop_ocr.json,audit.json}` 及 `b029f24b/复核版/原件裁图/` | `crops/`（如 `crops/page_001_cover.png`、`crops/cover_ocr.json`、`crops/crop_ocr.json`、`crops/derivation_audit.json`） | 局部裁图与双路 OCR 证据全部归入对应 `run_id/crops/` |
| 未来增量上传的加密 PDF / 解析超时 / 不支持格式 | `run.json`（无需 `parsed/`） | `run.json` Schema 原生预置完整状态机：`succeeded` / `failed` / `unparseable` / `interrupted` / `pending`，记录 `failure_code`（`encrypted_pdf`/`mineru_timeout`/`http_503`/`unsupported_format`）、`failure_reason`、`retryable` |
| `active_results` + 当前生效指针 | `docs/<doc_id>/current.json` | 记录 `active_run_id`、`source_sha256`、`result_sha256`、`review_version`、`updated_at`、`updated_by`、`previous_run_id` |

---

### 2.3 质检与准入状态映射（M7 门禁 + 局部放行 → 三态准入 + 双通道分离）

#### 现状 Gap
- M7 `quality_report.json` 输出文档级 `status`（`PASS`/`WARNING`/`FAILED`）和用途级 `gate.purposes.{terms,rag,cq}.decision`（`pass`/`review`/`block`），以及 `issues[]` 与 `gate.groups[]`。
- 离线 `p0_gate`/`p1_gate`/`p2_gate` 在 M7 `review` 文档上做单元级局部放行，产出 `TrialChunk`（`decision="trial", incomplete=True`），但放行结论散落在 CSV（`单元.csv`）与沙盒 JSONL 中，未与 M6 `semantic_units.json` 合一落盘。
- 8546 工作台存在人工豁免（`waiver`），可将 `review`/`block` 文档的非排除 `ready` 单元按指定用途放行。

#### 目标映射规则

1. **`quality/m7_report.json`**：逐字节保留原始 M7 `quality_report.json`（含 `gate` 字段），保证 `report_digest = fingerprint(m7_report)` 与现有全部校验逻辑（`R1`、`O1`、`8546`）零漂移。
2. **`quality/issues.jsonl`**：将三类问题统一扁平化展开（每行一个 JSON 对象），便于检索、聚合与前端定位：
   - `layer = "m7_issue"`：来自 `m7_report.issues[]`（含 `code`, `severity`, `message`, `locations`）。
   - `layer = "m7_group"`：来自 `m7_report.gate.groups[]`（含 `group_id`, `family`, `risk`, `locations`, `unit_ids`, `purposes`）。
   - `layer = "unit_gate"`：来自 `p0_gate`/`p1_gate`/`p2_gate` 对单元隔离的具体原因（如 `封面漏字`、`悬空图表引用`、`合并格扫描表`、`原页文本未互证`）。
3. **`units.jsonl`**：每行对应 M6 `semantic_units.json` 中的一个语义单元，完整保留原字段（`id`, `order`, `role`, `section`, `section_path`, `number`, `text`, `source_text`, `sources`, `term`, `review_reasons`, `status`），并**新增显式准入决策块 `admission`**：

| 目标准入态 `admission.tier` | 判定条件（从现有状态精确映射） | RAG 通道 (`rag_eligible`) | 本体通道 (`ontology_eligible`) | 进入的索引文件 |
|---|---|---|---|---|
| **`strict_pass`** | ① 常规路径：M7 `source_verified == true` 且 `status != "FAILED"` 且 `unit.id ∈ gate.purposes.<p>.released`（对应 `decision == "pass"`）；<br>② 人工豁免路径：经 `reviews.jsonl` 严格校验的生效 `waiver`（且 `needs_recheck == false`）覆盖该用途 `p` 且 `unit.id ∈ eligible_waiver_units` | `true`（仅当 `rag` 满足 ① 或 ②） | `true`（仅当 `cq` 或 `terms` 满足 ① 或 ②，且 `review_status == "approved"`、**非 `ooxml_docx`**） | `chunk_manifest.jsonl`（标注 `tier=strict_pass`）<br>`ontology_manifest.jsonl`（仅当 `ontology_eligible == true`） |
| **`rag_degraded`** | 未满足 `strict_pass`，但满足离线单元级核验（`p0_gate` / `p1_gate` / `p2_gate`：含规则平面 HTML 表、双路 240dpi OCR 互证、OOXML DOCX 等），且无已知缺陷/高风险污染 | `true`（标注 `incomplete=true`、`policy_digest`、`evidence_mode`） | **`false`（硬禁止，不可绕过）** | 仅入 `chunk_manifest.jsonl`（标注 `tier=rag_degraded`）；**绝不入 `ontology_manifest.jsonl`** |
| **`quarantined`** | 未满足以上任一准入条件（如整篇 `block`、34 份缺陷文档、39 号表 83、合并格扫描表、悬空引用、残缺键值行、人工 `excluded` 块等） | `false` | `false` | `quarantine_queue.jsonl`（附具体 `quarantine_reasons` 与 `issue_ids`） |

> **关键安全不变量**：`ontology_eligible` 与 `rag_eligible` 必须作为两个独立布尔字段分别求值并落盘。任何 `rag_degraded`、`TrialChunk`、`ooxml_docx`（在未完成分页/正式本体准入规范前）均被索引生成器硬门禁挡在 `ontology_manifest.jsonl` 之外。

4. **`chunks.jsonl`**：按批次落盘该文档的 RAG 切片，每行保留既有 `RagChunk.export()` / `TrialChunk.export()` 全字段，并统一补充顶层元数据：`doc_id`、`run_id`、`tier`（`strict_pass` | `rag_degraded`）、`is_dedup_primary`（7 对重复 PDF 归并后由主件 run 置为 `true`）。

---

### 2.4 审核记录映射（`demo.sqlite` + S2 IR → 只追加 `reviews.jsonl` 与失配重检）

#### 现状 Gap
- `demo.sqlite` 中审核数据分散在 4 张表：`events`（追加事件流）、`heads`（可变当前快照 JSON）、`activations`（版本激活历史）、`jobs`（重算产物 BLOB）。
- 现行 `events` 按 `batch = <doc_sha>:<result_sha>` 隔离：一旦文档重解析生成新 `result_sha256`，旧批次的 `patch`/`waiver`/`review` 变成孤岛，无法跨版本追踪失配。
- `patch` 仅记录 `block_id = "/pages/0/blocks/3"` 与 `before/after` 值，**未记录锚点块的 `bbox` 几何坐标与原始文本 SHA256 摘要**；重解析块序偏移后易错位。

#### 目标映射：`docs/<doc_id>/reviews.jsonl`（Append-Only）

参考 `goatfish` 分支 `src/ontology/support/ir/review.py` 的 `ReviewRecord` + `content_digest` 失配判 `stale_review` 设计，为每份文档建立唯一只追加审核日志 `docs/<doc_id>/reviews.jsonl`：

```json
// E:\ontology-data\docs\DB63-T-1976-2021_寒区公路隧道二次衬砌混凝施工技术规范\reviews.jsonl 单行 Schema
{
  "schema_version": "1.0",
  "review_id": "rev_019b8c7d6e5f4a3b",
  "seq": 22,
  "doc_id": "DB63-T-1976-2021_寒区公路隧道二次衬砌混凝施工技术规范",
  "source_sha256": "f554ea940c25ef55e158e14bc9040b80d1de78e6b5b4eb22fd86a3a21ef20f9d",
  "run_id": "run_20261226_mineru_a5604e4b",
  "result_sha256": "a5604e4b70df29fbd87f3bf601a45304d1a70ac444ea442614f8ba47bc81e8b8",
  "action": "patch",
  "base_version": 0,
  "resulting_version": 1,
  "actor": "Codex AI · task_f6e0b39947aa",
  "reason": "独立核验原PDF物理第16页C.2.7...",
  "created_at": "2026-12-26T15:08:10.546344Z",
  "bindings": [
    {
      "target_type": "block",
      "block_path": "/pages/15/blocks/4",
      "physical_page": 16,
      "bbox": [0.12, 0.34, 0.88, 0.41],
      "ooxml_path": null,
      "original_text_sha256": "e3b0c44298fc1c14...",
      "original_excerpt": "C.2.7 试验水压...",
      "unit_ids": ["..."]
    }
  ],
  "payload": {
    "edits": [{"block_id": "/pages/15/blocks/4", "field": "content", "value": "...", "before": "..."}]
  }
}
```

#### 从 `demo.sqlite` 历史记录到 `reviews.jsonl` 的无损补齐映射

| `demo.sqlite` 来源 | `reviews.jsonl` `action` | 锚点与摘要补齐方式（迁移脚本自动完成） |
|---|---|---|
| `events` (`action='patch'`) | `patch` | 根据 `batch` 找到对应的 `parsed/structured_content.json` 与 `middle_json.json`，为每个 `edit.block_id` 反查补齐 `physical_page`、`bbox`、`original_text_sha256`、`original_excerpt`（原文前 120 字） |
| `events` (`action='review'`) | `review_transition` | 绑定整篇 `source_sha256` + `result_sha256` + 当前 `document_digest` + `semantic_digest` |
| `events` (`action='waiver'`) | `waiver` | 绑定 `source_sha256` + `result_sha256` + 豁免所覆盖的 `items`、`purposes`、逐条 `released` 单元 ID 及其 `unit.text` 摘要 |
| `events` (`action='revoke_waiver'`) | `revoke_waiver` | 绑定被撤销的 `waiver` `review_id` |
| `events` (`action='recompute'`) | `recompute` | 绑定触发重算的 `overlay` 摘要与产出的新派生 `run_id` / `report_digest` |
| `activations` | `activate_run` | 绑定 `from_run_id` → `to_run_id` 及操作人/原因 |

#### 重解析/换版失配自动标记 `needs_recheck` 机制

当 `current.json` 切换到新的 `active_run_id`（无论因重解析还是同目录原件重扫替换）时，只读投影函数 `project_review_state(doc_id, active_run, reviews)` 确定性计算每条历史审核记录的适用性：

1. **精确命中（`valid`）**：`record.source_sha256 == active_run.source_sha256` 且 `record.result_sha256 == active_run.result_sha256` → 直接生效（与现行 `demo.sqlite` 100% 语义等价）。
2. **跨批次同原文校验（`rebind_candidate` / `needs_recheck`）**：若 `result_sha256` 或 `source_sha256` 变更：
   - 对比 `bindings` 中的 `(physical_page, bbox IoU ≥ 0.85, original_text_sha256)`（DOCX 比对 `ooxml_path` + `original_text_sha256`）；
   - **只要出现原件版本变化、锚点块缺失、坐标漂移或原内容摘要不一致，一律标为 `needs_recheck`**（记录 `mismatch_reasons`: `source_version_changed` / `bbox_drifted` / `content_changed` / `block_missing`）；
   - 即便同原件重解析后某块原文摘要恰好一致，对 `waiver` 与 `approved` 状态也**强制标为 `needs_recheck` 需人工确认**，绝不静默放行入本体（与 `goatfish` `stale_review` Fail-Closed 语义一致）。

---

### 2.5 索引与消费解耦（`indexes/*.jsonl` 自动重建与双入口物理分离）

`E:\ontology-data\indexes\` 下所有文件均为**无状态派生只读视图**，删除整个 `indexes/` 目录后执行 `python -m src.storage.indexer rebuild` 可在数秒内从 `docs/*` 100% 幂等重建（写临时文件后原子 `os.replace` 切换）：

| 索引文件 | 唯一消费方 | 每行关键字段 | 准入硬过滤规则 |
|---|---|---|---|
| `indexes/document_registry.jsonl` | 8546 文档库、全局监控、质量报告 | `doc_id`, `title`, `genre`, `standard_code`, `primary_sha256`, `original_count`, `active_run_id`, `run_status`, `m7_status`, `review_status`, `needs_recheck`, `unit_counts{total,strict_pass,rag_degraded,quarantined}`, `chunk_count`, `legacy_index` | 收录已入库 100% 逻辑文档（首期 131 个目录；后续增量支持含 `unparseable`/`failed`/`pending`） |
| `indexes/quarantine_queue.jsonl` | 8546 人工审核与隔离处理队列 | `queue_id`, `doc_id`, `run_id`, `granularity(doc\|unit)`, `unit_id`, `review_status`, `needs_recheck`, `priority`, `reasons[]`, `issue_ids[]`, `page_refs[]` | 仅收录 `run_status != succeeded`、`needs_recheck == true` 或 `admission.tier == quarantined` 的项 |
| `indexes/chunk_manifest.jsonl` | **RAG 切片消费 / 向量化 / 检索唯一入口** | `chunk_id`, `doc_id`, `source_sha256`, `run_id`, `result_sha256`, `tier(strict_pass\|rag_degraded)`, `incomplete`, `is_dedup_primary`, `unit_ids[]`, `chunks_relpath`, `line_no`, `report_digest`, `policy_digest` | 仅收录 `rag_eligible == true` 的切片；默认检索按 `tier` 与 `is_dedup_primary=true` 过滤 |
| `indexes/ontology_manifest.jsonl` | **O1–O9 本体构建 & S2 IR 唯一入口** | `doc_id`, `source_sha256`, `run_id`, `result_sha256`, `review_version`, `unit_id`, `purposes(terms\|cq\|rag)`, `via_waiver`, `semantic_digest`, `report_digest`, `units_relpath`, `line_no` | **四重硬门禁**：① `run_status == succeeded`；② `admission.tier == strict_pass` 且 `ontology_eligible == true`；③ `review_status == approved` 且 `needs_recheck == false`；④ 排除 `rag_degraded` 与未授权 `ooxml_docx` |

---

## 3. 代码兼容性改造方案

### 3.1 统一存储适配层设计（`src/storage/`）

遵循 **第一阶段 JSONL + 单一存储适配层收口 + 后续可平滑切换 SQLite / PostgreSQL** 的架构原则，新建独立包 `src/storage/`（设计范式对齐 `goatfish` 分支的 `OntologyIRRepository` + `JsonlRepository`）：

```text
src/storage/
├── __init__.py          # 导出 open_store(root=None, backend="jsonl", compat=...)；默认读 ONTOLOGY_DATA_ROOT
├── naming.py            # 语义化 doc_id 确定性生成器与安全校验器（含 4 级优先级、清洗、长度上限、防撞）
├── models.py            # Pydantic v2 严格契约: DocManifest, OriginalRef, RunMeta, CurrentPointer,
│                        # UnitRecord, IssueRecord, ChunkRecord, ReviewEvent, IndexRow...
├── interfaces.py        # Protocol 接口边界 (业务层唯一依赖，严禁业务层直接拼文件系统路径或 SQL):
│                        #   DocumentStore, RunStore, ReviewStore, IndexStore, StorageBackend
├── fs_utils.py          # Windows 长路径(\\?\)处理、防符号链接/目录穿越检查、FileLock、
│                        # atomic_write_bytes()、append_jsonl_fsync()、sha256_file()、hardlink_or_copy()
├── jsonl_backend.py     # Phase 1 默认实现: 按目标 E:\ontology-data\{docs,indexes,reports} 落盘
├── review_projector.py  # 只读审核投影器: 顺序重放 reviews.jsonl、构建 overlay/waiver、检测 needs_recheck
├── indexer.py           # 幂等索引重建引擎: rebuild_all() / rebuild_doc(doc_id) + 校验断言
├── compat_legacy.py     # 双读过渡适配器: 将旧 E:\night_20261221 / trial_ad209 / demo.sqlite 投影为 StorageBackend
└── db_backend_stub.py   # 预留接口占位: 明确未来 SqliteStorageBackend / PostgresStorageBackend 的表边界与映射
```

#### 核心接口边界（预留 SQLite / PostgreSQL 切换能力）

```python
class StorageBackend(Protocol):
    # 文档与原件（原件只读；doc_id 语义化且建档不可变）
    def put_original(self, file_path: Path, *, doc_id: str | None = None, meta: dict) -> tuple[DocManifest, OriginalRef]: ...
    def get_manifest(self, doc_id: str) -> DocManifest | None: ...
    def resolve_doc_id(self, *, source_sha256: str | None = None, legacy_index: int | None = None) -> str | None: ...
    def get_original_path(self, doc_id: str, source_sha256: str) -> Path: ...

    # 解析批次（按 run_id 不可变落盘）
    def create_run(self, doc_id: str, run_meta: RunMeta) -> Path: ...
    def publish_run_artifacts(self, doc_id: str, run_id: str, bundle: RunArtifactBundle) -> RunMeta: ...
    def get_run(self, doc_id: str, run_id: str) -> RunMeta | None: ...
    def list_runs(self, doc_id: str) -> list[RunMeta]: ...
    def get_current(self, doc_id: str) -> CurrentPointer | None: ...
    def set_current(self, doc_id: str, pointer: CurrentPointer, *, expected_prev_run_id: str | None) -> CurrentPointer: ...

    # 审核日志（只追加）与失配投影
    def append_review(self, doc_id: str, event: ReviewEvent, *, expected_version: int) -> ReviewEvent: ...
    def iter_reviews(self, doc_id: str) -> Iterator[ReviewEvent]: ...
    def project_review(self, doc_id: str, run_id: str | None = None) -> ProjectedReviewState: ...

    # 索引（可删重建，RAG 与本体入口物理分离）
    def rebuild_indexes(self, *, doc_ids: Sequence[str] | None = None) -> IndexStats: ...
    def iter_document_registry(self) -> Iterator[DocumentRegistryRow]: ...
    def iter_quarantine_queue(self) -> Iterator[QuarantineRow]: ...
    def iter_chunk_manifest(self, *, tiers: set[str] | None = None, dedup_primary_only: bool = True) -> Iterator[ChunkManifestRow]: ...
    def iter_ontology_manifest(self, *, purposes: set[str] | None = None) -> Iterator[OntologyManifestRow]: ...
```

**未来切 SQLite / PostgreSQL 的平滑性保证**：
- 业务模块（8546 API、RAG、O1–O9、M7 质检脚本）**只调用 `StorageBackend` Protocol**，不直接读 `.jsonl` 文件行号，也不直接写 SQL；
- 物理大文件（`original/<sha>.pdf|docx`、`parsed/images/*.webp`、`crops/*.png`、`parsed/_archive/result.zip`）即使切到 PostgreSQL 也仍保留在 E 盘对象目录，数据库只接管 `manifest`、`runs`、`units`、`chunks`、`reviews` 与索引查询，接口签名零变化。

---

### 3.2 需改造代码文件与模块清单

按依赖顺序由底层到上层排列（工作量按单名熟练工程师估算，合计约 **11–14 人日**）：

| 序号 | 依赖阶段 | 文件路径 | 当前问题 / 耦合点 | 具体改造点 | 估算工作量 |
|---:|---|---|---|---|---:|
| 1 | P0 基础层 | `src/storage/*`（新建，含 `naming.py`） | 无统一存储层与语义化命名规范 | 实现 `naming.py`、`models.py`、`interfaces.py`、`jsonl_backend.py`、`review_projector.py`、`indexer.py`、`compat_legacy.py` 及完整单测 | 3.0 人日 |
| 2 | P0 迁移工具 | `scripts/migrate_storage.py`<br>`scripts/verify_migration.py`<br>`scripts/rebuild_indexes.py`（新建） | 无存量迁移与守恒校验工具 | 实现零重解析首期迁移（135 PDF + 3 DOCX + 3/41 派生修复 + `demo.sqlite` 审核迁移）、逐字节哈希校验、41 题/135 篇回归与索引重建 CLI | 2.0 人日 |
| 3 | P0 配置 | `configs/settings.yaml`<br>`src/common/config.py` | 硬编码 `data/raw`、`data/parsed`、`data/outputs` | 新增 `storage.data_root`（支持环境变量 `ONTOLOGY_DATA_ROOT`，默认指向 `E:\ontology-data`）、`storage.backend: jsonl`、`storage.read_mode: legacy\|dual_verify\|v2` | 0.5 人日 |
| 4 | P1 解析层 | `src/step1_ingest/storage/__main__.py` | 写死 `<out>/<sha>/raw/markdown.md` | 保留原 CLI 兼容，新增输出至 `StorageBackend.publish_run_artifacts()`（落 `parsed/document.md`、`parsed/_archive/`、`run.json`） | 0.5 人日 |
| 5 | P1 解析层 | `src/step1_ingest/parsers/pdf/normalizer.py`<br>`src/step1_ingest/parsers/word/normalizer.py` | `normalize(doc_dir)` 强校验 `doc_dir.name == record["sha256"]`；DOCX 无 `document.md` | 放宽目录名限制改为校验 `record["sha256"]` 与 `run.json.source_sha256`；支持直接读取 `runs/<run_id>/parsed/`；DOCX 同步生成确定性 `document.md` | 1.0 人日 |
| 6 | P1 质检层 | `src/step1_ingest/processing/quality_checker.py`<br>`src/step1_ingest/processing/quality_gate.py`<br>`src/step1_ingest/processing/p0_gate.py`（及并入后的 `p1_gate.py`/`p2_gate.py`） | `_verified_snapshot()` 硬推导 `base/m3/<sha>`；P0/P1/P2 结果未标准化写回 `units.jsonl` / `issues.jsonl` | 增加 `verify_run(store, doc_id, run_id)` 入口；输出标准 `quality/m7_report.json`、`quality/issues.jsonl` 与含 `admission.tier` 的 `units.jsonl` | 1.5 人日 |
| 7 | P2 RAG 层 | `src/step1_ingest/path_b_rag/contracts.py`<br>`src/step1_ingest/path_b_rag/chunker.py`<br>`src/step1_ingest/path_b_rag/vector_store.py`<br>`src/step1_ingest/path_b_rag/retrieval/{guard,provenance}.py` | `load_chunks()` 仅接受旧目录路径；`TrialChunk` 与 `RagChunk` 未经统一清单接入 | 新增 `load_chunks_from_manifest(store, tiers=...)`；`vector_store` 消费 `indexes/chunk_manifest.jsonl` 并写入 `doc_id`/`run_id`/`tier` payload；`provenance` 通过 `StorageBackend` 定位 `parsed/middle_json.json` | 1.0 人日 |
| 8 | P2 本体层 | `src/ontology/release.py`（**O1 核心**）<br>`src/ontology/builds.py`<br>`src/ontology/integration/__init__.py`<br>`src/ontology/terms/rag.py` | `release.py` 直连 SQLite 查 7 张表并回退读 `v2/m6|m7` | 保持 `read_release()` 签名与 `Material`/`Release` 模型兼容，底层新增 `read_release_from_store(store, request)`，**唯一消费 `indexes/ontology_manifest.jsonl` + `docs/<doc_id>/reviews.jsonl` 验证回放**；双读期断言与旧 SQLite 输出逐字段一致；`feat/ontology-graph-studio` 与 `goatfish` S2 IR 零破坏 | 1.5 人日 |
| 9 | P2 工作台层 | `apps/workbench-api/{asset_store,version_store,ledger,preparation,samples,rebuild,parse_scheduler,mineru_engine,main}.py` | 12 张 SQLite 表与 `storage/{pdf,results}` 强耦合；`events`/`heads` 存 SQLite；`preparations` 存大 BLOB | 资产、候选版本、审核事件、质检产物读写切换至 `StorageBackend`（业务真理完全收口至 `docs/` 与 `reviews.jsonl`）；在 8546 前端展示 `needs_recheck` 与语义化 `doc_id`；`parse_scheduler` 若需并发锁仅保留可重建的轻量运行态 `runtime_queue.sqlite`（不存业务大 BLOB 或审核记录） | 2.0–3.0 人日 |
| 10 | P2 回归脚本 | `scripts/m7_{inventory,replay,trial,local,p0,repair,repair_audit,repair_eval}.py` | 硬编码 `基线索引.csv`、`E:\night_20261221`、`m7-repair-sandbox` | 新增 `--store-root` 参数，从 `StorageBackend` 读取基线与输出 `data/reports/<batch_id>/{quality_summary.json,coverage.csv,regression.json}`，旧路径仅作回退验证 | 0.5–1.0 人日 |

---

### 3.3 双读 / 兼容适配器过渡方案（确保改造期零中断）

为保证 **8546 工作台、RAG 检索、本体构建三条业务线在改造期间零停机、零回归**，采用 **三档读写开关 + 蓝绿镜像验收**：

1. **配置开关（`configs/settings.yaml` / 环境变量）**：
   - `STORAGE_READ_MODE=legacy`（初始态）：100% 走旧路径，零影响；
   - `STORAGE_READ_MODE=dual_verify`（灰度校验态）：同时从 `JsonlStorageBackend`（`E:\ontology-data\`）和 `LegacyCompatAdapter`（旧根 + `demo.sqlite`）读取，对返回核心对象（`Document`、`m7_report`、`Material`、`Summary`、`RagChunk`）做确定性摘要比对，发现差异写告警并安全回退旧结果；
   - `STORAGE_READ_MODE=v2`（切读完成态）：纯读目标存储架构，旧 `demo.sqlite` 与旧归档根进入只读归档。
2. **8546 工作台蓝绿验证（零中断）**：
   - 保持 `C:\OntologyWorkbench\wb-upload`（端口 **8546**）原封不动继续服务；
   - 在独立端口（**8547**）拉起新存储后端的工作台实例，指向 `E:\ontology-data\`（完全零占 C 盘），执行全量 API 契约测试（`apps/workbench-api/test_*.py`）+ 前端 E2E 审核/修订/豁免/重解析 `needs_recheck` 实测；
   - 8547 验收通过后，在维护窗口停止 8546 → 增量同步窗口期内 `demo.sqlite` 新增审核事件至 `reviews.jsonl` → 切换 `server.py` 指向 `ONTOLOGY_DATA_ROOT=E:\ontology-data` 并重启 8546 → 将旧 `demo.sqlite` 设为只读备份归档。
3. **O1–O9 本体构建过渡**：
   - O1 `src/ontology/release.py` 对 `builds.py`、`tbox`、`abox`、`validation`、`export` 以及 `feat/ontology-graph-studio` 的 `ontology_api.py` 保持 `Revision(document_sha256, result_sha256, version)` 外部 Wire Contract 100% 向后兼容；
   - 内部通过 `store.resolve_doc_id(source_sha256=rev.document_sha256)` 定位语义化 `doc_id` 并强制核验 `ontology_manifest.jsonl` 与 `reviews.jsonl`；
   - `goatfish` 分支合入后，其 S2 IR 的 L1 `Evidence` 直接绑定 `ontology_manifest.jsonl` 的 `(doc_id, run_id, unit_id, source_sha256, result_sha256)`。

---

## 4. 首期 135 份存量 PDF 与 3 份扩展 DOCX 无损迁移方案

### 4.1 零重解析复用映射策略（E 盘独立根 `E:\ontology-data\`，零占 C 盘）

**核心原则**：
- **绝不重新调用 MinerU 解析既有 135 份 PDF，绝不重新调用 LLM**。
- **物理根锁定在 E 盘 `E:\ontology-data\`**（E 盘余 69.64 GB，彻底规避 C 盘仅余 4.40 GB 的爆盘风险）。
- **首期范围锁定为已验收的 135 份 PDF + 3 份已解析 DOCX（共 138 份原件，323.25 MB → 131 个语义化逻辑目录）**；其余 **14 份未入池 PDF、3 份未解析 DOCX、1 份 XLSX** 留待后续经 8546 上传或增量入库通道处理。

| 迁移类别 | 首期存量来源 | 目标落盘位置（位于 `E:\ontology-data\`） | 操作方式与耗时 | E 盘增量体积（硬链 / 复制） |
|---|---|---|---|---|
| **A. 直接硬链/复制（零计算）** | `E:\ontology\知识库文档\` 中首期 135 PDF + 3 DOCX（138 份原件，323.25 MB） | `docs/<doc_id>/original/<sha256>.pdf\|docx`（7 对重复 PDF 双原件归入各自同一 `doc_id`） | E 盘同卷优先 **NTFS 硬链接**（`os.link`，并设只读属性）；亦可选择独立物理复制 | ~**0 MB**（独立复制约 323 MB） |
| **A. 直接硬链/复制（零计算）** | `E:\night_20261221\m3`（123 份）+ `E:\trial_ad209\recheck\m3`（12 份）的 `raw/*`、`result.zip`、`record.json`、`normalized/document.json` | `docs/<doc_id>/runs/<run_baseline>/parsed/`（含 `document.md`、`images/`、`_archive/`、`_intermediate/`） | 同卷硬链 + 逐字节 SHA256 核验；`raw/markdown.md` 映射为 `parsed/document.md` | ~**0 MB**（独立复制约 573 MB） |
| **A. 直接硬链/复制（零计算）** | 135 份 `v2/m7/<sha>/quality_report.json` 及 `v2/m5,m6/*` | `runs/<run_baseline>/quality/m7_report.json` 及 `parsed/_intermediate/` | 原字节硬链/复制，确保 `fingerprint(m7_report)` 字节级不变 | ~**0 MB**（独立复制约 256 MB） |
| **A. 直接硬链/复制（零计算）** | `m7-repair-sandbox/{3,41}/` 派生修复 M3 与 `1.png`/`1.json`/`crop_ocr.json`；`wb-upload/storage/results/` 中 3 份上传解析候选 | 同 `<doc_id>` 下新增独立批次 `runs/<run_repaired>/`（`parent_run_id = <run_baseline>`）与 `crops/` | 从 C 盘复制到 E 盘并校验 `result.zip` 摘要与图像 SHA256 | ~100 MB |
| **A. 直接硬链/复制（零计算）** | `m7-repair-sandbox/docx/<sha>/`（3 份已解析 DOCX） | `docs/DOCX_<标题>/runs/<run_ooxml>/parsed/` | 复制 `raw/*.json`、`_archive/{record.json,result.zip}` | ~2 MB |
| **B. 本地确定性转换（秒级，零外部调用）** | 上述 A 类产物 + `基线索引.csv` + `重复核验.csv` + `m7-repair-sandbox/rebuild-new/` + `固定严格对照.csv` | `manifest.json`、`run.json`、`current.json`、`quality/issues.jsonl`、`units.jsonl`、`chunks.jsonl`、DOCX `parsed/document.md` | 纯 Python 确定性转换脚本（138 份全量预计 **< 30 秒**） | ~75 MB |
| **B. 本地确定性转换（审核迁移）** | `C:\OntologyWorkbench\wb-upload\demo.sqlite`（只读 `mode=ro` 读取 8 资产、26 `events`、2 `activations`、6 `heads`、2 有效 `jobs`） | 对应 8 个语义化 `doc_id` 的 `reviews.jsonl` + `current.json`（含 `DB63-T-1976-2021_寒区...` 20 处补丁与 `DB61-T-1770-2023_公路隧道二次衬砌...` 1 项人工豁免） | 自动从 `parsed/structured_content.json` 反查补齐每处 `patch` 的 `bbox` + `original_text_sha256` + `original_excerpt` | ~5 MB |
| **C. 纯自动重建（可删可重跑）** | 从已迁入的 `E:\ontology-data\docs\` 全量扫描 | `E:\ontology-data\indexes\{document_registry,quarantine_queue,chunk_manifest,ontology_manifest}.jsonl`<br>`E:\ontology-data\reports\<batch_id>\{quality_summary.json,coverage.csv,regression.json}` | `python -m src.storage.indexer rebuild` + `verify_migration.py`（预计 **< 10 秒**） | ~15 MB |

> **磁盘空间核算**：硬链模式 E 盘净增仅 **~200 MB**（全量独立复制模式也仅 **~1.35 GB**），C 盘净增 **0 MB**。

---

### 4.2 分阶段实施路线

```text
Phase 0 (约 5.5 人日)          Phase 1 (约 1.5 人日)              Phase 2 (约 4-6 人日)               Phase 3 (观察 7-14 天)
统一接口层与迁移工具    ───▶   E 盘独立根全量试迁与验收    ───▶   模块逐一双读校验与切读      ───▶   旧目录与 demo.sqlite 只读归档
• src/storage/ (JSONL)        • E:\ontology-data\ 独立根          • Step 2.1: M7/R2 离线脚本          • 7-14 天双备观察
• naming.py (语义化 doc_id)    • 迁入 135 PDF + 3 DOCX (131目录)   • Step 2.2: RAG 检索切 chunk_manifest • 确认零旧路径依赖
• compat_legacy.py            • 迁入 3/41 修复 + 8546 审核历史    • Step 2.3: O1 release 切 ontology_  • 归档 E:\night_20261221、
• migrate_storage.py          • 数量守恒 + 哈希全验                 manifest + S2 IR 对接              trial_ad209 与 demo.sqlite
• rebuild_indexes.py          • 135 篇零误放 + 41 题零退化        • Step 2.4: 8547 蓝绿镜像验收        • 后续增量上传 14 PDF / 3 DOCX
• verify_migration.py                                             • Step 2.5: 8546 正式切读
```

#### 各阶段退出准入条件（Stage Gates）
- **Phase 0 → Phase 1 门禁**：`src/storage/`（含 `naming.py` 138 份干跑断言、`FileLock` 并发、原子写中断恢复、`reviews.jsonl` 跨版本 `needs_recheck`、索引删除重建一致性、Windows 长路径）单元测试 100% 通过。
- **Phase 1 → Phase 2 门禁**：在 `E:\ontology-data\` 完成首期 138 份（131 目录）全量试迁，第 4.3 节全部数量守恒、哈希校验、135 篇零误放回归与 41 题 BM25 基线回归 **100% 达标**，且旧目录（`E:\ontology\知识库文档`、`E:\night_20261221`、`E:\trial_ad209\recheck`、`wb-upload\demo.sqlite`）修改时间与哈希零变动、C 盘占用零增长。
- **Phase 2 → Phase 3 门禁**：所有消费端（M7 脚本、RAG 检索、O1–O9 本体、8546 工作台）均已以 `STORAGE_READ_MODE=v2` 稳定运行且全部既有 `pytest` + 前端 Playwright 测试通过；删除 `E:\ontology-data\indexes\` 并重建后全量校验结果逐字节一致。
- **Phase 3 收尾**：观察 7–14 天确认无任何旧路径依赖后，将 `E:\night_20261221`、`E:\trial_ad209\recheck` 与旧 `demo.sqlite` 设为只读归档；随后按需通过 8546 增量通道处理剩余 14 份未入池 PDF 与 3 份未解析 DOCX。

---

### 4.3 首期迁移验收指标（硬性量化门禁）

验收脚本 `scripts/verify_migration.py` 必须输出 `E:\ontology-data\reports\<batch_id>\{regression.json,quality_summary.json,coverage.csv}`，并满足以下 **全部硬指标**：

| 验收维度 | 核验项 | 首期目标基线（必须精确满足） |
|---|---|---|
| **1. 数量守恒** | 首期入库原件数与语义化逻辑目录数 | 原件 **138 份**（135 PDF + 3 DOCX），归并 7 对同文异哈希重复后生成 **131 个**语义化 `doc_id` 目录（128 PDF + 3 DOCX）；其余 18 份（14 PDF + 3 DOCX + 1 XLSX）确认**未迁入** |
| **1. 数量守恒** | 135 份基线 PDF 语义单元总量 | 总语义单元精确等于 **28,233**，其中 `ready` = **11,978** |
| **1. 数量守恒** | 3 份定点修复 DOCX 单元与切块 | 范围单元 **186**（26+80+80），准入单元 **132**（20+56+56），R2 试切块 **41**（9+16+16） |
| **1. 数量守恒** | 固定严格通道（`strict_pass`）切片数 | **7 篇 / 345 单元 / 151 块**（与 `data/m7-batch3/固定严格对照.csv` 逐块 ID 一致） |
| **1. 数量守恒** | 离线局部试切（`rag_degraded`）切片数 | 原始口径 **47 篇 / 1,016 单元 / 435 块**；逻辑去重口径 **45 篇 / 1,013 单元 / 432 块**（与 `b721a17` 验收基线精确一致） |
| **1. 数量守恒** | 线上 8546 `demo.sqlite` 审核历史迁移 | 8 资产、9 候选、**26 条 `events`**、2 条 `activations`、`f554ea94` 20 处补丁、`cc4aa4ac` 1 项豁免 **100% 无损迁移**；重放投影状态与旧 `heads` 逐字段一致 |
| **2. 命名与路径安全** | 语义化 `doc_id` 合法性与路径长度 | 冲突数 = **0**；非法字符/保留名 = **0**；最长 `doc_id` ≤ **64 字符**；最长完整路径 ≤ **180 字符**（远低于 260） |
| **2. 哈希完整性** | 原件、M3 ZIP、`middle_json`、`structured_content`、`m7_report` | 抽检率 **100%**（全量），逐字节 SHA256 与迁移前快照 **100% 匹配** |
| **2. 索引可重建性** | 删除 `E:\ontology-data\indexes\` 后全量重建 | 重建前后 4 张索引文件记录数与排序后 SHA256 **100% 一致** |
| **3. 135 篇零误放回归** | 34 份已知缺陷文档（242 项） | `S4` 误放 = **0** |
| **3. 135 篇零误放回归** | 编号 39 表 83（4 项未决：项 12/57/92/203） | 误放 = **0** |
| **3. 135 篇零误放回归** | 5 份未修封面漏字文档（3/8/11/41/44 基线 run） | 误放 = **0** |
| **3. 135 篇零误放回归** | 6 份原 `block` 阻断文档（43/92/101/122/145/148） | 误放 = **0** |
| **4. 41 题检索零退化** | 从新 `indexes/chunk_manifest.jsonl` 读取并重跑 41 题 BM25（`text` 同口径） | 目标证据覆盖 **≥ 40/41**；目标证据 Top 5 **≥ 38/41**；同源 Top 5 **≥ 39/41**；原 11 题 MRR@5 **≥ 0.450**（`embed_text` 口径 **≥ 0.553**） |
| **5. 本体与审核安全门禁** | `indexes/ontology_manifest.jsonl` 纯净度检查 | `rag_degraded` 记录数 = **0**；`ooxml_docx` 记录数 = **0**；`needs_recheck == true` 记录数 = **0** |
| **5. 失配重检演练** | 人工对测试副本修改文本并切换 `current.json` 到新 `run_id` | 历史审核自动投影为 `needs_recheck`，`ontology_manifest.jsonl` 自动剔除该文档 |

---

### 4.4 一键回滚方案

因为 Phase 0–Phase 2 全程**严格不修改、不删除任何旧存储目录与 `demo.sqlite`**：
1. **代码与脚本层回滚**：将环境变量/配置切回 `STORAGE_READ_MODE=legacy`（或切回改造前 Git commit），所有脚本与 O1/RAG 立即恢复读取 `E:\night_20261221`、`E:\trial_ad209\recheck` 与旧 `demo.sqlite`。
2. **8546 工作台回滚**：停止 8546 → 将 `C:\OntologyWorkbench\server.py` 启动参数切回原 `WB_DB=wb-upload\demo.sqlite`、`WB_HOME=wb-upload\storage`（以及切读前冻结备份 `demo.sqlite.bak`）→ 重启 8546，**10 秒内恢复**。
3. **新根回退清理**：直接删除 `E:\ontology-data\`（若使用 NTFS 硬链接，删除新根内链接条目完全不影响 `E:\ontology\知识库文档` 和 `E:\night_20261221` 原文件，因为 NTFS 仅在硬链接计数归零时才释放数据块）。

---

## 5. 风险清单与已锁定决策基线

### 5.1 主要工程风险与缓解措施

| 风险项 | 风险等级 | 具体表现 | 缓解措施 |
|---|---|---|---|
| **C 盘磁盘空间耗尽** | **高（已规避）** | C 盘当前仅余 **4.40 GB** | 已锁定在 E 盘建独立根 `E:\ontology-data\`（余 69.64 GB），全流程零占 C 盘 |
| **语义化中文路径与 Windows `MAX_PATH`** | 中（已验证） | 中文/长英文标题叠加 `runs/<run_id>/parsed/images/` 可能触发编码或 260 字符限制 | `naming.py` 强制 `MAX_DOC_ID_LEN=64` + 清洗非法字符/保留名（138 份实盘干跑最长仅 164 字符，0 冲突 0 非法），同时 `fs_utils.py` 统一封装 UTF-8 与 `\\?\` 长路径兜底 |
| **未来增量上传标准无编号/同名撞车** | 中 | 增量文档可能缺少标准号或与既有论文同名不同版 | 建档时检查目标目录是否已存在且非同原件/同文本；冲突时确定性追加 `_{source_sha256[:6]}` 后缀，永不覆盖既有目录 |
| **8546 并发写与 JSONL 撕裂** | 中 | 后台 `PreparationQueue`、`ParseScheduler` 与前端审核请求可能并发写同一文档目录 | 复用 `goatfish` 已验证的按 `doc_id` 细粒度 `FileLock` + 临时文件 `fsync` 后 `os.replace` 原子发布 + `reviews.jsonl` 追加 `fsync` + 乐观锁 `expected_version` |
| **并行分支合并冲突** | 中 | `fix-m7-batch3-p2`、`goatfish`、`feat/ontology-graph-studio` 与当前分支并存 | 新增独立包 `src/storage/`，尽量以新增适配层而非大面积重写原文件的方式演进；固定 `StorageBackend` 契约边界 |

---

### 5.2 主人已锁定关键决策（v1.0 生效基线）

以下 4 项核心架构决策已由主人拍板锁定，作为 Phase 0–Phase 3 实施的不可违背基线：

| 编号 | 决策主题 | 已锁定结论（v1.0 基线） | 落地执行约束 |
|---:|---|---|---|
| **1** | **文档目录标识命名与规范换版** | 采用 **语义化可读名称**（按标准号/专利号/报告里程日期/标题生成目录名） | 由 `src/storage/naming.py` 确定性生成，`MAX_DOC_ID_LEN=64`、清洗非法字符与保留名、冲突追加 6 位指纹、建档后目录永不改名；同版重扫/7 对重复归入同一目录，跨年份实质换版分目录并通过 `supersedes`/`superseded_by` 关联 |
| **2** | **线上 8546 `demo.sqlite` 长期定位** | **改造期双读过渡，验收后由新目录和 `reviews.jsonl` 接管，旧库归档只读** | 8547 镜像验收并通过双读比对后切换 8546；原 `demo.sqlite` 备份只读归档；后台解析队列若需轻量任务锁，仅保留可丢弃重建的运行态库（不存业务审核真理或大 BLOB） |
| **3** | **新存储根目录落盘位置与迁入方式** | **在 E 盘建独立数据根目录**（`E:\ontology-data\`，通过 `ONTOLOGY_DATA_ROOT` 配置），优先硬链接或复制迁入，**零占 C 盘** | 所有业务代码和脚本统一读取 `ONTOLOGY_DATA_ROOT`；E 盘同卷存量原件与 M3 归档优先 NTFS 硬链接（或按需全量复制至 E 盘），严禁在 C 盘工作区复制存量数据 |
| **4** | **首期迁移范围** | **首期仅迁移已验收的 135 份 PDF 与 3 份已解析 DOCX**（138 份原件 → 131 目录） | 其余 14 份未入池 PDF、3 份未解析 DOCX 与 1 份 XLSX 首期不迁入，留待切读完成后经增量上传通道按需入库；`run.json` 仍原生保留 `unparseable`/`failed`/`pending` 状态机支持增量场景 |

---

## 下一步行动建议

方案已定稿且 138 份实盘语义化命名干跑 100% 通过校验，**可立即启动 Phase 0 实施**：
1. 新建 `src/storage/`（`naming.py`、`models.py`、`interfaces.py`、`fs_utils.py`、`jsonl_backend.py`、`review_projector.py`、`indexer.py`、`compat_legacy.py`）并补齐单元测试；
2. 编写 `scripts/migrate_storage.py`、`scripts/rebuild_indexes.py`、`scripts/verify_migration.py`；
3. 在 `E:\ontology-data\` 执行 Phase 1 全量试迁并跑通第 4.3 节全部硬门禁验收。

</details>
