# AI 분석팀 데이터 형식 (team_version 1.3)

분석팀은 이 폴더에 결과만 씁니다. 텔레그램 발송과 주문은 각 앱이 합니다.
앱은 `https://raw.githubusercontent.com/wjdtks255-lgtm/Gateio_signal/main/team/<파일>` 로 읽습니다.

| 파일 | 내용 | 갱신 |
|---|---|---|
| `signals.json` | 진행 중 시그널 (코인 + 주식) | 코인 봇·주식 기록이 돌 때마다, 그리고 30분마다 |
| `scorecard.json` | AI 위원회 판정별·위원별 성적표 | 같음 |
| `editor.py` | 위 파일을 만드는 편집장 스크립트 | — |
| `history.py` | 코인 팀 등급 계산 (bot.py 시그널 카드와 같이 씀) | — |
| `kr_grade.py` | 주식 팀 등급과 실전 성적표 계산 | — |
| `grade_log.csv` | 시그널마다 처음 본 순간의 등급 기록 (채점용, 한 번 쓰면 안 고침) | 새 시그널이 보일 때 |
| `grader.py` | 채점관: 등급별 실제 성적 계산, 주간 리뷰 글 | — |

## signals.json

```json
{
 "team_version": "1.0",
 "generated_at": "2026-12-11T15:30:00+09:00",
 "grade_rule": {"A": ">= 70", "B": ">= 45", "C": "< 45", "crypto_score": "..."},
 "count": {"crypto": 8, "kr_stock": 2},
 "signals": [ ... ]
}
```

시그널 한 건 (두 시장 공통):

| 필드 | 설명 |
|---|---|
| `id` | 시그널 고유값 |
| `market` | `crypto` 또는 `kr_stock` |
| `symbol` | 코인 `BTC_USDT`, 주식 종목코드 `005930` |
| `name` | 표시용 이름 |
| `direction` | `long` / `short` |
| `grade` | `A` 우세 / `B` 보통 / `C` 불리, 표본 부족이나 미평가면 `null` |
| `score` | 0~100 규칙 점수 환산값 (참고용, 등급과 무관), 없으면 `null` |
| `entry` | 진입가 (코인은 숫자, 주식은 `[하단, 상단]`) |
| `stop` | 손절가 |
| `targets` | 목표가 목록 |
| `reasons` | 근거 목록 |
| `votes` | AI 위원회 결과 `{for, against, valid, verdict, avg_confidence}`, 없으면 `null` |
| `dissent` | 반론위원 의견 한 줄 |
| `status` | `active` 등 |
| `source` | 원본 파일 |
| `created_at` | 시그널 시각 (ISO 8601) |

코인에만 있는 필드: `grade_at_entry`(진입 순간 봇이 매긴 등급), `similar_cases`(`{n, win_rate, avg_r, basis}`), `rule_score`, `rule_score_max`, `members`(위원별 의견), `progress`, `strategy_version`.
주식에만 있는 필드: `grade_basis`(`backtest`·`backtest_pending`·`live_record`), `similar_cases`, `exchange`, `type`(swing·close·long), `last_price`, `report_url`.

## 지금 기준

- 코인 `grade`: 같은 전략 버전·방향·규칙 점수였던 과거 거래(`trades.csv` + `trades_audit.csv`)의 실제 결과로 정합니다.
  20건 이상일 때 평균 +0.20R 이상 A, 0R 이상 B, 0R 미만 C. 현재 버전 표본이 20건 미만이면 v5 이후를 합쳐서 보고(`basis`에 표시), 그래도 부족하면 `null`입니다.
  규칙 점수가 높다고 성과가 좋지 않아서(v6 점수 4 숏 평균 -0.02R, 점수 3 숏 +0.22R) 점수 대신 실제 결과를 씁니다.
- 같은 등급이 시그널 카드(`bot.py`)에도 표시되고, 슬롯의 `team` 필드에 저장됩니다.
- AI 위원회 의견은 `votes`에 기록만 하고 등급에는 넣지 않습니다.
- 주식 종가 베팅 `grade`: 시그널 당일 조건으로 퀀트 연구실 `similar.py`를 돌려, 통과하고 거래당 평균 +0.5% 이상이면 A, 0% 초과 B, 그 외 C.
  백테스트 데이터에 당일이 아직 없으면 `null`(`grade_basis: backtest_pending`)이고, 데이터가 갱신되면 다음 실행 때 채워집니다.
- 주식 단기·중장기 `grade`: 비교할 백테스트가 없어서 같은 유형 실전 종료 기록이 20건 이상일 때 거래당 평균 +1% 이상 A, 0% 이상 B, 미만 C. 그 전에는 `null`이고 `similar_cases`에 지금까지 기록이 들어갑니다.
- 주식 `score`는 쓰지 않습니다 (`null`).
- `scorecard.json`의 `kr_stock.by_type`: 유형별 실전 성적 (무효·미진입 제외, 왕복 비용 0.23% 반영, `avg_excess_pct`는 지수 대비 초과 수익).
- `generated_at`이 오래됐거나 파일이 깨졌으면, 앱은 팀 정보를 무시하고 기존 방식으로 동작해야 합니다.

## 채점 (scorecard.json `by_grade`)

`grade_log.csv`에 남은 "그때 매긴 등급"과 종료된 거래를 묶어 등급별 건수·승률·평균을 냅니다 (코인 R, 주식 비용 뺀 %).
등급 기능을 켠 2026-12-11 이후 시그널만 채점합니다. 과거 거래에 소급하면 기준을 만든 데이터로 다시 채점하는 셈이라 넣지 않습니다.
매주 월요일 주간 리뷰에 "AI팀 등급 채점" 메시지로 함께 올라갑니다.

## 형식을 바꿀 때

필드를 지우거나 뜻을 바꾸면 `team_version`을 올립니다. 필드 추가만 할 때는 그대로 둡니다.
