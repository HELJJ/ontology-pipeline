# 二衬试点 O1 快照与 O2 待审词典

Python 3.10+ 标准库，仓库根目录执行。所有输出路径须为新路径。原始解析只读，试点资料和登记簿留在内网隔离目录，不提交 Git。脚本不连接模型、检索服务或线上工作台。

## 首次登记

```sh
umask 077
python3 -m scripts.o2 snapshot /code/ontology-pipeline/data/ontology-data evidence
python3 -m scripts.o2 seed evidence pilot
```

snapshot 只取固定四个原件摘要的 current 解析，核验 verified、文件哈希、来源、块坐标和数量。四源 ready 各 59、114、26、80，其中规范性引用 4、5 条单列。快照按 55、109、26、80 验收。原始 unit、完整表块、表注、标题、章节路径与页块位置写入 snapshot.json。exclusions.jsonl 的 excluded 为 true 表示未选，false 表示保留但提示复查。未确认的续表不拼接。权威、现行性和生效日期均未知。快照只供离线建词，不能替代正式 O1 发布。

seed 仅首次初始化使用。新跑会分配新的 UUID4，重复冻结须沿用同一登记簿。保管命令输出的 registry_digest，独立于审稿文件校验。登记簿把 ID 绑定到类别、作用域及首条原始依据。驳回、合并、拆分后仍须保留原行和登记，禁止删除后重新分配。保存每次冻结输入与前序候选，复核版本链。文件权限和摘要防误改，不能替代审核人的身份认证或外部批准。

- pilot/review.json 保存六类 terms、aliases、redirects、value_normalization、unit_rules、required 及版本。所有提议初始为 pending。规则与术语的 basis 按 unit_id 回看原文。scope 精确匹配建模集、文档、章节路径、文档角色、单元角色。工序和事故仅作本来源上下文，案例中转引的标准不可提升为规范。
- pilot/index.jsonl 按首批相关性、支撑单元数和字面出现次数排序。mentions 只统计支撑单元中的字面串，可能包含子串。正则候选可能有截词、多义、漏词。先核对 needs_parent、指标边界、表头、简称、例外及单位。trial.jsonl 是首批核对出处，按选择规则取表格、简称和工序、案例上下文，不是逐单元审批任务。
- 在独立审稿副本上操作。歧义标 ambiguous，驳回标 rejected。确经人工核准的行填 status=approved 和 review 对象，含 reviewer、at（带时区），再将 src.ontology.o2.review_digest(snapshot_id, row) 记入 review.digest。审核截至时点后批准的行留在待审区。required 列出本次必需的有效 elem_id。value 必须绑定同作用域有效 dimension 的 parent_dimension_id。缺维度时不得猜测。
- aliases 以 token、elem_id、relation、scope、basis 登记。仅 exact、variant 经批准后参与唯一精确匹配。简称和近义留人工。redirects 用 elem_id、action、targets、scope、basis。merge 单目标，split 多目标，拆分必须重新裁定。追溯旧 ID 使用 resolve_id。新增词从已有快照原文回流，保持原登记历史。
- unit_rules 的 factor 转为 mm、MPa、秒、比值、台或摄氏量，temperature_delta 和 temperature 隔离。value_normalization 单列运算符，区间必须人工指定 include_lower 和 include_upper。非对称公差按上偏差、下偏差顺序校验。未支持的单位、复合单位或公式留人工。已审规则变化须提升 rules_version。

## 重放与差异核验

```sh
python3 -m scripts.o2 freeze evidence pilot cut1 --registry-digest "$PIN" --cutoff "$CUT"
python3 -m scripts.o2 freeze evidence pilot cut2 --registry-digest "$PIN" --cutoff "$CUT" --previous cut1/candidate.json
python3 -m scripts.o2 diff cut1/candidate.json cut2/candidate.json changes.json
python3 -m scripts.o2 feedback evidence pilot next --registry-digest "$PIN" --unit "$UID_FROM_SOURCE" --kind "$KIND" --quote "$SOURCE_QUOTE"
O2_SNAPSHOT=evidence O2_REVIEW=pilot python3 -B -m unittest discover -s tests -p test_o2_lite.py -v
```

PIN 为独立保存的登记摘要，CUT 为带时区的审核截止时间。后续冻结传 --previous 以校验登记、版本与已退役 ID。feedback 支持 --parent，输出新登记摘要。候选号覆盖快照、截点、登记、规则版本和已审内容，无整组版本。pending.jsonl 隔离普通待审。diff 的 compatible 表示增量兼容，breaking 表示删除、改登记或重定向，manual 表示需判读语义。unit_ids 是受相同作用域影响的保守范围，不等于实际已用 CQ 数。

## O3 正式入口

首次离线建版与后续锁版请见 [轻量 O3 首次建版](o3-lite.md)。以下说明仅针对已有工作台整组配置的兼容入口。

沿用 src.ontology.o3.build 和私有 modeling/o3.json、独立 approved_digest、严格 v2 工作台、正式 O1 账本和审核门禁。旧 dictionary 配置继续使用原路径。使用新路径时，整组配置以 o2_candidate 嵌入 candidate.json，显式锁定 o2_candidate_id 和 o1_snapshot_id，不得混入旧词典。sources 须绑定同一解析。config_set_version 独立于候选号，versions 的 O2、O3、O4 必须一致。没有审批、词典为空时不得放行。脚本不生成正式整组批准。

binding 的 condition_state、qualifier_state 必须与实际集合一致，有值为 specified，明确无条件为 unconditional，未知阻断相关绑定。五维键由对象、指标、数值角色、排序去重的维度值对、带 applies 或 except 标识的限定项构成。数字 value 还要有 quantity，包含 operator 原词、unit、dimension、values 及 normalize 返回的 normalized。O3 与 O4 复核使用同一路径，局部依赖缺失进入 pending/gaps。正式构建仍须满足原有证据、覆盖和发布要求。
