# 자비스 → 클로드 인수인계 (2026-12-16)

## 1. 배경

- 이슈 #140 "주식 현재가 갱신이 멈춤": 클로드 주간 토큰 소진으로 주식 현재가 갱신이 멈췄다.
- 원인 분석: 현재가 갱신 코드 자체는 AI 없이 GitHub Actions로 돌지만, GitHub 예약 실행(schedule)이 주식 워크플로에서는 거의 건너뛰어져 실제로는 클로드 브리핑 작업이 갱신을 깨워 왔다. 토큰이 소진되자 그 트리거가 사라진 것이다.
- 목적: 자주 도는 워크플로 완료 시점에 주식 갱신을 깨우는 workflow_run 트리거로 교체해, 토큰 소진 시에도 데이터 갱신이 멈추지 않게 한다.
- 자비스(Muse) GitHub 앱은 workflows 권한이 없어 `.github/workflows/` 파일을 수정할 수 없다. 그래서 설계와 파일 전문까지 준비해 이 브랜치(`jarvis/kr-stock-trigger`)에 인수인계 문서를 남긴다. 적용은 컴퓨터 클로드가 맡는다.

설계 요약:
- 트리거 원본: `Account Bot & Auto Trader` 완료 시점 (Dashboard가 이미 같은 방식으로 예약 누락을 우회 중)
- 가드: workflow_run으로 깨어난 경우에만 KST 평일 시간대 검사 (records 09~16시, market 07~16시). schedule과 workflow_dispatch는 기존대로 무조건 실행
- 과잉 실행 방지: 30분 버킷 캐시 마커, 같은 구간에서는 한 번만 갱신, 마커는 성공 뒤에만 저장해 실패 시 재시도
- 기존 concurrency 그룹 유지
- health_check.py의 KR 워크플로 멈춤 판정 활성화는 이번에 넣지 않는다. 주말·야간·월요일 아침 오탐 방지 조건과 함께 후속 과제로 다룬다.

## 2. 클로드가 할 일 (순서대로)

1. 이 브랜치(`jarvis/kr-stock-trigger`)에서 아래 3절의 두 워크플로 파일 전문을 그대로 적용한다.
   - `.github/workflows/kr_stock_records.yml`
   - `.github/workflows/kr_market.yml`
   - 적용 전 main의 현재 파일과 전문의 차이(diff)를 확인해, 의도한 변경(트리거·가드·마커) 외의 차이가 없는지 본다.
2. 이 브랜치로 PR을 생성한다. **main 직접 수정 금지.** PR 제목 예: "주식 현재가 갱신 트리거를 workflow_run으로 교체 (이슈 #140)".
3. **머지는 사용자 승인 후에만** 한다.
4. 머지 후 검증: 평일 장중에 주식 브랜치 갱신 커밋이 약 30분 간격으로 쌓이는지, 이슈 #140이 감시 점검에서 자동으로 닫히는지 확인한다. 닫히지 않으면 원인을 보고한다.
5. 롤백이 필요하면 이 PR을 되돌린다. 데이터 파일 형식 변경은 없다.

## 3. 워크플로 파일 전문 (복사 적용용)

### 3-1. .github/workflows/kr_stock_records.yml

