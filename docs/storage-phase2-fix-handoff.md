# Phase 2 独立验收整改复验

分支 storage-phase2-integrate，原验收 d36b17e，运行时代码 e21dbf1。交付提交以同包 REVISION 为准。230 上 /code/ontology-pipeline/p2-b 的 code 为整改前，fixed 为整改后。原 p2-q 只读。所有工单、破坏性注入和重建仅用新副本。未合并、切读或接触线上服务、正式向量库。以下各日志随包提供。

## 阻断项

1. probe-before.log 中 14 号补丁后权威 seq 27、投影末条 6，原表及重建均 49/82。probe-fixed.log 和 isolation2.log 中 SQLite 在三模式共用一条命令路径，提交前写 pending 并撤代，提交后投影一次。旧读补丁后即拒读，投影 27，重建 0/0，各模式重启旧报告 409。热缓存、读和发布核对事件、审核头、活动选择、准备就绪集合；发布前后和冷读再查事件及备份。模拟旧程序绕过写钩，热检索、O1 和重建均拒绝，重启对账仍不得签发失去准备结果的活动版本。final-check_phase2_write.log 中重算批准 v8 后 49/81，排除块引用 0，旧报告仍拒。check_storage_revision.log 包含跨进程、旧表重封、10 号和 DOCX。3 号实测同 PDF 切至 ac51369b 后 0，回到 19b693dc 后 29，重复切换指令被拒。
2. drift-before.log 中仅 14 号新 run 的 quality/m7_report.json 追加空格，双读和 v2 原均启动失败。drift-fixed.log、isolation2.log 中逐文档告警，legacy 与双读均 8 份、独立旧报告 200，v2 仅 7 份、受损报告 409，无关文档和 SAMOD 可用。新消费端仅在元数据可信且代入预期文件摘要可还原整树凭据时排除受损文档，双清单均不得含该源。未知漂移、索引损坏或未对账时继续整体拒读。离线严格快照及重建不修复损坏文件。
3. return-before.log 中 119 号资产回退 409，文档 200。rollback-live.log 中原 v2 上传在三模式两条 PDF 接口逐字节验 SHA，均 200、664400 字节，审核 v1 in_review 一致，改名上传 duplicate。final-check_phase2_parse.log 另测冻结归档回放和回退调度，不计为新算。原件只接受受控路径及匹配摘要。回退到 legacy 后真实任务 c7e6351848f7482090ecbe63f7115799 一次提交得到 b5c76467，原活动审核不变。post-rollback.log 在三个模式重启后核对 1 资产、2 就绪候选、1 活动、1 事件和 1 投影，重建仍为 0/0。
4. inputs-before.log 复现两项失败。old-r2.log 在 cce1aa4 同样本旧断言 2/2。用相同 trial 在旧、新代码分别运行包内 explain.py，见 evidence-old.log、evidence-new.log。hist-efc3575.log 与 hist-628b843.log 另用该提交前后两个相邻 Git 归档逐项确认分界。628b843 支持经验证的版面间隔和同级条款合并，84/80 变为 49/46。旧切片重复 order 36、57 各一条来源，254 去重为 252。两版 114 单元及有序块串 SHA256 同为 7aaf18045a94eb7d57e30a7077943fc6619f6e797d1f0125a5d2e782a8a632c1。术语 3.1 仍仅第 4 页，首命中包含 3、3.1 至 3.9 共 31 来源，3.5 跨 4/5 页。新断言锁定全部分组摘要、零重叠、来源顺序、页码及归档拒绝。没有改分块、模型或准入算法。

## 五段证据

- cli-fixed.log 覆盖 TEST-2020/2021 显式谱系及同 SHA 重入，双表 49/82、13/35。三份 OOXML 仅降级 9/16/16，本体 0。工作台仍仅上传 PDF。
- live-fixed.log 在 p2-write-f 真实上传 119，5002 MinerU 任务 264cc237d4a24dcf8b54a8522f92b6d2，结果 59448f0e，新增 5/9，金河煤矿命中，legacy 追加一次后撤代。dococr.log 是同源 5001 Docling OCR 3 页 19 文本，pair.log 为人工整理两引擎 meta 后显式比较 verified pass 5。工作台未自动调用 Docling。
- approve-fixed.log、reconsume.log 中 v1 未批拒绝，批准后发布前仍拒，重建后严格 O1 9 个 ID 完全相同，v1 继续拒绝。仅取材料，未调生成模型。
- final-verify_migration.log 守恒 135 PDF、3 DOCX、131 文档、143 批、28233 PDF 单元、11978 ready、26 事件、6 头、8 资产、9 候选。四表 131/124/583/313，泄漏 0。final-check_phase2.log 的 text/embed_text 各 41 题，覆盖 40，前五 38/37，同源 39，末 11 MRR 0.450/0.55303。仅 BM25，未验证外部向量消费者。
- 三模式 mirror、两轮 browser 日志覆盖两份报告、五题 1/2/2/1/3、页 12/12/6/11/7、检索及文档切换返回。前端构建通过、Node 18/18。完整审核及激活操作在 API 层执行。final-tests.log 为 130 通过、51 跳过、54 子测试通过，final-api.log 为 69 通过、13 跳过，保留缺样和平台跳过明细。final-extra-api.log 在 extra-trials 补 M1、独立 M3、同源双结果后定向 10/10。未覆盖项包括受限闭库、TEI/Qdrant、Windows DPAPI，不能计为通过。

## 在 230 新副本复验

