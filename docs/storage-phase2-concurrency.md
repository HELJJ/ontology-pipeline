# Phase 2 并发整改与独立复验

基线 d75fb3c48a47ddb2e9ca9d50b347e967ef68bfb7，分支 storage-phase2-integrate。运行时修复 18c9919，0cfc67e 仅调整测试及 Python 换行，436e701 增加写入溢出测试。包内 REVISION 指向交付 SHA。所有写入均在 230 的 p2-v、p2-vr、p2-vc、p2-vf 和测试自动创建的私有副本，未动验收现场、原件、8546 或正式向量库。旧读默认。未合并切读。

## 因果与约束

在 DELETE 日志下，O1 已用第一个连接读取材料，重复上传提交等待该读锁，原实现的新鲜度核验另建读连接，被等待提交的写者挡住。before-race*.log 首次未遇故障，again-race.log 的报告 6.43 秒后 HTTP 500，again-race-trace.log 在 freshness.binding 读取事件时 6.19 秒抛 database is locked。两次重叠上传均耗时 5.05 秒。仅看脚本退出码会漏报。

- read_release 仍先取得发布锁，再打开只读账本及 BEGIN。runtime.projection 把这一事务经 generation 传给热校验及冷 snapshot，每次 verify 都校验 main 是当前镜像的权威路径且事务活动。外来连接、未启事务或无绑定时拒绝。借用者不提交、不关闭连接。独立检索、离线发布继续自建只读事务。事件、头、活动、准备、待投影、归档、备份与清单校验保留。
- 绑定工作台的写事务在 BEGIN 前关闭该连接的 cache_spill，防止大 BLOB 在进入发布屏障前提前取得排他锁。原超时及日志模式不变。代价是单次写入的脏页留在内存直至提交。未将锁异常转成成功或跳过核验。
- check_phase2_race 在私有全量副本暂停第一次真实 O1 材料读取，另起真实上传，探针确认新 SELECT 已被 PENDING 拦住后恢复 O1。探针零超时仅用于观测锁。forced-baseline.log 中旧代码冷读 500、上传 201。final-check_phase2_race.log、repeat-check_phase2_race.log 两次修复测试冷、热均 200/201。另在同一报告先取结果再取材料的两次 O1 之间精确提交补丁，第一次有 82 条，复核拒绝 409、补丁 200，重发 409，SQLite 与投影各一条 seq27，预热检索和旧报告均拒，重建 14 号 0/0。每轮检查批次、明细、资产、事件计数。
- repeat-check_phase2_lock.log 验证等候发布锁时仍可 BEGIN EXCLUSIVE，解锁后有 82 条材料，且非权威与未启事务被拒。另以 16 页缓存插入 4 MiB 未提交页，独立零等待查询可读 26 个事件，随后回滚并验证未留下测试表。

## 正常业务并发结果

原附件两个脚本仅改副本路径断言。在 1959315 字节已登记 PDF 上运行，重复上传间隔 50 ms。统计只计并发请求，排除构建列表、预热、收尾。日志时间原精度 0.01 秒，表中依次为中位数、最近秩 P95、最大值，单位秒。

|运行|报告数|报告延时|上传数|上传延时|错误|
|---|---:|---|---:|---|---|
|原版 v2|10|1.86 / 6.43 / 6.43|91|0.20 / 0.35 / 5.05|2/101，1.98%|
|修复版 v2|10|1.77 / 1.97 / 1.97|100|0.20 / 0.35 / 0.62|0/110|
|双读|5|1.76 / 2.60 / 2.60|50|0.20 / 0.45 / 0.64|0/55|
|旧读|5|0.29 / 0.32 / 0.32|50|0.02 / 0.14 / 0.15|0/55|
|修复版合计|20|1.735 / 1.97 / 2.60|200|0.035 / 0.29 / 0.64|0/220|

修复版 race.py 8 轮 88 请求，race-trace.py 12 轮 132 请求。所有报告 200，上传 201 duplicate。counts-start/end 显示批次及明细均 94→294，唯一 duplicate 批次 92→292，资产、候选、活动、准备、事件、头六表逐行摘要相同。原版发生长等待会提前停止当轮上传，故分母不同。强制冷读完整校验时写者会等候，两次强制冷读整轮分别为 8.866、8.820 秒，正常业务已预热的延时不代表冷启性能。

## 独立复验

在 230 解包目录运行 Bash。先验包并按上次交接的方式从 p2-b 物理复制，以下示例用全新短名 p2-zv。若已存在须换名。包内 Git bundle 需 14cc425 基线。勿直接重跑保留现场。每次只启动一个工作台实例。