```yaml
name: KR stock records

# 매매기록 페이지용 보조 데이터(현재가, 지수 비교값, 원문 리포트 링크)를 장중 30분마다 갱신
# signals.json 만 바꾸므로 텔레그램 발송(reports/**.md)은 일어나지 않는다
on:
  schedule:
    - cron: '22,52 0-7 * * 1-5'   # 한국시간 09:22 ~ 16:52 평일, 30분마다
  # 예약 실행은 GitHub 사정으로 자주 건너뛰어짐 → 자주 도는 자동매매 워크플로가
  # 끝날 때마다 깨우되, 아래 가드가 장중 시간대와 30분 간격을 검사한다.
  # (클로드 브리핑 작업이 깨워 주던 구조를 대체해 토큰 소진 시에도 갱신이 멈추지 않게 함)
  workflow_run:
    workflows: ["Account Bot & Auto Trader"]
    types: [completed]
  workflow_dispatch:

permissions:
  contents: write

concurrency:
  group: kr-stock-records
  cancel-in-progress: false

jobs:
  update:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    env:
      BRANCH: claude/stock-morning-briefing-signals-ev46gr
    steps:
      - id: guard
        run: |
          run=true
          if [ "${{ github.event_name }}" = "workflow_run" ]; then
            dow=$(TZ=Asia/Seoul date +%u)
            hour=$(TZ=Asia/Seoul date +%H)
            if [ "$dow" -gt 5 ] || [ "$hour" -lt 9 ] || [ "$hour" -gt 16 ]; then
              run=false
            fi
          fi
          echo "run=$run" >> "$GITHUB_OUTPUT"
          echo "bucket=$(( $(date +%s) / 1800 ))" >> "$GITHUB_OUTPUT"
      - id: seen
        if: steps.guard.outputs.run == 'true' && github.event_name == 'workflow_run'
        uses: actions/cache/restore@v4
        with:
          path: .kr_records_gate
          key: kr-records-gate-${{ steps.guard.outputs.bucket }}
          lookup-only: true
      - id: decide
        run: |
          if [ "${{ steps.guard.outputs.run }}" = "true" ] && [ "${{ steps.seen.outputs.cache-hit }}" != "true" ]; then
            echo "run=true" >> "$GITHUB_OUTPUT"
          else
            echo "run=false" >> "$GITHUB_OUTPUT"
          fi
      - if: steps.decide.outputs.run == 'true'
        uses: actions/checkout@v4
        with:
          ref: ${{ env.BRANCH }}
          fetch-depth: 0
      - if: steps.decide.outputs.run == 'true'
        uses: actions/setup-python@v5
        with:
          python-version: '3.10'
      - if: steps.decide.outputs.run == 'true'
        run: python3 kr_stock/update_records.py
      - name: Commit if changed
        if: steps.decide.outputs.run == 'true'
        run: |
          git diff --quiet kr_stock/signals.json kr_stock/reports_index.json && { echo "no change"; exit 0; }
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add kr_stock/signals.json kr_stock/reports_index.json
          git commit -q -m "Update KR stock records"
          for i in 1 2 3 4; do
            git pull -q --rebase origin "$BRANCH" && git push -q origin "HEAD:$BRANCH" && exit 0
            sleep $((i * 5))
          done
          exit 1
      - if: steps.decide.outputs.run == 'true' && github.event_name == 'workflow_run'
        run: echo ok > .kr_records_gate
      - if: steps.decide.outputs.run == 'true' && github.event_name == 'workflow_run'
        continue-on-error: true
        uses: actions/cache/save@v4
        with:
          path: .kr_records_gate
          key: kr-records-gate-${{ steps.guard.outputs.bucket }}
```

### 3-2. .github/workflows/kr_market.yml

```yaml
name: KR market strip

# 매매기록 페이지 '시장 한눈에' 띠(코스피·코스닥·나스닥·美 반도체·원/달러·美 10년 금리) 갱신
# market.json 만 바꾸므로 텔레그램 발송(reports/**.md)은 일어나지 않는다
on:
  schedule:
    - cron: '22 22 * * 1-5'        # 한국시간 화~토 07:22 (미국장 마감 반영)
    - cron: '22,52 23 * * 0-4'     # 한국시간 평일 08:22, 08:52
    - cron: '22,52 0-7 * * 1-5'    # 한국시간 평일 09:22 ~ 16:52, 30분마다
  # 예약 실행 누락 대비: 자주 도는 자동매매 워크플로 완료 시 깨우고 가드가 거른다
  workflow_run:
    workflows: ["Account Bot & Auto Trader"]
    types: [completed]
  workflow_dispatch:

permissions:
  contents: write

concurrency:
  group: kr-market
  cancel-in-progress: false

jobs:
  update:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    env:
      BRANCH: claude/stock-morning-briefing-signals-ev46gr
    steps:
      - id: guard
        run: |
          run=true
          if [ "${{ github.event_name }}" = "workflow_run" ]; then
            dow=$(TZ=Asia/Seoul date +%u)
            hour=$(TZ=Asia/Seoul date +%H)
            if [ "$dow" -gt 5 ] || [ "$hour" -lt 7 ] || [ "$hour" -gt 16 ]; then
              run=false
            fi
          fi
          echo "run=$run" >> "$GITHUB_OUTPUT"
          echo "bucket=$(( $(date +%s) / 1800 ))" >> "$GITHUB_OUTPUT"
      - id: seen
        if: steps.guard.outputs.run == 'true' && github.event_name == 'workflow_run'
        uses: actions/cache/restore@v4
        with:
          path: .kr_market_gate
          key: kr-market-gate-${{ steps.guard.outputs.bucket }}
          lookup-only: true
      - id: decide
        run: |
          if [ "${{ steps.guard.outputs.run }}" = "true" ] && [ "${{ steps.seen.outputs.cache-hit }}" != "true" ]; then
            echo "run=true" >> "$GITHUB_OUTPUT"
          else
            echo "run=false" >> "$GITHUB_OUTPUT"
          fi
      - if: steps.decide.outputs.run == 'true'
        uses: actions/checkout@v4
        with:
          ref: ${{ env.BRANCH }}
      - if: steps.decide.outputs.run == 'true'
        uses: actions/setup-python@v5
        with:
          python-version: '3.10'
      - if: steps.decide.outputs.run == 'true'
        run: python3 kr_stock/market_data.py
      - name: Commit if changed
        if: steps.decide.outputs.run == 'true'
        run: |
          git diff --quiet kr_stock/market.json && { echo "no change"; exit 0; }
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add kr_stock/market.json
          git commit -q -m "Update KR market strip [skip ci]"
          for i in 1 2 3 4; do
            git pull -q --rebase origin "$BRANCH" && git push -q origin "HEAD:$BRANCH" && exit 0
            sleep $((i * 5))
          done
          exit 1
      - if: steps.decide.outputs.run == 'true' && github.event_name == 'workflow_run'
        run: echo ok > .kr_market_gate
      - if: steps.decide.outputs.run == 'true' && github.event_name == 'workflow_run'
        continue-on-error: true
        uses: actions/cache/save@v4
        with:
          path: .kr_market_gate
          key: kr-market-gate-${{ steps.guard.outputs.bucket }}
```

