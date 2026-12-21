# O1 本体构建接口 v1.0

基线为 d5ef1e9。入口是 Python 库，供独立 worker 调用。O1 不启动服务、不改上传审核库、不重跑解析或质检。使用受信任的工作台 SQLite v2 和对应归档，另给一个可写的构建库路径。对正在写入的库应通过一致性快照或工作台集成层读取，禁止只复制有未合并 WAL 的主文件。

## 调用

```python
from src.ontology.builds import Builds
from src.ontology.contracts import Request, Revision
from src.step1_ingest.processing.quality_gate import fingerprint

def dispatch(build_db, ledger, approved, config, handlers, target="export"):
    jobs = Builds(build_db, ledger)  # 两个 pathlib.Path
    request = Request(
        schema_version="1.0", target=target,
        documents=tuple(Revision(document_sha256=s.id,
                                 result_sha256=s.result_sha256,
                                 version=s.version) for s in approved),
        config_digest=fingerprint(config),
    )
    job = jobs.submit(request)
    return jobs.run(job.build_id, handlers)
```

- approved 取自当前审核 Summary。按文档摘要排序，同文档只允许一个版本。config 必须覆盖项目范围、模型及提示词版本、处理器修订、检索配置等影响输出的参数，不放密钥。构建 ID 绑定请求、放行报告、语义摘要和实际材料。重复 submit 返回同一任务。
- target 为 terms 或 cq 时可单独执行。其余目标按 terms → cq → tbox → abox → validation → export 顺序执行至目标。每份文档至少贡献一种需要的用途，每个必需用途在文档集中至少有一份有效放行。缺失时拒绝提交，不能用 RAG 替代 CQ。导出前验证出现 error 时停在 invalid，保留报告。
- submit 只入队。run 同步领取阶段，缺处理器停 waiting。异常记 failed 和异常类型。再次 run 从首个未提交阶段继续。status(id) 与 list_status() 可轮询，percent 按阶段等权，处理器上报阶段内整数 0–99。attempt 是逐阶段领取序号。进程异常退出后，确认原 worker 已停止，调用 recover(id, attempt) 再 run，旧令牌不能写回。外部文件或模型调用不在 SQLite 事务内，处理器按 (build_id, stage) 幂等暂存，待集成层重新检查 results 后发布。
- status 是执行历史。results(id) 返回已提交的阶段元组，materials(id) 返回证据，均重新验证放行。不要用历史成功状态授权读取。原件或 result.zip 不可读、非活动结果、未批准、gate_version 过期、重算与最后一次编辑不符、来源或用途错配均中止。只接受 v2 清洗及 M6/M7 1.0，审核流转可以递增版本而沿用上次重算。只读校验依赖受控账本，不能鉴别整库与归档同步伪造。

## 并行目录

O1 维护 src/ontology 下的 contracts.py、release.py、builds.py 和 tests/test_ontology_real.py。各实现单独新建以下子目录，提供符合 Handler 的函数 (context, progress) 并在集成层按 stage 注入，测试各用 tests/test_ontology_<stage>.py。无需编辑公共注册表、LLM 客户端或 RAG 代码。

|stage / 子目录|输出契约|要点|
|---|---|---|
|terms/|Terms、Term|标签、别名、定义|
|cq/|Questions、CQ|问题、可选已提交术语 ID，独立 CQ 留空|
|tbox/|TBox、Axiom|类、属性与约束三元组|
|abox/|ABox、Axiom|实例断言三元组|
|validation/|Validation、Finding|检查名、报告证据、分级发现与目标 ID|
|export/|Export、ExportFile|受控 URI、媒体类型、字节数与 SHA-256，文件实际验收由导出模块负责|

Context.previous 为前序输出。输出带 schema_version="1.0" 与 stage，阶段内 ID 唯一。每项 evidence 使用 context.materials 中的 m.citation，按 release 和 unit_id 回查 m.unit.sources。物理页从 1 起，page_idx、block_idx 从 0 起，bbox 为归一化左上右下坐标，span 是 source_text 上的半开区间。保留 printed、subpath、公式和图片来源。使用 model_dump_json / model_validate_json 往返，Request、Context、Status 可用 model_json_schema()，输出联合类型使用 builds.OUTPUT.json_schema()。

## R1–R5 边界与回归

d5ef1e9 尚未合入 R1 的 contracts.py 和 M7 _verified_snapshot，不能单拷 contracts.py。已核对 R1 b2afbad、R2 a3d185e、R3 0f9b758、R4 a9036f0、R5 1a1d2a3。审核覆盖层应从当前 Context 按文档调用 ctx.rag_chunks(document_sha256, RagChunk)，只给出 rag 与 cq 同时放行的完整单元。交给 SectionChunker.chunk 后按块顺序将 text 送 TEIEmbedder.embed，保持块和向量配对交给 HybridIndex.upsert。索引由集成层按版本隔离和撤回。对 HybridRetriever.retrieve(query, limit=10) 每个 hit 先 ctx.check_hit(hit.chunk)，整块通过才使用，返回对应 Citation。不得将未通过检查的片段送模型。

```powershell
# 指向离线 U7 QA demo.sqlite，原件及归档路径须仍然有效
python -B -m pytest tests/test_ontology_real.py -q
```

用环境变量 O1_QA_LEDGER 指定上述文件。测试只在 pytest 临时副本执行撤回与损坏检查。无归档时仅跑契约检查，缺 R1 时跳过检索桥接。实测 U7 QA 文档 7b181bb8… 的审核版本 2 关联版本 1 的重算，terms 禁用、rag/cq 各 7 单元。隔离加载 a3d185e 的 R1/R2 后生成 5 块，回查 7 单元。未调用 R3–R5 服务或下游模型，未生成业务产物。
