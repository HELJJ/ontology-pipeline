# Phase 2 冷报告与并发读取复验

原分支 storage-phase2-integrate，基线 c63cd5bca7b12d7c88fb7c676368dec38ac60aa1，最终代码 59ca79890b3688335a04575f18715ba221d17bf6，交付 SHA 见包内 REVISION。230 新根 p2-w，另有本次私有的 p2-wr、p2-wt、p2-ww、p2-wx、p2-wc、p2-wf。原件、验收库、共享依赖和正式服务未改。旧读仍默认，未合并或切读。

## 缺陷复现与变更

同机 DELETE 日志，真实 1959315 字节 PDF，单工作台、随机 127.0.0.1 端口。before-* 日志按原附件分别执行 three.py、cold.py、health.py，仅更换副本断言。报告起算后 90 ms 重入上传，再过 250 ms 查文档。原版 v2、双读文档分别 5.056、5.143 秒后 500。并查资产和文档时两种模式均 500。将首项换成构建列表，启动器同款队列探测分别 5.128、5.038 秒超时。SQLite 写者处于 PENDING 时，新读者不能越过它，之前 O1 一直持有 SHARED 直至全树核验结束。

- O1 在短事务里捕获权威库身份、全局事件和审核头摘要、活动选择、就绪集合及请求对应的原件位置、候选、审核头、准备 BLOB、事件与作业。立即回滚结束只读事务。PDF/ZIP 哈希、证据重放、材料校验和清单扫描都在事务外。交付前重新读取并逐项比较，拒绝跨版结果。无关批次不改变审核输入。旧读也复核请求材料，双读差异仍按原边界处理。
- 全树冷扫描先记录文件代际，在发布锁外检查不可变数据。只串行化进程内的消费者，扫描后回到发布锁，重核文件身份、待投影标记、权威账本、事件和备份再写缓存。热读检查代际和账本。备份与投影标记加入文件变化检查。检索和 O1 通过同一受保护的读取入口消费。离线发布及显式严格快照保留发布锁。
- 文档列表一次取得审核头，再在事务及活动选择锁外生成响应。资产计数和分页同一短快照，取完即关闭。批次、审核历史、解析尝试、候选及活动投影先取完行，再做模型或文件处理。启动器仍真实检查 /library（3 秒）及 documents?limit=1（5 秒）。列表的选择锁与数据库繁忙等待分别上限 1.5 秒。持续独占时给出 503 和 Retry-After，其他非锁数据库异常继续上抛。未改服务日志模式、延长超时或提供假健康结果。

## 最终版实测

- final-three、final-health、final-cold 原脚本在 v2 和双读下各重启一次。冷文档 0.010/0.009 秒，冷启动器队列 0.008/0.014 秒，冷资产 0.011/0.008 秒，均为 200。v2 热读零等待探针遇到一次瞬时 busy，两条并发打印交织，故这一整组 40 次操作独立保留，不计入以下逐条解析分母。serial-* 另跑一组，仅把并发打印串行化，不改变业务请求。冷报告 10.145–10.388 秒，冷上传最长 0.033 秒，文档、资产均不超过 0.012 秒，冷健康队列最长 0.007 秒。
- final-race 和 final-race-trace 共 10 轮 10 次报告与 100 次上传，0/110 失败，报告 P95 1.83 秒，上传 P95 0.10 秒。final-timed 在 0.01、0.09、0.34、1.5、4、6 秒同时插入四类请求，与冷报告和构建列表交错。12 次完整健康检查全部成功，最慢 2.1564 秒。文档、资产、上传分别最长 1.5729、1.9066、3.3788 秒。timed.py 用 AST 单独加载原控制器 healthy 函数，对真实构建出的 /library 和 API 请求，不运行控制器启动及停止代码。O1 捕获与返回复核每种模式各 22 次，v2/双读最大 18.879/13.350 毫秒。独立新鲜度读各 13 次，上界 5.303/2.567 毫秒。这些时间包含获取锁和释放的开销，属于持锁时长上界。
- metrics.py 逐条统计 serial 40、双请求 110、多读写 52，合计 0/202 操作失败。每次完整健康检查算一项，预热和收尾不计。加上原脚本打印交织的一组，四组批次、明细和唯一 duplicate 回执分别增加 12、100、12、12，共 136，六张权威表前后摘要均一致，未新增资产、事件或候选。统计与负向注入分开。