## 4. main.yml 시크릿 전달 두 줄 (PR #141 관련)

PR #141(클로드·GPT 위원)은 `ai_committee.py`만 변경했고, workflows 권한 문제로 `.github/workflows/main.yml`의 봇 실행 단계 env에 아래 두 줄을 넣지 못했다. 이 줄이 없으면 키를 등록해도 위원은 동작하지 않는다(안전한 상태).

```yaml
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

- 위치: `main.yml`에서 봇을 실행하는 단계의 `env:` 블록 안, 기존 시크릿 전달 줄들과 같은 들여쓰기.
- 이 변경은 PR #141 브랜치(`jarvis/claude-gpt-voters`)에 추가하거나 별도 PR로 낸다. 머지는 사용자 승인 후.
- **API 키 등록은 사용자가 직접** GitHub 저장소 Settings → Secrets and variables → Actions에서 한다. 키 값을 코드, 문서, 채팅에 넣지 말 것.
- 키 발급 전 Anthropic·OpenAI 콘솔에서 월 지출 한도를 먼저 거는 순서를 사용자에게 안내할 것 (구독과 별개 과금).

## 5. PR #141 리뷰 시 확인할 점

PR #141: 클로드·GPT 위원 추가 (기본 비활성+기록 전용), 브랜치 `jarvis/claude-gpt-voters`, 변경 파일 `ai_committee.py` 1개.

- 기본 비활성인지: 유료 위원(`claude`, `gpt`)은 `AI_PAID_ENABLED`에 이름이 있을 때만 켜진다. `AI_DISABLED_VOTERS`(무료 위원 전용, 기본 `gptoss,deepseek`)를 어떻게 바꿔도 켜지지 않는다. (PR #148에서 변경)
- 기록 전용인지: `AI_SHADOW_VOTERS` 기본값 `claude,gpt`로, 켜도 판정·가중 다수결·평균 확신도에서 제외되고 기록과 성적표에만 쌓이며 메시지에 [기록 전용] 표시가 붙어야 한다.
- 유료 호출 상한: `AI_PAID_MAX_PER_RUN`(기본 20)이 동작하고, 키가 없으면 조용히 건너뛰는지.
- 기존 위원 동작과 기록 열 순서가 바뀌지 않았는지 (새 위원은 명단 맨 뒤).
- 모델 ID 기본값(`CLAUDE_MODEL`, `GPT_MODEL` 환경변수로 교체 가능)이 키 등록 시점 콘솔의 현재 모델과 맞는지. 실제 키 호출 테스트는 아직 안 됐으므로 첫 실행 로그로 응답 형식을 확인할 것.
- 기록 전용으로 켜는 방법: Variables에 `AI_PAID_ENABLED`를 `claude,gpt`(또는 하나만)로 등록하고, `main.yml` 봇 실행 단계 env에 아래 줄을 키 전달 두 줄(4절)과 함께 별도 PR로 추가한다. 이 줄이 없으면 변수를 등록해도 켜지지 않는다. 승격(판정 반영)은 성적표 비교 후 사용자 결정으로만 한다.
  ```yaml
          AI_PAID_ENABLED: ${{ vars.AI_PAID_ENABLED || '' }}
  ```
- GPT 모델을 바꿀 때: `GPT_MODEL`을 GPT-6 Astra 계열(6.3 Astra 포함)이나 6.1 Sol로 바꾸면 기본 추론 강도 `none`이 거부된다. `GPT_REASONING_EFFORT`도 그 모델이 받는 값(예: `low`)으로 맞춘다. 맞추지 않으면 코드가 거부를 감지해 파라미터 없이 한 번 재시도한다(로그에 경고).

## 원칙 (공통)

- 무료 우선, 유료 승격: 일상 운영은 무료 모델, 각 모델이 특히 뛰어난 일에만 유료·구독 토큰을 쓴다.
- AI는 기록과 검증부터, 진입 결정은 성적표로 증명된 뒤 사용자 승인으로만.
- 계좌 정보(잔고·포지션·체결·손익)는 조회·사용하지 않는다.
