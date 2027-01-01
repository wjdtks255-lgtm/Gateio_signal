#!/usr/bin/env python3
"""종가 베팅 검증 데이터 만들기 (퀀트 연구실).

1) KRX 일별 시세(전 종목)를 캐시 폴더에 내려받는다 (KRX_API_KEY 필요, 이미 있는 날은 건너뜀).
2) '오늘 +3~15% 상승 · 거래대금 100억 원 이상'인 모든 경우를 뽑아 특징과 다음 날 결과를
   kr_stock/quant/trades.csv.gz 에 저장한다 (similar.py 가 시그널마다 과거 사례를 찾을 때 쓴다).
3) 채택 규칙(고가 근처 마감 + 거래량 평소 3배 이상)의 실제 거래 결과를 1만 번 순서만 섞어 다시 돌려
   연속 손실·최대 낙폭·20거래 성적 범위를 kr_stock/quant/stats.json 에 저장한다.

모든 수익률은 수수료·세금 왕복 0.23%를 뺀 값이다. 다음 날 시가·종가가 30% 넘게 끊긴 경우(액면분할 등)는 뺀다.
사용: python3 kr_stock/quant/build.py [--cache DIR] [--no-download]
"""
import csv, datetime, gzip, json, os, random, statistics as S, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
COST = 0.23
START = datetime.date(2024, 1, 2)
SIMS = 10000
WINDOW = 20          # '한 달'로 보는 거래 수 (하루 한 건 안팎)


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


CACHE = arg("--cache", os.path.expanduser("~/.cache/kr_quant"))


def num(x):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return 0.0


def download(day):
    p = os.path.join(CACHE, day + ".json")
    if os.path.exists(p):
        return
    key = os.environ.get("KRX_API_KEY")
    rows = []
    for api, m in (("stk_bydd_trd", "K"), ("ksq_bydd_trd", "Q")):
        out = None
        for _ in range(3):
            try:
                rq = urllib.request.Request(f"https://data-dbg.krx.co.kr/svc/apis/sto/{api}?basDd={day}", headers={"AUTH_KEY": key})
                out = json.load(urllib.request.urlopen(rq, timeout=40)).get("OutBlock_1", [])
                break
            except Exception:
                out = None
        if out is None:
            return
        for x in out:
            rows.append([x["ISU_CD"], m, x["TDD_CLSPRC"], x["TDD_OPNPRC"], x["TDD_HGPRC"], x["TDD_LWPRC"], x["ACC_TRDVOL"], x["ACC_TRDVAL"], x["FLUC_RT"]])
    if not rows:  # 휴장일이거나 아직 집계 전: 빈 파일을 만들지 않는다
        return
    json.dump(rows, open(p, "w"), separators=(",", ":"))


