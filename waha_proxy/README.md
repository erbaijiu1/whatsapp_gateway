# WAHA Proxy V1
独立通信服务，不修改原 Meta 网关或 AI Agent。仅单账号 default、私聊文本发送；接收文字及媒体类型标识，不下载媒体。
统一接口前缀 /waha_proxy/api，Nginx 不剥离前缀。
- POST /waha_proxy/api/webhook/waha：WAHA HMAC 原始请求体验签（SHA512 hex）。
- POST /waha_proxy/api/v1/messages/send：Bearer PROXY_API_KEY；请求 {"request_id":"unique","account_code":"default","chat_id":"85200000000@c.us","message_type":"text","content":{"text":"hello"}}。
- GET /waha_proxy/api/v1/sessions 和 /v1/sessions/default（均带完整前缀及 Bearer）。
- GET /waha_proxy/api/health：仅进程存活，不代表 WhatsApp 在线。
- /waha_proxy/api/docs：OpenAPI。
下游回调 JSON 字段见 app/main.py normalize；X-Proxy-Signature 为原始请求体 HMAC SHA256 hex，密钥 BUSINESS_WEBHOOK_SECRET。message.received 可触发 AI；message.sent 只同步记录（含手机人工发送和 API 发送，不能直接区分来源）；下游按账号、消息 ID、事件去重，禁止对 message.sent 自动回复。message.status 和 session.status 用于状态跟踪。
下游 2xx 必须表示已持久化。Proxy 转发最多三次，失败返回 503 由 WAHA 重试；有限重试不保证不丢失。发送 SQLite 持久幂等，同 ID 不同内容或不确定发送返回 409，不自动重发；submitted 不代表送达。单实例运行。
## 部署
在 /data/toc_service/toCom/whatsapp_gateway/waha_proxy 下执行，环境文件位于 /data/toc_service/toCom/envs/waha_proxy.env：
```sh
mkdir -p ../../envs
cp .env.example ../../envs/waha_proxy.env
# 填写不同随机密钥、Dashboard 密码、可从容器访问的测试接收 URL
docker compose -p waha-proxy config --quiet
docker compose -p waha-proxy up -d --build
curl http://127.0.0.1:8012/waha_proxy/api/health
```
通过 SSH 隧道访问 3012 端口的 /dashboard，启动 default 会话并用测试号码扫码。不要暴露 WAHA 公网端口。生产部署可将 proxy 加入现有共享 web 网络并通过 nginx 容器转发，示例仅适用于宿主机 nginx，暂未修改统一部署根目录。建议首次验证后固定 WAHA 镜像版本或 digest。
## 测试
pip install -r requirements.txt pytest; python -m pytest -q
先用测试号码验证收发、手机发送同步、重启持久化、断线状态和首条广告消息。非官方接入有账号限制及协议变化风险。
## 现有 AI Agent 对接
与 logistics_ai_agent 的 feature/waha-proxy-v1 分支配套使用。新增兼容发送接口 POST /waha_proxy/api/internal/messages，原 Agent 发送客户端无需修改。
Proxy 环境：
- BUSINESS_WEBHOOK_URL=http://logistics-ai-agent:8000/logistics_ai_agent/api/internal/whatsapp/waha/events
- BUSINESS_WEBHOOK_SECRET 与 Agent WHATSAPP_GATEWAY_INGRESS_TOKEN 相同（作为 Bearer，同时用于 HMAC）。
- PROXY_API_KEY 与 Agent WHATSAPP_GATEWAY_TOKEN 相同。
Agent 环境：
- WHATSAPP_GATEWAY_URL=http://waha-proxy:8080/waha_proxy/api
- WHATSAPP_GATEWAY_TOKEN、WHATSAPP_GATEWAY_INGRESS_TOKEN 按上述关系填写。
两个容器必须加入同一共享网络 web（当前独立 compose 需额外网络覆盖配置，见 deploy/compose.network.yml）。
保持 REVIEW_REQUIRED，先用测试号码验证；不要同时接收同一账号的 Meta 和 WAHA 回调。
消息来源 source 为 customer/manual/api/unknown，SQLite observed 表保存消息ID、来源、request_id，发送成功按 provider message ID 关联。manual 表示没有匹配的 Proxy API 发送且没有未决请求，是推断而非设备级证明；未决请求可能造成 unknown。API 响应晚于回调时注册表最终可更新为 api，但已投递 unknown 事件尚无自动纠正机制。Agent 对已识别 API echo 不重复入库，人工/unknown 出站消息入库不触发 AI。LID 原样保留，不与手机号自动合并。
参考 https://waha.devlike.pro/docs/how-to/events/ 及 https://waha.devlike.pro/docs/how-to/config/