使用 Bash。先在解包目录校验。包内 Git 增量需已有 14cc425。以下目录名仅示例，mkdir 若已存在必须另选新的短名称。所有路径替换仅在副本执行，确保 ONTOLOGY_DATA_ROOT 始终显式指向新根。服务监听限本机，按顺序运行，避免抢占工作台租约。

~~~sh
set -eu
B=$PWD
sha256sum -c SHA256SUMS
A=/code/ontology-pipeline/p2-b
export D=/code/ontology-pipeline/p2-rx P=/code/ontology-pipeline/p2-53e
mkdir "$D" "$D/tmp"
git clone --no-local "$A/fixed" "$D/fixed"
cd "$D/fixed"
git bundle verify "$B/phase2-fixes.bundle"
git fetch "$B/phase2-fixes.bundle" refs/heads/storage-phase2-integrate
git checkout --detach "$(cat "$B/REVISION")"
cp -a "$A"/{wb,ontology-data,backups,u7.json,trial,extra-trials} "$D/"
mkdir -p data
cp -a "$D/wb/trials/acceptance" data/
cp -a "$A/fixed/apps/workbench-web/node_modules" apps/workbench-web/
export PATH="$P/env/bin:$P/tools/node_modules/.bin:$PATH" PLAYWRIGHT_BROWSERS_PATH="$P/browser"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. TMPDIR="$D/tmp" ONTOLOGY_DATA_ROOT="$D/ontology-data" NO_PROXY=127.0.0.1,localhost,10.13.14.230
unset STORAGE_READ_MODE WB_DB WB_HOME WB_TRIALS WB_BENCH
sed -e "s/p2-b/$(basename "$D")/g" -e 's/p2-e/p2-b/g' "$B/paths.py" | python -
sed -i "s|$A/|$D/|g" "$D/trial/m1.json" "$D/extra-trials/m1.json"
for t in verify_migration check_storage_safety check_storage check_storage_revision check_phase2 check_phase2_parse check_phase2_write check_phase2_isolation check_phase2_lock
do python -m scripts.$t
done
RAG_TRIAL_ROOT=$D/trial python -m pytest -q -rsf -p no:cacheprovider tests
python "$B/explain.py"
for rev in efc3575 628b843
do
  mkdir "$D/hist-$rev"
  git archive "$rev" src scripts | tar xf - -C "$D/hist-$rev"
  (cd "$D/hist-$rev" && python "$B/explain.py")
done
(cd apps/workbench-api
 export WB_TRIALS="$D/wb/trials" WB_BENCH="$D/wb/bench"
 export WB_TEST_PDF="$(find "$D/ontology-data/docs" -name '93b3b366*.pdf' -print -quit)"
 export WB_TEST_ARCHIVE="$(find /code/ontology-pipeline/data/legacy/night_20261221/m3 -name '93b3b366*' -print -quit)"
 python -m pytest -q -rsf -p no:cacheprovider
)
(cd apps/workbench-api && WB_TRIALS="$D/extra-trials" python -m pytest -q -rsf -p no:cacheprovider test_versions.py test_engine.py::test_m1_evidence)
(cd apps/workbench-web && npm run build && O8_DOCS="$D/u7.json" node --test contract.test.mjs src/ontology/*.test.mjs)
for m in legacy dual_verify v2
do STORAGE_READ_MODE=$m python -m scripts.check_mirror
done
for m in v2 dual_verify
do STORAGE_READ_MODE=$m python -m scripts.check_phase2_browser
done
~~~

若需真实新算，沿用上段环境，先确认 5001/5002 可用。只在空目标创建一轮，任务超时应查原任务状态。脚本中固定名称须用下列替换，审批前另拷贝同一 v1 现场供回退试验，或先回退再审批并精确指定原活动候选。以下采用独立副本。

~~~sh
N=p2-write-rx
R=p2-write-ry
T=/code/ontology-pipeline
sed "s/p2-write-f/$N/g" "$B/newfix.py" | python -
sed 's/p2-j/p2-rj/g' "$B/cli-fix.py" | python -
P2_FIXTURES=$D/ontology-data ONTOLOGY_DATA_ROOT=$T/$N/ontology-data STORAGE_READ_MODE=v2 python -u "$B/live.py" --child
mkdir "$T/$R"
cp -a "$T/$N"/{ontology-data,backups,wb} "$T/$R/"
(cd "$T/$R/wb" && sed -e "s/p2-b/$R/g" -e "s/p2-e/$N/g" "$B/paths.py" | python -)
sed "s/p2-write-b/$R/g" "$B/rollback-live.py" | ONTOLOGY_DATA_ROOT=$T/$R/ontology-data python -u -
sed "s/p2-write-b/$R/g" "$B/post-rollback.py" | ONTOLOGY_DATA_ROOT=$T/$R/ontology-data python -u -
ONTOLOGY_DATA_ROOT=$T/$N/ontology-data STORAGE_READ_MODE=v2 python -u "$B/approve.py"
python "$B/dococr.py"
sed "s/p2-write-f/$N/g" "$B/pair.py" | python - > "$D/pair.log"
ONTOLOGY_DATA_ROOT=$T/p2-rp/ontology-data python -m scripts.phase2 ingest "$D"/pair/*.pdf --archive "$(awk '{print $NF}' "$D/pair.log")" --comparison "$D/pair"
~~~

## 边界

旧读默认。未指定环境变量时存储工具默认隔离目录 p2-b，复验务必按上文显式设置新目录。部署仍依赖 SQLite、旧归档与准备 BLOB，禁止与离线审核并写。撤代至显式成功重建期间新检索会停读。未测跨机压力或断电。线上停写增量、双备、正式发布、回滚演练与观察留给任务 131。协调者须先安排独立复验，通过后再启动 131。
