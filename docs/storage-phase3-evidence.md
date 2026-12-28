# Phase 3 隔离实演记录 · 2026-12-28

**结论：暂不放行生产。** 独立复验尚未进行。基线 6bf9e6a5274906ff82592edc85fdaf8268b7038c，分支 storage-phase3-cutover。代码头 7aba8d4c60929a762cd16d7d7f0fa68148e3cf59，交付提交另含手册和本记录。对应 SHA 见包内 HEAD。没有合并、停止或改动实际 8546、实际向量服务、共享数据和旧工作树。维护动作均只在新物理副本执行。

## 盘点与平台

1. 8546 只读盘点为 127.0.0.1，PID 34616，Python 3.14 pythonw.exe -I -S -B C:\OntologyWorkbench\server.py。server.py / control.py 的 SHA256 分别为 cb718c49… 和 5f10eaba…。旧配置使用 wb-upload 下的 demo.sqlite、storage、trials、bench、env 和工作台静态资源。新部署需额外安装 filelock，已更新 stage.ps1。旧实例不识别新锁，正式必须另行排空和停止。
2. Windows/watermark.log 对真实线上 SQLite 及迁移副本只读比较，12 表有序摘要相同，路径按原件和 result.zip 内容归一；8 资产、9 候选、8 活动、6 头、26 事件、3 批、3 项、3 解析、3 尝试、2 激活、2 作业、3 准备。两份 succeeded、SAMOD 载荷、三格式导出与 queries.json 摘要相同，见 build-hash.log。维护窗口须重新采样。
3. E:\ontology\知识库文档 160 PDF、6 DOCX，另有 162 字节 Office 锁文件。去重后 155 份，冻结 138 份无缺失。新增清单按哈希见 watermark.log。Windows 18546 再上传额外 14 PDF，13 个 created 并按摘要回读验证，279c4abd 限制提取被拒绝。未把新上传自动送解析或批准。3 个有效 DOCX 走 OOXML，增加 0/1/24 分块，四表 134/127/608/313；额外临时文件按哈希改名后 BadZipFile，未发布，后续代码加格式前检。见 intake.log、docx.log、dpapi.log。
4. Windows 独立根 E:\workbench-131。首次按默认 tar 解包非 ASCII 路径错误，重新用 Python tarfile UTF-8 物理解包。首次两张清单行序与 Linux 不同，导出 URI 残留 Linux 前缀致一份报告 409。修正排序和 URI 后四表逐字节相同，见 win2-out.log。旧库已设只读并移出 wb 目录，独立打包 release 使用纯复制、无 symlink 权限依赖。控制器 18546 启动/健康/停止，两个报告 200（11.144/2.063 秒），检索 200，未重建 demo.sqlite。Windows 当前用户 DPAPI 用临时测试值往返，损坏配置、受限 PDF 用例通过，未读取真实密钥。见 smoke-stage.log、launcher.log、service.log、dpapi.log。
5. Windows 增量回退含 21 资产、17 批，双备各 9133 项用时 29.890 秒，回退 10.718 秒，resume 9.213 秒，12 表逐一匹配，旧库仍缺席。legacy 报告均 200，v2 专用检索返回预期 404，见 Windows/rollback.log、legacy-smoke.log。

## 230 独立根和测试证据

工作目录 /code/ontology-pipeline/p2-131/fixed，Git bundle 经 SSH 同步，独立检出。样本来自 p2-z 物理副本，依赖复用 p2-53e 的只读程序，字节码关闭、临时文件和缓存独立。应用回环随机端口，Node 集成用私有 8557。未把脚本的固定根当作生产路径。

