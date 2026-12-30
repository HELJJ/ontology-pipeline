# O3 V1.0 实现和 230 独立复验说明

2026-12-30。分支 `feat/o3-llm-v1-codex`，代码提交 `ca9980f`。只交付隔离候选和失败证据，正式建模入口仍被上游拦截。

## 来源和边界

抓取后 origin/main 为 b607c79 脚手架。151e37f、9bad091 均为 43de46f 的祖先。以 origin/light-o1-o2-o3 的 43de46f 为基线，保留物理、表格、词典与代录核验。未从 4dfab2a 的盲提炼实验或 silverside 取代码，未修改原分支。旧的规则发现、模板问句重算、历史候选生成及旧锁版 CLI 已移除，原 25 项依赖规则出题和历史包的测试按新契约改写，并非旧版 25 项原样通过。

230 从 /code/ontology-pipeline/data/ontology-data 重新运行 O1 lite export，摘要与既有快照一致。只读重放 recorded 的 registry、review 和 candidate。快照固定为 0f5a708903d316e373e627275f35e68e88e1699a4afbacb783b99a51c41183a3，候选号为 o2-3c8f0a552017fc5ebff0229c628d1996766940db284df0d8659dedb49674c6f8。只有 6 个词义、1 个单位规则和 2 个数值规则，另有 600 项待裁。两行代录决定不足以证明整批 O1 正式发布和 O2 建模登记。

默认入口必须提供独立审核渠道的只读登记文件和文件 SHA-256（--registration、--pin）。scripts/o3_run.py 的 registration 校验审核时间及 target 的快照、登记簿、候选、O2 摘要、文档、用途和状态，并从同一固定文件取 config_set_version。没有要求预先存在 O3 或 O4。摘要不能独立认证审批者。当前只适配上述固定试点版本，后续正式快照或词典变更需另核并更新固定值。未实测正式正向登记。--isolated 单独显式选择，组号为空，cq_modeling.jsonl 为空。绝不把代录、审批草稿或历史候选当成本次审批。

## 目录与处理

- src/ontology/o3.py、o3_lite.py、o3_boundary.py、o3_discovery.py、o3_inventory.py、o3_evidence.py 保留 O1/O2 复核、表格网格、跨页连续性、图题定位和结构门禁。scripts/o3_first.py 仍可用于准备 O2 送审证据。
- o3_model.py 只投影固定四源的 ready 单元、章节、原表、注释和作用域词典。按文档和章节分批，表格单独成包。Instructor JSON + Pydantic v2，deepseek-v4-pro，显式 Tenacity 总计最多 3 次，重抄总计 1 次。首轮返回合法空命中且含数值限值、强条或表格才补漏。失败批不当作空命中。缓存键涵盖正文上下文、提示词、模型、词典、schema 和轮次。失败也缓存，复跑使用同一结果。修正错误后另建缓存或升级版本。
- o3_verify.py 回查同解析的原始单元、structured_content、middle_json 唯一物理框及 DOCX 原件段落。码点区间左闭右开。归一化按字符 NFKC 和去空白映射，歧义暂扣，未找到才重抄。重抄仍失败采用 SequenceMatcher 局部候选窗，≥0.92 待裁，低于此值作废。图题不证明图意。仅核准的同单元续表和列表可直接取证，跨单元孤立引导、缺附录或无法确认图义保守阻断。6 个 DOCX 重复段落无法唯一反查，覆盖反查按上游缺件计，不造页码。
- o3_pipeline.py 按题绑定冻结作用域词典的标准词、别名与重定向，核数量规则，未知条件与明确无条件分开，五维键用 ID 和排序后的条件、适用限定与例外。撞键双向暂扣，不删题。输出候选、逐题待裁、缺口、失败、覆盖和 SHA-256 清单。O9 独立目录只写保留集，--reserve 和 --reserve-pin 接受独立只读 JSONL 及摘要，校验来源、标签、问题和 ID 交叉哈希。未提供真实 O9 文件，本次独立文件为空，未做真实盲审。未实现发布、代审或 O4 锁版。
- o3_search.py 在 230 内部计算 BGE-M3 + HDBSCAN 和余弦候选对。二跳从 legacy/night_20261221 与 legacy/trial_ad209/recheck 的 v2/m6 构造固定 123+12 个唯一文档的只读检索集合，共 11978 个 ready 单元。当前登记索引只有 131 份，故检索使用历史 M6，并非现行正式库。BM25 字符二元组和 BGE-M3 两路各取 100，RRF 后取 16，BGE-Reranker-v2-m3 每批 4 条，0.8 阈值。种子本身有强线索时先列 seed_recheck，只有外部强线索列 not_in_seeds，均不足列 not_found_in_corpus。后者只指该次检索未命中，不能据此断言全库无答案。失败时不输出确定缺口。只保留线索坐标、摘要和分数，检索正文不送 DeepSeek。
- scripts/o3_receipt.py 核验文件摘要、计数、隔离和请求用量。tests/test_o3_real.py 包含错版、产品、角色、重抄、模糊边界、编号、条件冲突、词典、二跳和盲测反例。

## 实测结果

|范围|生成|程序通过|人工通过|正式发布|阻断题|额外失败批|
|---|---:|---:|---:|---:|---:|---:|
|质量指南|124|0|0|0|124|1|
|四源含质量指南|439|0|0|0|439|8|

