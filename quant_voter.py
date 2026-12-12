#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""퀀트 위원 — 봇 자신의 지난 거래로 배운 계산식이 '이 시그널이 이길 확률'을 낸다 (AI 위원회의 한 자리)

- 아이디어 출처: virattt/ai-hedge-fund 의 'LLM 애널리스트와 퀀트 모델을 같은 자리에 앉힌다'(MIT)
- 모델: 로지스틱 회귀 (외부 라이브러리 없이 순수 파이썬). 입력은 봇이 이미 계산한 숫자뿐:
  품질 점수, 1H RSI, 15M RSI, 1H ADX, 거래량 배수, 롱/숏, 코인 여부, 레버리지
- 스스로 성장: 실행할 때마다 trades.csv + trades_audit.csv 의 최신 종료 거래로 다시 배운다 (API 호출 없음)
- 12/12 기준 시험: 앞쪽 거래로 배우고 처음 보는 최근 거래에서 상위 절반 +0.03R / 하위 절반 -0.15R.
  한 번의 시험이라 우연일 수 있어 다른 위원처럼 참고·기록용으로만 쓴다.
"""
from __future__ import annotations

import csv
import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TRADES_FILE = Path("trades.csv")
AUDIT_FILE = Path("trades_audit.csv")
MIN_TRAIN = 100
FEATURES = ["score", "rsi_1h", "rsi_15m", "adx_1h", "volume_surge", "is_long", "is_coin", "leverage"]

_model: Optional[Dict[str, Any]] = None


def _row_features(score, rsi1h, rsi15, adx, vol, direction, category, leverage) -> List[float]:
    return [float(score), float(rsi1h), float(rsi15), float(adx), float(vol),
            1.0 if direction == "LONG" else 0.0, 1.0 if category == "코인" else 0.0, float(leverage)]


def load_training() -> Tuple[List[List[float]], List[int]]:
    """종료 거래 중 진입 당시 지표(감사 기록)가 있는 것만. trades.csv 는 열 수로 형식이 갈려서 직접 읽음."""
    if not TRADES_FILE.exists() or not AUDIT_FILE.exists():
        return [], []
    with AUDIT_FILE.open(newline="", encoding="utf-8") as f:
        audit = {(r["closed_at"], r["symbol"]): r for r in csv.DictReader(f)}
    X, y = [], []
    with TRADES_FILE.open(newline="", encoding="utf-8-sig") as f:
        for raw in csv.reader(f):
            if len(raw) < 15 or raw[0] == "closed_at":
                continue
            a = audit.get((raw[0], raw[1]))
            if not a:
                continue
            try:
                X.append(_row_features(a["score"], a["rsi_1h"], a["rsi_15m"], a["adx_1h"], a["volume_surge"],
                                       raw[2], raw[3], raw[4]))
                y.append(1 if float(raw[11]) > 0 else 0)
            except (KeyError, ValueError):
                continue
    return X, y


def train(X: List[List[float]], y: List[int], iters: int = 400, lr: float = 0.3, l2: float = 0.01) -> Dict[str, Any]:
    n, d = len(X), len(X[0])
    mean = [sum(r[j] for r in X) / n for j in range(d)]
    std = [math.sqrt(sum((r[j] - mean[j]) ** 2 for r in X) / n) or 1.0 for j in range(d)]
    Z = [[(r[j] - mean[j]) / std[j] for j in range(d)] for r in X]
    w, b = [0.0] * d, 0.0
    for _ in range(iters):
        gw, gb = [0.0] * d, 0.0
        for zi, yi in zip(Z, y):
            p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, b + sum(wj * zj for wj, zj in zip(w, zi))))))
            err = p - yi
            gb += err
            for j in range(d):
                gw[j] += err * zi[j]
        b -= lr * gb / n
        w = [wj - lr * (gj / n + l2 * wj) for wj, gj in zip(w, gw)]
    return {"w": w, "b": b, "mean": mean, "std": std, "base": sum(y) / n, "n": n}


def predict(model: Dict[str, Any], x: List[float]) -> float:
    z = model["b"] + sum(wj * (xj - m) / s for wj, xj, m, s in zip(model["w"], x, model["mean"], model["std"]))
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


def get_model() -> Optional[Dict[str, Any]]:
    """실행(프로세스)마다 한 번 최신 기록으로 다시 배움."""
    global _model
    if _model is None:
        X, y = load_training()
        if len(y) < MIN_TRAIN or len(set(y)) < 2:
            logging.info("퀀트 위원: 학습 거래 %d건으로 부족", len(y))
            _model = {}
        else:
            _model = train(X, y)
            logging.info("퀀트 위원: %d건으로 학습 (기본 승률 %.1f%%)", _model["n"], _model["base"] * 100)
    return _model or None


def vote(signal: Dict[str, Any]) -> Dict[str, Any]:
    """ai_committee 의 다른 위원과 같은 형식으로 답함."""
    model = get_model()
    if not model:
        return {"error": "학습 기록 부족"}
    try:
        x = _row_features(signal["rule_score"], signal["rsi_1h"], signal["rsi_15m"], signal["adx_1h"],
                          signal["volume_surge"], signal["direction"], signal["category"], signal.get("leverage", 0))
    except (KeyError, TypeError, ValueError):
        return {"error": "입력 부족"}
    p = predict(model, x)
    base = model["base"]
    decision = "ENTER" if p >= base else "SKIP"
    return {"decision": decision, "confidence": int(round(p * 100)),
            "reason": f"과거 {model['n']}건 학습: 이길 확률 {p * 100:.0f}% (평균 {base * 100:.0f}%)",
            "model": f"logistic-{model['n']}"}
