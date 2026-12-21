# O7 本体导出

基于 1fa90bb 和 O1 v1.0。O8 在已有 O1 环境安装本目录 requirements.txt，使用同一个 Builds 和持久、独占、非 Web 可访问的本地目录。配置摘要纳入 VERSION、处理器代码修订、pyoxigraph 版本、暂存位置标识及上游配置。仅允许受信任的服务账号写入目录和构建库。

~~~python
from src.ontology.export import VERSION, make_handler, verify_export

handlers["export"] = make_handler(jobs, private_root)
state = jobs.run(job.build_id, handlers)
if state.status == "succeeded":
    blobs = verify_export(jobs, private_root, job.build_id)
~~~

- Handler 只接收目标为 export、前五阶段按序提交、O6 没有 error 的 Context。核对构建指纹、引用与 jobs.results 当前放行。warning、info 和检查名保留。O6 负责语义验证，O7 检验格式和内容保真，不执行推理或 OWL DL 认证。
- 只暂存 private_root / build_id 下的 ontology.owl（application/rdf+xml）、ontology.ttl（text/turtle）、ontology.jsonld（application/ld+json）。按三元组排序，内存回读一致后整目录重命名，再从磁盘回读。既有目录必须匹配，损坏或冲突时拒绝覆盖。ExportFile.id 为文件名，uri 是内部 file URI。暂存目录可能包含撤回、任务失败或未提交的文件，不能列目录发布，也不能把内部路径传给前端。
- 每次取用前调用 verify_export。它要求完整成功状态，复验放行，并从已提交前序结果重建图，核对固定路径、媒体类型、字节数、SHA-256、证据与三个默认图的完整三元组集合。返回文件名到已验字节的字典。O8 仍须执行访问控制、业务验收和发布前 jobs.results 复验，使用已验字节，禁止凭历史状态直接打开 URI。O7 不发布、不联网。

## 映射

- 遵循 O4 4c47e33 和 O5 ea20fbc。保留资源与断言的 urn IRI，展开标准词汇，o4: 映射到 urn:o4:。保留类型、子类、标签、定义、属性、定义域、值域、限制节点及实例断言。基数用 xsd:nonNegativeInteger，数据属性按 O4 的七种 XSD 值域保留词法，对象属性值为 IRI。未知谓词、缺少数据值域、无法无损表示的 RDF/XML 名称或文本等均阻止提交。
- 本体 IRI 基于有序文档摘要集合，owl:versionIRI 和 owl:versionInfo 绑定 build_id。urn:o7: 下的 request、terms、cq、validation 注释以 JSON 字符串保留 O1 记录。每个 owl:Axiom 以原 ID 标注三元组、阶段与 evidence。证据 IRI 取完整 Citation 指纹，citation、sources 为 JSON 字符串，保留审核版本、语义和报告摘要、单元 ID、物理页、印刷页、块、bbox、subpath、span、公式和图片来源。span 通过 jobs.materials 中的 unit.source_text 解读。不复制原件。

## 离线验证

设置 O1_QA_LEDGER 为已关闭且 WAL 已合并的 U7 QA demo.sqlite，RAG_TRIAL_ROOT 指向 trial_ad209/recheck。运行以下命令。

~~~powershell
python -m pip install -r src/ontology/export/requirements.txt
python -B -m pytest -q -rs tests/test_ontology_export.py tests/test_ontology_real.py tests/test_ontology_inputs_real.py
~~~

2026-12-21 共 19 通过、1 跳过。标准词汇和词法检查覆盖三个编解码器。7b181bb8… 缺 terms 放行，c4d032c8… 在临时库为 pending v0，均无法提交 export。未生成业务本体。真实串联需 O7_BUILD_DB、O7_LEDGER、O7_BUILD_ID 指向已提交通过的 O6 且等待 export 的真实构建。重跑上述命令将在 SQLite 在线备份和临时目录执行导出、回读及逐文件破坏检测，不改原库。
