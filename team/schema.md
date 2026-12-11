# AI 분석팀 데이터 형식 (team_version 1.0)

분석팀은 이 폴더에 결과만 씁니다. 텔레그램 발송과 주문은 각 앱이 합니다.
앱은 `https://raw.githubusercontent.com/wjdtks255-lgtm/Gateio_signal/main/team/<파일>` 로 읽습니다.

| 파일 | 내용 | 갱신 |
|---|---|---|
| `signals.json` | 진행 중 시그널 (코인 + 주식) | 코인 봇·주식 기록이 돌 때마다, 그리고 30분마다 |
| `scorecard.json` | AI 위원회 판정별·위원별 성적표 | 같음 |
| `editor.py` | 위 파일을 만드는 편집장 스크립트 | — |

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
| `grade` | `A` / `B` / `C`, 아직 평가 안 했으면 `null` |
| `score` | 0~100 팀 점수, 없으면 `null` |
| `entry` | 진입가 (코인은 숫자, 주식은 `[하단, 상단]`) |
| `stop` | 손절가 |
| `targets` | 목표가 목록 |
| `reasons` | 근거 목록 |
| `votes` | AI 위원회 결과 `{for, against, valid, verdict, avg_confidence}`, 없으면 `null` |
| `dissent` | 반론위원 의견 한 줄 |
| `status` | `active` 등 |
| `source` | 원본 파일 |
| `created_at` | 시그널 시각 (ISO 8601) |

코인에만 있는 필드: `rule_score`, `rule_score_max`, `members`(위원별 의견), `progress`, `strategy_version`.
주식에만 있는 필드: `exchange`, `type`(swing·close·long), `last_price`, `report_url`.

## 지금 기준 (1단계)

- 코인 `score` = 봇 규칙 점수(0~6)를 100점으로 환산. AI 의견은 `votes`에 기록만 하고 점수에는 넣지 않습니다.
  `scorecard.json`에서 AI 찬성 거래가 반대 거래보다 나은 게 확인되면 가중치를 줍니다.
- 주식 `grade`·`score`는 아직 `null`입니다 (3단계에서 붙임).
- `generated_at`이 오래됐거나 파일이 깨졌으면, 앱은 팀 정보를 무시하고 기존 방식으로 동작해야 합니다.

## 형식을 바꿀 때

필드를 지우거나 뜻을 바꾸면 `team_version`을 올립니다. 필드 추가만 할 때는 그대로 둡니다.
