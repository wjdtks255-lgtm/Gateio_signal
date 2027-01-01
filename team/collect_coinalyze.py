#!/usr/bin/env python3
"""Coinalyze 청산·미결제약정·펀딩비·롱숏비율 수집 (기록 전용).

섀도와 같은 코인 12심볼(바이낸스 USDT 무기한)의 1시간 값을 하루 한 번 받아
team/coinalyze/YYYY-MM.csv (UTC 월별)에 쌓는다. 시그널·주문·알림·매매 규칙에 쓰지 않는다.
데이터 출처: Coinalyze (https://coinalyze.net)

- 매번 최근 3일을 다시 받아 (시각, 심볼)로 중복을 없앤다. 하루 이틀 빠져도 메워진다.
- 아직 끝나지 않은 시간 봉은 저장하지 않는다.
- t_utc 는 구간의 시작 시각이다. 값은 구간이 끝나야 알 수 있으므로 백테스트에서는
  t_utc + 1시간 이후에만 쓴다 (미래 정보 누수 방지).
- 빈 칸은 API 가 값을 주지 않은 것이다. 0 으로 간주하지 않는다.
- 실패하면 30분 간격으로 하루 최대 3번까지 시도한다.

    COINALYZE_API_KEY=... python3 team/collect_coinalyze.py [--force] [--dry-run]

표준 라이브러리만 사용. 키는 환경변수로 받아 요청 헤더로만 보내고 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from strategy_shadow import COINS_A, COINS_B

# 수집 범위는 기존 코호트 A/B로 고정한다(섀도 코호트 C 확대와 분리).
COINS = COINS_A + COINS_B

UTC = timezone.utc
OUT_DIR = Path(__file__).resolve().parent / "coinalyze"
STATE_FILE = OUT_DIR / "state.json"
API = "https://api.coinalyze.net/v1/"
EXCHANGE = "A"         # Coinalyze 거래소 코드: 바이낸스
LOOKBACK_HOURS = 72
MAX_ATTEMPTS = 3       # 하루 최대 시도 (실패 알림 폭주 방지)
RETRY_GAP_MIN = 30
CALLS_PER_MIN = 40     # 무료 한도. 요청 하나가 심볼 수만큼 호출로 계산된다
# API 경로, 추가 인자, {응답 필드: 저장할 열}
ENDPOINTS: List[Tuple[str, Dict[str, str], Dict[str, str]]] = [
    ("liquidation-history", {"convert_to_usd": "true"}, {"l": "liq_long_usd", "s": "liq_short_usd"}),
    ("open-interest-history", {"convert_to_usd": "true"}, {"c": "oi_close_usd"}),
    ("funding-rate-history", {}, {"c": "funding_close_pct"}),
    ("long-short-ratio-history", {}, {"r": "ls_ratio", "l": "long_pct", "s": "short_pct"}),
]
FIELDS = ["t_utc", "symbol"] + [c for _, _, m in ENDPOINTS for c in m.values()]
Rows = Dict[Tuple[str, str], Dict[str, str]]


class ApiError(Exception):
    """키가 들어가지 않은 안전한 오류 설명만 담는다."""


class Client:
    def __init__(self, key: str) -> None:
        self.key = key
        self.calls: List[Tuple[float, int]] = []

    def _throttle(self, cost: int) -> None:
        while True:
            now = time.monotonic()
            self.calls = [(t, c) for t, c in self.calls if now - t < 61]
            if not self.calls or sum(c for _, c in self.calls) + cost <= CALLS_PER_MIN:
                return
            time.sleep(max(0.1, 61 - (now - self.calls[0][0])))

    def get(self, path: str, params: Dict[str, str], cost: int) -> Any:
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, headers={"api_key": self.key, "User-Agent": "Mozilla/5.0"})
        err = ""
        for i in range(3):
            self._throttle(cost)
            self.calls.append((time.monotonic(), cost))
            wait = 3.0 * (i + 1)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                err = f"HTTP {e.code}"
                if e.code == 429:
                    try:
                        wait = min(65.0, float(e.headers.get("Retry-After") or 60) + 1)
                    except ValueError:
                        wait = 61.0
                elif e.code < 500:
                    break
            except Exception as e:  # 네트워크·형식 오류. 종류만 남긴다
                err = type(e).__name__
            if i < 2:
                time.sleep(wait)
        raise ApiError(f"{path} {err}")


def resolve_symbols(client: Client) -> Dict[str, str]:
    """Coinalyze 심볼 → 저장소 심볼(BTC_USDT 형식)."""
    want = {c.split("_")[0]: c for c in COINS}
    out: Dict[str, str] = {}
    markets = client.get("future-markets", {}, 1)
    if not isinstance(markets, list):
        raise ApiError("future-markets 형식 오류")
    for m in markets:
        if (m.get("exchange") == EXCHANGE and m.get("is_perpetual")
                and m.get("quote_asset") == "USDT" and m.get("base_asset") in want):
            out[m["symbol"]] = want[m["base_asset"]]
    return out


def merge(rows: Rows, data: Any, names: Dict[str, str], cols: Dict[str, str],
          start: int, end: int) -> int:
    """[start, end) 구간의 값만 합친다. 받은 값의 개수를 돌려준다."""
    n = 0
    for item in data if isinstance(data, list) else []:
        sym = names.get(item.get("symbol"))
        if not sym:
            continue
        for h in item.get("history") or []:
            t = int(h.get("t", 0))
            if not start <= t < end:
                continue
            key = (datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%MZ"), sym)
            row = rows.setdefault(key, {**dict.fromkeys(FIELDS, ""), "t_utc": key[0], "symbol": sym})
            for src, col in cols.items():
                if h.get(src) is not None:
                    row[col] = format(float(h[src]), ".10g")
                    n += 1
    return n


def month_files(start: int, end: int) -> List[Path]:
    months = {datetime.fromtimestamp(t, UTC).strftime("%Y-%m") for t in (start, end - 1)}
    return [OUT_DIR / f"{m}.csv" for m in sorted(months)]


def load_rows(files: List[Path]) -> Rows:
    rows: Rows = {}
    for p in files:
        if p.exists():
            with p.open(encoding="utf-8", newline="") as f:
                rows.update({(r["t_utc"], r["symbol"]): r for r in csv.DictReader(f)})
    return rows


def save(files: List[Path], rows: Rows, state: Dict[str, Any]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    order = {c: i for i, c in enumerate(COINS)}
    for p in files:
        part = [r for k, r in rows.items() if k[0].startswith(p.stem)]
        if not part:
            continue
        with p.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, FIELDS, lineterminator="\n")
            w.writeheader()
            w.writerows(sorted(part, key=lambda r: (r["t_utc"], order.get(r["symbol"], 99))))
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8", newline="\n")


def should_run(state: Dict[str, Any], now: datetime) -> bool:
    today = now.strftime("%Y-%m-%d")
    if state.get("last_success") == today:
        print("오늘(UTC) 이미 수집함")
        return False
    if state.get("attempt_date") == today:
        if state.get("attempts", 0) >= MAX_ATTEMPTS:
            print("오늘 시도 횟수를 다 씀")
            return False
        if now - datetime.fromisoformat(state["last_attempt"]) < timedelta(minutes=RETRY_GAP_MIN):
            print("재시도 간격 대기 중")
            return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="오늘 이미 수집했어도 다시 실행")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않음")
    args = ap.parse_args()
    key = os.getenv("COINALYZE_API_KEY", "").strip()
    if not key:
        print("COINALYZE_API_KEY 없음: 건너뜀")
        return 0
    now = datetime.now(UTC).replace(microsecond=0)
    today = now.strftime("%Y-%m-%d")
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not args.force and not should_run(state, now):
        return 0

    end = int(now.timestamp()) // 3600 * 3600   # 진행 중인 시간의 시작 = 저장 구간의 끝(미포함)
    start = end - LOOKBACK_HOURS * 3600
    files = month_files(start, end)
    rows = load_rows(files)
    before = len(rows)
    errors: List[str] = []
    client = Client(key)
    try:
        names = resolve_symbols(client)
        absent = sorted(set(COINS) - set(names.values()))
        if absent:
            print("::warning::Coinalyze 에 없는 심볼: " + ", ".join(absent))
        if not names:
            raise ApiError("수집할 심볼을 찾지 못함")
        for path, extra, cols in ENDPOINTS:
            try:  # 하나가 실패해도 나머지는 저장한다
                data = client.get(path, {"symbols": ",".join(names), "interval": "1hour",
                                         "from": str(start), "to": str(end - 1), **extra}, len(names))
                n = merge(rows, data, names, cols, start, end)
                print(f"{path}: 값 {n}개")
                if n == 0:
                    errors.append(f"{path} 빈 응답")
            except ApiError as e:
                errors.append(str(e))
    except ApiError as e:
        errors.append(str(e))

    state["attempts"] = state.get("attempts", 0) + 1 if state.get("attempt_date") == today else 1
    state["attempt_date"], state["last_attempt"] = today, now.isoformat()
    state["last_error"] = "; ".join(errors)
    if not errors:
        state["last_success"] = today
    print(f"새 행 {len(rows) - before}개")
    if not args.dry_run:
        save(files, rows, state)
    if errors:
        print("::warning::Coinalyze 수집 실패: " + state["last_error"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
