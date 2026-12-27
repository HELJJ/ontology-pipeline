# 230 中文检索模型联调（2026-12-27）

在仓库根目录使用 Python 3 和 OpenSSH。限已有 230 SSH 授权、已核验主机指纹、使用 ~/.ssh/id_ed25519_codex 的操作员。脚本通过 SSH 标准输入传 JSON，在远端读取对应容器的 API_KEY 并调用 TEI。无需导出凭据或开放端口。每次调用新建 SSH 连接，适合离线实验，耗时包含建连。不要把此管理权限提供给应用用户。

```sh
python scripts/stage2_tei.py
```

上述命令依次验证两端 GET /health、/info，执行合成中文测试。业务接入示例如下。

```python
from scripts.stage2_tei import embed, rerank

q = "如何判断苹果已经成熟？"
docs = ["地铁早上六点开始运营。", "成熟的苹果果皮转色，散发果香，果肉甜脆。", "苹果树冬季需要修剪枝条。"]
vectors = embed([q, *docs])
for hit in rerank(q, docs):
    print(hit["score"], docs[hit["index"]])
```

- 复用 ontology-bge-m3-tei，远端 http://10.13.14.230:8090/v1/embeddings，仅监听该内网 IP 的原有映射保持不变。BAAI/bge-m3，CLS，单批至多 64 条，批 token 预算 32768。4 个向量各 1024 维，范数约 1。按候选输入顺序余弦为 0.3910、0.7577、0.5679。仓库 R5 记录修订 a46a13810c9d7f876fccd8d7017512ebc265d2c1，/info 的 model_sha 为空，未独立确认该修订。实测 /mnt/ontology-rag/models/BAAI/bge-m3/model.safetensors SHA-256 为 bf0653812b740fc2d5880cd77beb1be1d2ca080cb95de2e1d1452cfe2a17a5ca。
- 未发现运行中的重排服务。旧缓存 bge-reranker-base 位于其他项目，未使用。新增 rag-stage2-rerank，仅发布 http://127.0.0.1:18091/rerank。采用 [ModelScope BAAI/bge-reranker-v2-m3](https://modelscope.cn/models/BAAI/bge-reranker-v2-m3) 修订 e099d4b9cdbd291b1569d416f19aaa6523570bc3，按仓库元数据核验全部 5 个下载文件，权重 SHA-256 为 d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286。返回零基下标和 sigmoid 分数，降序为 1 (0.924824)、2 (0.000212)、0 (0.000016)。另测 16 条候选，熊猫主食正确项下标 15 排第一 (0.978177)。样例仅验证调用与相对顺序。
- 两者同为 TEI 1.6.1，float16，输入上限 8192 token，关闭自动截断。重排每对含查询、候选及特殊符号，单批最多 16 对，批预算 8192 token。建议串行小批，超限先分段。多批需恢复原始下标并按分数全局排序。

## 运维

部署前 16 核逻辑 CPU，1 分钟负载 0.38，可用内存 223 GiB，磁盘可用 198 GiB。两张 RTX 3090 均有进程，采样利用率 0%，GPU 1 空闲约 22 GiB。重排与原向量服务共享 GPU 1，测试后各占 1424 MiB 显存，重排容器内存约 913 MiB，模型目录约 2.2 GiB。CPU 和主存限制不限制显存或 GPU 时间。既有任务繁忙时暂停实验。未改动既有容器、驱动、防火墙、正式库或 8546。

在 230 上执行以下检查。新容器未设置自动重启。主机重启后先确认资源，再用 docker start rag-stage2-rerank 恢复。

```sh
nvidia-smi
docker port rag-stage2-rerank
(cd /mnt/rag-stage2-rerank/model && sha256sum -c ../manifest)
```

回滚只需在 230 执行 docker stop rag-stage2-rerank，再执行 docker rm rag-stage2-rerank。保留专属目录 /mnt/rag-stage2-rerank（权限 0700，含模型、校验单和私有 tei.env），不删除共享镜像。需要重建时使用以下原命令，之后重跑本地健康检查。

```sh
docker run -d --name rag-stage2-rerank --gpus device=1 --cpus 2 --memory 6g --restart=no \
  -p 127.0.0.1:18091:80 --env-file /mnt/rag-stage2-rerank/tei.env \
  -v /mnt/rag-stage2-rerank/model:/data/BAAI/bge-reranker-v2-m3:ro \
  sha256:081e033351c735e0ef568d684b0228932a9f49d1940d4ce5475acbe33eba5ff3 \
  --model-id /data/BAAI/bge-reranker-v2-m3 --dtype float16 --max-batch-tokens 8192 \
  --max-client-batch-size 16 --max-concurrent-requests 16 --tokenization-workers 2
```
