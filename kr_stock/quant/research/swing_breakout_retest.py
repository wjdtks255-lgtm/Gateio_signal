#!/usr/bin/env python3
"""퀀트 연구실 9회: '저점이 높아지다 전고점을 넘은 뒤, 눌림에서 전고점을 지키면 산다' 규칙 검증.

사용자가 12/21 보낸 차트 매매법(5단계)을 일봉으로 옮겼다.
1) 반등 때마다 저점이 낮아지는 종목은 뺀다 → 최근 확정된 저점 2개가 높아지는 중(저점 상승)
2) 저점이 높아진 뒤 직전 고점을 넘어야 한다 → 종가가 가장 최근 확정 고점(전고점) P 를 처음 넘은 날 = 돌파일
3) 전고점에 선을 긋는다 → 기준선 P
4) 돌파해도 바로 사지 않고 눌림을 기다린다 → 돌파 뒤 15거래일 안에 저가가 P×1.02 이하로 내려온 날
5) 장 마감까지 전고점을 지키면 그때 산다 → 그날 종가가 P 이상이면 종가에 매수
   (그 전에 종가가 P×0.97 아래로 떨어지면 돌파 실패로 보고 취소)
고점·저점 확정: 앞뒤 5거래일 중 가장 높은(낮은) 날, 5거래일 뒤에야 확정된 것으로 본다(미래 정보 차단).
유동성: 돌파일 직전 20거래일 평균 거래대금 50억 원 이상, 주가 1,000원 이상.
비교: 돌파일 종가에 바로 추격 매수(4단계를 건너뛴 경우).
청산: (가) 지금 단기 규칙 손절 -5%·목표 2R·10거래일, (나) 손절 = 기준선 P×0.97(선이 깨지면 정리)·목표 2R·10거래일.
일봉만 쓰므로 같은 날 손절·목표를 모두 건드리면 손절. 다음 날 시가가 손절가 아래면 시가에 정리. 수수료·세금 왕복 0.23%.
앞 기간 = 2024~2025, 뒤 기간 = 2026.
사용: python3 kr_stock/quant/research/swing_breakout_retest.py [--cache DIR]
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, simulate, stat, COST

SPLIT = "20260101"
K = 5          # 고점·저점 확정 폭
WAIT = 15      # 돌파 뒤 눌림을 기다리는 최대 거래일
HOLD = 10


def sim_level(bars, entry, stop, tgt_r, hold):
    """bars: 진입 다음 날부터 (o,h,l,c). 손절가를 직접 받는다."""
    risk = entry - stop
    if risk <= 0:
        return None
    tgt = entry + risk * tgt_r
    for o, h, l, c in bars[:hold]:
        if o <= stop or o >= tgt:
            return (o / entry - 1) * 100 - COST
        if l <= stop:
            return (stop / entry - 1) * 100 - COST
        if h >= tgt:
            return (tgt / entry - 1) * 100 - COST
    return (bars[min(hold, len(bars)) - 1][3] / entry - 1) * 100 - COST


def pivots(H):
    hi, lo = [], []
    for j in range(K, len(H) - K):
        h, l = H[j][3], H[j][4]
        win = H[j - K:j + K + 1]
        if h == max(x[3] for x in win):
            hi.append((j + K, j, h))   # (확정일 인덱스, 발생 인덱스, 가격)
        if l == min(x[4] for x in win):
            lo.append((j + K, j, l))
    return hi, lo


def main():
    hist = load()
    rows = {k: [] for k in ("retest_a", "retest_b", "chase_a", "chase_b")}
    meta = []
    for code, H in hist.items():
        if len(H) < 80:
            continue
        hi, lo = pivots(H)
        hp = lp = 0
        last_bo = -99
        for b in range(30, len(H) - WAIT - HOLD - 1):
            while hp < len(hi) and hi[hp][0] <= b - 1:
                hp += 1
            while lp < len(lo) and lo[lp][0] <= b - 1:
                lp += 1
            if hp < 1 or lp < 2 or b - last_bo < WAIT:
                continue
            day, c, o, h, l, v, val, fl, mkt = H[b]
            if day < "20240101" or c < 1000:
                continue
            P = hi[hp - 1][2]
            pc = H[b - 1][1]
            if not (pc <= P < c):
                continue
            L1, L2 = lo[lp - 2][2], lo[lp - 1][2]
            if not L2 > L1:
                continue
            if sum(x[6] for x in H[b - 20:b]) / 20 < 5e9:
                continue
            # 거래정지·권리락 등 이상 가격 제외
            seg = H[b:b + WAIT + HOLD + 1]
            if any(abs(seg[k][1] / seg[k - 1][1] - 1) > 0.31 for k in range(1, len(seg))):
                continue
            last_bo = b
            nxt_b = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            per = "front" if day < SPLIT else "back"
            rows["chase_a"].append((day, simulate([(c, c, c, c)] + nxt_b, c, 5, 2, HOLD + 1)))
            r = sim_level(nxt_b, c, P * 0.97, 2, HOLD)
            if r is not None:
                rows["chase_b"].append((day, r))
            for t in range(b + 1, b + 1 + WAIT):
                dt, ct, ot, ht, lt = H[t][0], H[t][1], H[t][2], H[t][3], H[t][4]
                if ct < P * 0.97:
                    break
                if lt <= P * 1.02 and ct >= P:
                    bars = [(x[2], x[3], x[4], x[1]) for x in H[t + 1:t + 1 + HOLD]]
                    if len(bars) < HOLD:
                        break
                    rows["retest_a"].append((dt, simulate([(ct, ct, ct, ct)] + bars, ct, 5, 2, HOLD + 1)))
                    r = sim_level(bars, ct, P * 0.97, 2, HOLD)
                    if r is not None:
                        rows["retest_b"].append((dt, r))
                    meta.append((dt, code, round((ct / P - 1) * 100, 2), t - b))
                    break

    names = {
        "retest_a": "눌림에서 전고점 지킨 날 종가 매수 · 손절5%·목표2R·10일",
        "retest_b": "눌림에서 전고점 지킨 날 종가 매수 · 선 깨지면 손절(P-3%)·목표2R·10일",
        "chase_a": "돌파한 날 종가 바로 추격 · 손절5%·목표2R·10일",
        "chase_b": "돌파한 날 종가 바로 추격 · 선 깨지면 손절(P-3%)·목표2R·10일",
    }
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "results": {}}
    for k, xs in rows.items():
        xs.sort()
        allv = [x for _, x in xs]
        fr = [x for d, x in xs if d < SPLIT]
        bk = [x for d, x in xs if d >= SPLIT]
        yrs = {}
        for d, x in xs:
            yrs.setdefault(d[:4], []).append(x)
        out["results"][k] = {"name": names[k], "all": stat(allv), "front": stat(fr), "back": stat(bk),
                             "years": {y: round(sum(v) / len(v), 3) for y, v in sorted(yrs.items())}}
    if meta:
        waits = sorted(m[3] for m in meta)
        out["retest_wait_median"] = waits[len(waits) // 2]
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_retest.json"), "w"),
              ensure_ascii=False, indent=1)
    for k, v in out["results"].items():
        print(v["name"]); print("  전체", v["all"]); print("  앞  ", v["front"]); print("  뒤  ", v["back"]); print("  연도", v["years"])
    print("눌림까지 걸린 거래일 중앙값", out.get("retest_wait_median"))


if __name__ == "__main__":
    main()
