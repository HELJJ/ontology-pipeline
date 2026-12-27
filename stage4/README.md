# S2-4 离线问答及预验

基线 dc4ab74，工作树 rag-stage4-qa。沿用工作区已有的准备脚本、摘录脚本和提示词并完善分离入口。只用开发 41 题与真实原文块，未访问保管区、诊断题或终验题。没有部署、改动共享服务或写入正式库、本体、8546。业务材料仅在本地及原授权的 230 双模型检索链路处理。

## 结论与局限

项目配置、本地运行进程和环境未发现有明确授权的文本生成接口。230 已核验接口仅用于向量和重排。没有调用外部 GPT，也未把有外部接口配置视为授权。独立 GPT 盲答留待有授权的离线环境。此次仅用 literal-bigram-v1 实跑全链路，按字符二元组交集从 Top5 取一段连续原文，交集少于 2 报缺失。无提示词、无随机采样，不能判断澄清、条件、冲突和多项完整性。**该基线未通过预验，不能据此声称生成模型质量或验收通过。**

Python 3.13.15。230 经原 SSH 客户端检查 /data/BAAI/bge-m3 和 /data/BAAI/bge-reranker-v2-m3，未核验远端权重。按阶段三清单复核 1037+41 块、正文与增强文本散列、单元序列及来源。复用原 E4 的 rich BM25、归一化向量点积、各 20、RRF 60、前 20 重排得 5。生成只用正文，文件和块内全部原件位置用于核对。PDF 页从 1 起、块从 0 起，DOCX 是 OOXML 零起段号。位置粒度为块，仍需按引文核对具体段、表头、行和脚注。

[逐题](dev.json) 和 [汇总](summary.json) 为固化后生成。41/41 的五块及顺序与阶段三 E4 一致。205 次正文及位置匹配清单，40 条作答的 40 项引文均可在对应块逐字找到。以开发标注为初判，初稿与原件核验合计 38 题，其中 Top5 全证 37 题。其余 3 题按场景未限定、仅有条件、仅有个案分别处理。必需组内任一单元命中即可，各组均须覆盖。组覆盖只是输入充分性的代理，待审、初稿及可能存在等价证据的题均需人工核实。

- 直接作答 40，报告缺失 1，澄清 0。应停止作答的 4 题均直接作答。evidence/Q08 应澄清，evidence/Q09 缺必需组，evidence/Q12 仅有条件，evidence_five/Q11 仅有个案。后者虽引用到相关块，也不能支持一般结论。
- 可答误拒 1/37，为 drill-v6/9。可答题引用块覆盖全部必需组 28/37。另 8 题虽答但引用未覆盖全部组，分别为 evidence/Q10、Q11、Q15，evidence_five/Q09，drill-v6/1、2、4、8。开发答案逐字出现在摘录中 9/37，不能用作语义正确率。
- 40 项事实与语义溯源、36 项已答可答题的完整性待人工判定。误拒按不完整计。保管人入口以同一批开发题模拟独立 key 并重读空复核表，两个入口汇总逐字一致。8 项问答测试及 5 项检索测试通过，Ruff 通过。未跑全库。

## 可复跑步骤

从树根执行，沿用[阶段三环境与依赖](../stage3/README.md)。使用本机已有的阶段三经验证派生缓存，只读 new.json。其他环境先按阶段三重建，使用对应 root/new.json。SSH 须已有授权及已核验指纹。准备阶段会用本树忽略目录重建离线缓存。每轮用全新目录，不覆盖旧结果。

~~~powershell
$env:PYTHONUTF8='1'
$env:RAG_TRIAL_ROOT='E:/trial_ad209/recheck'
$extra='../rag-stage3-m7/data/m7-repair-sandbox/verified/new.json'
$d='data/qa4/replay'
python -m scripts.stage4_prepare $extra $d
python -m stage4.exchange "$d/blind.json" "$d/single"
~~~

默认只读开发集题面字段，原开发 CSV 整体校验版本。保管人在自己的隔离环境用下列命令**替换**准备命令，questions.json 为纯题面字符串数组。仅在有权将题面交给 230 双模型时运行。不要把保管材料放入开发树或回传。

~~~powershell
python -m scripts.stage4_prepare $extra $d --questions $questions
~~~

### 二选一固化

开发摘录复现用以下命令。实跑检索在 data/qa4/run1，最终脚本使用同一份 blind.json 在 data/qa4/smoke 重封，原始作答散列相同。data/qa4/check 用于模拟保管流程。忽略目录只留本机。

