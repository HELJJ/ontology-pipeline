# O2 术语与 CQ 检索

基线 1fa90bb。只从 O1 Builds 注入的 Context 取材。请求 config_digest 应覆盖 O2 代码修订、项目范围、分类配置、模型与提示版本、检索模式、切块参数、嵌入版本和权限策略版本。

## 术语

```python
from src.ontology.terms import handle
from src.ontology.terms.inventory import inventory

state = jobs.run(build_id, {"terms": handle})
report = inventory(jobs, build_id)  # 在 terms 已提交后调用
```

handle(context, progress) 逐一读取 terms 放行的 M6 term，拆分中英文名称，首名为主名，其他名称为别名。按 NFC、全角 ASCII 转半角、折叠空白后的主名与定义生成稳定 ID，保留大小写和上下标。同名异义分列，重复项合并别名和全部 Citation。缺失或无法在原文定位的名称或定义会中止阶段。全量范围只含本次放行单元，不做 top-k 采样，不接受 CQ/RAG 替补。

O1 1.0 的 Term 没有分类字段。inventory 返回可 JSON 序列化的独立报告，绑定 build_id 和 terms_digest。每条含 category、method、originals，逐来源保留 citation、原文、条号、章节路径和完整 sources。用 source_text[start:end] 回查 span，页码 physical_page 从 1 起，evidence.bbox 为归一化页框。报告含受控原文，由 O8 按 build_id 暂存，发布或再次读取前必须 jobs.results(build_id) 复验，撤回后禁读并清理。

分类默认用本地后缀规则，六类为设备设施、组织人员、过程活动、参数指标、信息对象、其他，供初筛。仅在集成层具备真实逐条外发许可时才给 inventory 传 permit(citation, label)、calls=Counter()、max_calls 正整数。策略必须确认该版本、该用途、该原文标签为非敏感且允许发往 AISJ。仅 True 放行。最多发送 60 字的主名，不发送定义、别名和页框。O0 依次使用 gpt-6.3-astra、失败后 gpt-6.2-astra，medium，关闭内部重试。两者共享本次调用预算，失败或预算耗尽保留本地结果。密钥按需从 LOCALAPPDATA 下 Ontology-AISJ-56/.env 读入进程。calls 记录尝试次数，O0 不返回 token 用量。重复调用 inventory 会重新分类，集成层应按构建和报告配置复用已复验报告、累计调用量。

## CQ 检索

```python
from src.ontology.terms.rag import CQIndex, collection

retriever = CQIndex(jobs, context)  # O3 当前 cq Context，离线 R4 BM25
hits = retriever.retrieve(query, limit=10)
citations = [context.check_hit(hit.chunk) for hit in hits]
```

只处理 rag 与 cq 双放行单元，无交集则拒绝建库，O3 可独立处理 CQ 放行材料。按文档执行 R1、R2 SectionChunker 及覆盖审计，R5 校验报告与来源，逐命中执行 O1 整块检查，查询前后重读账本。命中可在当前 CQ 任务中使用，外发仍须另行审批。

混合模式传 CQIndex(jobs, context, embedder=tei, index=store)。由 O8 在获准的内网范围内创建 R3 TEIEmbedder 和 R4 HybridIndex，固定 model=tei.model、collection=collection(context.build_id)，SQLite 日志与 TEI 缓存按构建独占。按 TEI token 上限切块，同一文档按顺序嵌入后整体 upsert。O8 负责失败与撤回后的物理清理，禁止直接暴露底层索引。

## 2026-12-21 离线验证记录

设置 O1_QA_LEDGER 指向已关闭的 U7 QA wb-upload/demo.sqlite，RAG_TRIAL_ROOT 指向 E:\trial_ad209\recheck。使用包含工作台 API 依赖、httpx、python-dotenv 的 Python 环境。

```powershell
python -B -m pytest -q -rs -s tests/test_ontology_terms.py tests/test_ontology_real.py
```

- 15 通过，1 跳过。U7 7b181bb8… 的 CQ 构建 df4fd898490bdac940076ea6ed8bf8dbd9714660e6c1cef6a3e4d76daccf7fe4，5 块离线检索覆盖 7 个 Citation。terms 提交、缩减上下文、撤回后的旧索引查询均被拒绝。撤回仅在临时副本。
- c4d032c8… 通过真实归档在临时账本注册为 pending v0。terms、cq 都在 submit 被拒，0 个构建。未运行 PDF 解析。
- AISJ 两个模型各 0 次，TEI、Qdrant 各 0 次。无已放行的 terms 单头账本，未生成业务术语报告。设置 O2_TERMS_LEDGER 指向此类离线账本后可执行正向测试。真实分类质量、受控外发、混合召回及 O3/O8 串联仍待验证。
