"""자동매매 실거래 기록을 주간 자동 점검용으로 내보낸다.

auto_state.json 은 Actions 캐시에만 있으므로, 매일 한 번 이 파일을 만들어
워크플로 아티팩트(auto-review)로 올린다. 실거래 손익(USDT)과 잔고 기록을 포함한다
(사용자가 공개해도 된다고 함, 2026-12-06). API 키 등 비밀값은 상태 파일에 없다.
사용: python export_auto_review.py [출력=auto_review.json]

점검 세션 환경에서는 아티팩트 다운로드 주소(blob 저장소)가 막혀 있을 수 있어서,
같은 내용을 gzip+base64 로 job 로그에도 찍는다(AUTO_REVIEW_B64 BEGIN/END 사이).
로그는 gh api .../actions/jobs/{id}/logs 로 읽을 수 있다.
"""
import base64
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

KEEP = ("closed_at", "symbol", "direction", "reason", "entry", "exit", "leverage",
        "entry_time", "score", "tp1", "tp2", "r", "pnl")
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
        "equity_log": st.get("equity_log", []),
        "open": {s: {k: p.get(k) for k in OPEN_KEEP} for s, p in (st.get("positions") or {}).items()},
    }
    text = json.dumps(data, ensure_ascii=False, indent=1)
    out.write_text(text, encoding="utf-8")
    print(f"auto review: 종료 {len(data['history'])}건 · 보유 {len(data['open'])}개 → {out}")
    blob = base64.b64encode(gzip.compress(text.encode("utf-8"))).decode("ascii")
    print("AUTO_REVIEW_B64 BEGIN")
    for i in range(0, len(blob), 76):
        print(blob[i:i + 76])
    print("AUTO_REVIEW_B64 END")


if __name__ == "__main__":
    main()
