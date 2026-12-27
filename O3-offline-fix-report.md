# O3 离线修复与回归验收报告

**结论：已完成 `O3-two-round-diagnosis.md` 中的全部 P0 与 P1 离线改动，并通过 62 槽历史回放、队列全状态模拟、31/20 分批一致性校验与 28 项离线单元测试。** 全程未发起任何 DeepSeek 外发请求，未修改上游快照或历史运行目录，未启动第三轮与 O4。历史成绩仍维持 v1 `14/20`、v2 `12/20` 及 `16/20` 门槛不变，等待用户决定是否启动第三轮实测。

## 一、P0 / P1 改动落地清单

| 优先级 / 模块 | 落地文件 | 核心实现 |
|---|---|---|
| P0 输入组织与 Prompt | `scripts/o3_candidate.py` | 仅读取已放行 A 缓存段落及必要章名；`annotate()` 按分句标注主对象及偏移、阶段、情态词、否定、一般、特例、允许区间、单一目标及 `时效` 元数据；新提示 `o3.3.1` 固化四项已拍板业务口径。 |
| P0 输出与证据校验 | `scripts/o3_candidate.py` | 候选模式要求返回 `n/target/question/anchor/answer`；`locate()` 定位 `quote_span` 与 `source_span`，区分 `not verbatim`、`outside allowed span`、`ambiguous answer span`（重复命中消歧）；保留 `quote_answer` 与 `display_answer` 双栏且强校验两栏均为原文连续逐字片段（不拼接、不删词）；分句情态词、跨阶段及章名范围校验。 |
| P0 时效与一般工况数值 | `scripts/o3_candidate.py` | 时效仅接受明确现行性问句并强制核验 `currency=unknown` 与 `scope.documents.drafting.currency`；`numeric_ok()` 在题干与引文中联合核验主对象、比较符、单位、完整唯一数值/范围、阶段与一般工况，拒绝特例分支及题干含数字。 |
| P0 分阶段脱敏调用观测 | `scripts/o3_queue.py` | 接入 `httpcore` trace 记录 `connect_tcp / start_tls / send_request_headers / send_request_body / receive_response_headers / receive_response_body` 时间戳、`write_started / written / headers_at / read_at`、`delivery` 分类（`not_sent / written_unknown / responded_parse_failed / responded_http_error / responded_ok / unknown`）、脱敏异常类名链 `chain`、`trace_hash`、合规回执 `id/id_hash`、白名单整数 `usage` 与退避信息；不记录密钥、原始请求头或未放行文本。 |
| P1 固定分批编排 | `scripts/o3_candidate.py`<br>`scripts/o3_candidate_plan.json` | 固定同组每批最多 2 条且最多 1 个锁定抽样位置；按原组轮转顺序先为 20 个锁定位置各建 1 批，再依次配入同组剩余 11 个非抽样位置，共 20 批覆盖全部 31 输入；发送前强校验无遗漏、无重复、20 锁定位置不变。 |
| P1 原子断点与退避重试 | `scripts/o3_queue.py` | 断点键绑定输入摘要、模型、版本、提示摘要与分批清单；独占文件锁 + 临时文件 `fsync` + `os.replace` 发送前落盘；仅明确瞬态失败（HTTP 429/500/502/503/504 或未发出连接错误）最多重试 2 次（总计 3 次），默认 `2s / 6s + jitter`，有效 `Retry-After`（秒数或 HTTP-date）优先；连续 3 次同类失败暂停队列；耗尽、已写待对账（`reconcile`）与进程中断（`interrupted`）均不自动创建新键；解析失败与校验退回不触发重试或重采样。 |

## 二、两轮 56 题 + 6 空位新口径离线回放

回放入口为 `python -X utf8 -m scripts.o3_candidate`，结果独立输出至 `runs/evidence_pipeline/o3_candidate/replay.jsonl`。回放前后核对 `o3_trial_v1`（摘要 `1406ccf4fc1d...`）与 `o3_trial_v2`（摘要 `310fac7fff8d...`）全部文件零改动；下表为新口径统一诊断回放结果，**不改写历史分数**。

