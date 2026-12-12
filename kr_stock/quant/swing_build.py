#!/usr/bin/env python3
"""단기 시그널 '과거 비슷한 사례' 데이터 만들기 (퀀트 연구실 5회).

KRX 일별 전 종목 캐시(~/.cache/kr_quant, build.py 가 받음)에서 단기 시그널과 비슷한 후보
(당일 +3~15% 상승 · 거래대금 100억 원 이상)를 모두 찾아, 다음 날 시가에 사서
지금 단기 규칙(손절 -5%, 목표 손실 폭의 2배, 10거래일)과 넓힌 규칙(손절 -7%, 목표 3배)으로
정리했을 때의 결과(수수료·세금 0.23% 뺀 값)를 swing_cases.csv.gz 로 저장한다.
사용: python3 kr_stock/quant/swing_build.py [--cache DIR]
"""
import csv, gzip, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "research"))
from swing_exit_grid import load, simulate  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    hist = load()
    rows = []
    for code, H in hist.items():
        for i in range(60, len(H) - 11):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            if not (3 <= fl < 15 and val >= 1e10):
                continue
            nxt = H[i + 1:i + 12]
            if any(abs(nxt[k][1] / (nxt[k - 1][1] if k else c) - 1) > 0.31 for k in range(len(nxt))):
                continue
            av = sum(x[5] for x in H[i - 20:i]) / 20
            ma20 = sum(x[1] for x in H[i - 19:i + 1]) / 20
            ma60 = sum(x[1] for x in H[i - 59:i + 1]) / 60
            hi60 = max(x[3] for x in H[i - 60:i])
            r5 = (c / H[i - 5][1] - 1) * 100
            bars = [(b[2], b[3], b[4], b[1]) for b in nxt]
            rows.append({"date": day, "code": code, "mkt": mkt, "chg": round(fl, 2), "volx": round(v / av, 2) if av else 0,
                         "close_vs_high": round(c / h * 100, 2), "ma20": int(c > ma20), "ma60": int(c > ma60),
                         "vs_hi60": round(c / hi60 * 100, 1), "r5": round(r5, 1), "val_eok": round(val / 1e8),
                         "ret_5_2": round(simulate(bars, bars[0][0], 5, 2, 10), 3),
                         "ret_7_3": round(simulate(bars, bars[0][0], 7, 3, 10), 3)})
    rows.sort(key=lambda r: r["date"])
    with gzip.open(os.path.join(HERE, "swing_cases.csv.gz"), "wt", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    print(f"{len(rows):,}건 {rows[0]['date']}~{rows[-1]['date']}")


if __name__ == "__main__":
    main()
