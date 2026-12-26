# S2 本地回放与接口说明

基线为 `feat-s2-ir-storage` 的 `f18ec00`，包含 `42d7451` 的 S2 与 O2 规格，原本体代码最近一次基线为 `628b843`。复用原有 Digest、BBox、fingerprint、DATATYPES 和 pyoxigraph 往返校验。未修改工作台账本、旧版流水线、O2 起草逻辑及后续业务模块。

## 使用

- 以项目独立目录初始化 `src.ontology.support.ir.JsonlRepository(root)`。按证据、陈述、概念或待归类、元素顺序调用协议中的 `put_*`。每次替换该层全量快照，传入原始记录，避免把审核投影写回。Evidence 额外携带 source_text，便于在写入与重读时核验半开区间。ID 留空由程序计算，输入非空 ID 时校验一致性。
- 通过 `save_config` 顺序注册 Scope、Skeleton、ExtractionRules。配置摘要取 Pydantic JSON 规范化内容，当前版本路径和摘要由 configs/current/manifest.json 管理。独立审核使用 `append_reviews`、`latest_review` 和 `review_view`。元素读取会自动投影，其他对象保留原始迭代与显式只读视图。
- 在 `ir.tabular_review` 中调用 `export_review(repo, kind="skeleton", fmt="xlsx", coverage=...)`。coverage 可传入以规则 ID 为键的 O2 章节覆盖及表格风险信息，缺失时保留空值。概念审核用 `kind="concepts"`。CSV 模式返回每张表一个 UTF-8-SIG 文件的目录。仅改动审核列，别名及关系端点用英文逗号分隔，新增顶层类需填写 JSON 格式的 edited_corpus_grounding。调用 `import_review(repo, path)`，异地回传时显式指定原导出目录名作为 batch_id。scope_document 和 extraction_rule 为 O2 四张表新增的审核目标类型。所有行校验通过后再持锁提交，文件分别原子替换，审核仅追加。跨文件断电恢复没有数据库事务保证。
- 编译命令为 `python -m src.ontology.support.compiler ROOT --version VERSION --build-id ID`。仅调试时添加 `--include-draft-preview`。正式编译核对三份配置、审核态、依赖、起草集及质量准入。构建目录不可复写。预览和正式目录分离。O10 冻结与发布不在本模块执行。

## 实测范围

运行 `python -m pytest -q -rs`。S2 用例在 `tests/test_s2_real.py`，默认只读相邻 pearlside 工作区的 runs/evidence_pipeline/evidence_five，亦可用 S2_PILOT 指向该目录。需要其同级 raw 及 documents.json 指定的原始 MinerU 归档。缺少缓存目录时跳过，未提供模拟语料。回放仅写 pytest 临时目录。

- V-S2-01 核验五份解析归档的 SHA-256 和全部 842 个单元。DB61 132 个、DB62 440 个，逐块对照 middle_json 原文、路径与 bbox。工序 60 个、两份案例各 105 个，按 Docling self_ref 对照原文。全部 270 个 Docling 节点 prov 为空，M7 缺失按 UNCHECKED 处理。DB62 的 FAILED 试跑依据为 O2 §7.1，未推定正式豁免。防排水案例留存，未参与骨架起草。缺证据、错误引用和同层重复主键被拦截。
- V-S2-02 逐字校验旧缓存 147 条陈述中的 113 条 verified。其余 34 条为 unmatched_model_response，无 unit_id，未转成事实。旧缓存无完整原子量值、条件、例外及检验槽位。按 DB61 第 5.2.5 条、表 4 混凝土浇筑行和表 3 实测项目直接取值，覆盖正文、三个共用证据的独立参数、允许偏差、频率、方法和原文冲突告警。29 个表单元都没有 th 标签。试验只验证 S2 保真和门禁，整库抽取及多级表头恢复归 O1-Deep。
- V-S2-03/04 使用真实术语、定义、关系、领域边界及项目简报回放。旧缓存没有冻结的 O1-Lite v0.1、专家骨架或规则覆盖统计。临时测试用 units 摘要绑定输入，用两份 PDF 的 8 个正式术语和原文中的包含关系检验表格，规则取 O2 规格的 3+1 配置。审核操作由测试程序执行，不代表专家认可这些术语作为顶层类。验证 XLSX/CSV、概念与待归类、只读列篡改、数量越界、留存冲突、版本不可变、审核保留及内容漂移。
- V-S2-05 关联 cqs 和 cq_elements 中的业务问题、模式和术语绑定。正式图纳入 2 个审核通过或修订元素，排除 6 个，重复编译字节相同。验证预览隔离、驳回不泄露、未审父类、继承环、试跑质量阻断和 RDF 往返。属性及基数结构仅做预览验证，不将带条件的推荐性条文发布为无条件公理。

本地全量结果为 65 项通过、83 项跳过、36 个子测试通过。6 项 S2 测试均执行。既有跳过项依赖未配置的历史验收目录、账本快照、模型或服务。新增代码和测试通过 Ruff。未进行推送、合并或部署。