| 范围 | 位置数 | 空位 | 通过 (`pass`) | 正确拒答 (`abstain`) | 拦截 (`reject`) | 拦截编号 |
|---|---:|---:|---:|---:|---:|---|
| v1 全部 | 31 | 1 (`A075`) | 21 | 1 (`A080`) | 8 | `A058, 076, 077, 060, 103, 110, 114, 101` |
| v1 原样本 | 20 | 0 | 14 | 1 (`A080`) | 5 | `A058, 076, 103, 110, 114` |
| v2 全部 | 31 | 5 (`设备组`) | 20 | 0 | 6 | `A076, 077, 054, 059, 114, 80` |
| v2 原样本 | 20 | 3 (`A045,046,079`) | 13 | 0 | 4 | `A076, 054, 059, 80` |

**四项已拍板业务口径核对结果：**

1. **否定列举（A054）**：`v1 A054` 答案保留首个“无”（`无削弱钢筋截面伤痕、无污染、无锈蚀`），回放通过且独立展示栏输出完整原文状态句 `钢筋表面应无削弱钢筋截面伤痕、无污染、无锈蚀`；`v2 A054` 截掉首个“无”，被 `negative list` 拦截。第三轮候选模式另要求题干中性（禁止“应无”双重否定问法）。
2. **联合动作（A059）**：`v1 A059` 题干明示单一目标“如何防止发生偏位”，允许合列 `预埋准确，固定牢固`；`v2 A059` 改问“如何预埋和固定”无单一目标，被 `joint goal` 拦截。
3. **一般工况与数值（A101 及 A082/102/107/112/113）**：`v2 A101`（题干含“一般”，引文 `9 m～12 m`）消除旧规则误拒，双栏输出原文引文 `9 m～12 m` 与独立展示答案 `拱墙衬砌模板台车的长度一般为 9 m～12 m`；`v1 A101` 特殊分支仍被拦截；两轮所有通过限值题均实现数值、单位、比较符与适用工况零错，双栏答案均为原文逐字连续片段且偏移严格对齐 `source_text`。
4. **时效（A080）**：`v1 A080` 明确询问条款是否仍然现行且元数据为 `unknown`，保留 `abstain`；`v2 A080` 询问“现行规定是什么”，被 `currency intent/metadata` 拦截。

## 三、队列状态与历史日志离线回放验证

- **真实 v2 7 组调用日志只读回放**（`o3_queue.replay_legacy_logs()`）：工序、材料、风险、条件限值、来源时效、时效 6 组最终状态均为 `legacy_state=completed` / `new_final_state=success` / `final_delivery=responded_ok`；设备组 3 次 `RemoteProtocolError`（历史 `exhausted`）及工序/材料首次断连因无阶段 trace，均明确标记为 `delivery=unknown`、`new_state=reconcile`，不再把缺失阶段日志的断连当作无成本重试。
- **MockTransport 离线全状态模拟**（`tests/test_o3_queue.py`）：已逐项验证以下状态且全程零外发：
  - `success` 与幂等恢复：20 批 31 槽全通，复跑发送 0 次请求；
  - `retry -> success`：`2s / 6s + jitter` 退避、数字秒数 `Retry-After`、HTTP-date `Retry-After`、非法 `Retry-After` 回退默认抖动，以及 `not_sent` 连接失败重试；
  - `exhausted` 与 `consecutive 503` 连续失败暂停：3 次 503 耗尽后自动暂停队列，复跑发送 0 次请求且键不变；
  - `interrupted`：模拟发送前原子落盘后进程崩溃，恢复时标记 `delivery=unknown` 并立即暂停（0 发送、不创建新键）；
  - `reconcile`：模拟 `send_request_body.started` 后断连，标记 `delivery=written_unknown` 并暂停队列；
  - `parse_failed` 与校验退回不重试：HTTP 200 截断标记 `responded_parse_failed`，A076 补“应”记录在 `results` 中，均触发 0 次重试；
  - 脱敏与键防漂移：原始 `x-request-id`、异常消息文本、未白名单 usage 字段与 `Authorization` 均未写入断点文件，篡改 `key` 触发 `checkpoint drift`。

## 四、第三轮预登记分批清单与字节/预算估算（未启动）

预登记文件：`scripts/o3_candidate_plan.json`（版本 `o3.3.1`，模型 `deepseek-v4-pro`，`max_tokens=800`，`attempts=3`，`pause_after=3`，`threshold=16`，`budget_cny=3`，总键 `55d23434a43dd29ef7e47932400d3900097d1aac9bb4f1957cf13776140392e6`）。

