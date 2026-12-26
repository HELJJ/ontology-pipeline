# O4 本体结构处理器

基线 `1fa90bb`，O1 v1.0。O8 仅在受信任的 `Builds.run` 中注册下列处理器。请求目标至少为 tbox，配置摘要应包含 VERSION、代码修订、模型、medium、外发策略版本和上游配置，不放凭据。

```python
from src.ontology.tbox import make_handler, VERSION

handlers["tbox"] = make_handler(
    jobs.ledger, authorize=check_external_release, record_call=count_attempt,
    model="gpt-6.3-astra",
)
state = jobs.run(job.build_id, handlers)
# 仅在已提交 tbox 后读取，O1 再验当前放行
box = jobs.results(job.build_id)[2]
```

- O2 Terms、O3 Questions 必须已按序提交。处理器复查 build_id、账本放行、对应用途和每条引用。O1 审核通过本身无法确认允许外发。集成方提供本地同步函数 `check_external_release(context, prompt)`，按当前构建和准确内容核实全部片段可向 AISJ 外发且非敏感。仅显式 True 放行。没有授权依据时拒绝，禁止记录 prompt。
- 请求仅含术语名、别名、定义、问题和局部下标，不传文档、出处、摘要或原 ID。试运行总提示超过 6000 字符拒绝，不截断。许可后仅在进程内读取 `$env:LOCALAPPDATA\Ontology-AISJ-56\.env`，使用 O0 medium，重试为零。`count_attempt(build_id, model)` 在每次 generate 前同步记一次，不含内容。O0 未提供 token 用量。备选 gpt-6.2-astra 需显式选用并更新请求摘要，不自动追加调用。成功结果仅在同一 handler 进程内缓存，进程崩溃或失败重试可能再次调用，需查调用记录。
- 结构提议只用 O2 定义作为关系依据，校验逐字引文。没有依据时允许无层级、属性或基数。CQ 只用于结构覆盖。引文存在和结构覆盖不能证明语义蕴含或实际可回答性，需联调复核。

## O5–O7 读取约定

O1 Axiom 三元组按字典序去重并汇集 Citation，ID 为 `urn:o4:axiom:` 加三元组指纹。资源使用 `urn:o4:class:`、`urn:o4:property:`、`urn:o4:restriction:` 加指纹。类以组内最小术语 ID 为锚点。共享名称且定义归一后一致自动归并，模型补充归并须有别名联系或相同定义。层级在归并后检查自环与多节点环。

|谓词|object 的含义|
|---|---|
|rdf:type|owl:Class、owl:ObjectProperty、owl:DatatypeProperty、owl:Restriction|
|rdfs:label、skos:altLabel、skos:definition|文本|
|o4:sourceTerm、o4:coversCQ|上游原始 Term.id、CQ.id，作为注释字符串。每题须覆盖全部关联术语对应的类，属性覆盖包含其定义域和对象值域|
|rdfs:subClassOf|父类或限制节点|
|rdfs:domain、rdfs:range|类 ID，数据属性值域为 xsd:string、boolean、integer、decimal、date、dateTime 或 anyURI，均带 xsd: 前缀|
|owl:onProperty|属性 ID|
|owl:minCardinality、owl:maxCardinality|非负整数字符串，RDF 导出按 xsd:nonNegativeInteger 处理|

## 离线核验与缺口

在仓库根目录使用 O1 环境和工作台 API 依赖。

```powershell
$env:O4_PENDING_ROOT='E:\trial_ad209\recheck'
python -B -m pytest -q -rs tests/test_ontology_tbox.py tests/test_ontology_real.py::test_schema
```

2026-12-21 实测 c4d032c8… 经临时 Ledger.register 为 pending v0，目标 tbox 在 submit 报 inactive or unreviewed result，任务数 0。未读取密钥，AISJ 两模型均 0 次。无真实 TBox 结果文件。测试只检查结构算法、契约及真实拦截，未构造业务样本。

待有合法放行和 O2/O3 实际产物后由 O8 注入以上回调完成小规模验证。设置 O4_BUILD_ID、O4_BUILD_DB、O4_LEDGER 指向已提交 TBox 的真实构建与审核库，再运行同一命令。test_released_build 用 SQLite 在线备份到临时构建库，复验结果、引用、层级和覆盖，不调用模型。
