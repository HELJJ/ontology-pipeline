# O1 本体构建接口 v1.0

集成基线 6374491 包含 U7 d5ef1e9、O1 f07075e、O0 d06e7eb 和 R1–R5 03a816f。入口是 Python 库，供独立 worker 调用。O1 不启动服务、不改上传审核库、不重跑解析或质检。使用受信任的工作台 SQLite v2 和对应归档，另给一个可写的构建库路径。对正在写入的库应通过一致性快照或工作台集成层读取，禁止只复制有未合并 WAL 的主文件。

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

本树已包含 M7 _verified_snapshot 和 R1 契约。已核对 R1 b2afbad、R2 a3d185e、R3 0f9b758、R4 a9036f0、R5 1a1d2a3。审核覆盖层应从当前 Context 按文档调用 ctx.rag_chunks(document_sha256, RagChunk)，只给出 rag 与 cq 同时放行的完整单元。交给 SectionChunker.chunk 后按块顺序将 text 送 TEIEmbedder.embed，保持块和向量配对交给 HybridIndex.upsert。索引由集成层按版本隔离和撤回。对 HybridRetriever.retrieve(query, limit=10) 每个 hit 先 ctx.check_hit(hit.chunk)，整块通过才使用，返回对应 Citation。不得将未通过检查的片段送模型。

```powershell
# 指向离线 U7 QA demo.sqlite，原件及归档路径须仍然有效
python -B -m pytest tests/test_ontology_real.py -q
```

用环境变量 O1_QA_LEDGER 指定已关闭且 WAL 已合并的 QA 副本来源。测试只在临时副本执行撤回与损坏检查。缺账本时仅跑契约检查。R1 在集成树是必需依赖。

## 2026-12-21 离线核验

- 在独立 Python 3.14 环境安装 apps/workbench-api/requirements.txt、httpx 和 python-dotenv，直接从根目录导入 TEIEmbedder、HybridIndex 和 retriever.HybridRetriever。无需外部工作树代码、PYTHONPATH 或动态加载。未验证 pyproject 全量安装，离线缓存缺 openai 所需 jiter，O0 使用 httpx。
- 设置 RAG_TRIAL_ROOT 指向 trial_ad209/recheck，设置 O1_QA_LEDGER 指向 U7 QA 的 wb-upload/demo.sqlite。关闭 R2_TOKEN_LIVE、R3_LIVE、R4_LIVE、R5_LIVE。运行下列命令通过 46 项及 50 个子测试，跳过 TEI 相关 3 项、R4 和 R5 联机各 1 项。O0 仅测离线协议，未运行付费探针。

```powershell
python -B -m pytest -q -rs tests/test_llm_client.py tests/test_ontology_real.py tests/test_ontology_inputs_real.py (Get-ChildItem tests/test_rag*.py).FullName
```

- U7 QA 7b181bb8… 已批准 v2，沿用 v1 重算。terms 被禁，rag/cq 各 7 单元，经 O1 上下文分成 5 块并回查全部 7 单元。拒绝 terms 和 export。
- c4d032c8… 的 M7 read_verified 分别返回 terms 9、rag 114、cq 82 单元。完整 rag 分成 84 块，MiddleJsonArchiveCache 核验 254 条来源。仅用于离线输入校验。将归档通过工作台 Ledger.register 注册到空临时库，pending v0 尚无审核头，Builds.submit 对 terms、cq 均报 inactive or unreviewed result，构建列表为空。需真实审核通过后按最新版本重新读取。不能直接将 84 块交给 CQ。
- 工作台 API 目录使用临时账本、六份配对 WB_TRIALS、WB_BENCH 和匹配的 U7 QA WB_TEST_PDF、WB_TEST_ARCHIVE，pytest 63 通过、2 跳过。改用含 extra0、extra1 的 U7 trials，test_versions.py 8 项全过，覆盖单独 M3 和同文档不同摘要。Web 目录 node --test contract.test.mjs 2 项通过。未连接运行中的工作台或测试线上服务。

## O2–O8 建议分工

沿用上表六个阶段目录，测试随阶段独立。以下编号按阶段顺序建议，集成层单独维护。

|任务|目录（相对 src/ontology）|依赖|
|---|---|---|
|O2|terms/|O1 terms 材料，模型调用统一走 O0|
|O3|cq/|O1 cq 材料，O0，检索走 R1–R5 和 Context 双用途校验。独立运行无需 O2|
|O4|tbox/|O2 Terms、O3 Questions|
|O5|abox/|O4 TBox 及前序材料|
|O6|validation/|O4 TBox、O5 ABox 和前序输出，error 阻止导出|
|O7|export/|O6 Validation 通过及前序输出，校验文件内容与摘要|
|O8|integration/|注入六个 Handler，衔接工作台当前版本、任务状态、按版本隔离的索引和发布前 results 复验|