分批校验确认：共 **20 批**（工序 4、材料 3、设备 3、风险 3、条件限值 3、来源时效 3、时效 1），覆盖全部 **31 输入**（无遗漏、无重复），**20 锁定抽样位置**与 `o3_retest_plan.json` 完全一致且每批恰好 1 个锁定位置，设备组拆分为 `[45, 103]`、`[46, 115]`、`[79]` 三批，单批耗尽至多影响 1 个样本位。

| 批次 | 组别 | 槽位 | 锁定样本位 | 请求体字节 | 请求摘要（前 12 位） |
|---:|---|---|---:|---:|---|
| 1 | 工序 | A044, A077 | A044 | 2017 | `7a0a4ffb4c00` |
| 2 | 材料 | A043, A060 | A043 | 1924 | `c120ab883731` |
| 3 | 设备 | A045, A103 | A045 | 1865 | `9af44cf7b81d` |
| 4 | 风险 | A057, A114 | A057 | 1917 | `43704119e254` |
| 5 | 条件限值 | A082, A107 | A082 | 2038 | `4ed7d01af278` |
| 6 | 来源时效 | A056 | A056 | 1783 | `02fbc76d11f7` |
| 7 | 时效 | A080 | A080 | 1711 | `01dc792588b1` |
| 8 | 工序 | A053, A081 | A053 | 1818 | `12ca35209ce7` |
| 9 | 材料 | A054, A108 | A054 | 1902 | `419a991ece88` |
| 10 | 设备 | A046, A115 | A046 | 1998 | `b8889f0c4c6a` |
| 11 | 风险 | A059 | A059 | 1570 | `077b58edb6a3` |
| 12 | 条件限值 | A101, A112 | A101 | 2200 | `f047aa3f4a6c` |
| 13 | 来源时效 | A047 | A047 | 1607 | `23b14448b7f1` |
| 14 | 工序 | A058 | A058 | 1582 | `f66a6b51c3ca` |
| 15 | 材料 | A055, A111 | A055 | 1874 | `a8b24011338a` |
| 16 | 设备 | A079 | A079 | 1541 | `f32171239248` |
| 17 | 风险 | A110 | A110 | 1654 | `3e4017132e75` |
| 18 | 条件限值 | A102, A113 | A102 | 2159 | `9ac199577980` |
| 19 | 来源时效 | A075 | A075 | 1568 | `7cb8b2a11a4e` |
| 20 | 工序 | A076 | A076 | 1553 | `2a93bc0d34d4` |

**字节与预算估算（基于 `httpx.Request` JSON 序列化离线计长与 v1/v2 价表口径 `[low, 2*low]`）：**

- **首次请求体总字节**：**36,281 字节**（单批 1,541–2,200 字节，均值 1,814.0 字节），为 v2 原 7 批（14,694 字节）的 **2.47 倍**，较 v2 原提示按 20 批重排（33,894 字节）为 **1.07 倍**（分句预标注增量约 7%）。
- **费用估算（不含无回执断连未知计费；字节倍数不直接等同费用倍数）**：
  - 乐观基线（0 重试、第 2–20 批命中系统提示缓存）：约 `0.07044～0.14088 元`；
  - 保守含重试（0% 缓存命中 + 30% 重试开销）：约 `0.12843～0.25685 元`；
  - 理论硬上限（0% 缓存命中、全部 20 批均跑满 3 次且每次打满 800 输出 token）：约 `0.84393～1.68785 元`，低于预登记 `3.00 元` 预算上限。

## 五、离线验收命令与当前状态

- `python -m pytest -q tests/test_o3_trial.py tests/test_o3_retest.py tests/test_o3_offline_review.py tests/test_o3_candidate.py tests/test_o3_queue.py`：**28 passed**。
- `python -m ruff check scripts/o3_candidate.py scripts/o3_queue.py tests/test_o3_candidate.py tests/test_o3_queue.py`：**All checks passed**。
- `python -X utf8 -m scripts.o3_offline_review` 与 `python -X utf8 -m scripts.o3_candidate`：均离线通过，历史快照零漂移。

**下一步建议**：离线修复与回归已全部闭环，当前未发起任何外发调用；待用户审阅本报告后决定是否授权启动第三轮单次预登记实测。
