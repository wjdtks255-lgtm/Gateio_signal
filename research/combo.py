"""통합 전략: ICT 스윕(1H 신호) + 4H 살아있는 오더블록 위치 필터 (+선택: 거래량).
롱: 1H 저점 스윕 → 구조돌파/변위 확인, 단 스윕 꼬리가 4H 강세 오더블록(빈칸 남은) 근처여야 함.
사용: python combo.py [loc=near|in|off] [pad=0.5] [ict 키=값 ...]
"""
import bisect, json, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
import bot  # noqa: E402
import backtest as bt  # noqa: E402
import ob_backtest as ob  # noqa: E402


def zone_index(c1):
    """4H 존 목록 + 각 존의 소멸 시각(1H 종가가 존 반대편으로 마감 또는 7일)."""
    p = dict(ob.DEFAULT)
    zs = ob.zones(ob.agg4h(c1), 14400, p)
    closes_t = [x[0] + 3600 for x in c1]
    closes = [x[4] for x in c1]
    out = []
    for avail, d, lo, hi, a in zs:
        end = avail + 7 * 86400
        k = bisect.bisect_left(closes_t, avail)
        while k < len(closes_t) and closes_t[k] < end:
            if (d == 1 and closes[k] < lo) or (d == -1 and closes[k] > hi):
                end = closes_t[k]
                break
            k += 1
        out.append((avail, end, d, lo, hi))
    return out


def main():
    loc, pad = "near", 0.5
    args = []
    for kv in sys.argv[1:]:
        k, v = kv.split("=")
        if k == "loc":
            loc = v
        elif k == "pad":
            pad = float(v)
        else:
            args.append(kv)
    p = dict(bt.DEFAULT)
    for kv in args:
        k, v = kv.split("=")
        dv = bt.DEFAULT[k]
        p[k] = (v in ("1", "True", "true")) if isinstance(dv, bool) else type(dv)(v)
    start = int(datetime(2026, 11, 12, tzinfo=timezone.utc).timestamp())
    v6 = int(datetime(2026, 11, 30, 18, tzinfo=timezone.utc).timestamp())
    allt = []
    for f in sorted((bt.DATA / "1h").glob("*.json")):
        c1 = json.loads(f.read_text())
        if len(c1) < 300:
            continue
        zs = zone_index(c1)

        def filt(t, d, ref, atr, zs=zs):
            if loc == "off":
                return True
            now = t + 3600
            for avail, end, zd, lo, hi in zs:
                if zd != d or not (avail <= now < end):
                    continue
                m = pad * atr if loc == "near" else 0.0
                if lo - m <= ref <= hi + m:
                    return True
            return False

        for tr in bt.run(c1, p, start, filt):
            tr["sym"] = f.stem; tr["cat"] = bot.get_asset_category(f.stem)
            allt.append(tr)
    print(f"[통합 1H] loc={loc} pad={pad} " + " ".join(args))
    bt.summarize("전체 (11/12~12/04)", allt)
    bt.summarize(" v5 기간 (~11/30)", [x for x in allt if x["t"] < v6])
    bt.summarize(" v6 기간 (11/30~)", [x for x in allt if x["t"] >= v6])
    for c_ in ("코인", "주식", "원자재"):
        bt.summarize(f" {c_}", [x for x in allt if x["cat"] == c_])
    bt.summarize(" 롱", [x for x in allt if x["dir"] == 1])
    bt.summarize(" 숏", [x for x in allt if x["dir"] == -1])
    gross = sum(x["gross"] for x in allt)
    print(f" 수수료 전 {gross:+.1f}R / 수수료 {gross - sum(x['r'] for x in allt):.1f}R")


if __name__ == "__main__":
    main()
