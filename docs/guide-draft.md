# 质量指南两题隔离草稿

基于 43b45ca。旧复验文档中的独立登记要求不再适用。入口直接验轻量快照、O2 重放、解析文件、版本和哈希。历史缓存由 --history 或 O3_HISTORY 指定，始终隔离。cache-v21 仅有补漏包，单独使用会缺缓存。入口禁联网，原专项修复脚本未运行。

在 230 的新代码副本内执行，依赖在隔离目录 deps（rdflib 7.6.0、pyoxigraph 0.5.14、pyshacl 0.40.2）。以下命令在 unshare -n bash 内运行。

```bash
set -eu
umask 077
T=$(mktemp -d /root/guide-replay.XXXXXXXX)
D=/root/light137-e1329.sAvhlWBT
C=/root/o3-fix-81aa/cache-v21
export O3_HISTORY=/root/o3-codex-69f4
export PATH="$O3_HISTORY/env/bin:$PATH" PYTHONPATH=/root/guide-o5.4MGdZl9E/deps
export O3_LITE=$D O2_TRANSCRIPT=$D O2_REVIEW=$D/pilot O2_SNAPSHOT=$D/evidence
export O3_FIXED_ROWS=/root/o3-fix-81aa/recheck.2XRFyf95/four/isolated/isolated_candidates.jsonl
python -m scripts.o3_run "$D" "$T/guide" --private "$T/held" --cache "$C"
python -m scripts.o3_receipt "$T/guide/isolated" --cache "$C" --private "$T/held/isolated"
python -m scripts.guide_draft "$D" "$T/graph"
python -m pytest -q tests/test_o2*.py tests/test_o3*.py tests/test_guide_draft.py
```

质量指南 55 单元，136 题全部暂扣，离线回放新增 0 元。见[两题待确认清单](guide-next.md)。五个指定回归只取历史样例，未扩量出题。第 500 题还需回查中文标准第 11 条，89、107、114、255 只解除比较符误判。

O4 输入仅为本次任务明确确认的 handoff/draft.json 两题，按文件摘要及顺序绑定 CQ-01、CQ-02。原文件仍为 pending，未改审核状态。新候选和 O9 无入口。沿用 SAMOD 稳定 ID 方式，旧五题编译器绑定其专用模型且由 PyOxigraph 直接编译，本版改用 JSON-LD 上下文和 RDFLib。schema.ttl 和两份 .rq 按 O2 标识关联，O5 复核表格、证据及已审规则，输出 draft.ttl、draft.rdf、draft.jsonld 并回读比对。results.json 含查询、原文和定位结果，shacl.txt 为小范围体检。

两项均为第 1 章范围内、混凝土浇筑前、第 5.5 节表 3 的允许偏差，主筋纵向间距 [-10,+10] mm、钢筋保护层厚度 [-5,+10] mm，均含端点。原行其他单元格仅供溯源。未确认检查方法、频率、表注、其他工况、例外或现行性，不能作无条件规则。未发布或整组锁版。

第二轮报告其余限制保留，包括清单漏项、长引前件、同跨度错配、复合单位及比较同义词、表头继承、商业标识、聚簇及回执校验、外发授权、盲测隔离实测、定位与覆盖缺口、二跳版本和跨源冲突。未处理瑕疵单元。
