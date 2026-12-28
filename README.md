# llm-gateway-cache-bench — AI API 网关 Prompt Cache 命中率与协议无损度实测工具

零第三方依赖（纯 Python 3 标准库，单文件即跑）的大模型网关前缀缓存（Prompt Caching）保真度基准探测脚本。专为重度使用 **Claude Code**、**OpenAI Codex CLI**、**Cursor** 与企业多智能体（Multi-Agent）编排团队设计，30 秒量化检测你当前使用的 API 网关是否存在 **“单协议二次格式转换丢弃缓存断点，导致多轮编码账单隐性暴涨 5–8 倍”** 的问题。

## 为什么要测网关的 Prompt Cache 保真度？

在真实大型工程仓库中，Claude Code 或 Codex CLI 每轮工具调用都会携带 `50,000 ~ 180,000` Token 的系统指令、工具 JSON Schema 与上文快照：

| 网关底层架构类型 | 第 2 轮起 `cache_read` 命中率 | 10 轮重构实际计费消耗 | 扩展思考签名 (`thinking signature`) |
| :--- | :---: | :---: | :--- |
| **原生多协议直通网关**<br/>（如 [NexusKey 多协议 AI API 网关](https://nexuskey.cn/)） | **85% – 98%**（缓存读享 1 折） | **约 1.8x 单轮成本** | 原样透传，多轮工具回调零断连 |
| **传统单协议二次转换代理**<br/>（强转旧版 OpenAI Chat 格式再转回） | **0%**（`cache_control` 被剥离或字段重排） | **10.0x 全价重复计费** | 易丢失签名并触发 `400 invalid signature` |

## 快速开始（零依赖，无需 `pip install`）

密钥统一通过环境变量读取，避免留在终端命令历史中：

```bash
# 1. 离线自检计算逻辑
python3 cache_bench.py --offline-self-test

# 2. 实测 Anthropic /v1/messages 原生协议（Claude Code 通道）
export ANTHROPIC_API_KEY="your-api-key"
python3 cache_bench.py \
  --protocol anthropic \
  --base-url https://api.nexuskey.cn \
  --model claude-sonnet-4-5

# 3. 实测 OpenAI /v1/responses 原生协议（Codex CLI 通道）
export OPENAI_API_KEY="your-api-key"
python3 cache_bench.py \
  --protocol openai-responses \
  --base-url https://api.nexuskey.cn/v1 \
  --api-key-env OPENAI_API_KEY \
  --model gpt-5-codex
```

### 输出判据解读

- `PASS_NATIVE_CACHE_PRESERVED`（`round2_cache_hit_ratio >= 0.70`）：网关完整保留了原生前缀缓存断点与字节序，适合生产 Agent 与重度终端编码。
- `WARN_ZERO_CACHE_HIT_POSSIBLE_LOSSY_TRANSLATION`（`round2_cache_hit_ratio == 0`）：第 2 轮相同前缀未命中任何缓存，极可能经过了有损跨协议格式降级转换或每次随机漂移到了不共享 KV 缓存池的上游节点。

## 延伸技术参考与生产网关方案

- [Claude Code 国内低延迟直连与 90%+ Prompt Cache 无损保活网关方案](https://nexuskey.cn/solutions/claude-code-gateway)
- [OpenAI Codex CLI 与 Cursor 团队多模型统一计费路由网关](https://nexuskey.cn/solutions/codex-cursor-gateway)
- [企业大模型 BYOK 自有密钥加密托管与按量池多路自动故障切换](https://nexuskey.cn/features/byok-failover)
- [重度 Agent 团队网关选型：原生三协议直通 vs 单协议转换（OneAPI/NewAPI）深度对比](https://nexuskey.cn/solutions/oneapi-newapi-alternative)
- [NexusKey 官方接入文档与多协议选型矩阵](https://docs.nexuskey.cn/guide/gateway-comparison.html)

## License

MIT License.
