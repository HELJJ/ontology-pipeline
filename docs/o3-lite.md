> 历史说明。此分支已移除规则出题及旧锁版命令，请使用 [O3 V1.0 复验说明](o3-codex-v1.md)。

# 轻量 O3 首次建版

原来的 `src.ontology.o3.build` 仍按工作台 v2、同代发布索引、正式 SQLite 账本、已审批整组配置和 O4 复核执行。它消费既有锁版。首次离线建版使用 `python3 -m scripts.o3_lite start`。命令只读文件、无存储模块依赖，先验 O1 与 O2，再验独立的人工作业登记，输出待审草稿。只有后续 `lock` 使用整组版号及 O4 输入。两条入口均不发布。

## 对应的准入证据

| 旧入口检查 | 轻量启动检查 |
| --- | --- |
| 工作台路径、环境变量、phase3 标记 | 私有只读普通文件，拒绝软链接、硬链接及可写输入，POSIX 校验所有者和目录权限。独立固定 snapshot_id 和登记摘要。 |
| 同代 publication、索引及当前解析 | 四个固定原件、verified 导出、解析文件摘要、快照与 exclusions 摘要、逐来源计数、页块定位、解析版本、角色与章节校验。离线只对该快照负责，不能声称全库缺失或现行。 |
| O1 SQLite 记录 CQ 用途 | 人工登记逐文档授权快照用于建模集 O3 草稿。解析 ready 自身无此授权。只从已审字典覆盖的规范作用域发现候选。工序、事故和未确认续表禁止作规范证据。 |
| 事先给出 O2/O3/O4 同版 | 由词典审核记录、截点、规则、登记簿重算冻结候选。人工独立登记快照与候选组合，草稿阶段没有整组版号。后续另审绑定、O4 内容和整组版本。 |

快照固定原件与解析版本。更新时重新导出、独立核对摘要、审查差异。仅有摘要不能验证审批人身份，审批文件和原始字节 SHA256 必须由审核人通过可信渠道分别提供。勿把程序自产摘要当作授权。所有阶段保留盲集检查，证据搜索只限已授权来源。不得给空候选登记放行。

## 待审包及回流

以下命令在隔离目录执行，输出均须是新路径。设置 SNAP 为独立验过的 O1 快照编号，OLD 为旧登记摘要。已有 batch 时沿用其 ID，勿重复初始化。

```sh
umask 077
python3 -m scripts.o3_first evidence pilot batch --snapshot-id "$SNAP" --registry-digest "$OLD"
```

保留返回的登记摘要 PIN。batch/review.json 是全量审稿副本。batch/minimum.json 按内容摘要列出首批需要的词项和规则，附词义建议、原文定位与来源。plans.json 保存两条待核证据组合和依赖清单，无批准状态或题库。表前时机、范围、频率、方法和五列原始行分别锚定。仅允许从同一原件同一解析的第一章范围正文，经明确的 scope_from 引用该章已审限定词，必须与完整适用句对应。其他词均精确匹配当前作用域。

tables.jsonl 核对所选表块。excluded-notes.jsonl 仅供裁定，排除项不进入题目。核对原件有无遗漏表注、工况和例外，确认两端开闭及单位。aliases.json 是另一个来源的简称，不能自动替换。parents.jsonl 保留未确认父维度的列头和建议。未决项不挂父 ID。

## 对话决定由开发侧代录

审核人可以在对话中核对两行并授权开发侧代录，无需用户填文件或提供校验码。开发侧保存实际决定的只读转录，区分审核人与代录人，并核对转述来源和授权范围。仅在明确确认两行允许偏差、包含两端、第 1 章适用范围及检测时机时使用下列入口。其他解释不得套用。

```sh
umask 077
python3 -m scripts.o2_transcribe decision-source.json evidence batch cut2/candidate.json recorded
python3 -m scripts.o3_lite start evidence recorded recorded/candidate.json draft.json --plans batch/plans.json --transcript recorded/event.json
```

decision-source.json 由开发侧按实际决定记录。reference、source、reviewer、recorder、decision、authorization 分别保存对话引用、来源、审核人、代录人、决定和代录授权。action 为 confirm_two_intervals。intervals 以两个原指标为键，值为上下限的十进制字符串数组，顺序为下限、上限。unit 为 mm，bounds 为 closed。scope、timing 与计划中的限定词精确一致。limits 明列未获授权内容。inputs 从已核准取材范围内的原送审包提取 snapshot_id、registry_digest、previous 候选号、plans_digest、minimum_digest 及 book_digest。摘要用 src.ontology.o3.digest 计算，禁止依照运行结果倒改确认内容。

