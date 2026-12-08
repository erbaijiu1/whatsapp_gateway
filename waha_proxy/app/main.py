import os, hmac, hashlib, json, asyncio, sqlite3
from contextlib import asynccontextmanager, closing
from fastapi import FastAPI, Request, HTTPException, Depends
from pydantic import BaseModel, Field
import httpx

PREFIX = "/waha_proxy/api"
def env(name):
    value = os.environ.get(name, "")
    if not value: raise RuntimeError(f"Missing {name}")
    return value

def db():
    con = sqlite3.connect(os.environ.get("DELIVERY_DB", "/data/deliveries.sqlite3"))
    con.execute("CREATE TABLE IF NOT EXISTS sends (id TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS observed (id TEXT PRIMARY KEY, source TEXT NOT NULL, request_id TEXT)")
    return con

@asynccontextmanager
async def lifespan(app):
    for name in ("WAHA_API_KEY", "WHATSAPP_HOOK_HMAC_KEY", "PROXY_API_KEY", "BUSINESS_WEBHOOK_URL", "BUSINESS_WEBHOOK_SECRET"):
        env(name)
    with closing(db()) as con: con.commit()
    yield

app = FastAPI(lifespan=lifespan, docs_url=PREFIX+"/docs", openapi_url=PREFIX+"/openapi.json", redoc_url=None)
def authorize(request: Request):
    if not hmac.compare_digest(request.headers.get("Authorization",""), "Bearer "+env("PROXY_API_KEY")):
        raise HTTPException(401, "Unauthorized")

async def waha(method, path, payload=None):
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.request(method, os.getenv("WAHA_BASE_URL","http://waha:3000")+path,
                headers={"X-Api-Key":env("WAHA_API_KEY")}, json=payload)
            r.raise_for_status()
            return r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502,"WAHA request failed; send outcome may be unknown")

class Send(BaseModel):
    request_id: str = Field(min_length=1,max_length=200)
    account_code: str = "default"
    chat_id: str = Field(min_length=1,max_length=200)
    message_type: str = "text"
    content: dict

def normalize(data):
    event=data.get("event")
    p=data.get("payload")
    if not isinstance(p,dict): raise ValueError("Invalid payload")
    if event == "message.any":
        if not p.get("id") or not p.get("from"): raise ValueError("Missing message identifiers")
        own=bool(p.get("fromMe"))
        chat=p.get("to") if own else p["from"]
        if not chat: raise ValueError("Missing chat identifier")
        if not chat.endswith(("@c.us","@lid","@s.whatsapp.net")): return None
        return {"event":"message.sent" if own else "message.received","channel":"whatsapp","provider":"waha",
          "account_code":data.get("session","default"),"message_id":p["id"],"sender_id":p["from"],"chat_id":chat,
          "message_type":"media" if p.get("hasMedia") else "text","content":{"text":p.get("body") or ""},
          "timestamp":p.get("timestamp"),"from_me":own}
    if event in ("message.ack","session.status"):
        return {"event":"message.status" if event=="message.ack" else event,"channel":"whatsapp","provider":"waha",
          "account_code":data.get("session","default"),"payload":p}
    return None

