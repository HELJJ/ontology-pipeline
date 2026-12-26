# O3 文档能力问题

在 O1 受控 worker 中注入，使用当前批准版本的 Material 和另行确认可发往 AISJ 的最小原文。调用方负责核准主题与每个片段的外发权限，CQ 放行本身不授予外发权限。仅在进程内从指定凭据文件加载 O0 客户端，不向构建参数写入凭据。

```python
from src.ontology.cq import make_handler, Excerpt, Scope, Draft
from src.ontology.terms.rag import CQIndex

scope = Scope(topic=cleared_topic, cleared=tuple(
    Excerpt(citation=m.citation, text=text) for m, text in authorized_pairs
))
handlers["cq"] = make_handler(
    jobs, client=client, scope=scope, directory=staging_dir,
    authorize=check_external_release, record_call=count_attempt,
    retriever_factory=CQIndex,
)
```

- 配置摘要应覆盖处理器修订、PROMPT、MODELS、客户端非密参数、scope、检索模式和索引版本。每批 1–10 段，每段至多 400 字符。处理器在当前 CQ 材料中核对完整 Citation 和原文子串，模型仅接收主题、片段和固定指令。直接模式传 retriever_factory=None。每次主备请求分别检查 authorize(context, prompt)，复验放行并在 generate 前调用 record_call(build_id, model)。未传 client 仅可回读缓存。
- 检索模式使用 O8 为当前版本按 Context.rag_chunks 建立的 R1–R5 检索器，查询仅发送获准主题。所有命中先过 Context.check_hit，任一非法块中止，仅保留命中与授权片段的交集。无交集不回退。证据使用完整单元引用，跨页来源从 jobs.materials 回查。
- 输出为 O1 Questions。按 NFKC、大小写、空白和末尾问号归一去重，合并证据。仅链接问题和片段共同出现的已提交术语名或别名，跳过歧义名称。模型不接收术语表。原文锚点校验不能保证语义正确，同义改写与事实蕴含仍需复核。
- 在支持硬链接的受控目录按构建 ID 暂存 cq.json。发布前必须先用 jobs.results(key) 复验。用 Draft.model_validate_json 读取文件，details[问题ID] 给出 response.questions 的索引，每项含 category、answer_type、anchor 和 sources 的下标 source。calls 记录成功暂存前本次调用的模型序列，主备各至多一次，失败未暂存或中断重跑可能再次计费。O0 未提供 token 统计。
- 设置 O1_QA_LEDGER、RAG_TRIAL_ROOT 和 O3_QA_ROOT（已关闭的 v1 产物目录） 后运行 python -B -m pytest -q tests/test_ontology_cq.py。离线重放 U7 批准 v2 的真实提问。c4d032c8 仅在临时账本验证拒绝提交。真实验证采用直接模式，仅取 24a20388 单元内一段无主体名称的作业设计描述，主备各一次，由备选返回一个 constraint / boolean 问题。尚无批准术语联调，未访问在线检索服务。
