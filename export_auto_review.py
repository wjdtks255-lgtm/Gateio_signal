"""자동매매 실거래 기록을 주간 자동 점검용으로 내보낸다 (금액 정보 없이 R 배수만).

auto_state.json 은 잔고 노출을 막으려고 Actions 캐시에만 있으므로,
매일 한 번 이 파일을 만들어 워크플로 아티팩트(auto-review)로 올린다.
USDT 손익·잔고·증거금·수량은 넣지 않는다.
사용: python export_auto_review.py [출력=auto_review.json]
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

KEEP = ("closed_at", "symbol", "direction", "reason", "entry", "exit", "leverage",
        "entry_time", "score", "tp1", "tp2", "r")
OPEN_KEEP = ("direction", "entry_price", "entry_time", "stop", "tp1", "tp2", "tp3",
             "tp1_reached", "tp2_reached", "score", "leverage")


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "auto_review.json")
    try:
        st = json.loads(Path("auto_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    data = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "trade_count": st.get("trade_count", 0),
        "brake": {k: v for k, v in (st.get("brake") or {}).items() if k in ("level", "since", "avg_r")},
        "history": [{k: h.get(k) for k in KEEP} for h in st.get("history", [])],
        "open": {s: {k: p.get(k) for k in OPEN_KEEP} for s, p in (st.get("positions") or {}).items()},
    }
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"auto review: 종료 {len(data['history'])}건 · 보유 {len(data['open'])}개 → {out}")


if __name__ == "__main__":
    main()