@app.post(PREFIX+"/webhook/waha")
async def webhook(request: Request):
    raw=await request.body()
    expected=hmac.new(env("WHATSAPP_HOOK_HMAC_KEY").encode(),raw,hashlib.sha512).hexdigest()
    if not hmac.compare_digest(request.headers.get("X-Webhook-Hmac",""),expected):
        raise HTTPException(401,"Invalid signature")
    try: event=normalize(json.loads(raw))
    except (ValueError, TypeError, AttributeError): raise HTTPException(400,"Invalid event")
    if event is None: return {"status":"ignored"}
    if event["event"] in ("message.received", "message.sent"):
        event["source"] = "customer"
        if event["event"] == "message.sent":
            event["source"] = "unknown"
            for attempt in range(10):
                with closing(db()) as con, con:
                    match_row=con.execute("SELECT request_id FROM observed WHERE id=? AND source='api'",(event["message_id"],)).fetchone()
                    pending=con.execute("SELECT 1 FROM sends WHERE result IS NULL LIMIT 1").fetchone()
                match=match_row[0] if match_row else None
                if match:
                    event.update(source="api",request_id=match)
                    break
                if not pending:
                    event["source"]="manual"
                    break
                await asyncio.sleep(0.3)
        if event["source"] == "unknown":
            # Let WAHA retry after an in-flight send; unresolved sends remain conservative.
            # The source registry is still updated by the eventual send response.
            pass
        with closing(db()) as con, con:
            con.execute("INSERT INTO observed VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET source=excluded.source,request_id=excluded.request_id WHERE observed.source != 'api'",(event["message_id"],event["source"],event.get("request_id")))
    body=json.dumps(event,ensure_ascii=False,separators=(",",":")).encode()
    signature=hmac.new(env("BUSINESS_WEBHOOK_SECRET").encode(),body,hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(timeout=10) as client:
        for attempt in range(3):
            try:
                r=await client.post(env("BUSINESS_WEBHOOK_URL"),content=body,headers={"Content-Type":"application/json","X-Proxy-Signature":signature,"Authorization":"Bearer "+env("BUSINESS_WEBHOOK_SECRET")})
                r.raise_for_status()
                return {"status":"forwarded"}
            except httpx.HTTPError:
                if attempt < 2: await asyncio.sleep(1)
    raise HTTPException(503,"Business receiver unavailable")

@app.post(PREFIX+"/v1/messages/send",dependencies=[Depends(authorize)])
async def send(req: Send):
    if req.account_code!="default" or req.message_type!="text" or not req.chat_id.endswith(("@c.us","@lid","@s.whatsapp.net")):
        raise HTTPException(400,"Only default session and direct text supported")
    text=req.content.get("text")
    if not isinstance(text,str) or not text.strip() or len(text)>4096: raise HTTPException(400,"Invalid text")
    digest=hashlib.sha256(json.dumps(req.model_dump(),sort_keys=True).encode()).hexdigest()
    with closing(db()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT digest,result FROM sends WHERE id=?",(req.request_id,)).fetchone()
        if row:
            if row[0]!=digest or row[1] is None: raise HTTPException(409,"Conflicting or uncertain send; verify before retry")
            return json.loads(row[1])
        con.execute("INSERT INTO sends VALUES (?,?,NULL)",(req.request_id,digest))
    result=await waha("POST","/api/sendText",{"session":req.account_code,"chatId":req.chat_id,"text":text})
    if not isinstance(result,dict) or not isinstance(result.get("id"),str):
        raise HTTPException(502,"Unknown send outcome")
    answer={"success":True,"request_id":req.request_id,"message_id":result["id"],"status":"submitted"}
    with closing(db()) as con, con:
        con.execute("UPDATE sends SET result=? WHERE id=?",(json.dumps(answer),req.request_id))
        con.execute("INSERT INTO observed VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET source=excluded.source,request_id=excluded.request_id",(result["id"],"api",req.request_id))
    return answer

class LegacySend(BaseModel):
    message_id: str
    account_code: str = "default"
    recipient: str
    content: str

@app.post(PREFIX+"/internal/messages",dependencies=[Depends(authorize)])
async def legacy_send(req: LegacySend):
    chat=req.recipient if "@" in req.recipient else req.recipient+"@c.us"
    result=await send(Send(request_id=req.message_id,account_code=req.account_code,chat_id=chat,content={"text":req.content}))
    return {"status":"sent","message_id":result["message_id"]}

@app.get(PREFIX+"/v1/sessions",dependencies=[Depends(authorize)])
async def sessions():
    data=await waha("GET","/api/sessions?all=true")
    return [{"account_code":s["name"],"status":s["status"],"connected":s["status"]=="WORKING"} for s in data]

@app.get(PREFIX+"/v1/sessions/{session}",dependencies=[Depends(authorize)])
async def session(session:str):
    if session!="default": raise HTTPException(404,"Unknown session")
    s=await waha("GET","/api/sessions/default")
    return {"account_code":session,"status":s["status"],"connected":s["status"]=="WORKING"}

@app.get(PREFIX+"/health")
async def health():
    return {"status":"ok"}