def main():
    os.makedirs(CACHE, exist_ok=True)
    today = datetime.date.today()
    try:  # KRX 휴장일(kr_stock/holidays.json)은 받지 않는다
        hol = set(json.load(open(os.path.join(HERE, "..", "holidays.json")))["holidays"])
    except Exception:
        hol = set()
    days, d = [], START
    while d <= today:
        if d.weekday() < 5 and d.isoformat() not in hol:
            days.append(d.strftime("%Y%m%d"))
        d += datetime.timedelta(days=1)
    if "--no-download" not in sys.argv:
        if not os.environ.get("KRX_API_KEY"):
            sys.exit("KRX_API_KEY 가 없습니다")
        # 오늘·어제 파일은 아직 덜 채워졌을 수 있어 다시 받는다
        for day in days[-2:]:
            p = os.path.join(CACHE, day + ".json")
            if os.path.exists(p) and os.path.getsize(p) < 1000:
                os.remove(p)
        with ThreadPoolExecutor(10) as ex:
            list(ex.map(download, days))
    files = sorted(f[:-5] for f in os.listdir(CACHE) if f.endswith(".json") and os.path.getsize(os.path.join(CACHE, f)) > 1000)

    hist = {}
    for day in files:
        for r in json.load(open(os.path.join(CACHE, day + ".json"))):
            c, o, h, l = num(r[2]), num(r[3]), num(r[4]), num(r[5])
            if c <= 0 or o <= 0:
                continue
            hist.setdefault(r[0], []).append((day, c, o, h, l, num(r[6]), num(r[7]), num(r[8]), r[1]))

    rows = []
    for code, H in hist.items():
        for i in range(20, len(H) - 1):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            if not (3 <= fl < 15 and val >= 1e10):
                continue
            av = sum(x[5] for x in H[i - 20:i]) / 20
            if av <= 0:
                continue
            o1, c1 = H[i + 1][2], H[i + 1][1]
            if abs(o1 / c - 1) > 0.3 or abs(c1 / c - 1) > 0.3:
                continue
            rows.append([day, code, mkt, round(fl, 2), round(v / av, 2), round(val / 1e8), round(c / h * 100, 2),
                         round((o1 / c - 1) * 100 - COST, 3), round((c1 / c - 1) * 100 - COST, 3)])
    rows.sort()
    with gzip.open(os.path.join(HERE, "trades.csv.gz"), "wt", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "code", "mkt", "chg", "volx", "val_eok", "close_vs_high", "ret_open", "ret_close"])
        w.writerows(rows)

    # 채택 규칙: 고가의 98% 이상에서 마감 + 거래량 3배 이상, 다음 날 시가 정리
    rule = [r for r in rows if r[6] >= 98 and r[4] >= 3]
    rets = [r[7] for r in rule]
    rng = random.Random(20261210)
    streaks, mdds, wins = [], [], []
    for _ in range(SIMS):
        seq = rets[:]
        rng.shuffle(seq)
        run = best = 0
        eq = peak = mdd = 0.0
        for x in seq:
            run = run + 1 if x <= 0 else 0
            best = max(best, run)
            eq += x
            peak = max(peak, eq)
            mdd = min(mdd, eq - peak)
        streaks.append(best)
        mdds.append(mdd)
        k = rng.randrange(0, len(seq) - WINDOW)
        wins.append(sum(seq[k:k + WINDOW]))
    # '한 달(20거래)' 성적은 순서를 섞은 배열에서 연속 20거래 구간을 뽑아 만든다 (1만 번)
    q = lambda xs, p: sorted(xs)[int(len(xs) * p)]
    # 20거래 안에서 연속 손실이 N번 이상 나올 확률
    def streak_prob(n):
        hit = 0
        for _ in range(SIMS):
            seq = [rets[rng.randrange(len(rets))] for _ in range(WINDOW)]
            run = 0
            for x in seq:
                run = run + 1 if x <= 0 else 0
                if run >= n:
                    hit += 1
                    break
        return round(hit / SIMS * 100, 1)
    stats = {
        "updated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M"),
        "period": [files[0], files[-1], len(files)],
        "rule": "고가 근처 마감(고가의 98% 이상) + 거래량 평소 3배 이상 + 3~15% 상승 + 거래대금 100억 원 이상, 다음 날 시가 정리",
        "trades": len(rets),
        "win": round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1),
        "avg": round(S.mean(rets), 3),
        "sims": SIMS,
        "window": WINDOW,
        "month_p5": round(q(wins, .05), 2), "month_median": round(q(wins, .5), 2), "month_p95": round(q(wins, .95), 2),
        "month_loss_prob": round(sum(1 for x in wins if x < 0) / SIMS * 100, 1),
        "streak_median_all": int(q(streaks, .5)), "streak_p95_all": int(q(streaks, .95)),
        "streak5_in_month": streak_prob(5), "streak7_in_month": streak_prob(7), "streak10_in_month": streak_prob(10),
        "mdd_median_all": round(q(mdds, .5), 2), "mdd_p5_all": round(q(mdds, .05), 2),
        "worst_trade": round(min(rets), 2), "best_trade": round(max(rets), 2),
    }
    json.dump(stats, open(os.path.join(HERE, "stats.json"), "w"), ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    print("cases", len(rows))


if __name__ == "__main__":
    main()
