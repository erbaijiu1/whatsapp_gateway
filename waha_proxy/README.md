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
当前 Agent 旧网关发送协议 /internal/messages 和入站协议不同于本服务，暂不直接切换 WHATSAPP_GATEWAY_URL。下一阶段增加适配，特别是人工消息落库且不触发 AI、@lid 标识原样保存。保持 REVIEW_REQUIRED，先验证通信。
参考 https://waha.devlike.pro/docs/how-to/events/ 及 https://waha.devlike.pro/docs/how-to/config/
