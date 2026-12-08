# 국내 주식 브리핑·시그널

- `reports/YYYY-MM-DD/HHMM_종류.md` (종류: briefing, signal, intraday, alert, closing(종가 베팅), long(중장기), weekly): 모닝 브리핑, 장 전 시그널, 장중 점검, 조건 깨짐 알림이 한 파일씩 쌓입니다.
- `signals.json`: 시그널이 나간 뒤 아직 끝나지 않은 종목(진입가·손절가·목표가)과 정리된 종목 기록입니다. `type` 은 swing(단기, 10거래일)·close(종가 베팅, 다음 거래일 10시 이후 정리)·long(중장기, 60거래일)입니다.
- `send_telegram.py`: 리포트 마크다운을 텔레그램 메시지로 바꿔 보냅니다.
- `.github/workflows/kr_stock_telegram.yml`: `reports/`에 새 파일이 올라오면 텔레그램으로 자동 발송합니다.

## 텔레그램 설정 (GitHub Secrets)

| 이름 | 설명 |
|---|---|
| `KR_STOCK_TELEGRAM_TOKEN` | 주식 알림 전용 봇 토큰 (필수) |
| `KR_STOCK_TELEGRAM_CHAT_ID` | 받을 채팅·그룹·채널 ID (필수) |

두 값이 없으면 발송하지 않습니다. 코인 선물 봇(`GATE_*`)으로는 보내지 않습니다.

※ 정보 제공용이며 투자 권유가 아닙니다.

## 업데이트 기록·안내

- 기능이나 기준을 바꾸면 페이지 업데이트 내역에 기록합니다.
  - `updates.json`: 매매기록 페이지의 '업데이트 내역'에 표시됩니다. 맨 앞에 `{date, time, cat, title, items[]}` 항목을 추가합니다. cat 은 web·briefing·signal·intraday·weekly·rule·guide 중 하나 이상의 배열입니다.
  - 업데이트 안내는 텔레그램으로 보내지 않습니다(12/8 사용자 요청). `updates/` 폴더는 지난 안내문 보관용입니다.