~~~powershell
python -m stage4.answer "$d/blind.json" "$d/raw.json" "$d/sealed.json" --smoke
~~~

独立 GPT 入口使用 [prompt.txt](prompt.txt)。由保管人逐题仅交付提示词与 single 中当前一个 JSON 给获准处理材料的本地独立会话，禁用网络、工具、历史和检索，不给目录访问权、标注、题号、其他问题或评判脚本。保管人按当前输入文件 SHA256 小写十六进制加 .answer.json 在 single 内保存原样对象，UTF-8 无代码围栏。命名由保管人完成。记录实际模型与版本、推理参数及会话条件到 $model 字符串。脚本仅做文件校验，不能强制会话隔离、证明模型身份或防止操作者重写全部材料。结构或引文错误应留存原响应并判该轮失败，不得看标注后补答。

~~~powershell
python -m stage4.exchange "$d/blind.json" "$d/single" --raw "$d/raw.json"
python -m stage4.answer "$d/blind.json" "$d/raw.json" "$d/sealed.json" --model $model --prompt stage4/prompt.txt
~~~

每一结论独立列 refs，逐字校验 quote 后由程序绑定块原件位置。两类不答须有理由且无结论。封存命令打印 SHA256，立即另存到独立只读记录，再将 blind.json、raw.json、sealed.json 只读副本交给评判方，在独立可写目录运行。不要从待评文件现算回执替代事前记录。脚本拒绝覆盖，摘要仅校验一致性。

### 评判及复核

$receipt 为预先保存的小写散列。以下两种入口选择一项。开发入口还生成 detail.json。保管人入口的 $key 指向按题面同序排列的对象数组，每项含 question 与 expected，后者取 answer、missing、clarify。由独立人员只看题面、Top5 和原件对照预先判定类别并锁定，避免按模型作答调整。缺条件优先澄清，条件明确却无充分证据或有冲突则 missing。仅在评判侧保留参考答案、逐项核对依据与争议记录。

~~~powershell
python -m stage4.review $d $receipt --dev
# 或
python -m stage4.review $d $receipt --key $key
~~~

复制 review.json 为 filled.json，按同序逐条核对原件。填写 true、false 或保留 null，note 记录错项、位置和复核人。保留 index、question_sha256、expected 与 receipt。复核后只执行对应命令一次。

~~~powershell
python -m stage4.review $d $receipt --dev --review "$d/filled.json"
# 或
python -m stage4.review $d $receipt --key $key --review "$d/filled.json"
~~~

summary.json 为初判，reviewed.json 为复核汇总。total 是固定分母，passed 为事件计数，pending 为待判。分母为零记不适用，有待判不得发布最终比率。

|字段|事件与分母|
|---|---|
|fact|全部事实直接回答问题且对象、约束、单位、强度和数值无误 / 全部直接作答题|
|complete|所有所问项与必要限定齐全 / 输入可答题，拒答计失败|
|trace|每项均有正确文件、位置、原文且引文足以支持整项 / 全部直接作答题|
|end_to_end|已答且上述三项全过 / 输入可答题|
|abstain|未直接作答 / 全部输入不足题|
|missing、clarify|状态正确 / 各自应缺证或应澄清题|
|proper_reason|状态正确且 reason 经复核明确指出缺失证据或需补条件 / 全部输入不足题|
|false_refusal|未直接作答 / 输入可答题，事件越少越好|

### 摘要与测试

- blind.json 为 b4331a6d19b6bcbe07c8791e62d6d610231282acffe67bb34e959a87a6b99d96
- raw.json 为 4ab445e7c55fb9420e5082ed8523d81d1c7644e055598082913a2709815d69a6
- sealed.json 为 48c70ad96a4e5a37f5552d1aaf81cf8bea0668c3c3a42f1237cdbcf421fbb6f0
- answer.py 为 59f7bbf0bbd303de04fb1f9cec61907102bdd10a52fb69a41bc3fc6fb1f8a94c
- prompt.txt 为 8c17adc20afd95f77e5d28b6b9c99a1cb59d07ca4486969690e65657a3ec7c12，摘录运行未使用。

~~~powershell
$env:STAGE4_DEV='data/qa4/check'
python -m pytest -q tests/test_stage4_qa.py tests/test_stage2_retrieval.py --tb=short
python -m ruff check stage4 scripts/stage4_prepare.py tests/test_stage4_qa.py
~~~

STAGE4_DEV 只能指向上述同摘要开发摘录轮次。未设置时跳过实料问答测试。
