"""
시장 체제(Regime) 판단 엔진
---------------------------
단순 점수 합산이 아닌, 규칙 기반 3단계 체제:
  RISK_ON → CAUTION → RISK_OFF (우선순위: RISK_OFF > CAUTION > RISK_ON)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import config
from data_fetcher import IndicatorSnapshot, MarketData


@dataclass
class RegimeResult:
    regime: str  # RISK_ON | CAUTION | RISK_OFF
    triggers: list[str] = field(default_factory=list)       # 체제 결정에 쓰인 조건
    risk_on_score: int = 0
    caution_score: int = 0
    interpretation: str = ""
    action_guide: list[str] = field(default_factory=list)


def _is_valid_rate(val: float) -> bool:
    return val is not None and not (isinstance(val, float) and math.isnan(val))


# ---------------------------------------------------------------------------
# 개별 조건 평가
# ---------------------------------------------------------------------------

def _risk_off_triggers(data: MarketData) -> list[str]:
    """RISK_OFF: 하나라도 충족 시."""
    t: list[str] = []
    u = data.us10y
    r = data.real_rate
    d = data.dxy
    s = data.sox
    n = data.nvda

    if u.value > config.US10Y_RISK_OFF_MIN:
        t.append(f"미국10년물 {u.value:.2f}% (> {config.US10Y_RISK_OFF_MIN})")

    if _is_valid_rate(r.value) and r.value > config.REAL_RATE_RISK_OFF_MIN:
        t.append(f"실질금리 {r.value:.2f}% (> {config.REAL_RATE_RISK_OFF_MIN})")

    if d.value > config.DXY_RISK_OFF_MIN:
        t.append(f"DXY {d.value:.2f} (> {config.DXY_RISK_OFF_MIN})")

    if s.above_ma_long is False:
        t.append("SOX 60일선 하회")

    # NVDA 급락 + 추세 훼손
    ret = n.extra.get("return_nd")
    trend_ok = n.extra.get("trend_positive", n.above_ma_short)
    crash = ret is not None and ret <= config.NVDA_CRASH_PCT
    trend_broken = trend_ok is False or n.above_ma_short is False
    if crash and trend_broken:
        t.append(f"NVDA 급락({ret:.1f}%) + 추세 훼손")

    return t


def _caution_triggers(data: MarketData) -> list[str]:
    """CAUTION 후보: 구간 조건 2개 이상."""
    t: list[str] = []
    u = data.us10y
    r = data.real_rate
    d = data.dxy
    s = data.sox
    w = data.wti

    if config.US10Y_CAUTION_LOW <= u.value <= config.US10Y_CAUTION_HIGH:
        t.append(f"미국10년물 {u.value:.2f}% ({config.US10Y_CAUTION_LOW}~{config.US10Y_CAUTION_HIGH})")

    if _is_valid_rate(r.value) and config.REAL_RATE_CAUTION_LOW <= r.value <= config.REAL_RATE_CAUTION_HIGH:
        t.append(f"실질금리 {r.value:.2f}% ({config.REAL_RATE_CAUTION_LOW}~{config.REAL_RATE_CAUTION_HIGH})")

    if config.DXY_CAUTION_LOW <= d.value <= config.DXY_CAUTION_HIGH:
        t.append(f"DXY {d.value:.2f} ({config.DXY_CAUTION_LOW}~{config.DXY_CAUTION_HIGH})")

    if s.above_ma_short is False:
        t.append("SOX 20일선 하회")

    if w.value > config.WTI_CAUTION_MIN:
        t.append(f"WTI ${w.value:.1f} (> {config.WTI_CAUTION_MIN})")

    return t


def _risk_on_conditions(data: MarketData) -> tuple[int, list[str]]:
    """RISK_ON: 5개 조건 중 충족 개수."""
    met: list[str] = []
    u, r, d, s, n = data.us10y, data.real_rate, data.dxy, data.sox, data.nvda

    if u.value < config.US10Y_RISK_ON_MAX:
        met.append(f"미국10년물 {u.value:.2f}% < {config.US10Y_RISK_ON_MAX}")

    if _is_valid_rate(r.value) and r.value < config.REAL_RATE_RISK_ON_MAX:
        met.append(f"실질금리 {r.value:.2f}% < {config.REAL_RATE_RISK_ON_MAX}")

    if d.value < config.DXY_RISK_ON_MAX:
        met.append(f"DXY {d.value:.2f} < {config.DXY_RISK_ON_MAX}")

    if s.above_ma_short is True:
        met.append("SOX 20일선 상회")

    if n.extra.get("trend_positive") or n.above_ma_short is True:
        met.append("NVDA 추세 양호")

    return len(met), met


# ---------------------------------------------------------------------------
# 해석 및 행동 가이드
# ---------------------------------------------------------------------------

INTERPRETATIONS = {
    "RISK_ON": (
        "AI/반도체 리스크온 환경이 유지되는 것으로 판단됩니다. "
        "금리·달러·반도체 모멘텀이 레버리지 포지션에 우호적입니다."
    ),
    "CAUTION": (
        "반도체 업황은 유지되지만, 금리 부담으로 AI/반도체 밸류에이션 압박이 "
        "확대될 가능성이 있습니다. 다만 업황 자체 훼손은 아직 제한적입니다."
    ),
    "RISK_OFF": (
        "단순 조정을 넘어, 반도체 리레이팅 종료 또는 매크로 리스크 급증 "
        "가능성을 시사합니다. 레버리지 포지션에 보수적 대응이 필요합니다."
    ),
}

ACTION_GUIDES = {
    "RISK_ON": [
        "레버리지 유지 가능",
        "눌림목 추가매수 가능",
        "현금 비중 확대 불필요",
    ],
    "CAUTION": [
        "신규 레버리지 확대 금지",
        "현금 10~20% 확보 시작",
        "급등 시 일부 익절 고려",
        "추격매수 금지",
    ],
    "RISK_OFF": [
        "레버리지 30~50% 축소 검토",
        "현금 비중 확대",
        "일반 반도체 ETF 전환 고려",
        "공격적 추가매수 금지",
    ],
}


def evaluate_regime(data: MarketData) -> RegimeResult:
    """
    체제 판단 우선순위:
      1) RISK_OFF 트리거 1개 이상 → RISK_OFF
      2) CAUTION 트리거 2개 이상 → CAUTION
      3) RISK_ON 조건 대부분(기본 4/5) → RISK_ON
      4) 그 외 → CAUTION (중립·불확실)
    """
    risk_off = _risk_off_triggers(data)
    if risk_off:
        regime = "RISK_OFF"
        triggers = risk_off
    else:
        caution = _caution_triggers(data)
        risk_on_count, risk_on_met = _risk_on_conditions(data)

        if len(caution) >= config.CAUTION_MIN_TRIGGERS:
            regime = "CAUTION"
            triggers = caution
        elif risk_on_count >= config.RISK_ON_MIN_CONDITIONS:
            regime = "RISK_ON"
            triggers = risk_on_met
        elif caution:
            regime = "CAUTION"
            triggers = caution
        else:
            regime = "CAUTION"
            triggers = ["명확한 리스크온 조건 미충족 — 중립 관망 구간"]

    risk_on_count, _ = _risk_on_conditions(data)
    caution_count = len(_caution_triggers(data))

    return RegimeResult(
        regime=regime,
        triggers=triggers,
        risk_on_score=risk_on_count,
        caution_score=caution_count,
        interpretation=INTERPRETATIONS[regime],
        action_guide=ACTION_GUIDES[regime],
    )


def format_indicator_line(ind: IndicatorSnapshot) -> str:
    """메시지용 지표 한 줄 요약."""
    rate_names = {"미국10년물", "실질금리"}
    if ind.name in rate_names:
        val_str = f"{ind.value:.2f}%"
    elif ind.name == "WTI":
        val_str = f"${ind.value:.2f}"
    else:
        val_str = f"{ind.value:.2f}"

    parts = [f"{ind.name} {val_str}"]
    if ind.change_pct is not None:
        sign = "+" if ind.change_pct >= 0 else ""
        parts.append(f"({sign}{ind.change_pct:.2f}%)")
    if ind.above_ma_short is not None:
        parts.append("20일선 상회" if ind.above_ma_short else "20일선 하회")
    if ind.above_ma_long is not None and ind.name == "SOX":
        parts.append("60일선 상회" if ind.above_ma_long else "60일선 하회")
    return " ".join(parts)
