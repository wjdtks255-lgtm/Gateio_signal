#!/usr/bin/env python3
"""AI 검증팀: 새 시그널을 서로 다른 회사의 AI 네 명이 근거 번호를 달아 따로 검토하고, 숫자를 기계로 대조한다.

아이디어(사용자 요청 12/12, TradingAgents 식 리서치 사무실 응용):
- 담당을 나눈다: 기업(재료) · 퀀트(가격·과거 사례) · 거시(시장 전체) · 위험(반대 의견).
- 각 AI 에게는 번호가 붙은 자료(e1, e2 ...)만 준다. 주장마다 근거 번호를 달게 한다.
- 팀장은 AI 가 아니라 코드다: 근거 번호가 실제로 있는지, 문장 속 숫자가 그 자료에 있는지 대조해
  확인 안 되는 주장은 '확인 안 됨'으로 표시하고 그 담당의 표는 세지 않는다.
- 결과는 kr_stock/ai_team.json 에 남는다(참고 정보, 시그널을 막지 않음). 적중률은 나중에 퀀트 연구실이 잰다.

GitHub Actions(kr_stock_ai_team.yml)에서 저장소 시크릿 GEMINI_API_KEY · GROQ_API_KEY · OPENROUTER_API_KEY 로 돈다.
무료 한도를 코인 봇과 나눠 쓰므로 시그널 하나에 담당별 한 번만 부른다.
사용: python3 kr_stock/ai_team.py [--date YYYY-MM-DD] [--dry-run]
"""
import json, os, re, sys, time
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
SIGNALS = os.path.join(HERE, "signals.json")
OUT = os.path.join(HERE, "ai_team.json")
KST = timezone(timedelta(hours=9))
UA = {"User-Agent": "Mozilla/5.0"}
TIMEOUT = 60
KEEP_DAYS = 120

ROLES = [
    {"key": "biz", "name": "기업 담당", "provider": "gemini", "backup": ["groq-alt", "gemini-lite"],
     "ask": "이 회사에 오늘 실제로 새 재료(공시·수주·실적·정책·목표주가)가 있었는지, 시그널 근거가 자료로 뒷받침되는지 본다."},
    {"key": "quant", "name": "퀀트 담당", "provider": "groq", "backup": ["groq-alt"],
     "ask": "가격 흐름(최근 5·20거래일 등락, 석 달 최고가 대비 위치, 거래량 배수)과 과거 비슷한 사례 성적으로 지금 진입이 유리한지 본다."},
    {"key": "macro", "name": "거시 담당", "provider": "openrouter", "backup": ["groq-alt", "gemini-lite"],
     "ask": "코스피·코스닥 흐름이 이 시그널에 우호적인지 본다."},
    {"key": "risk", "name": "위험 담당", "provider": "gemini-lite", "backup": ["groq-alt"],
     "ask": "반대 의견 담당이다. 이 시그널이 틀릴 수 있는 이유(추격 매수, 손절 폭, 공시 주의, 시장 약세)를 가장 강하게 찾는다."},
]

SYSTEM = (
    "너는 한국 주식 리서치 팀의 {name}이다. {ask}\n"
    "규칙: 아래 번호가 붙은 자료(e1, e2 ...)에 있는 사실만 쓴다. 숫자를 쓸 때는 자료에 적힌 숫자를 그대로 쓰고 "
    "그 문장 끝에 근거 번호를 [e3] 처럼 붙인다. 자료에 없는 숫자·뉴스·업종 이야기는 지어내지 않는다. "
    "한국어 합니다체로 짧게. 매수 권유 표현 금지.\n"
    "반드시 JSON 하나만 답한다: {{\"stance\": \"찬성\" 또는 \"반대\", \"point\": \"한 줄 요지\", "
    "\"claims\": [{{\"text\": \"근거 문장\", \"cites\": [\"e2\"]}}] (2~3개)}}"
)


def now_kst():
    return datetime.now(KST)


def num(x):
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None


# ---------- 자료 모으기 ----------
def naver_realtime(codes):
    url = "https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes)
    try:
        d = requests.get(url, headers=UA, timeout=10).json()
        return {x["itemCode"]: x for x in d.get("datas", [])}
    except Exception as e:
        print("naver realtime 실패:", e)
        return {}


def naver_index():
    try:
        d = requests.get("https://polling.finance.naver.com/api/realtime/domestic/index/KOSPI,KOSDAQ", headers=UA, timeout=10).json()
        return {x["itemCode"]: x for x in d.get("datas", [])}
    except Exception as e:
        print("naver index 실패:", e)
        return {}