各阶段可先依照 Context 和 Output 开发。真实串联验收受审核和上游实际产物约束。本次未生成下游业务结果。

## O8 接线与本轮验收（O2–O5、O7）

依次合入 65f20ef、790d4c6、4c47e33、ea20fbc，兼容修订 1b3e111，随后合入 453e074。O7 依赖 pyoxigraph==0.5.14，已在项目依赖与 export/requirements.txt 固定。以下代码在 O8 独立 worker 内使用，输入为已核准的 Scope、私有目录、策略回调及 O0 客户端。构建库与审核库分离，CQ 暂存和导出暂存也要分开。

~~~python
from src.ontology import terms, cq, tbox, abox, export
from src.ontology.terms.rag import CQIndex

def handlers_for(jobs, scope, cq_root, export_root, client, authorize, record_call):
    options = {"authorize": authorize, "record_call": record_call, "client": client}
    return {
        "terms": terms.handle,
        "cq": cq.make_handler(jobs, scope=scope, directory=cq_root,
                              retriever_factory=CQIndex, **options),
        "tbox": tbox.make_handler(jobs.ledger, **options),
        "abox": abox.make_handler(jobs.ledger, **options),
        "export": export.make_handler(jobs, export_root),
    }
~~~

- 传入真实 O0 client。无外发许可时 authorize 必须拒绝，不能单靠 client=None 禁用外发，O4、O5 可自行读取配置。authorize(context, prompt) 逐次检查完整内容，只有 True 放行。record_call(build_id, model) 在每次 generate 前同步核减预算并持久记次，预算不足或记账失败须抛异常。按阶段统计可由回调闭包绑定阶段。不要落盘提示或密钥。O3 主备分别授权计数，O4、O5 默认只用主模型，换模型须显式传 model 并更新配置摘要。O2 handle 纯本地，inventory 可选分类有独立 permit、Counter 和 max_calls，默认零外发。
- 由 jobs.run(key, handlers) 注入当前 Context。CQIndex 在 CQ 执行时按构建创建，默认本地 BM25，双放行交集为空或授权片段未命中时拒绝。直接模式显式设 retriever_factory=None。模式、Scope、各处理器版本、模型、授权策略和索引配置均纳入 config_digest。不要跨模式复用构建或草稿。
- O4 读取 Terms、Questions。O5 按序接收 Terms、Questions、TBox，核对来源术语、问题覆盖和结构引用。O4/O5/O7 共用七种 XSD 值域。O5 只从 cq 放行的原文提取实例。各阶段证据均按完整 Citation 从 jobs.materials(key) 获取。
- 上方历史示例未注册 validation。当前 O9 已接入 O6，详见 [工作台配置和门禁](integration/README.md)。O6 接入前，目标 export 在缺失处理器处 waiting，禁止生成或发布业务成果。O6 有 error 时 O1 停在 invalid。接入后仅对成功的完整构建调用 export.verify_export(jobs, export_root, key)，授权和验收通过后取已验字节，发布前再验 jobs.results(key)，不暴露文件 URI。
- 本次设置 O1_QA_LEDGER 指向已关闭的 U7 QA 库、O3_QA_ROOT 指向已关闭的 Ontology-O3-QA/v1，RAG_TRIAL_ROOT 与 O4_PENDING_ROOT 指向 trial_ad209/recheck。断网回归命令为下方 PowerShell。原始归档与历史构建只读，变更限测试临时副本。

~~~powershell
python -B -m pytest -q -rs (Get-ChildItem tests/test_ontology*.py).FullName
~~~

48 通过，4 跳过。7b181bb8… v2 的 CQIndex 实测 5 块覆盖 7 条引用，O3 主题命中授权片段，授权拒绝时零记次。独立回读历史直接模式构建 7fb22275… 的草稿，重组 1 个问题与原库及 questions.json 一致，未触发授权或记次。标准样本 pending 拒绝提交。三格式只用标准词汇及类型字面量做内存回读。未调用 AISJ、TEI、Qdrant。跳过真实 terms、TBox、ABox 及 O6 通过后的导出。授权成功扣次、主备切换、混合检索及真实跨阶段证据仍待验证，业务导出与文件损坏检测留给 O9。
