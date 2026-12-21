# O0 通用 LLM 客户端

安装项目依赖 httpx、pydantic、python-dotenv。在本工作树根目录已忽略的 .env 中填写 .env.example 的 LLM 三项。只填写 AISJ 专用密钥。不要将密钥写入示例、命令行或日志。

`LLMClient.from_env()` 先检查进程环境，再检查项目 .env，使用首个具备完整凭据的来源。可单设 AISJ_API_KEY，或在同一来源设置 LLM_API_KEY 和 LLM_BASE_URL（https://api.aisj.ai 或 https://api.aisj.ai/v1）。请求固定发送至 https://api.aisj.ai/v1/chat/completions，禁用环境代理和重定向。客户端独立读取配置，不加载 settings.yaml。

默认使用 gpt-6.3-astra，可用 LLM_MODEL 或构造参数 model 指定 gpt-6.2-astra。请求固定使用 reasoning_effort=medium。模型切换须显式指定，避免重复计费。普通文本调用 `client.generate(prompt)`。结构化调用示例见 tests/test_llm_client.py 中的 Answer 和 probe。传入 Pydantic 模型时，每层对象应禁止额外字段，所有字段应必填。客户端发送严格 JSON Schema 并在本地严格校验，拒答、截断或格式异常抛出 LLMError。

默认 max_tokens=4096 对应 max_completion_tokens，timeout=60 为 HTTP 各阶段超时秒数，retries=2 为额外重试次数。超时、网络中断、远端协议错误及 HTTP 408、429、500、502、503、504 按指数退避重试。超时后重发可能重复计费，按需设 retries=0。

从项目根目录执行离线协议测试 `python -m unittest tests.test_llm_client`。付费探测需显式执行 `python -m tests.test_llm_client --probe`，按优先顺序每个模型至多一次，只发送 2+2 及其输出格式要求，每次上限 256 个生成令牌。任一失败返回非零。通过仅表示请求被接受且回答通过校验，无法证明中转站实际采用的推理强度。