recorded/event.json 记录实际代录 UTC 时间和九项逐条映射。每条绑定来源、审核人、代录人、事件摘要和允许使用的行。receipt.json 绑定快照重放后的候选和待审清单。保留目录与交接摘要，同一目录重复运行只比对，不改时间和 ID。修订追加新目录，既有记录禁止原地编辑。摘要可检测篡改，不能独立认证对话人，代录无独立签署效力。

此入口仅产出两道待审草稿。工况键空缺为 null，其他工况与例外均未知。原表检查频率和方法作为出处保留。禁止整表扩展、自动审批题目或以代录记录锁版。正式整组流程仍需相应审核与授权。

## 独立审核文件与重跑

1. 审核人复制 batch/decisions.json 为 decisions.json。按 minimum.json 同一键逐项核对，确认后把 status 填为 approved、rejected 或 ambiguous，并填真实 reviewer 和带时区的 at。未处理保留 pending。不要改动摘要或键。拟调整词义、条件、单位或依据时先修订提案并重新送审。将审核文件置于私有目录，设为只读。DEC 是审核人独立提供的该文件字节 SHA256。CUT 是真实审核截点，带时区。以下命令从已留存的 cut2 往后重跑。

```sh
python3 -m scripts.o2_decisions batch decisions.json reviewed --decision-digest "$DEC"
python3 -m scripts.o2 freeze evidence reviewed reviewed-cut --registry-digest "$PIN" --cutoff "$CUT" --previous cut2/candidate.json
python3 -m scripts.o2 diff cut2/candidate.json reviewed-cut/candidate.json reviewed-diff.json
python3 -m scripts.o3_lite start evidence reviewed reviewed-cut/candidate.json request.json --plans batch/plans.json --snapshot-id "$SNAP" --registry-digest "$PIN"
```

2. 上一步未附登记，预期退出 2。检查 request.json 的 missing 与 issues。至少一条计划依赖齐全后，审核人根据本次 request.json 的 target 原样填入 registration.json 的 target，确认 O1 适用来源及 CQ 用途、O2 候选、范围例外与表注边界。真实批准后才填写同级 status 为 approved、reviewer 和 at，时间不得早于冻结截点。独立提供只读文件 SHA256 为 REG。旧候选号或旧计划摘要无效。不指定 --plans 可按获准规范作用域先做发现，只有具备完整绑定的草稿才能进入锁版。

```sh
python3 -m scripts.o3_lite start evidence reviewed reviewed-cut/candidate.json draft.json --plans batch/plans.json --snapshot-id "$SNAP" --registry-digest "$PIN" --registration registration.json --registration-digest "$REG"
```

3. 草稿待审。discovery 是额外发现线索，不能直接写入绑定。审核人逐项核对 proposals 中的 binding。group.json 的 target 为 purpose 取 group-lock、draft_digest 取上步返回值、registration 取 REG 的对象。外层填真实 status、reviewer、at、全新的 config_set_version、o4_digest 和实际批准的 bindings 列表。仅将明确获准的原 binding 状态改为 approved，其余字段必须与提案一致。变更内容需重新启动审核。o4-input.json 须含 dataset 为 modeling、相同 config_set_version、o2_candidate_id 和 draft_digest，以及所审 O4 配置。o4_digest 使用 src.ontology.o3.digest 计算解析后完整对象的规范摘要。GROUP 为审核人独立提供的 group.json 文件字节 SHA256。

```sh
python3 -m scripts.o3_lite lock evidence reviewed reviewed-cut/candidate.json locked --plans batch/plans.json --snapshot-id "$SNAP" --registry-digest "$PIN" --registration registration.json --registration-digest "$REG" --draft draft.json --decision group.json --decision-digest "$GROUP" --o4 o4-input.json
```

锁版重放草稿并比对摘要，复用原 O3 生成、证据检查、冲突隔离及 validate_o4。任何选中绑定未通过即停止输出。结果仅为离线整组文件，不写回工作台，也不代表 O4 导入或上线。