~~~sh
set -eu
B=$PWD
sha256sum -c SHA256SUMS
python3 "$B/summarize.py"
A=/code/ontology-pipeline/p2-b
export D=/code/ontology-pipeline/p2-zv P=/code/ontology-pipeline/p2-53e
mkdir "$D" "$D/tmp"
git clone --no-local "$A/fixed" "$D/fixed"
cd "$D/fixed"
git bundle verify "$B/phase2.bundle"
git fetch "$B/phase2.bundle" refs/heads/storage-phase2-integrate
git checkout --detach "$(cat "$B/REVISION")"
cp -a "$A"/{wb,ontology-data,backups,u7.json,trial,extra-trials} "$D/"
mkdir -p data
cp -a "$D/wb/trials/acceptance" data/
cp -a "$A/fixed/apps/workbench-web/node_modules" apps/workbench-web/
export PATH="$P/env/bin:$P/tools/node_modules/.bin:$PATH" PLAYWRIGHT_BROWSERS_PATH="$P/browser"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. TMPDIR="$D/tmp" ONTOLOGY_DATA_ROOT="$D/ontology-data" NO_PROXY=127.0.0.1,localhost,10.13.14.230
unset STORAGE_READ_MODE WB_DB WB_HOME WB_TRIALS WB_BENCH
sed -e "s/p2-b/$(basename "$D")/g" -e 's/p2-e/p2-b/g' "$B/paths.py" | python -
sed -i "s|$A/|$D/|g" "$D/trial/m1.json"
mkdir "$D/before"
git archive d75fb3c scripts src apps/workbench-api | tar xf - -C "$D/before"
cp scripts/check_phase2_race.py "$D/before/scripts/"
(cd "$D/before" && python -Bu -m scripts.check_phase2_race) >"$D/forced-baseline.log" 2>&1 && exit 1
grep 'cold 500 201' "$D/forced-baseline.log"
for t in race race-trace
do sed "s/p2-vr/$(basename "$D")/g" "$B/$t-fixed.py" > "$D/$t.py"
done
for label in before again
do
  for t in race race-trace
  do (cd "$D/before" && STORAGE_READ_MODE=v2 python -Bu "$D/$t.py") >"$D/$label-$t.log" 2>&1
  done
done
python "$B/counts.py" > "$D/counts-start.log"
n=0
for m in v2 dual_verify legacy v2
do
  for t in race race-trace
  do
    n=$((n+1))
    STORAGE_READ_MODE=$m python -Bu "$D/$t.py" >"$D/normal-$n-$m-$t.log" 2>&1
  done
done
python "$B/counts.py" > "$D/counts-end.log"
cp "$B/summarize.py" "$D/"
python "$D/summarize.py"
for t in check_phase2_lock check_phase2_race check_phase2_isolation check_phase2_parse check_phase2_write verify_migration check_storage_safety check_storage check_storage_revision check_phase2
do python -Bu -m scripts.$t
done
for m in legacy dual_verify v2
do STORAGE_READ_MODE=$m python -Bu -m scripts.check_mirror
done
(cd apps/workbench-web && npm run build && O8_DOCS=$D/u7.json node --test contract.test.mjs src/ontology/*.test.mjs)
for m in v2 dual_verify
do STORAGE_READ_MODE=$m python -Bu -m scripts.check_phase2_browser
done
RAG_TRIAL_ROOT=$D/trial python -m pytest -q -rsf -p no:cacheprovider tests
~~~

## 既往故障及五段结果

1. cli.log 验同摘要、TEST-2020/2021 双向谱系，两 PDF 49/82、13/35，OOXML 降级 9/16/16 且本体均 0。final-check_phase2_parse.log 验原件两接口、重启、改名去重、解析回退与 legacy 投影。
2. check_phase2.log 用已有 MinerU、Docling 比对证据和三份真实 DOCX 复算。119 号解析调度本轮采用冻结响应回放。reconsume.log 另用上轮真实新算的 p2-write-f 物理副本重建，严格 O1 返回与清单一致的 9 个单元，旧 v1 拒绝，检索命中。本轮没有重新提交外部解析或模型任务。
3. final-check_phase2_isolation.log 记录单档漂移双读告警仍有 8 份，v2 仅 7 份、旧报告 409，恢复后正常。准备异常、候选往返 0→29、旧读补丁跨模式重启 0/0 检查通过。final-check_phase2_write.log 的 14 号 v8 重算批准后 49/81，旧报告继续拒。check_storage_revision.log 覆盖跨进程、排除块、撤代和旧表重封。
4. verify_migration.log 守恒 135 PDF、3 DOCX、26 事件、131 文档、143 批，四表 131/124/583/313，泄漏 0。text、embed_text 各 41 题，覆盖 40，前五 38/37，同源 39/39，末 11 MRR 0.45/0.55303。仅 BM25。
5. mirror 三模式复核两个报告各 82 条、8 份文档与五题。Chromium 双读和 v2 各跑五题、溯源、检索及切换返回，前端构建和 Node 18/18 通过。tests.log 130 通过、51 跳过、54 子测试通过。api.log 69 通过、13 跳过。extra.log 定向补样 10/10。API 环境及补样命令见同仓 storage-phase2-fix-handoff.md。复验 CLI 需将包内 cli.py 的 p2-vc 替换成另一个空闲短名。复验 reconsume.py 需另复制 p2-write-f 的 wb、ontology-data、backups 并按 paths.py 重定位和显式设置 ONTOLOGY_DATA_ROOT 及 v2。

## 范围与交接

本轮是单主机文件锁、DELETE 日志、单个工作台实例的业务并发与同步屏障测试。未覆盖多机、高写入压力、断电、长时内存、闭库 U7/V6、Windows DPAPI 及正式向量消费者。日志不代表全量生产延时承诺。不得用非权威 SQLite 替换当前账本。所有测试要显式传入私有根。请协调者安排独立复验，验收通过后再继续任务 131 的停写增量核对、双备、切换和回滚演练。
