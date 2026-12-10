"""코스피·코스닥 상장 종목 목록(stocks.json)을 만든다. 리그 종목 검색용.
KRX 일별매매정보(KRX_API_KEY)에서 가장 최근 거래일 목록을 받아 시가총액 순으로 [코드, 이름, 시장(K/Q)] 을 쓴다."""
import datetime, json, os, sys, urllib.request

KEY = os.environ.get("KRX_API_KEY", "")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stocks.json")

def get(api, day):
    req = urllib.request.Request(f"https://data-dbg.krx.co.kr/svc/apis/sto/{api}?basDd={day}", headers={"AUTH_KEY": KEY})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("OutBlock_1", [])

def main():
    if not KEY:
        sys.exit("KRX_API_KEY 없음")
    d = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=9)
    for _ in range(10):
        d -= datetime.timedelta(days=1)
        day = d.strftime("%Y%m%d")
        rows = [(r, "K") for r in get("stk_bydd_trd", day)] + [(r, "Q") for r in get("ksq_bydd_trd", day)]
        if rows:
            break
    else:
        sys.exit("목록을 받지 못함")
    rows.sort(key=lambda x: -float(x[0].get("MKTCAP") or 0))
    data = {"date": day, "list": [[r["ISU_CD"], r["ISU_NM"], m] for r, m in rows]}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("stocks:", len(data["list"]), day)

if __name__ == "__main__":
    main()