|检查|实测与证据（Linux/）|
|---|---|
|全量及双清单|inventory.log 独立 6754 项，135 PDF、3 DOCX、131 逻辑文档、143 运行；verify-short.log 的 PDF 28233 单元、11978 ready，缺陷 34 文档 242 项，零泄漏，131/124/583/313。RAG strict 151，降级 432，本体全部严格 PDF。长根首次 verify_migration 触发 180 字符预算，另建 p2-P 重新验证最长 179，未调宽断言。|
|确定性和词法检索|rebuild.log 撤出索引后热读拒绝，19.748 秒重建四表与发布字节一致。bm.log 两字段 82 次 API 对照，覆盖 40/41、同源 39、Top5 38/37，末 11 题 MRR 0.450/0.55303。|
|新增及撤销|check_phase2、final-check_phase2_parse、final-check_phase2_write、check_storage_revision、check_phase2_isolation 验证真实 119 归档回放、三模式重启、去重及选择，14 号 seq27 补丁后 0/0、全量 534/231，重算批准 v8 回到单档 49/81，旧报告持续拒绝。3/41/101 标记对应 29/20/0。未宣称本轮重新调用远端 MinerU。|
|长锁及并发|final-recheck.log 三模式四路 503，release.log 新账本报告 5.082 秒、上传 15.101 秒、列表约 1.57 秒，Retry-After 1。持锁批次、项目、事件、资产计数不变，恢复 200/201/200/200。full-report、full-builds 冷请求 10.389/7.734 秒，同时 6 轮健康、列表和上传，强锁拒绝后恢复。final-check_phase2_race、check_phase2_cold、check_phase2_lock 覆盖脏页、外部事务、旧报告和唯一事件。lease.log 为并发第二实例被租约拒绝。permission.log 为 UID 65534 对私有 0700 根下账本、日志和指针读写均拒绝。|
|正式工具演练|release.log 引入 release 代码及静态资源。freeze 0.237 秒，sync 19.677 秒，两备份各 7735 项、相同摘要 0947247f…、合计 17.961 秒，重复指定一份被拒绝。switch 6.294 秒、archive 0.215 秒、resume 7.476 秒。旧 demo.sqlite 移出后报告和资产可用。restore-release.log 两备份各自在原路径空根独立恢复并验证，6.217/6.221 秒。|
|切后无损回退|rollback.log 真实 119 并发 6 上传，1 created、5 duplicate，回读与回执一致。审核冲突 409，唯一 seq27。sync 19.584 秒，切后双备各 7097 项 15.726 秒，回退 6.060 秒。12 表内容相同、审核 v7、9 资产、24 批、27 事件及原件可读，旧库摘要 4843b836… 未变。recover.log 两份各自还原 6.482/6.014 秒，尾序和批次均完整。|
|中断恢复|fault.log 在 journal 提交后 SQLite 前注入锁故障，拒绝消费，恢复 seq28。再在备份已追加时仅向主投影写入 11 字节并抛错，读继续拒绝。重启精确续写到 seq30、v8，再次提交 409，81 条严格材料。中断时日志堆栈为预期注入。|
|前端与来源|release.log 两份 82 材料报告、8 文档、SAMOD 五题。Chromium 点击结果行 1/2/2/1/3，物理页 12/12/6/11/7，核对框、检索、切回。build.log 构建成功，node-final.log 25/25，包含真实上传回执、U7 队列样本和任务。|
|向量|vector.log 独立模型物理副本、空 Qdrant，仅回环 32768/32769。583 个 embed_text 全量入库，41 问各 Top5 回查 ID 与源哈希。isolated.log 另一对临时容器，进程级只允许连接新回环端口，R2–R5 原测试 24 通过、22 子测试，真实 BGE-M3 1024 维、热缓存、过滤、替换、重建、混合回查与清理 404。未接触正式集合。模型服务返回 model_sha=null，未独立认证部署版本。|
|闭库与套件|all-final.log 145 通过、36 跳过、62 子测试；api2.log 71 通过、11 跳过；api3.log 10 项、qa.log 闭库 V6 模式与浏览器 2 项、single.log 8 项、revoke.log 8 项另测，存在重叠。o7-current.log 将闭库真实 terms 至 validation 输出通过 Builds 重新提交为当前身份，确认 waiting 后实际导出、校验和篡改拒绝测试通过。原 058822c5 是已导出 succeeded，不能直接用作 waiting 样本。|

## 不通过项及适用边界

- 指定 U7 7b181bb8 / 09b08fc6 v2 的闭库、对应 O3 响应和结构修订对照件未找到。已有 7b18 为 0fba949c，不能替代。ontology.log 使用不匹配输入初跑 44 通过、5 失败、5 错误，其中四项撤销在真实补丁补齐后独立 8/8 通过，O7 以上述重放复测，五项 CQ 无同版输入仍未通过。早期混合 fixture 及缺失 docs.json 的前端失败已用独立版本套件及实际 API 队列复验。其余跳过见原始日志，含指定 M5、串行扩展、P0、局部批次等，不得用重叠测试抵扣。
- 未确认生产代理超时、长期负载、跨盘断电、生产备份域、实际用户密钥、13 个新 PDF 的解析审核、全部消费端持续 v2 运行或生产端模型。未向外部模型发送材料。双备为同机不同物理副本，回退证明限于最新账本和日志仍可用、已完成排空的场景。实际切换及 7–14 天观察归档需另行批准。
- 测试随修复分段执行。切后写入与恢复首轮基于 1691984，故障注入 cfced6a，含完整 release 的工具实演 f157eab，最终启动包、Windows 增量回退、API 和三模式长锁为 7aba8d4。需独立复验最终提交。