质量指南 124、机械化指南 194、工序 35、事故 86。Pass 1 为 408，Pass 2 新增 31。7 个首轮批和 1 个二轮批结构请求耗尽，未计入生成。5 次引文重抄均精确命中，另 459 次直接精确命中，25 题存在歧义引文。较早 multi 运行有 1 条重抄后幻觉，最终轮无真实模糊项，0.92 边界由测试覆盖。429 题对象缺绑定、287 题条件未知、21 题案例角色不合规，原因可重叠。真实完整五维键不足，跨文档冲突正例仅经构造测试。语义候选对 160，未自动合并。引文触及 179/270 单元、259/532 证据块、15/23 图表块，属于生成覆盖。程序通过覆盖为 0。二跳共 79 项，63 项待回查种子、13 项外部线索、3 项检索未命中。

四源最终链路 101 个模型返回，输入 236547（命中 155264），输出 107230 tokens。按 [DeepSeek 官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 的低峰/高峰区间，每百万缓存输入 0.15–0.30 元、未命中 4.5–9 元、输出 13.5–27 元，估算 1.84–3.67 元。全开发过程含早期失败及提示词迭代，按响应 ID 去重 201 个返回、输入 578222、命中 420992、输出 239240，估算 4.00–8.00 元，非账单。最早调试发现 Instructor 的整数重试参数造成一次 4 次尝试，已改显式总次数，最终版本不沿用该提示词。四源最终 79/79 请求缓存命中，重放新增费用 0。BGE 向量亦已缓存，避免浮点变化影响候选对。

## 230 复验

隔离根目录 /root/o3-codex-69f4，code 为 ca9980f 干净归档子集。guide/isolated、four/isolated、again/isolated 是验收输出，reserved-guide-v1 和 reserved-four-v1 为独立留存根。verified-tests.log 记录 80 passed，1 条 anyio 的 pytest 弃用警告。formal.log 为正式拒绝。guide-summary.json 和 four-summary.json 为回执。cache 为私有只读条目。guide.json、guide2.json、four.json 及 single、multi、case-fix 是早期调用证据，不作正式成果。四源与重复运行清单逐字一致，SHA-256 为 d6404a7cd6ac002af903d55f7f1310e1096c6f54812e39cd0fd0e75c4ec1416a。

```bash
umask 077
R=/root/o3-codex-69f4
D=/root/light137-e1329.sAvhlWBT
cd "$R/code"
export PATH="$R/env/bin:$PATH"
O2_TRANSCRIPT=$D O2_REVIEW=$D/pilot O2_SNAPSHOT=$D/evidence O3_LITE=$D python -m pytest -q tests/test_o2*.py tests/test_o3*.py
ruff check --target-version py310 src/ontology/o3*.py scripts/o3_{receipt,run}.py tests/test_o3_real.py
T=$(mktemp -d "$R/recheck.XXXXXXXX")
python -m scripts.o3_run "$D" "$T/formal" --private "$T/held" --cache "$R/cache" # 预期 2
python -m scripts.o3_run "$D" "$T/one" --private "$T/held-one" --cache "$R/cache" --isolated
python -m scripts.o3_run "$D" "$T/all" --private "$T/held-all" --cache "$R/cache" --isolated --all
diff "$T/all/isolated/o3_manifest.json" "$R/four/isolated/o3_manifest.json"
python -m scripts.o3_receipt "$T/all/isolated" --cache "$R/cache" --also "$R/guide.json" "$R/guide2.json" "$R/four.json" "$R"/{single,multi,case-fix}/isolated/o3_coverage_audit.json
```

新环境安装项目 o3 与 dev extras。--live 才会从标准输入读取授权密钥，禁止写入命令参数及仓库。重放无需密钥。早期二跳调用后，原 127.0.0.1:18091 的 rag-stage2-rerank 于 01:11:02 UTC 报 queue Full 并退出 139，未重启或修改原服务，需运维核查。最终小批验证使用同镜像及只读权重的隔离实例 127.0.0.1:18874，完成后仅停止该临时实例。若另起全新缓存，须先提供该隔离端口和 230 本机 BGE 服务，否则不能验证新增检索。未变更线上生效指针，未合并。

### 隔离重排复建

仅新查缺需要。先确认 GPU 1 可用且 18874 未占用。在 230 使用已存在的镜像、只读权重和私有环境文件，不读取或回显密钥。前述缓存复验无需启动服务。

```bash
docker run --rm -d --name o3-codex-69f4-rerank --gpus device=1 \
  --env-file /mnt/rag-stage2-rerank/tei.env -p 127.0.0.1:18874:80 \
  -v /mnt/rag-stage2-rerank/model:/data/BAAI/bge-reranker-v2-m3:ro \
  sha256:081e033351c735e0ef568d684b0228932a9f49d1940d4ce5475acbe33eba5ff3 \
  --model-id /data/BAAI/bge-reranker-v2-m3 --dtype float16 --max-batch-tokens 8192 \
  --max-client-batch-size 4 --max-concurrent-requests 64 --tokenization-workers 2
```

确认本次创建成功并完成验证后执行 `docker stop o3-codex-69f4-rerank`。不得指向原服务。