- final-check_phase2_cold.log 在冷扫描取完旧数据、缓存安装之前暂停，SQLite 可立即 BEGIN EXCLUSIVE。3 次重复上传与 6 次列表读取合计 0.0743 秒。并发提交补丁 200，重复补丁 409，放开扫描后报告 409，未装旧缓存，SQLite 与文档投影各仅一次 seq27，旧检索拒读。独立负向故障另持 EXCLUSIVE，文档与资产均在约 1.51 秒内返回 503，解锁后队列恢复 200。故障注入不计入正常统计。
- final-check_phase2_race.log 在新的短读窗口强制 PENDING，冷热分别 200/201，补丁精确插入同一报告的两次 O1 之间后为 409/200，旧报告拒绝，14 号重建 0/0。final-check_phase2_lock.log 核验外来或无事务连接拒绝、等待发布锁时不占 SQLite、4 MiB 脏页回滚。final-check_phase2_isolation.log 覆盖单档漂移双读 8 份、v2 7 份、归档恢复、准备异常、同源切换和三模式重启。
- 五段回归含 CLI 版号谱系及去重，两 PDF 49/82 和 13/35，三 DOCX 降级 9/16/16、本体 0。旧读回退调度及 PDF 字节、审核重算 v8 的 49/81 与排除引用检查见 parse、write、storage_revision 日志。119 使用上轮真实新算归档的独立副本，严格 O1 9 条全部同 ID，过期版本拒读。没有重新提交解析和模型任务。
- 冻结 135 PDF、3 DOCX、26 事件、131 文档、143 批，四表 131/124/583/313，泄漏 0。两字段各 41 题，覆盖 40、前五 38/37，同源 39/39。三模式镜像复验两个 82 材料报告和 8 文档，双读及 v2 Chromium 五题、溯源和文档切换通过。构建成功、Node 18/18。主测试 130 通过、51 跳过、54 子测试通过，API 69 通过、13 跳过，补样定向 10/10。详见随包日志。
- 此轮只验证单机、单工作台、SQLite DELETE 及本地 BM25。报告冷计算依然约 10 秒。事务外保留请求材料快照有内存成本。未包含长期压力、多机、断电、闭库 U7/V6、Windows DPAPI、真实 Windows 启动流程或正式向量消费者。独立验收通过前不进入正式切换。

## 230 独立复验命令

在解包目录执行 Bash。先验包。依赖 14cc425 基线。只用全新短名，已有则换名。脚本按顺序执行，同一个工作台实例不得与其他写测共用副本。所有路径替换只在副本内做。测量脚本通过包装函数记时，确定性回归使用同步屏障，原三请求脚本直接运行。

~~~sh
set -eu
B=$PWD
sha256sum -c SHA256SUMS
python3 metrics.py
A=/code/ontology-pipeline/p2-b
export D=/code/ontology-pipeline/p2-zw P=/code/ontology-pipeline/p2-53e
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
N=$(basename "$D")
sed -e "s/p2-b/$N/g" -e 's/p2-e/p2-b/g' "$B/paths.py" | python -
sed -i "s|$A/|$D/|g" "$D/trial/m1.json"
(cd apps/workbench-web && npm run build && O8_DOCS=$D/u7.json node --test contract.test.mjs src/ontology/*.test.mjs)
mkdir "$D/before"
git archive c63cd5b scripts src apps/workbench-api | tar xf - -C "$D/before"
for t in three cold health race race-trace
do sed "s/p2-wr/$N/g" "$B/$t-fixed.py" >"$D/$t.py"
done
sed "s/p2-wx/$N/g" "$B/timed.py" >"$D/timed.py"
for t in three health cold
do for m in v2 dual_verify
   do (cd "$D/before" && STORAGE_READ_MODE=$m python -Bu "$D/$t.py") > "$D/before-$t-$m.log" 2>&1
   done
done
for suite in final two multi serial
do
  case $suite in
    final|serial) cases="three health cold" ;;
    two) cases="race race-trace" ;;
    multi) cases=timed ;;
  esac
  python "$B/counts.py" >"$D/$suite-start.log"
  for t in $cases
  do for m in v2 dual_verify
     do
       prefix=final
       wrapper=""
       if [ "$suite" = serial ]; then prefix=serial; wrapper="$B/serial.py"; fi
       STORAGE_READ_MODE=$m python -Bu $wrapper "$D/$t.py" >"$D/$prefix-$t-$m.log" 2>&1
     done
  done
  python "$B/counts.py" >"$D/$suite-end.log"
done
cp "$B/metrics.py" "$D/"
python "$D/metrics.py"
for t in check_phase2_cold check_phase2_race check_phase2_lock check_phase2_isolation check_phase2_parse check_phase2_write verify_migration check_storage_safety check_storage check_storage_revision check_phase2
do python -Bu -m scripts.$t
done
for m in legacy dual_verify v2
do STORAGE_READ_MODE=$m python -Bu -m scripts.check_mirror
done
for m in dual_verify v2
do STORAGE_READ_MODE=$m python -Bu -m scripts.check_phase2_browser
done
RAG_TRIAL_ROOT=$D/trial python -m pytest -q -rsf -p no:cacheprovider tests
~~~

其他 API 补样、CLI 与新算归档复验沿用 docs/storage-phase2-fix-handoff.md 的隔离配置，包内 cli.py 的 p2-wc 必须换为新的独立短名。reconsume.py 仅用于另行复制 p2-write-f 的 wb、ontology-data、backups 并重定位、显式设置 ONTOLOGY_DATA_ROOT 与 v2 后的独立副本。
