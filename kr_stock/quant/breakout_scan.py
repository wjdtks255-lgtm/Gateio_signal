#!/usr/bin/env python3
"""단기 시그널 후보 찾기: 저점 상승 중 전고점 돌파 (퀀트 연구실 9회, 12/21 사용자 승인).

규칙(research/swing_breakout_retest.py 의 '돌파한 날 종가 바로 추격 · 선 깨지면 손절'과 같은 계산):
- 고점·저점: 앞뒤 5거래일 중 가장 높은(낮은) 날. 5거래일이 지나야 확정된 것으로 본다.
- 최근 확정 저점 2개가 높아지는 중(저점 상승)
- 어제 종가 ≤ 전고점(가장 최근 확정 고점의 고가) < 오늘 현재가  → 오늘 처음 종가로 넘는 날
- 직전 20거래일 평균 거래대금 50억 원 이상, 주가 1,000원 이상
- 같은 종목은 앞선 돌파 뒤 15거래일 안의 돌파는 다시 세지 않는다(백테스트와 같음)
- (10회, 12/23 사용자 승인) 돌파한 날 같은 시장(코스피/코스닥)에서 전날보다 오른 종목이 40% 이상이고,
  그 종목의 당일 거래대금이 직전 20거래일 평균의 2배 이상일 때만 낸다.
  15:07 거래대금은 하루치가 다 차지 않은 값이라 실제보다 약간 엄격하게 걸린다.
- (11회, 12/23 사용자 승인) 현재가(종가)가 전고점보다 3% 이상 위일 때만 낸다(살짝 넘은 돌파는 두 기간 모두 손실).
매매: 돌파한 날 종가(15:20~15:30 종가 단일가)에 산다. 손절 = 전고점 × 0.97, 목표 = 손실 폭의 2배(2R), 최대 10거래일.
  ※ 다음 날 시가에 사면 두 기간 모두 마이너스(-0.43%, -0.35%)라 반드시 돌파한 날 종가에 산다.
백테스트(2024-01 ~ 2026-12, 수수료·세금 0.23% 뺀 값): 789번 · 승률 41.8% · 평균 +1.07%
  (2024~2025 +0.84%, 2026 +1.37%, 2024년만 -1.99%). 10회 규칙만은 1,261번 · 평균 +0.63%, 9회 기본 규칙은 3,518번 · 평균 +0.28%.

사용:
  python3 kr_stock/quant/breakout_scan.py            # 장중(15:00 전후): 네이버 현재가로 오늘 봉을 붙여 찾는다
  python3 kr_stock/quant/breakout_scan.py --day 20261218   # 캐시에 있는 날로 다시 계산(확인용)
출력: 후보 JSON 목록 (code, name, market, price, chg, prior_high, stop, t1, t2, avg_value_억)
"""
import json, os, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.expanduser("~/.cache/kr_quant")
K, WAIT, LOOKBACK = 5, 15, 160
BT = {"n": 789, "win": 41.8, "avg": 1.07, "front": 0.84, "back": 1.37, "basis": "저점 상승 중 전고점을 종가로 3% 이상 처음 넘은 날 종가 매수 · 그날 시장에서 오른 종목 40% 이상 · 거래대금 평소 2배 이상 · 전고점 -3% 손절 · 목표 2R · 10거래일 (2024-01~2026-12)"}
MIN_BREADTH, MIN_VALUE_X, MIN_GAP = 40.0, 2.0, 3.0


def breadth(hist, today):
    """오늘 시장별로 전날보다 오른 종목 비율(%). 백테스트 breadth_map 과 같은 계산."""
    up, tot = {}, {}
    for H in hist.values():
        if len(H) < 2 or H[-1][0] != today or H[-2][1] <= 0:
            continue
        r = H[-1][1] / H[-2][1] - 1
        if abs(r) > 0.31:
            continue
        m = H[-1][8]
        tot[m] = tot.get(m, 0) + 1
        up[m] = up.get(m, 0) + (r > 0)
    return {m: round(up[m] / v * 100, 1) for m, v in tot.items() if v >= 200}


def num(x):
    try:
        return float(str(x).replace(",", ""))
    except Exception:
        return 0.0


def tick(p):
    for lim, t in ((2000, 1), (5000, 5), (20000, 10), (50000, 50), (200000, 100), (500000, 500)):
        if p < lim:
            return t
    return 1000


