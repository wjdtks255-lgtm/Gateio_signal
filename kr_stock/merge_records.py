#!/usr/bin/env python3
"""signals.json 충돌 자동 해결 (git 병합 드라이버) — 12/18 주간 점검 4번 제안, 사용자 수락.

예약 작업의 커밋과 GitHub Actions 의 기록 갱신(kr_stock_records)이 같은 시각에 signals.json 을 바꾸면
`git pull --rebase` 가 충돌로 멈춰 발송이 빠질 수 있다. 이 드라이버는 두 쪽을 합친다.

규칙(어느 쪽 변경도 잃지 않게):
- active·closed 항목은 (code, signal_date, type) 으로 같은 종목을 찾는다.
- 한쪽이라도 closed 로 옮긴 항목은 closed 로 본다(정리는 되돌리지 않음). 두 쪽 모두 closed 면 alerts 가 더 많은 쪽.
- 두 쪽 모두 active 면 alerts 가 더 많은 쪽, 같으면 last_check 가 더 늦은 쪽.
- 한쪽에만 있는 항목은 그대로 넣는다(새 시그널).
- issues_sent 는 (date, time, title) 기준 합집합, 날짜·시각 순서.
- 그 밖의 최상위 값은 B(병합되어 들어오는 쪽)를 쓰고, 사전이면 A 에만 있는 키를 보탠다.
가격·진입 여부 같은 계산값은 다음 update_records.py 실행이 다시 맞춘다.

설정: .gitattributes 의 `kr_stock/signals.json merge=krrecords` 와
`git config merge.krrecords.driver "python3 kr_stock/merge_records.py %O %A %B"` (update_records.py 가 처음 실행될 때 자동으로 넣음).
사용: git 이 호출한다. %A 파일에 결과를 쓰고, 합칠 수 없으면 종료 코드 1(보통 충돌로 남음).
"""
import json, sys


def key(s):
    return (s.get("code"), s.get("signal_date"), s.get("type", "swing"))


def better(x, y):
    """같은 종목의 두 기록 중 더 진행된 쪽."""
    ax, ay = len(x.get("alerts") or []), len(y.get("alerts") or [])
    if ax != ay:
        return x if ax > ay else y
    return x if str(x.get("last_check") or "") >= str(y.get("last_check") or "") else y


def merge(a, b):
    out = dict(b)
    for k, v in a.items():
        if k not in out:
            out[k] = v
        elif isinstance(v, dict) and isinstance(out[k], dict):
            out[k] = {**v, **out[k]}
    act, clo = {}, {}
    order = []
    for side in (b, a):
        for s in side.get("closed", []) or []:
            k = key(s)
            clo[k] = better(clo[k], s) if k in clo else s
            if k not in order:
                order.append(k)
        for s in side.get("active", []) or []:
            k = key(s)
            act[k] = better(act[k], s) if k in act else s
            if k not in order:
                order.append(k)
    out["closed"] = [clo[k] for k in order if k in clo]
    out["active"] = [act[k] for k in order if k in act and k not in clo]
    seen, iss = set(), []
    for side in (a, b):
        for i in side.get("issues_sent", []) or []:
            t = (i.get("date"), i.get("time"), i.get("title"))
            if t not in seen:
                seen.add(t)
                iss.append(i)
    if iss or "issues_sent" in out:
        iss.sort(key=lambda i: (str(i.get("date")), str(i.get("time"))))
        out["issues_sent"] = iss
    return out


def main():
    _, pa, pb = sys.argv[1:4]
    try:
        a = json.load(open(pa, encoding="utf-8"))
        b = json.load(open(pb, encoding="utf-8"))
    except Exception as e:
        print(f"merge_records: 읽기 실패 {e}", file=sys.stderr)
        return 1
    with open(pa, "w", encoding="utf-8") as f:
        f.write(json.dumps(merge(a, b), ensure_ascii=False, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
