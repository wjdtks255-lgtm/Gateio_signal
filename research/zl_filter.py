import sys, json, time
sys.path.insert(0, __import__("os").path.dirname(__file__)); sys.path.insert(0, ".")
import numpy as np, bot, dashboard, aegis
rows = [r for r in bot.read_trade_csv() if int(bot.safe_float(r.get("strategy_version"))) >= 5]
cache = {}
def h1(sym):
    if sym in cache: return cache[sym]
    d = aegis.load("1h", sym.replace("_USDT", ""))
    if d is None:
        t1 = int(time.time()); out=[]; cur=t1-370*86400
        while cur < t1:
            end=min(cur+3600*1900,t1)
            out += bot.parse_candles(bot.api_get("/candlesticks",{"contract":sym,"interval":"1h","from":cur,"to":end}))
            cur=end+3600; time.sleep(0.12)
        out=sorted({c["t"]:c for c in out}.values(), key=lambda c:c["t"])
        d={k:np.array([c[k] for c in out],float) for k in "ohlcv"}; d["t"]=np.array([c["t"] for c in out])
    if d is not None and len(d["c"])>100:
        z=aegis.zlsma(d["c"],32); d["z"]=z
    cache[sym]=d; return d
res=[]
for r in rows:
    try:
        d=h1(r["symbol"]); 
        if d is None: continue
        et=int(bot.parse_iso(r["entry_time"]).timestamp())
        i=np.searchsorted(d["t"], et-3600, side="right")-1   # 진입 시점 직전 완성 1h 봉
        if i<2 or np.isnan(d["z"][i]): continue
        s=1 if r["direction"]=="LONG" else -1
        res.append(dict(r=float(r["net_r"]), pos=(d["c"][i]-d["z"][i])*s>0, slope=(d["z"][i]-d["z"][i-1])*s>0, auto=dashboard.auto_pass(r)==1))
    except Exception as e: print("!",r["symbol"],e)
def st(x):
    return f"{len(x):4d}건 평균 {np.mean(x):+.3f}R 합계 {np.sum(x):+.1f}R 승률 {np.mean([v>0 for v in x])*100:.0f}%" if x else "0건"
print("전체", st([x["r"] for x in res]))
h=len(res)//2
for key in ("pos","slope"):
    for sub,name in ((res,"전체"),(res[:h],"앞절반"),(res[h:],"뒤절반"),([x for x in res if x["auto"]],"자동기준")):
        print(key,name,"일치",st([x["r"] for x in sub if x[key]]),"| 불일치",st([x["r"] for x in sub if not x[key]]))
