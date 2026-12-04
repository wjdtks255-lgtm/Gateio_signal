#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
리포트용 그래프 (텔레그램 사진 앨범으로 전송)
- 시그널 봇 가상 기록(trades.csv + trades_audit.csv, 전략 v5 이후)과 자동매매 실거래 기록으로 PNG 생성
- 그래프 생성·전송이 실패해도 봇 본체에는 영향이 없도록 공개 함수는 예외를 삼킴
"""

import collections
import json
import logging
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

import bot

MIN_VERSION = 5   # 이 전략 버전부터 그래프에 포함 (v5 → v6 비교)

BLUE, ORANGE, RED, GRAY, TXT = "#257de0", "#f47230", "#ec4647", "#9a9a9a", "#191919"


def _setup():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    try:
        import koreanize_matplotlib  # noqa: F401  (나눔고딕 등록 + 기본 글꼴 지정)
    except ImportError:
        from matplotlib import font_manager
        for path in ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                     "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
            if Path(path).exists():
                font_manager.fontManager.addfont(path)
                plt.rcParams["font.family"] = font_manager.FontProperties(fname=path).get_name()
                break
    plt.rcParams.update({"axes.unicode_minus": False, "font.size": 11, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": "#999", "axes.labelcolor": "#444",
                         "xtick.color": "#555", "ytick.color": "#555", "axes.grid": True,
                         "axes.axisbelow": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.8})
    return plt


def _signal_rows() -> List[Dict[str, Any]]:
    rows = []
    for r in bot.read_trade_csv():
        version = int(bot.safe_float(r.get("strategy_version")))
        if version < MIN_VERSION:
            continue
        try:
            rows.append({"t": datetime.fromisoformat(str(r["closed_at"])), "v": version,
                         "r": float(r["net_r"]), "dir": r.get("direction", ""), "cat": r.get("category", ""),
                         "score": bot.safe_float(r.get("score")), "adx": bot.safe_float(r.get("adx_1h")),
                         "vol": bot.safe_float(r.get("volume_surge")),
                         "rsi15": bot.safe_float(r.get("rsi_15m"), 50.0), "rsi1h": bot.safe_float(r.get("rsi_1h"), 50.0)})
        except (KeyError, ValueError):
            continue
    rows.sort(key=lambda d: d["t"])
    return rows


def make_charts(out_dir: Path, history: Optional[List[Dict[str, Any]]] = None,
                strict: Optional[Dict[str, float]] = None, kind: str = "signal") -> List[Path]:
    """PNG 파일 경로 목록을 돌려줌.
    kind="signal": 시그널 봇 가상 기록 그래프 (시그널 채널용)
    kind="auto"  : 자동매매 실거래 + 자동매매 기준 검증 그래프 (계좌방용)
    strict = 자동매매 기준 {"score","adx","vol"}."""
    plt = _setup()
    import matplotlib.dates as md
    strict = strict or {"score": 4, "adx": 22, "vol": 1.0}
    out: List[Path] = []
    if kind == "auto":
        _real_charts(plt, md, out_dir, history or [], out)
    rows = _signal_rows()
    if len(rows) < 2:
        return out
    def chasing(d):  # 자동매매와 같은 추격 진입 기준
        if d["dir"] == "LONG":
            return d["rsi15"] > strict.get("chase_long15", 62) or d["rsi1h"] > strict.get("chase_long1h", 64)
        return d["rsi15"] < strict.get("chase_short15", 38)

    def auto(d):
        need = strict.get("vol_coin", strict["vol"]) if d["cat"] == "코인" else strict["vol"]
        return (d["score"] >= strict["score"] and d["adx"] >= strict["adx"] and d["vol"] >= need
                and not chasing(d))
    versions = sorted({d["v"] for d in rows})
    starts = {v: min(d["t"] for d in rows if d["v"] == v) for v in versions}
    foot = f"기간 {rows[0]['t']:%m/%d}~{rows[-1]['t']:%m/%d} UTC · 시그널 봇 가상 기록 (R = 거래당 위험 1단위)"
    if kind == "auto":
        foot += (f" · 자동매매 기준: 점수{strict['score']:g}+ · ADX{strict['adx']:g}+ · "
                 f"거래량{strict['vol']:.1f}배+(코인 {strict.get('vol_coin', strict['vol']):.1f}배+) · 추격 제외")

    def finish(fig, name, title, note=None):
        fig.suptitle(title, x=0.02, ha="left", fontsize=15, color=TXT, fontweight="bold")
        fig.text(0.02, 0.01, note or foot, fontsize=8, color="#777")
        path = out_dir / name
        fig.savefig(path, dpi=150, facecolor="white")
        plt.close(fig)
        out.append(path)

    comp = versions[-2:]
    cols = [BLUE, ORANGE][:len(comp)] if len(comp) == 2 else [ORANGE]
    if kind == "auto":
        _filter_chart(plt, rows, comp, cols, auto, finish)
        return out

    # 1) 누적 손익 곡선
    fig, ax = plt.subplots(figsize=(9, 5.2))
    fig.subplots_adjust(top=0.86, bottom=0.14, left=0.08, right=0.90)
    for sel, col, lab in [(lambda d: True, BLUE, "시그널 봇 전체")]:
        xs, ys, c = [], [], 0.0
        for d in rows:
            if sel(d):
                c += d["r"]
                xs.append(d["t"])
                ys.append(c)
        if xs:
            ax.plot(xs, ys, color=col, lw=2, label=lab)
            ax.plot([xs[-1]], [ys[-1]], "o", color=col, ms=6, mec="white", mew=1.5)
            ax.annotate(f"{ys[-1]:+.1f}R", (xs[-1], ys[-1]), xytext=(8, 0), textcoords="offset points",
                        ha="left", va="center", fontsize=10, color=TXT)
    for v in versions[1:]:
        ax.axvline(starts[v], color=GRAY, ls="--", lw=1)
        ax.text(starts[v], ax.get_ylim()[1], f" v{v} 시작", color="#555", fontsize=10, va="top")
    ax.axhline(0, color="#bbb", lw=1)
    ax.set_ylabel("누적 손익 (R)")
    ax.xaxis.set_major_formatter(md.DateFormatter("%m/%d"))
    finish(fig, "1_cumulative.png", f"시그널 봇 누적 손익 (v{versions[0]} → v{versions[-1]})")

    # 2) 일별 손익
    daily: "collections.OrderedDict[str, float]" = collections.OrderedDict()
    for d in rows:
        key = d["t"].strftime("%Y-%m-%d")
        daily[key] = daily.get(key, 0.0) + d["r"]
    days, vals = list(daily), list(daily.values())
    fig, ax = plt.subplots(figsize=(9, 5.2))
    fig.subplots_adjust(top=0.86, bottom=0.16, left=0.08, right=0.97)
    ax.bar(range(len(days)), vals, color=[BLUE if v >= 0 else RED for v in vals], width=0.75,
           edgecolor="white", linewidth=1)
    ax.axhline(0, color="#888", lw=1)
    step = max(1, len(days) // 25)
    ax.set_xticks(range(0, len(days), step))
    ax.set_xticklabels([days[i][5:].replace("-", "/") for i in range(0, len(days), step)], rotation=60, fontsize=9)
    if len(versions) > 1:
        first = starts[versions[-1]].strftime("%Y-%m-%d")
        vi = next(i for i, x in enumerate(days) if x >= first)
        ax.axvspan(vi - 0.5, len(days) - 0.5, color="#f2f2f2", zorder=0)
        ax.text(vi - 0.4, max(vals + [1]) * 0.95, f"v{versions[-1]}", color="#555")
    for i, v in enumerate(vals):
        if abs(v) >= 10:
            ax.text(i, v + (0.6 if v > 0 else -0.6), f"{v:+.0f}", ha="center",
                    va="bottom" if v > 0 else "top", fontsize=8, color=TXT)
    ax.set_ylabel("하루 손익 합계 (R)")
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color=RED)],
              ["수익일", "손실일"], loc="upper right", frameon=False)
    finish(fig, "2_daily.png", "일별 손익")

    # 3) 롱·숏 / 자산별 (최근 두 버전 비교)
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 5.2), gridspec_kw={"width_ratios": [2, 3]})
    fig.subplots_adjust(top=0.80, bottom=0.14, left=0.08, right=0.98, wspace=0.3)
    for ax, key, order, names, ttl in [(a1, "dir", ["LONG", "SHORT"], ["롱", "숏"], "방향"),
                                       (a2, "cat", ["코인", "주식", "원자재"], ["코인", "주식", "원자재"], "자산")]:
        w = 0.8 / len(comp)
        for j, (v, col) in enumerate(zip(comp, cols)):
            ys = [sum(d["r"] for d in rows if d["v"] == v and d[key] == o) for o in order]
            xs = [i + (j - (len(comp) - 1) / 2) * w for i in range(len(order))]
            ax.bar(xs, ys, width=w - 0.04, color=col)
            for x, y in zip(xs, ys):
                ax.text(x, y + (1 if y >= 0 else -1), f"{y:+.0f}", ha="center",
                        va="bottom" if y >= 0 else "top", fontsize=9, color=TXT)
        ax.axhline(0, color="#888", lw=1)
        ax.set_xticks(range(len(order)))
        ax.set_xticklabels(names)
        ax.set_title(ttl, fontsize=12, color=TXT)
        ax.set_ylabel("합계 (R)")
    fig.legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in cols], [f"v{v}" for v in comp],
               loc="upper right", ncol=len(comp), frameon=False, bbox_to_anchor=(0.98, 0.93))
    finish(fig, "3_groups.png", "롱·숏 / 자산별 손익")

    return out


def _filter_chart(plt, rows, comp, cols, auto, finish) -> None:
    """시그널 봇 기록을 자동매매 기준으로 나눠 비교 (자동매매 필터가 효과 있는지)."""
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 5.2))
    fig.subplots_adjust(top=0.80, bottom=0.14, left=0.08, right=0.98, wspace=0.3)
    data = {}
    for v in comp:
        for ok in (True, False):
            rs = [d["r"] for d in rows if d["v"] == v and auto(d) == ok]
            data[(v, ok)] = (len(rs), sum(x > 0 for x in rs) / len(rs) * 100 if rs else 0.0,
                             sum(rs) / len(rs) if rs else 0.0)
    w = 0.8 / len(comp)
    for ax, idx, ylab, ttl in [(a1, 2, "거래당 평균 (R)", "거래당 평균 손익"), (a2, 1, "승률 (%)", "승률")]:
        for j, (v, col) in enumerate(zip(comp, cols)):
            ys = [data[(v, ok)][idx] for ok in (True, False)]
            xs = [i + (j - (len(comp) - 1) / 2) * w for i in range(2)]
            ax.bar(xs, ys, width=w - 0.04, color=col)
            for x, y, ok in zip(xs, ys, (True, False)):
                label = f"{y:+.2f}" if idx == 2 else f"{y:.0f}%"
                below = idx == 2 and y < 0
                ax.text(x, y + (-0.01 if below else 0.01 if idx == 2 else 1), f"{label}\n{data[(v, ok)][0]}건",
                        ha="center", va="top" if below else "bottom", fontsize=8.5, color=TXT)
        ax.set_xticks(range(2))
        ax.set_xticklabels(["자동매매 기준 통과", "미달"])
        ax.set_title(ttl, fontsize=12, color=TXT)
        ax.set_ylabel(ylab)
        ax.axhline(0, color="#888", lw=1)
    a2.axhline(50, color=GRAY, ls=":", lw=1)
    a2.set_ylim(0, 85)
    lo, hi = a1.get_ylim()
    a1.set_ylim(lo - 0.08, hi + 0.08)
    fig.legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in cols], [f"v{v}" for v in comp],
               loc="upper right", ncol=len(comp), frameon=False, bbox_to_anchor=(0.98, 0.93))
    finish(fig, "4_auto_filter.png", "자동매매 기준 검증: 시그널 중 기준 통과 vs 미달")


def _real_charts(plt, md, out_dir: Path, history: List[Dict[str, Any]], out: List[Path]) -> None:
    """자동매매 실거래 그래프: 누적 USDT, 일별 USDT, 롱/숏."""
    real = sorted([h for h in history if h.get("pnl") is not None], key=lambda h: h["closed_at"])
    if len(real) < 2:
        return
    note = "자동매매 실거래 · 게이트아이오 정산 기준 (수수료·펀딩비 포함) · 종료된 거래만"

    def finish(fig, name, title):
        fig.suptitle(title, x=0.02, ha="left", fontsize=15, color=TXT, fontweight="bold")
        fig.text(0.02, 0.01, note, fontsize=8, color="#777")
        path = out_dir / name
        fig.savefig(path, dpi=150, facecolor="white")
        plt.close(fig)
        out.append(path)

    # 1) 누적 실현손익
    fig, ax = plt.subplots(figsize=(9, 5.2))
    fig.subplots_adjust(top=0.86, bottom=0.14, left=0.09, right=0.90)
    xs, ys, c = [datetime.fromisoformat(real[0]["closed_at"])], [0.0], 0.0
    for h in real:
        c += h["pnl"]
        xs.append(datetime.fromisoformat(h["closed_at"]))
        ys.append(c)
    ax.step(xs, ys, where="post", color=ORANGE, lw=2)
    ax.plot(xs[1:], ys[1:], "o", color=ORANGE, ms=4)
    ax.plot([xs[-1]], [ys[-1]], "o", color=ORANGE, ms=6, mec="white", mew=1.5)
    ax.annotate(f"{ys[-1]:+.2f} USDT", (xs[-1], ys[-1]), xytext=(8, 0), textcoords="offset points",
                ha="left", va="center", fontsize=10, color=TXT)
    ax.axhline(0, color="#bbb", lw=1)
    ax.set_ylabel("누적 실현손익 (USDT)")
    locator = md.AutoDateLocator(minticks=3, maxticks=8)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(md.ConciseDateFormatter(locator))
    wins = sum(1 for h in real if h["pnl"] > 0)
    finish(fig, "1_real_cumulative.png", f"자동매매 누적 손익 ({len(real)}건 · 승률 {wins / len(real):.0%})")

    # 2) 일별 손익 (KST 기준 날짜)
    daily: "collections.OrderedDict[str, float]" = collections.OrderedDict()
    for h in real:
        key = (datetime.fromisoformat(h["closed_at"]) + timedelta(hours=9)).strftime("%m/%d")
        daily[key] = daily.get(key, 0.0) + h["pnl"]
    days, vals = list(daily), list(daily.values())
    fig, ax = plt.subplots(figsize=(9, 5.2))
    fig.subplots_adjust(top=0.86, bottom=0.16, left=0.09, right=0.97)
    ax.bar(range(len(days)), vals, color=[BLUE if v >= 0 else RED for v in vals],
           width=min(0.75, 0.15 * len(days) + 0.3), edgecolor="white", linewidth=1)
    ax.axhline(0, color="#888", lw=1)
    step = max(1, len(days) // 25)
    ax.set_xticks(range(0, len(days), step))
    ax.set_xticklabels([days[i] for i in range(0, len(days), step)], rotation=60 if len(days) > 10 else 0, fontsize=9)
    ax.set_xlim(-0.8, max(len(days), 4) - 0.2)
    span = max(abs(v) for v in vals) or 1
    for i, v in enumerate(vals):
        ax.text(i, v + span * (0.02 if v >= 0 else -0.02), f"{v:+.2f}", ha="center",
                va="bottom" if v >= 0 else "top", fontsize=8.5, color=TXT)
    ax.set_ylabel("하루 실현손익 (USDT)")
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color=RED)],
              ["수익일", "손실일"], loc="upper right", frameon=False)
    finish(fig, "2_real_daily.png", "자동매매 일별 손익 (한국시간)")

    # 3) 롱 / 숏
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 5.2))
    fig.subplots_adjust(top=0.84, bottom=0.14, left=0.09, right=0.98, wspace=0.3)
    groups = [("LONG", "롱"), ("SHORT", "숏")]
    stats = []
    for key, _ in groups:
        ps = [h["pnl"] for h in real if h.get("direction") == key]
        stats.append((len(ps), sum(ps), sum(p > 0 for p in ps) / len(ps) * 100 if ps else 0.0))
    for ax, idx, ylab, ttl in [(a1, 1, "합계 (USDT)", "실현손익 합계"), (a2, 2, "승률 (%)", "승률")]:
        ys = [st[idx] for st in stats]
        ax.bar(range(2), ys, width=0.55, color=[BLUE if (idx == 2 or y >= 0) else RED for y in ys])
        for i, (y, st) in enumerate(zip(ys, stats)):
            label = f"{y:+.2f}" if idx == 1 else f"{y:.0f}%"
            ax.text(i, y, f"{label}\n{st[0]}건", ha="center", va="top" if (idx == 1 and y < 0) else "bottom",
                    fontsize=9, color=TXT)
        ax.set_xticks(range(2))
        ax.set_xticklabels([g[1] for g in groups])
        ax.set_title(ttl, fontsize=12, color=TXT)
        ax.set_ylabel(ylab)
        ax.axhline(0, color="#888", lw=1)
    a2.axhline(50, color=GRAY, ls=":", lw=1)
    a2.set_ylim(0, 110)
    lo, hi = a1.get_ylim()
    pad = (hi - lo) * 0.15
    a1.set_ylim(lo - pad, hi + pad)
    finish(fig, "3_real_side.png", "자동매매 롱 / 숏 성적")


def send_album(token: str, chat_id: str, paths: List[Path], caption: str = "") -> bool:
    """사진 여러 장을 한 묶음(앨범)으로 전송."""
    if not token or not chat_id or not paths:
        return False
    media, files = [], {}
    for i, path in enumerate(paths[:10]):
        item = {"type": "photo", "media": f"attach://p{i}"}
        if i == 0 and caption:
            item["caption"] = caption
        media.append(item)
        files[f"p{i}"] = (path.name, path.read_bytes(), "image/png")
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMediaGroup",
                          data={"chat_id": chat_id, "media": json.dumps(media)}, files=files, timeout=60)
        data = r.json() if r.content else {}
        if not data.get("ok"):
            logging.error("telegram album failed (%s): %s", r.status_code, data.get("description"))
            return False
        return True
    except (requests.RequestException, ValueError) as exc:
        logging.error("telegram album failed: %s", type(exc).__name__)
        return False


def send_report_charts(token: str, chat_id: str, history: Optional[List[Dict[str, Any]]] = None,
                       strict: Optional[Dict[str, float]] = None, kind: str = "signal") -> bool:
    """그래프를 만들어 전송. 어떤 오류가 나도 False 만 돌려줌."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            paths = make_charts(Path(tmp), history, strict, kind)
            caption = "📈 자동매매 성적 그래프" if kind == "auto" else "📈 시그널 봇 성적 그래프"
            return send_album(token, chat_id, paths, caption)
    except Exception:
        logging.exception("report charts failed")
        return False
