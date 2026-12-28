"""국내 주식 브리핑·시그널 리포트(마크다운)를 텔레그램으로 보낸다.

사용법: python kr_stock/send_telegram.py 파일1.md [파일2.md ...]

환경변수
  KR_STOCK_TELEGRAM_TOKEN / KR_STOCK_TELEGRAM_CHAT_ID  (주식 전용, 필수)
  코인 선물 봇(GATE_*)으로는 절대 보내지 않는다. 값이 없으면 발송하지 않고 종료한다.
"""
import html
import os
import re
import sys
import time

import requests

LIMIT = 3800  # 텔레그램 한 메시지 최대 4096자, 태그 여유분 확보

TOKEN = os.getenv("KR_STOCK_TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.getenv("KR_STOCK_TELEGRAM_CHAT_ID", "").strip()

LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
BOLD = re.compile(r"\*\*(.+?)\*\*")
CODE = re.compile(r"`([^`]+)`")


def inline(text: str) -> str:
    """한 줄의 마크다운 인라인 문법을 텔레그램 HTML로 바꾼다."""
    out, pos = [], 0
    for m in LINK.finditer(text):
        out.append(_fmt(text[pos:m.start()]))
        out.append(f'<a href="{html.escape(m.group(2), quote=True)}">{_fmt(m.group(1))}</a>')
        pos = m.end()
    out.append(_fmt(text[pos:]))
    return "".join(out)


def _fmt(s: str) -> str:
    s = html.escape(s, quote=False)
    s = BOLD.sub(r"<b>\1</b>", s)
    s = CODE.sub(r"<code>\1</code>", s)
    return s


def to_html(md: str) -> str:
    lines = []
    for raw in md.splitlines():
        line = raw.rstrip()
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if re.fullmatch(r"-{3,}|\*{3,}", stripped):
            lines.append("──────────")
        elif m := re.match(r"#{1,6}\s+(.*)", stripped):
            lines.append(f"<b>{inline(m.group(1))}</b>")
        elif stripped.startswith(">"):
            lines.append(f"▎{inline(stripped.lstrip('> ').strip())}")
        elif m := re.match(r"[-*]\s+(.*)", stripped):
            bullet = "  ◦ " if indent >= 2 else "• "
            lines.append(bullet + inline(m.group(1)))
        else:
            lines.append(inline(stripped))
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def chunks(text: str):
    """문단 경계에서 나눠 한 메시지 길이를 넘지 않게 한다."""
    buf = ""
    for para in text.split("\n\n"):
        piece = para if not buf else "\n\n" + para
        if len(buf) + len(piece) <= LIMIT:
            buf += piece
            continue
        if buf:
            yield buf
        while len(para) > LIMIT:
            cut = para.rfind("\n", 0, LIMIT)
            cut = cut if cut > 0 else LIMIT
            yield para[:cut]
            para = para[cut:].lstrip("\n")
        buf = para
    if buf:
        yield buf


def send(text: str) -> None:
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    for part in chunks(text):
        payload = {"chat_id": CHAT_ID, "text": part, "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        r = requests.post(url, json=payload, timeout=20)
        if r.status_code != 200:
            # HTML 해석 실패 시 태그를 지우고 일반 텍스트로 다시 보낸다.
            payload.pop("parse_mode")
            payload["text"] = html.unescape(re.sub(r"<[^>]+>", "", part))
            r = requests.post(url, json=payload, timeout=20)
        r.raise_for_status()
        time.sleep(1)


KIND_LABEL = {"briefing": "모닝 브리핑", "signal": "장 전 시그널", "intraday": "장중 점검",
              "alert": "조건 깨짐 알림", "closing": "종가 베팅", "long": "중장기", "weekly": "주간"}


def header_for(path: str) -> str:
    """reports/YYYY-MM-DD/HHMM_종류.md 경로에서 [주식] 제목과 기준 시각을 만든다."""
    parts = path.replace("\\", "/").split("/")
    name = parts[-1].rsplit(".", 1)[0]
    date = parts[-2] if len(parts) >= 2 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parts[-2]) else ""
    m = re.match(r"(\d{2})(\d{2})_(\w+)", name)
    if m:
        label = KIND_LABEL.get(m.group(3), m.group(3))
        when = f"{date} {m.group(1)}:{m.group(2)}" if date else f"{m.group(1)}:{m.group(2)}"
        return f"<b>[주식] {label}</b> <i>기준 {when} KST</i>\n\n"
    return "<b>[주식] 리포트</b>\n\n"


def main(paths):
    if not TOKEN or not CHAT_ID:
        print("KR_STOCK_TELEGRAM_TOKEN / KR_STOCK_TELEGRAM_CHAT_ID 가 없어 발송하지 않습니다.")
        return
    for p in paths:
        with open(p, encoding="utf-8") as f:
            send(header_for(p) + to_html(f.read()))
        print(f"sent: {p}")


if __name__ == "__main__":
    main(sys.argv[1:])
