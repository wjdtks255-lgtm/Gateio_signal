#!/usr/bin/env python3
"""단기 시그널 후보의 '과거 비슷한 사례' 확인 (퀀트 연구실 5회, 시그널 내기 전 필수 점검).

swing_cases.csv.gz(지난 약 3년, 당일 +3~15% 상승·거래대금 100억 원 이상 종목 4만여 건을 다음 날 시가에 사서
손절 -5%·목표 손실 폭 2배·10거래일로 정리한 결과, 수수료·세금 0.23% 뺀 값)에서
오늘 후보와 비슷했던 경우의 성적을 보여 준다.

연구 결과: 차트·거래량만으로 고른 단기 후보는 어떤 유형도 평균이 플러스가 아니었다(전체 거래당 -0.54%).
그래서 플러스 여부로 거르지 않고, 앞 기간(2024~2025)과 뒤 기간(2026) 모두 전체보다 꾸준히 0.3%p 이상 나빴던
유형만 제외한다.
  제외 1) 최근 5거래일 +15% 이상 이미 오른 종목 중 코스닥이거나, 거래량 평소 4배 이상이거나, 고가 대비 밀려 끝난 경우
  제외 2) 코스닥 종목이 60거래일 최고가를 넘어선 날(돌파 추격)
제외 3) 아침 시그널에서 전날 같은 시장에서 오른 종목이 40% 미만인 날(6회, --breadth-check 를 주면 breadth.py 로 자동 확인, --breadth 퍼센트로 직접 줄 수 있음)
등급: 비슷한 사례 평균이 전체보다 0.2%p 이상 나으면 A, 비슷하면 B, 0.2%p 이상 나쁘면 C. 모두 참고용 상대 성적이다.

사용: python3 kr_stock/quant/similar_swing.py --chg 6.4 --volx 2.1 --high-ratio 99.1 --r5 8.0 --vs-hi60 97 --market K
     (--chg 오늘 등락률 %, --volx 오늘 거래량 ÷ 최근 20거래일 평균, --high-ratio 현재가 ÷ 당일 고가 × 100,
      --r5 최근 5거래일 누적 등락률 %(오늘 포함), --vs-hi60 현재가 ÷ 직전 60거래일 최고가 × 100, --market K 코스피 / Q 코스닥)
      --backtest 를 주면 제외 규칙의 과거 효과를 출력한다.
출력: 한 줄 요약 + JSON. 종료 코드 0 = PASS, 2 = FAIL
"""
import csv, gzip, json, os, statistics as S, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SPLIT = "20260101"


def arg(name, cast=float, default=None):
    return cast(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def load():
    rows = list(csv.DictReader(gzip.open(os.path.join(HERE, "swing_cases.csv.gz"), "rt")))
    for r in rows:
        for k in ("chg", "volx", "close_vs_high", "vs_hi60", "r5", "ret_5_2"):
            r[k] = float(r[k])
    return rows


def block_reason(chg, volx, hr, r5, hi60, mkt):
    if r5 >= 15 and (mkt == "Q" or volx >= 4 or hr < 98):
        return "최근 5거래일 동안 이미 15% 이상 오른 뒤라 과거 비슷한 경우의 성적이 특히 나빴습니다"
    if mkt == "Q" and hi60 is not None and hi60 >= 100:
        return "코스닥 종목이 최근 석 달 최고가를 넘어선 날 따라 산 경우 과거 성적이 특히 나빴습니다"
    return None


def band(x, cuts):
    for lo, hi in zip(cuts, cuts[1:]):
        if lo <= x < hi:
            return lo, hi
    return cuts[-2], cuts[-1]


def stat(xs):
    return {"n": len(xs), "win": round(sum(x > 0 for x in xs) / len(xs) * 100, 1), "avg": round(S.mean(xs), 2)} if xs else {"n": 0}


def backtest(rows):
    def br(r):
        return block_reason(r["chg"], r["volx"], r["close_vs_high"], r["r5"], r["vs_hi60"], r["mkt"])
    for label, f in (("앞 기간 2024~2025", lambda r: r["date"] < SPLIT), ("뒤 기간 2026", lambda r: r["date"] >= SPLIT), ("전체", lambda r: True)):
        sub = [r for r in rows if f(r)]
        p = [r["ret_5_2"] for r in sub if not br(r)]; b = [r["ret_5_2"] for r in sub if br(r)]
        print(f"{label}: 전체 {stat([r['ret_5_2'] for r in sub])} | 통과 {stat(p)} | 제외 {stat(b)}")


def main():
    rows = load()
    if "--backtest" in sys.argv:
        return backtest(rows)
    chg, volx, hr, r5 = arg("--chg"), arg("--volx"), arg("--high-ratio"), arg("--r5")
    hi60, mkt = arg("--vs-hi60"), arg("--market", str)
    if None in (chg, volx, hr, r5) or mkt not in ("K", "Q"):
        sys.exit(__doc__)
    base = S.mean(r["ret_5_2"] for r in rows)
    near = hr >= 98
    cb = band(chg, [-100, 3, 5, 8, 15, 100])
    pick = [r for r in rows if r["mkt"] == mkt and (r["close_vs_high"] >= 98) == near and cb[0] <= r["chg"] < cb[1]]
    basis = "같은 시장·상승률 구간·고가 근처 마감 여부"
    if len(pick) < 300:
        pick = [r for r in rows if r["mkt"] == mkt and (r["close_vs_high"] >= 98) == near]
        basis = "같은 시장·고가 근처 마감 여부"
    out = {"basis": basis, **stat([r["ret_5_2"] for r in pick]), "all_avg": round(base, 2)}
    d = out.get("avg", base) - base
    out["grade"] = "A" if d >= 0.2 else "C" if d <= -0.2 else "B"
    reason = block_reason(chg, volx, hr, r5, hi60, mkt)
    # 퀀트 연구실 6회(12/17 사용자 승인): 전날 같은 시장에서 오른 종목이 40% 미만이면 새 단기 후보를 내지 않는다.
    # 아침 시그널만 적용: --breadth-check(자동 확인) 또는 --breadth 퍼센트를 줄 때만 본다.
    bp = arg("--breadth")
    if bp is None and "--breadth-check" in sys.argv:
        try:
            import breadth as _b
            br = _b.breadth()
            bp = br.get(mkt, {}).get("pct")
            out["breadth_day"] = br.get("day")
        except Exception:
            bp = None
    if bp is None:
        if "--breadth-check" in sys.argv:
            out["breadth_note"] = "시장 폭 확인 못함(직접 확인: python3 kr_stock/quant/breadth.py)"
    else:
        out["breadth"] = bp
        if not reason and bp < 40:
            reason = f"전날 {'코스피' if mkt == 'K' else '코스닥'}에서 오른 종목이 {bp}%뿐인 약한 날이라 새 단기 후보를 쉼"
    out["result"] = "FAIL" if reason else "PASS"
    if reason:
        out["note"] = reason
    print(f"{out['result']} 등급 {out['grade']} · 과거 비슷한 사례 {out['n']:,}번 · 승률 {out.get('win')}% · 거래당 평균 {out.get('avg', 0):+.2f}% "
          f"(같은 방식 전체 평균 {base:+.2f}%, 손절 -5%·목표 2배·10거래일, 수수료·세금 뺀 값)" + (f" · {reason}" if reason else ""))
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(2 if reason else 0)


if __name__ == "__main__":
    main()
