# O3 文档驱动 CQ 开发交接

## 基线和差距

2026-12-29 从 HELJJ/ontology-pipeline fetch 后，远端 samod-8546-integration 位于 204c4370407a759656f5fa543a74c5bf7b2e471b。git merge-base --is-ancestor 151e37f 204c437 返回 1，共同祖先 b607c79。远端当时没有包含迁移的分支。经协调者授权，本分支直接从本地 storage-phase3-cutover 的 151e37fb0b21470231d404e92298b1bb3c9521a1 创建。git merge-base --is-ancestor 6bf9e6a5274906ff82592edc85fdaf8268b7038c 151e37f 返回 0。未合并 SAMOD。推送前检查了相对远端的 65 个本地提交，300 个新增历史 blob，未见原件、台账、数据库、数据包或密钥。存储交接文档含既有内部路径。

定稿依据为 2026-12-29 stage3a-decisions 与 o4-v1-baseline。该存储树无所指的 docs/reviews/O1-O9-v1-implementation-review.md，未据此猜测附录字段。只读核对 204c437 的 O3-two-round-diagnosis、O3-v4-offline-fix-report、O3-round4-report、O3-samod-5cq-report。v1、v2、v3 补跑合并、v4 分别为 14、12、8、13 / 20，未达到 16 / 20。五题是定向选样，禁止类不足。原 src/ontology/cq 处理器以授权摘录生成 Questions，未提供五维绑定、完整依赖证据与扩检覆盖。保留旧路径供历史回归，新接口不调用旧模型、向量服务或任何外部 API。下列定位数不代表业务题质量。

## 正式调用契约

在已绑定统一存储的 O1 受控 worker 内调用 src.ontology.o3.build(ledger, config, approved_digest=...)。ledger 是 O1 SQLite 路径。严格要求 STORAGE_READ_MODE=v2，直接使用 O1 read_release(target="cq") 复核当前批准记录、M6/M7 及严格本体清单。禁用 legacy、dual_verify 和 preview。结束再次校验当前材料和清单。程序只返回内存中的 draft，由调用方独立存放，不切换版本、不写审核、不发布。O4 只接收 dataset=modeling 且与整组版本一致的结果，pending_adjudication 须待裁定。

输入来自独立批准的 O2 快照。调用方从受控配置台账独立读取 approved_digest，算法为 o3.digest 对配置按键排序的 UTF-8 JSON 求 SHA-256。不得从未受信请求自行签发。以下字段是 O3 的最小适配契约，v0.8 未具备，须与冻结 O2 实物再联调。

- dataset=modeling，review_status=frozen，config_set_version 非空，versions 下 O2、O3、O4 的值与之相同。dictionary 按 object、metric、role、dimension、value、qualifier 和表面词两级索引。每个词条须有 kind、label、elem_id、status=approved、level=concept。别名映射同一标准 ID。跨版本永久 ID 管理归 O2。
- sources 按原件 SHA-256 索引，列 filename、result_sha256、version（O1 审核版本）、currency（unknown、current、superseded）。已知时效需 currency_evidence。seed_documents 为种子 SHA 列表，sources 其余文档均须通过相同准入，作为本地扩检池。
- bindings 逐条沿用 id、subject、parameter_or_action、document_sha256、source_version、unit_id、span、raw、modality、exception、inspection。必须重新锚定 O1 单元 ID 与 source_text 左闭右开字符区间，禁止直接使用旧 O2 短 ID。正式项须 status=approved，补 value_role、conditions（维度和值二元组）、qualifiers（适用范围与例外）、dependencies（terms、unit_id、span、quote）。未定位依赖可省 unit_id，检索命中仍只给候选。问题按受控绑定生成，原文逐字作答，附来源时效。原文含疑似产品实例时保守转待裁定，不能代替专家语义核验。
- 先检查整批隔离标签，拒绝混入。五维键只由 O2 标准 ID 和排序去重后的工况及限定构成。所有同键题逐条保留，原文差异保守标 conflict，须人工判断是否语义矛盾。units 含完整单元及物理块、全列表格、表题与脚注，coverage 允许空数组，table_audit 仅记物理单元格跨度交集，非合并格语义还原或全题覆盖证明。备注、脚注保留复核。跨文档依赖逐项核对出处及引文。种子无命中才记 not_in_seeds，随后扩至其他文档。仅清单覆盖、无隔离且检索集合完整时允许 not_found_in_corpus，范围限该快照的严格 CQ 原文和指定检索词。检索不全保留 search_incomplete。

## 230 隔离实测

工作目录 /tmp/o3-f68f，输入为只读 /code/ontology-pipeline/data/ontology-data 及授权复制的 O2-review-v0.8.zip（SHA-256 a46083b0568369bc8292e4f83b17c94dcc5bcaed3f70e95a9b175491341e05e6）。未在数据根发现已冻结 O2 包，三份送审 YAML 均为 draft，无 elem_id 词典、统一版本和归一化配置。数据根缺 publication.json。四源当前登记与 CQ 均 review，严格本体清单均 0 条，两个 PDF 还需复检。

|来源|O2 结果前缀|当前结果前缀|当前 M6 单元|阻断|
|---|---|---|---:|---|
|二衬质量指南|18b563eceed5|91f55bed127e|145|边界，历史 WARNING|
|4970 机械化指南|19b693dccadb|6a80262fddef|258|边界、续表与章节，历史 FAILED|
|钻爆法相关工序|813dc200d683|94c7af0ea653|35|未分页和章节，旧解析不可定位|
|二衬典型事故|66c345834da4|1ea17b6f21ce|105|未分页，旧解析不可定位|

在隔离目录从仓库根执行，使用新文件名，已存在会拒写。

```sh
export O3_ARCHIVE="$PWD/O2-review-v0.8.zip"
export O3_DATA=/code/ontology-pipeline/data/ontology-data
python3 -B -m unittest discover -s tests -p test_o3_real.py -v
python3 -B -m scripts.o3_audit "$O3_DATA" "$O3_ARCHIVE" replay.json
sha256sum replay.json
```

七项通过。verified.json 两次复算一致，SHA-256 5bd9d5059c1c4fbaea5e595694acde615c772bd4ba567880fd56c7c3514aa412。737 条旧证据中两份 PDF 的 572 条块坐标匹配，100 条预览绑定原文跨度和物理块文本可定位，仅生成 diagnostic_only，涉及 38 条证据，699 条未引用。29 张表中 2 张带非空脚注。5 处转引查完四源及其余 127 条登记题名，未做未批准正文检索，均 search_incomplete。另以 7 份文档 313 个真实严格清单单元复核坐标。无模型调用，无盲题输入，无模拟放行。正式 CQ 0，未运行正向冻结词典五维碰撞、正式 O4 联调和批量质量验收。待上游补齐批准版本、完整配置与新坐标后，须独立验证。诊断脚本锁定本次送审包与阻断现场，基线变化须重审。
