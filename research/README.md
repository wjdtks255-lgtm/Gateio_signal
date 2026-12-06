# 전략 백테스트 도구

새 매매법을 실전에 넣기 전에 같은 종목·같은 기간·수수료 포함으로 비교하기 위한 스크립트들.
데이터(`research/data/`)는 저장소에 올리지 않는다 — 필요할 때 `fetch.py` 로 받는다.

```bash
# 저장소 루트에서 실행 (trades.csv 의 v5 이후 종목 목록을 사용)
python research/fetch.py 1h  2026-10-20 2026-12-04T09:00:00
python research/fetch.py 15m 2026-11-06 2026-12-04T09:00:00
python research/fetch.py 5m  2026-11-11 2026-12-04T09:00:00

python research/backtest.py 1h                 # ICT Sweep Pro (TradingView 지표 그대로 이식)
python research/combo.py loc=off useVol=1      # ICT + 거래량 1.2배 (현재 기록 모드 전략)
python research/ob_backtest.py htf=4h          # 오더블록 다중 시간대 (4H 자리 → 5M 몸통 BOS)
python research/crt.py ltf=15m htf=14400       # CRT + TBS (4H 범위 → 15M 확인)
```

옵션은 `키=값` 으로 바꾼다 (각 파일 상단 `DEFAULT` 참고). 수수료는 편도 0.05% (테이커).

## 결과 기록 (152종목 · 11/12~12/04 · 수수료 포함 · BTC -29% 하락장)

| 전략 | 건수 | 승률 | 합계 | 거래당 |
|---|---|---|---|---|
| 시그널 봇 v5+v6 (실제 가상 기록) | 471 | – | +45.6R | +0.10R |
| ICT 스윕 15M | 582 | 58% | +96.8R | +0.17R |
| ICT 스윕 1H | 149 | 60% | +40.4R | +0.27R |
| **ICT 스윕 1H + 거래량 1.2배 (기록 모드 채택)** | 85 | 68% | +43.8R | **+0.52R** |
| 오더블록 1H+4H → 5M | 2,071 | 35% | +105.9R | +0.05R |
| 오더블록 4H → 5M | 588 | 41% | +76.5R | +0.13R |
| CRT+TBS 일봉 → 1H | 256 | 25% | -95.8R | -0.37R |
| CRT+TBS 4H → 15M | 1,543 | 33% | -342.7R | -0.22R |

주의: 같은 데이터로 여러 조합을 비교해 고른 결과라 실전 성적은 이보다 낮다고 봐야 한다.
한 번의 하락장 구간뿐이므로, 채택 전에 기록 전용 모드(`ict_shadow.py`)로 새 데이터에서 다시 확인한다.
