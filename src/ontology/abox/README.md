# O5 实例断言

基于 1fa90bb 和 O1 v1.0。仅由 O8 在可信 Builds.run 中注入，目标 abox 或后续阶段。

```python
from src.ontology.abox import VERSION, make_handler

handlers["abox"] = make_handler(
    jobs.ledger, authorize=check_external_release, record_call=count_attempt,
    model="gpt-6.3-astra", client=aisj_client,
)
state = jobs.run(job.build_id, handlers)
# 确认 abox 已提交后再读
abox = jobs.results(job.build_id)[3]
sources = {m.citation: m.unit.sources for m in jobs.materials(job.build_id)}
for assertion in abox.items:
    locations = tuple(sources[c] for c in assertion.evidence)
```

- 将 VERSION、代码修订、模型、medium、外发策略版本和上游配置写入 config_digest，不含密钥。client 可注入 O0 LLMClient，省略时使用 O0 from_env。默认 gpt-6.3-astra，备选 gpt-6.2-astra 需显式更换并更新配置摘要。重试为零。处理器仅在进程内按构建和提示缓存批次响应，失败重跑可能再次计费。
- 接收已提交 Terms、Questions、TBox。复核用途、引用、当前账本和构建 ID。抽取仅用 cq 放行的原文，按同文档至多 6 个单元合批，合计超过 3600 字符时分批，超长单元独立处理。术语专用材料仅通过 O4 结构提供语义。每次调用前 check_external_release(context, prompt) 必须在本地确认完整提示（含类定义、属性和原文）允许外发并返回 True，审核放行本身不代表外发许可。count_attempt(build_id, model) 同步记次，禁止记录提示。
- 严格校验单元顺序、引文逐字匹配和来源区间。仅接受同单元内的事实。实例 ID 为 urn:o5:instance: 加文档摘要、O4 类、限定词和名称的组合指纹，名称保留大小写并做 NFKC 和空白归一。同范围内按明确别名对齐，冲突和环拒绝。不跨文档合并。限定词依赖模型识别，同名同类且无区分信息可能误合并，需抽验。
- 每条 Axiom 使用 urn:o5:axiom: 加三元组指纹，相同断言合并引用。rdf:type 指向 O4 类，rdfs:label 和 skos:altLabel 为原文。其余谓词为 O4 属性 ID，对象属性指向实例，数据属性保留原文词法，导出据 O4 rdfs:range 赋型。检查继承、定义域、值域、七种 XSD 常用词法（日期使用 ISO 日历日期，URI 取绝对形式）及最大基数。最小基数缺失留给 O6 检查，禁止补造值。无实例时失败。
- 每个 Citation 回查该单元全部 Source，保留物理页、印刷页、归一化 bbox、块、subpath、span、公式和图片。O1 未提供断言级引文字段，多框单元返回所有框。引文包含实体和值不能单独证明语义正确。

## 离线回归

设置 O1_QA_LEDGER 指向已关闭且无 WAL 的 U7 QA demo.sqlite，RAG_TRIAL_ROOT 指向 trial_ad209/recheck。

```powershell
python -B -m pytest -q -rs tests/test_ontology_abox.py tests/test_ontology_real.py tests/test_ontology_inputs_real.py
```

本轮 23 通过，1 跳过。7b181bb8… 的 7 个单元可回查页框，缺 terms 放行，提交 abox 被拒。未外发、未构造上游或生成业务实例。真实 O2–O4 及获准的 O0 调用完成后，将 O5_BUILD_ID、O5_BUILD_DB、O5_LEDGER 指向已提交 ABox 的构建和账本，重跑以校验真实结果。该项使用 SQLite 在线备份到临时构建库，不调用模型。
