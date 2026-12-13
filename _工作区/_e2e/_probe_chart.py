import sys, json
sys.path.insert(0, "_工作区/_e2e")
from _common import Ctx, login
ctx = Ctx(); login(ctx)
rec = ctx.api("POST", "/experiment-records", {
    "title": "probe-chartdata 临时", "status": "finished",
    "conditions": {"a": "b"},
    "metrics": [{"name":"M1","value":0.04},{"name":"M2","value":0.003},{"name":"M3","value":0.9}],
}, expect=(200,201))
rid = rec["id"]
print("record id:", rid)
print("metrics 存了:", json.dumps(rec.get("metrics"), ensure_ascii=False)[:300])
cd = ctx.api("GET", f"/experiment-records/{rid}/chart-data")
print("\nchart-data 顶层键:", list(cd) if isinstance(cd,dict) else type(cd))
print(json.dumps(cd, ensure_ascii=False)[:1200])
ctx.api("DELETE", f"/experiment-records/{rid}", expect=(200,204))
print("\n已清理")