def naver_daily(code, count=70):
    """(날짜, 시가, 고가, 저가, 종가, 거래량) 목록, 오래된 것부터."""
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0"
    try:
        t = requests.get(url, headers=UA, timeout=10).text
        rows = re.findall(r'data="([^"]+)"', t)
        out = []
        for r in rows:
            p = r.split("|")
            if len(p) >= 6:
                out.append((p[0], *[float(v) for v in p[1:6]]))
        if out:
            return out
    except Exception as e:
        print("naver daily 실패:", code, e)
    return yahoo_daily(code)


def yahoo_daily(code):
    for sfx in (".KS", ".KQ"):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}{sfx}?range=6mo&interval=1d", headers=UA, timeout=10).json()
            res = r["chart"]["result"][0]; q = res["indicators"]["quote"][0]
            out = [(datetime.fromtimestamp(t, KST).strftime("%Y%m%d"), o, h, l, c, v)
                   for t, o, h, l, c, v in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"]) if c and v is not None]
            if out:
                return out
        except Exception:
            continue
    return []


def pct(a, b):
    return round((a / b - 1) * 100, 2) if a and b else None


def evidence_for(sig, rt, idx):
    """번호 붙은 자료 목록 [(id, 글)]."""
    ev = []
    add = lambda text: ev.append((f"e{len(ev) + 1}", text))
    typ = {"swing": "단기(10거래일)", "close": "종가 베팅(다음 날 시가 정리)", "long": "중장기(60거래일)"}.get(sig.get("type", "swing"), "단기")
    entry = sig.get("entry")
    ent = f"{entry[0]:,}~{entry[1]:,}원" if isinstance(entry, list) and len(entry) == 2 else str(entry)
    add(f"시그널: {sig['name']}({sig['code']}) {typ}, {sig.get('signal_date')} {sig.get('signal_time', '')} 발표, "
        f"기준가 {num(sig.get('ref_price')) or 0:,.0f}원, 진입 구간 {ent}, 손절가 {num(sig.get('stop')) or 0:,.0f}원, "
        f"1차 목표가 {num(sig.get('t1')) or 0:,.0f}원, 2차 목표가 {num(sig.get('t2')) or 0:,.0f}원")
    if sig.get("reasons"):
        add("시그널을 낸 쪽이 적은 근거(이 팀이 검증할 대상): " + " / ".join(map(str, sig["reasons"]))[:600])
    x = rt.get(sig["code"])
    if x:
        add(f"네이버 시세({x.get('marketStatus', '')}): 현재가 {x.get('closePrice')}원, 전일 대비 {x.get('fluctuationsRatio')}%, "
            f"고가 {x.get('highPrice')}원, 저가 {x.get('lowPrice')}원, 거래량 {x.get('accumulatedTradingVolume')}주")
    d = naver_daily(sig["code"])
    if len(d) >= 25:
        c = [r[4] for r in d]; v = [r[5] for r in d]
        last = c[-1]
        avg20 = sum(v[-21:-1]) / 20 if len(v) > 21 else None
        hi60 = max(r[2] for r in d[-61:-1]) if len(d) > 61 else max(r[2] for r in d[:-1])
        ma20 = sum(c[-20:]) / 20
        add(f"일봉({d[-1][0]} 기준): 종가 {last:,.0f}원, 최근 5거래일 {pct(last, c[-6]):+.2f}%, 최근 20거래일 {pct(last, c[-21]):+.2f}%, "
            f"20일 평균선 {ma20:,.0f}원 {'위' if last > ma20 else '아래'}, 직전 석 달 최고가 {hi60:,.0f}원 대비 {pct(last, hi60):+.2f}%, "
            f"거래량 최근 20일 평균의 {v[-1] / avg20:.1f}배" if avg20 else "")
    bt = sig.get("backtest")
    if isinstance(bt, dict) and bt.get("n"):
        add(f"과거 비슷한 사례 점검: {bt.get('n'):,}번, 승률 {bt.get('win')}%, 거래당 평균 {bt.get('avg')}%"
            + (f", 같은 방식 전체 평균 {bt.get('all_avg')}%, 등급 {bt.get('grade')}" if bt.get("grade") else "")
            + f", 결과 {bt.get('result', '')}")
    rk = sig.get("risk")
    if isinstance(rk, dict) and rk.get("verdict"):
        add(f"공시 점검: {'통과' if rk['verdict'] == 'PASS' else '주의'}" + (f" ({', '.join(rk.get('warn') or [])})" if rk.get("warn") else ""))
    for k, nm in (("KOSPI", "코스피"), ("KOSDAQ", "코스닥")):
        i = idx.get(k)
        if i:
            add(f"{nm} 지수: {i.get('closePrice')}, 전일 대비 {i.get('fluctuationsRatio')}%")
    return [(i, t) for i, t in ev if t]


# ---------- AI 부르기 ----------
def call(provider, system, prompt):
    if provider in ("gemini", "gemini-lite"):
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("키 없음")
        model = os.getenv("KR_GEMINI_MODEL", "gemini-flash-latest") if provider == "gemini" else os.getenv("KR_GEMINI_LITE_MODEL", "gemini-flash-lite-latest")
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                          headers={"x-goog-api-key": key}, timeout=TIMEOUT,
                          json={"systemInstruction": {"parts": [{"text": system}]},
                                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}})
        r.raise_for_status()
        parts = r.json()["candidates"][0]["content"]["parts"]
        return model, "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if provider == "groq":
        key, url, models = os.getenv("GROQ_API_KEY"), "https://api.groq.com/openai/v1/chat/completions", [os.getenv("KR_GROQ_MODEL", "openai/gpt-oss-120b")]
    elif provider == "groq-alt":
        # 다른 담당이 한도(429)에 걸렸을 때 쓰는 예비 모델
        key, url, models = os.getenv("GROQ_API_KEY"), "https://api.groq.com/openai/v1/chat/completions", [os.getenv("KR_GROQ_ALT_MODEL", "llama-3.3-70b-versatile")]
    else:
        key, url = os.getenv("OPENROUTER_API_KEY"), "https://openrouter.ai/api/v1/chat/completions"
        models = [m for m in os.getenv("KR_OPENROUTER_MODELS", "").split(",") if m] or openrouter_free()
    if not key:
        raise RuntimeError("키 없음")
    last = None
    for m in models:
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT,
                              json={"model": m, "temperature": 0.2,
                                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
            r.raise_for_status()
            return m, r.json()["choices"][0]["message"].get("content") or ""
        except Exception as e:
            last = e
    raise RuntimeError(str(last) if last else "모델 없음")


def openrouter_free():
    try:
        ids = [m.get("id", "") for m in requests.get("https://openrouter.ai/api/v1/models", timeout=10).json().get("data", [])]
    except Exception:
        return []
    free = [i for i in ids if i.endswith(":free") and not i.startswith(("openai/", "google/"))]
    pref = ["deepseek/", "meta-llama/", "mistralai/", "nvidia/", "z-ai/", "qwen/"]
    out = []
    for p in pref:
        out += [i for i in free if i.startswith(p) and i not in out]
    return out[:3]


def parse(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if d.get("stance") not in ("찬성", "반대"):
        return None
    return d


# ---------- 팀장(코드): 근거 대조 ----------
NUM_RE = re.compile(r"[-+]?\d[\d,]*\.?\d*")


def numbers(s):
    out = set()
    for t in NUM_RE.findall(s or ""):
        v = num(t.strip("+").rstrip("."))
        if v is not None:
            out.add(round(abs(v), 2))
    return out


def verify(claims, ev):
    evmap = dict(ev)
    checked = []
    for c in (claims or [])[:4]:
        text = str(c.get("text", ""))[:300]
        cites = [str(x).strip("[]") for x in (c.get("cites") or [])]
        cites += [x for x in re.findall(r"\b(e\d+)\b", text) if x not in cites]
        known = [x for x in cites if x in evmap]
        pool = set()
        for x in known:
            pool |= numbers(evmap[x])
        body = re.sub(r"\[?e\d+\]?", "", text)
        nums = {n for n in numbers(body) if n >= 1 or n == 0}
        missing = sorted(n for n in nums if n not in pool)
        if not known:
            status = "근거 번호 없음"
        elif missing:
            status = "숫자 불일치"
        else:
            status = "확인"
        checked.append({"text": re.sub(r"\s*\[(e\d+)(,\s*e\d+)*\]", "", text).strip(), "cites": known, "status": status,
                        **({"missing": missing[:5]} if missing else {})})
    return checked


def review(sig, rt, idx, dry=False):
    ev = evidence_for(sig, rt, idx)
    prompt = "자료:\n" + "\n".join(f"{i}: {t}" for i, t in ev) + "\n\n위 시그널을 네 담당 기준으로 검토해 JSON 으로 답하라."
    def one(role):
        if dry:
            return role, {"stance": "찬성", "point": "(시험 실행)", "claims": [{"text": f"현재 기준가는 {ev[0][1].split('기준가 ')[1].split('원')[0]}원입니다 [e1]", "cites": ["e1"]}]}, "dry"
        # 본 담당 모델이 한도에 걸리거나 답이 깨지면 예비 모델 순서대로 다시 묻는다
        for i, prov in enumerate([role["provider"]] + role.get("backup", [])):
            if i:
                time.sleep(3 + 2 * ROLES.index(role))  # 같은 무료 한도를 한꺼번에 두드리지 않게
            try:
                model, text = call(prov, SYSTEM.format(**role), prompt)
                d = parse(text)
                if d:
                    return role, d, model
                print(role["name"], prov, "답 형식 오류")
            except Exception as e:
                print(role["name"], prov, "실패:", str(e)[:200])
        return role, None, None
    with ThreadPoolExecutor(4) as pool:
        res = list(pool.map(one, ROLES))
    members, yes, no = [], 0, 0
    try:  # 성적표 가중치 (ai_team_score.py). 결과가 충분히 쌓이기 전에는 모두 1 = 단순 다수결
        from ai_team_score import load_weights
        weights = load_weights()
    except Exception:
        weights = {}
    wyes = wno = 0.0
    for role, d, model in res:
        if not d:
            members.append({"role": role["key"], "name": role["name"], "status": "응답 없음"})
            continue
        claims = verify(d.get("claims"), ev)
        ok = sum(c["status"] == "확인" for c in claims)
        counted = ok >= 1 and all(c["status"] != "숫자 불일치" for c in claims)
        w = weights.get(role["key"], 1.0)
        if counted:
            yes += d["stance"] == "찬성"; no += d["stance"] == "반대"
            wyes += w * (d["stance"] == "찬성"); wno += w * (d["stance"] == "반대")
        members.append({"role": role["key"], "name": role["name"], "model": (model or "").split("/")[-1].replace(":free", ""),
                        "stance": d["stance"], "point": str(d.get("point", ""))[:160], "claims": claims, "counted": counted,
                        "weight": w})
    return {"time": now_kst().strftime("%H:%M"), "evidence": [{"id": i, "text": t} for i, t in ev], "members": members,
            "yes": yes, "no": no, "weighted_yes": round(wyes, 2), "weighted_no": round(wno, 2),
            "summary": f"찬성 {yes} · 반대 {no}"
                       + (f" (성적 가중 {wyes:.1f} 대 {wno:.1f})" if any(v != 1.0 for v in weights.values()) else "") + (f" · 근거 확인 안 된 의견 {sum(1 for m in members if m.get('stance') and not m['counted'])}개 제외" if any(m.get('stance') and not m['counted'] for m in members) else "")}


def main():
    dry = "--dry-run" in sys.argv
    day = sys.argv[sys.argv.index("--date") + 1] if "--date" in sys.argv else now_kst().strftime("%Y-%m-%d")
    S = json.load(open(SIGNALS))
    out = json.load(open(OUT)) if os.path.exists(OUT) else {}
    cut = (now_kst() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    out = {k: v for k, v in out.items() if k.split("|")[0] >= cut}
    todo = [s for s in S.get("active", []) + S.get("closed", [])
            if s.get("signal_date") == day and f"{day}|{s.get('signal_time', '')}|{s['code']}" not in out]
    if not todo:
        print("검토할 새 시그널 없음"); return
    rt, idx = naver_realtime([s["code"] for s in todo]), naver_index()
    for s in todo:
        k = f"{day}|{s.get('signal_time', '')}|{s['code']}"
        out[k] = {"name": s["name"], "code": s["code"], "type": s.get("type", "swing"), **review(s, rt, idx, dry)}
        print(k, out[k]["summary"])
        time.sleep(2)
    out = dict(sorted(out.items(), reverse=True))
    if dry:
        print(json.dumps(list(out.values())[0], ensure_ascii=False, indent=1)[:3000]); return
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
    try:  # 새 결과로 성적표 갱신 (다음 검토부터 가중치 반영)
        import ai_team_score
        ai_team_score.main()
    except Exception as e:
        print("성적표 갱신 실패:", str(e)[:200])


if __name__ == "__main__":
    main()