def down(p):
    t = tick(p); return int(p // t * t)


def up(p):
    t = tick(p); return int(-(-p // t) * t)


def load(until=None):
    days = sorted(f[:-5] for f in os.listdir(CACHE) if f.endswith(".json") and os.path.getsize(os.path.join(CACHE, f)) > 1000)
    if until:
        days = [d for d in days if d <= until]
    days = days[-LOOKBACK:]
    hist = {}
    for d in days:
        for r in json.load(open(os.path.join(CACHE, d + ".json"))):
            c, o = num(r[2]), num(r[3])
            if c > 0 and o > 0:
                hist.setdefault(r[0], []).append((d, c, o, num(r[4]), num(r[5]), num(r[6]), num(r[7]), num(r[8]), r[1]))
    return days, hist


def accepted(H):
    """백테스트와 같은 방식으로 돌파일 인덱스 목록(마지막 봉 포함)."""
    hi, lo = [], []
    for j in range(K, len(H) - K):
        win = H[j - K:j + K + 1]
        if H[j][3] == max(x[3] for x in win):
            hi.append((j + K, H[j][3]))
        if H[j][4] == min(x[4] for x in win):
            lo.append((j + K, H[j][4]))
    out, hp, lp, last = [], 0, 0, -99
    for b in range(30, len(H)):
        while hp < len(hi) and hi[hp][0] <= b - 1:
            hp += 1
        while lp < len(lo) and lo[lp][0] <= b - 1:
            lp += 1
        if hp < 1 or lp < 2 or b - last < WAIT:
            continue
        c, pc = H[b][1], H[b - 1][1]
        P = hi[hp - 1][1]
        if c < 1000 or not (pc <= P < c) or not lo[lp - 1][1] > lo[lp - 2][1]:
            continue
        if sum(x[6] for x in H[b - 20:b]) / 20 < 5e9:
            continue
        last = b
        out.append((b, P))
    return out


def live_bars(codes):
    bars = {}
    for i in range(0, len(codes), 60):
        u = "https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes[i:i + 60])
        try:
            d = json.load(urllib.request.urlopen(u, timeout=15))
        except Exception:
            continue
        for x in d.get("datas", []):
            p, o = num(x.get("closePriceRaw") or x.get("closePrice")), num(x.get("openPriceRaw") or x.get("openPrice"))
            if p <= 0 or o <= 0 or x.get("tradeStopType", {}).get("name") not in (None, "TRADING"):
                continue
            r = num(x.get("fluctuationsRatioRaw") or x.get("fluctuationsRatio"))
            if str((x.get("compareToPreviousPrice") or {}).get("code")) in ("4", "5"):
                r = -abs(r)
            v = num(x.get("accumulatedTradingVolumeRaw") or x.get("accumulatedTradingVolume"))
            bars[x["itemCode"]] = (p, o, num(x.get("highPriceRaw") or x.get("highPrice")),
                                  num(x.get("lowPriceRaw") or x.get("lowPrice")), v, p * v, r)
    return bars


def main():
    day = sys.argv[sys.argv.index("--day") + 1] if "--day" in sys.argv else None
    names = {}
    try:
        for c, n, m in json.load(open(os.path.join(ROOT, "stocks.json")))["list"]:
            names[c] = (n, m)
    except Exception:
        pass
    if day:
        days, hist = load(day)
        if days[-1] != day:
            sys.exit(f"캐시에 {day} 없음")
        today = day
    else:
        # 전날 시세는 KRX가 다음 날 아침에 공개한다: 캐시에 없으면 build.py 로 먼저 덧붙인다
        import subprocess
        try:
            subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "build.py")],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
        except Exception:
            pass
        days, hist = load()
        import datetime, zoneinfo
        today = datetime.datetime.now(zoneinfo.ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")
        if days[-1] >= today:
            hist = {c: [x for x in H if x[0] < today] for c, H in hist.items()}
        live = live_bars(sorted(hist))
        for c, b in live.items():
            if c in hist:
                p, o, h, l, v, val, r = b
                hist[c].append((today, p, o, h, l, v, val, r, hist[c][-1][8]))
    br = breadth(hist, today)
    out, skipped = [], []
    for code, H in hist.items():
        if len(H) < 60 or H[-1][0] != today:
            continue
        # 거래정지·권리락 같은 이상 가격 제외
        if abs(H[-1][1] / H[-2][1] - 1) > 0.31 or H[-1][7] >= 29.5:
            continue
        acc = accepted(H)
        if not acc or acc[-1][0] != len(H) - 1:
            continue
        P = acc[-1][1]
        p = H[-1][1]
        stop = down(P * 0.97)
        risk = p - stop
        nm, mk = names.get(code, (code, "K" if H[-1][8] == "K" else "Q"))
        avg = sum(x[6] for x in H[-21:-1]) / 20
        vx = round(H[-1][6] / avg, 2) if avg else 0
        b = br.get(H[-1][8])
        why = []
        if b is None or b < MIN_BREADTH:
            why.append(f"시장 폭 {b}%")
        if vx < MIN_VALUE_X:
            why.append(f"거래대금 평소의 {vx}배")
        if (p / P - 1) * 100 < MIN_GAP:
            why.append(f"전고점보다 {round((p / P - 1) * 100, 2)}%만 위")
        if why:
            skipped.append({"code": code, "name": nm, "price": int(p), "chg": round(H[-1][7], 2), "why": " · ".join(why)})
            continue
        out.append({"breadth": b, "value_x": vx, "code": code, "name": nm, "market": "KOSPI" if H[-1][8] == "K" else "KOSDAQ", "price": int(p),
                    "chg": round(H[-1][7], 2), "prior_high": int(P), "above_high_pct": round((p / P - 1) * 100, 2),
                    "stop": stop, "risk_pct": round(risk / p * 100, 2), "t1": up(p + risk * 2), "t2": up(p + risk * 3),
                    "avg_value_억": int(sum(x[6] for x in H[-21:-1]) / 20 / 1e8), "value_억": int(H[-1][6] / 1e8)})
    out.sort(key=lambda x: -x["value_억"])
    print(json.dumps({"day": today, "backtest": BT, "breadth": br, "candidates": out, "skipped": skipped}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
