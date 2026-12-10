#!/usr/bin/env python3
"""종가 베팅 후보의 '과거 비슷한 사례' 확인 (시그널 내기 전 필수 점검).

지난 3년 전 종목 데이터(trades.csv.gz)에서 오늘 후보와 조건이 비슷했던 날을 모두 찾아
다음 날 시가에 정리했을 때의 결과(수수료·세금 0.23% 뺀 값)를 보여 준다.

비슷함의 기준: 고가 근처 마감(고가의 98% 이상) 여부가 같고, 상승률 구간·거래량 배수 구간이 같다.
사례가 100번 미만이면 상승률 구간을 넓혀 다시 찾는다. 다만 꼭 맞는 구간에 사례가 30번 이상 있고 평균이 0% 이하면 FAIL.
통과 기준: 사례 100번 이상 + 거래당 평균 0% 초과 → PASS, 아니면 FAIL (시그널 내지 않음).

사용: python3 kr_stock/quant/similar.py --chg 6.4 --volx 4.2 --high-ratio 99.1 [--market Q]
     (--chg 오늘 등락률 %, --volx 오늘 거래량 ÷ 최근 20거래일 평균, --high-ratio 현재가 ÷ 고가 × 100)
출력: 한 줄 요약 + JSON. 종료 코드 0 = PASS, 2 = FAIL
"""
import csv, gzip, json, os, statistics as S, sys

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_N = 100
CHG = [(3, 5), (5, 8), (8, 12), (12, 15)]
VOLX = [(3, 5), (5, 10), (10, 1e9)]


def arg(name, cast=float, default=None):
    return cast(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def band(x, bands):
    for lo, hi in bands:
        if lo <= x < hi:
            return lo, hi
    return None


def main():
    chg, volx, hr = arg("--chg"), arg("--volx"), arg("--high-ratio")
    mkt = arg("--market", str)
    if chg is None or volx is None or hr is None:
        sys.exit(__doc__)
    rows = list(csv.DictReader(gzip.open(os.path.join(HERE, "trades.csv.gz"), "rt")))
    near = hr >= 98
    cb, vb = band(chg, CHG), band(volx, VOLX)
    tries = []
    if cb and vb:
        tries.append(("상승률·거래량 배수·고가 근처 여부가 같은 경우", lambda r: cb[0] <= float(r["chg"]) < cb[1] and vb[0] <= float(r["volx"]) < vb[1]))
    if vb:
        tries.append(("거래량 배수·고가 근처 여부가 같은 경우(상승률 3~15%)", lambda r: vb[0] <= float(r["volx"]) < vb[1]))
    tries.append(("거래량 3배 이상·고가 근처 여부가 같은 경우", lambda r: float(r["volx"]) >= 3))
    res = None
    for label, f in tries:
        pick = [r for r in rows if (float(r["close_vs_high"]) >= 98) == near and f(r) and (not mkt or r["mkt"] == mkt)]
        if len(pick) >= MIN_N or label == tries[-1][0]:
            res = (label, pick)
            break
    label, pick = res
    rets = [float(r["ret_open"]) for r in pick]
    out = {"basis": label + (" · 같은 시장" if mkt else ""), "n": len(rets)}
    if rets:
        out.update(win=round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1), avg=round(S.mean(rets), 2),
                   up=round(S.mean([x for x in rets if x > 0] or [0]), 2), down=round(S.mean([x for x in rets if x <= 0] or [0]), 2),
                   worst=round(min(rets), 2), period=f"{pick[0]['date'][:4]}~{pick[-1]['date'][:4]}" if pick else "")
    ok = len(rets) >= MIN_N and out.get("avg", 0) > 0
    out["result"] = "PASS" if ok else "FAIL"
    # 넓혀서 찾았더라도, 꼭 맞는 구간에 사례가 30번 이상 있는데 평균이 0% 이하면 통과시키지 않는다
    if cb and vb and label != tries[0][0]:
        ex = [float(r["ret_open"]) for r in rows if (float(r["close_vs_high"]) >= 98) == near and tries[0][1](r) and (not mkt or r["mkt"] == mkt)]
        out["exact_n"] = len(ex)
        if ex:
            out["exact_avg"] = round(S.mean(ex), 2)
        if len(ex) >= 30 and S.mean(ex) <= 0:
            out["result"] = "FAIL"; ok = False
            out["note"] = f"꼭 맞는 조건의 과거 사례 {len(ex)}번은 거래당 평균 {S.mean(ex):+.2f}%였습니다"
    if chg < 5 and volx >= 5:   # 퀀트 연구실 2회: 3~5% 상승인데 거래량 5배 이상은 과거 69번 평균 -0.44%
        out["note"] = "조금 오른 날 거래량만 크게 터진 경우는 과거 평균이 마이너스였습니다(69번, 거래당 -0.44%)"
        out["result"] = "FAIL"; ok = False
    if not near:
        out["note"] = "고가 근처 마감이 아니라 종가 베팅 기준에 맞지 않습니다"
        out["result"] = "FAIL"; ok = False
    if volx < 3:
        out["note"] = "거래량이 평소 3배 미만이라 종가 베팅 기준에 맞지 않습니다"
        out["result"] = "FAIL"; ok = False
    if rets:
        print(f"{out['result']} 과거 비슷한 사례 {len(rets):,}번 · 승률 {out['win']}% · 다음 날 시가 정리 거래당 평균 {out['avg']:+.2f}% (수수료·세금 뺀 값)")
    else:
        print("FAIL 과거 비슷한 사례 없음")
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(0 if ok else 2)


if __name__ == "__main__":
    main()
