from app.main import normalize
def test_incoming():
    p={"event":"message.any","session":"default","payload":{"id":"a","from":"123@lid","to":"456@c.us","fromMe":False,"body":"hi"}}
    assert normalize(p)["chat_id"]=="123@lid"
    assert normalize(p)["event"]=="message.received"
    p["payload"]["fromMe"]=True
    assert normalize(p)["chat_id"]=="456@c.us"
    assert normalize(p)["event"]=="message.sent"
def test_group_ignored():
    assert normalize({"event":"message.any","payload":{"id":"a","from":"123@g.us"}}) is None
