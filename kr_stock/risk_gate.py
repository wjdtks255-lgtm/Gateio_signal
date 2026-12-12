#!/usr/bin/env python3
"""AI 리스크 점검관: 시그널을 내기 전에 종목별 위험 신호를 확인한다.

1) 거래 상태: 네이버 시세의 거래정지·거래 가능 상태
2) 최근 공시(기본 14일): 설치된 trader-kr-news 스킬(news.py, DART list.json)을 돌려 꼬리표를 본다
   - BLOCK: 유상증자·전환사채·신주인수권부사채·교환사채, 거래정지·매매거래정지, 관리종목, 상장폐지·상장적격성,
     불성실공시, 감사의견(거절·한정·부적정), 횡령·배임, 투자경고·투자위험, 회생절차·부도
   - WARN : 최대주주 변경·주식담보, 단기과열·투자주의, 소송, 감자, 자회사(종속회사)의 증자·사채 발행
3) 판정: BLOCK 이 하나라도 있으면 BLOCK, WARN 만 있으면 WARN, 공시를 못 읽었으면 UNCHECKED, 나머지 PASS

공시 목록은 날짜별로 ~/.cache/kr_risk 에 캐시해 두 번째부터 빠르다. DART 연결이 끊기면 3번까지 다시 시도한다.
사용: python3 kr_stock/risk_gate.py 005930 000660 [--days 14] [--json]
종료 코드: 0 = 모두 PASS/WARN, 2 = BLOCK 있음, 3 = 점검 못 한 종목 있음(BLOCK 없음)
"""
import json, os, subprocess, sys, urllib.request

NEWS = os.path.expanduser("~/.claude/skills/trader-kr-news/news.py")
WORKDIR = os.path.expanduser("~/.cache/kr_risk")
BLOCK_WORDS = ("유상증자", "전환사채", "신주인수권부사채", "교환사채", "거래정지", "매매거래정지", "관리종목", "상장폐지",
               "상장적격성", "불성실공시", "감사의견", "의견거절", "횡령", "배임", "투자경고", "투자위험", "회생절차", "부도")
WARN_WORDS = ("최대주주변경", "최대주주 변경", "담보제공", "단기과열", "투자주의", "소송", "감자")
# 임원·주요주주 소유상황보고는 대형주에서 주식 보상 등으로 매주 수십 건씩 나와 매도인지 알 수 없으므로 보지 않는다.
SUB_WORDS = ("종속회사", "자회사")      # 자회사의 증자 등은 그 회사 주식이 늘어나는 일이 아니라 주의로만 본다
SKIP_WORDS = ("철회", "해제", "취소")   # '투자경고종목지정해제' 같은 좋은 소식은 위험으로 보지 않음


def naver_status(codes):
    out = {}
    try:
        rq = urllib.request.Request("https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes),
                                    headers={"User-Agent": "Mozilla/5.0"})
        for x in json.load(urllib.request.urlopen(rq, timeout=15)).get("datas", []):
            stop = (x.get("tradeStopType") or {}).get("name") or ""
            out[x["itemCode"]] = {"name": x.get("stockName"), "trade_stop": stop not in ("", "TRADING"),
                                  "stop_text": (x.get("tradeStopType") or {}).get("text") or ""}
    except Exception:
        pass
    return out


def dart_items(codes, days):
    if not os.path.exists(NEWS):
        return None
    os.makedirs(WORKDIR, exist_ok=True)
    for _ in range(3):
        try:
            p = subprocess.run([sys.executable, NEWS, "check", "--symbols", *codes, "--days", str(days), "--all",
                                "--dry-run", "--json"], cwd=WORKDIR, capture_output=True, text=True, timeout=240)
            if p.returncode == 0 and p.stdout.strip():
                d = json.loads(p.stdout)
                items = list(d.get("items") or [])
                for rows in (d.get("by_symbol") or {}).values():
                    items += rows
                seen, out = set(), []
                for it in items:
                    if it.get("rcept_no") not in seen:
                        seen.add(it.get("rcept_no")); out.append(it)
                return out
        except Exception:
            pass
    return None


def judge(codes, days=14):
    st = naver_status(codes)
    items = dart_items(codes, days)
    res = {}
    for c in codes:
        r = {"code": c, "name": (st.get(c) or {}).get("name"), "verdict": "PASS", "block": [], "warn": [],
             "checked_dart": items is not None}
        if (st.get(c) or {}).get("trade_stop"):
            r["block"].append("거래 정지 상태(" + st[c]["stop_text"] + ")")
        for it in (items or []):
            if it.get("symbol") != c:
                continue
            name = it.get("report", "")
            if any(w in name for w in SKIP_WORDS):
                continue
            label = f"{it.get('date')} {name}"
            if any(w in name for w in BLOCK_WORDS):
                (r["warn"] if any(w in name for w in SUB_WORDS) else r["block"]).append(label)
            elif any(w in name for w in WARN_WORDS):
                r["warn"].append(label)
        r["verdict"] = "BLOCK" if r["block"] else "UNCHECKED" if items is None else "WARN" if r["warn"] else "PASS"
        res[c] = r
    return res


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    days = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 14
    codes = [a for a in args if a.isdigit() and len(a) == 6 and a != str(days)]
    if not codes:
        sys.exit(__doc__)
    res = judge(codes, days)
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False))
    else:
        mark = {"PASS": "통과", "WARN": "주의", "BLOCK": "제외", "UNCHECKED": "공시 확인 못 함"}
        for r in res.values():
            print(f"{r['code']} {r['name'] or ''}: {mark[r['verdict']]}" + "".join(f"\n  - 제외 사유: {x}" for x in r["block"])
                  + "".join(f"\n  - 주의: {x}" for x in r["warn"]))
    v = [r["verdict"] for r in res.values()]
    sys.exit(2 if "BLOCK" in v else 3 if "UNCHECKED" in v else 0)


if __name__ == "__main__":
    main()
