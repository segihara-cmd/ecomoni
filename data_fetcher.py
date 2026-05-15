"""
데이터 수집 모듈
----------------
yfinance + FRED(선택)로 지표를 수집하고,
현재값·전일 대비 변화율·이동평균 위치를 계산합니다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

import pandas as pd
import yfinance as yf

import config

logger = logging.getLogger(__name__)


@dataclass
class IndicatorSnapshot:
    """단일 지표의 스냅샷."""

    name: str
    value: float
    prev_value: Optional[float] = None
    change_pct: Optional[float] = None
    # 이동평균 관련 (해당 시에만)
    ma_short: Optional[float] = None
    ma_long: Optional[float] = None
    above_ma_short: Optional[bool] = None
    above_ma_long: Optional[bool] = None
    extra: dict[str, Any] = field(default_factory=dict)
    source: str = "yfinance"
    as_of: Optional[datetime] = None
    is_stale: bool = False


@dataclass
class MarketData:
    """전체 시장 데이터 번들."""

    us10y: IndicatorSnapshot
    real_rate: IndicatorSnapshot
    dxy: IndicatorSnapshot
    sox: IndicatorSnapshot
    nvda: IndicatorSnapshot
    wti: IndicatorSnapshot
    fetch_errors: list[str] = field(default_factory=list)
    is_holiday_warning: bool = False


def _pct_change(current: float, previous: float) -> Optional[float]:
    if previous is None or previous == 0 or pd.isna(previous) or pd.isna(current):
        return None
    return ((current - previous) / previous) * 100.0


def _last_valid(series: pd.Series) -> tuple[Optional[float], Optional[pd.Timestamp]]:
    """시리즈에서 마지막 유효값과 날짜 반환."""
    s = series.dropna()
    if s.empty:
        return None, None
    return float(s.iloc[-1]), s.index[-1]


def _check_stale(as_of: Optional[pd.Timestamp]) -> bool:
    if as_of is None:
        return True
    if hasattr(as_of, "tz_localize"):
        as_of = as_of.tz_localize(None) if as_of.tzinfo else as_of
    age = (datetime.now() - pd.Timestamp(as_of).to_pydatetime()).days
    return age > config.STALE_DATA_MAX_DAYS


def _fetch_yf_history(ticker: str, days: int = config.HISTORY_DAYS) -> pd.DataFrame:
    """yfinance로 OHLCV 히스토리 조회."""
    end = datetime.now()
    start = end - timedelta(days=days + 30)
    t = yf.Ticker(ticker)
    df = t.history(start=start.strftime("%Y-%m-%d"), end=end.strftime("%Y-%m-%d"), auto_adjust=True)
    if df is None or df.empty:
        raise ValueError(f"yfinance 데이터 없음: {ticker}")
    return df


def _snapshot_from_close(
    name: str,
    close: pd.Series,
    ma_short: Optional[int] = None,
    ma_long: Optional[int] = None,
    source: str = "yfinance",
) -> IndicatorSnapshot:
    """종가 시리즈로 IndicatorSnapshot 생성."""
    close = close.dropna()
    if len(close) < 2:
        raise ValueError(f"{name}: 유효 데이터 부족")

    current, as_of = _last_valid(close)
    prev, _ = _last_valid(close.iloc[:-1]) if len(close) > 1 else (None, None)
    change = _pct_change(current, prev) if prev is not None else None

    ma_s = ma_l = None
    above_s = above_l = None
    if ma_short and len(close) >= ma_short:
        ma_s = float(close.rolling(ma_short).mean().iloc[-1])
        above_s = current > ma_s
    if ma_long and len(close) >= ma_long:
        ma_l = float(close.rolling(ma_long).mean().iloc[-1])
        above_l = current > ma_l

    return IndicatorSnapshot(
        name=name,
        value=current,
        prev_value=prev,
        change_pct=change,
        ma_short=ma_s,
        ma_long=ma_l,
        above_ma_short=above_s,
        above_ma_long=above_l,
        source=source,
        as_of=pd.Timestamp(as_of).to_pydatetime() if as_of is not None else None,
        is_stale=_check_stale(as_of),
    )


def _fetch_fred_series(series_id: str, days: int = config.HISTORY_DAYS) -> pd.Series:
    """FRED API로 시리즈 조회. 실패 시 예외."""
    if not config.FRED_API_KEY:
        raise ValueError("FRED_API_KEY 미설정")
    from fredapi import Fred

    fred = Fred(api_key=config.FRED_API_KEY)
    end = datetime.now()
    start = end - timedelta(days=days + 60)
    data = fred.get_series(series_id, observation_start=start.strftime("%Y-%m-%d"))
    if data is None or data.empty:
        raise ValueError(f"FRED 데이터 없음: {series_id}")
    return data.dropna()


def _fetch_us10y() -> IndicatorSnapshot:
    """미국 10년물 — FRED 우선, 실패 시 ^TNX."""
    errors: list[str] = []
    if config.FRED_API_KEY:
        try:
            s = _fetch_fred_series(config.FRED_SERIES_US10Y)
            current, as_of = _last_valid(s)
            prev, _ = _last_valid(s.iloc[:-1]) if len(s) > 1 else (None, None)
            return IndicatorSnapshot(
                name="미국10년물",
                value=current,
                prev_value=prev,
                change_pct=_pct_change(current, prev) if prev else None,
                source="FRED:DGS10",
                as_of=pd.Timestamp(as_of).to_pydatetime() if as_of else None,
                is_stale=_check_stale(as_of),
            )
        except Exception as e:
            errors.append(f"FRED DGS10: {e}")
            logger.warning("FRED 10년물 실패, yfinance 대체: %s", e)

    df = _fetch_yf_history(config.TICKER_US10Y_YF)
    snap = _snapshot_from_close("미국10년물", df["Close"], source="yfinance:^TNX")
    # ^TNX는 퍼센트 단위(예: 4.5)로 제공되는 경우가 많음
    return snap


def _fetch_real_rate() -> IndicatorSnapshot:
    """미국 10년 실질금리 (TIPS) — FRED DFII10."""
    if not config.FRED_API_KEY:
        raise ValueError("실질금리는 FRED_API_KEY 필요 (DFII10)")

    s = _fetch_fred_series(config.FRED_SERIES_REAL10Y)
    current, as_of = _last_valid(s)
    prev, _ = _last_valid(s.iloc[:-1]) if len(s) > 1 else (None, None)
    return IndicatorSnapshot(
        name="실질금리",
        value=current,
        prev_value=prev,
        change_pct=_pct_change(current, prev) if prev else None,
        source="FRED:DFII10",
        as_of=pd.Timestamp(as_of).to_pydatetime() if as_of else None,
        is_stale=_check_stale(as_of),
    )


def _fetch_dxy() -> IndicatorSnapshot:
    df = _fetch_yf_history(config.TICKER_DXY)
    return _snapshot_from_close("DXY", df["Close"])


def _fetch_sox() -> IndicatorSnapshot:
    df = _fetch_yf_history(config.TICKER_SOX)
    return _snapshot_from_close(
        "SOX",
        df["Close"],
        ma_short=config.MA_SHORT_DAYS,
        ma_long=config.MA_LONG_DAYS,
    )


def _fetch_nvda() -> IndicatorSnapshot:
    """NVDA: 20일 추세(이동평균 대비) 및 최근 N일 수익률."""
    df = _fetch_yf_history(config.TICKER_NVDA)
    close = df["Close"].dropna()
    snap = _snapshot_from_close(
        "NVDA",
        close,
        ma_short=config.NVDA_TREND_DAYS,
    )
    lookback = config.NVDA_CRASH_LOOKBACK_DAYS
    if len(close) >= lookback + 1:
        past = float(close.iloc[-(lookback + 1)])
        ret = _pct_change(snap.value, past)
        snap.extra["return_nd"] = ret
        snap.extra["lookback_days"] = lookback
    # 20일선 기울기: 최근 5일 MA vs 5일 전 MA
    if len(close) >= config.NVDA_TREND_DAYS + 5:
        ma = close.rolling(config.NVDA_TREND_DAYS).mean()
        slope = float(ma.iloc[-1] - ma.iloc[-6])
        snap.extra["ma20_slope"] = slope
        snap.extra["trend_positive"] = slope > 0 and (snap.above_ma_short is True)
    else:
        snap.extra["trend_positive"] = snap.above_ma_short is True
    return snap


def _fetch_wti() -> IndicatorSnapshot:
    df = _fetch_yf_history(config.TICKER_WTI)
    return _snapshot_from_close("WTI", df["Close"])


def fetch_all_market_data() -> MarketData:
    """
    모든 지표를 수집합니다.
    개별 지표 실패 시 fetch_errors에 기록하고 가능한 범위에서 진행합니다.
    """
    errors: list[str] = []
    snapshots: dict[str, Optional[IndicatorSnapshot]] = {
        "us10y": None,
        "real_rate": None,
        "dxy": None,
        "sox": None,
        "nvda": None,
        "wti": None,
    }

    fetchers = {
        "us10y": _fetch_us10y,
        "real_rate": _fetch_real_rate,
        "dxy": _fetch_dxy,
        "sox": _fetch_sox,
        "nvda": _fetch_nvda,
        "wti": _fetch_wti,
    }

    for key, fn in fetchers.items():
        try:
            snapshots[key] = fn()
            logger.info("%s 수집 완료: %.4f", snapshots[key].name, snapshots[key].value)
        except Exception as e:
            msg = f"{key} 수집 실패: {e}"
            errors.append(msg)
            logger.error(msg)

    # 필수 지표 누락 시 예외
    required = ["us10y", "sox", "nvda", "dxy", "wti"]
    missing = [k for k in required if snapshots[k] is None]
    if missing:
        raise RuntimeError(f"필수 지표 수집 실패: {missing}. 오류: {errors}")

    # 실질금리 없으면 경고만 (FRED 키 없을 때)
    if snapshots["real_rate"] is None:
        errors.append("실질금리(DFII10) 미수집 — FRED_API_KEY 설정 권장")
        # 실질금리 없이는 CAUTION/RISK_OFF 일부 규칙 생략; placeholder
        snapshots["real_rate"] = IndicatorSnapshot(
            name="실질금리",
            value=float("nan"),
            source="unavailable",
            is_stale=True,
        )

    stale_any = any(
        s and s.is_stale for s in snapshots.values() if s is not None
    )

    return MarketData(
        us10y=snapshots["us10y"],
        real_rate=snapshots["real_rate"],
        dxy=snapshots["dxy"],
        sox=snapshots["sox"],
        nvda=snapshots["nvda"],
        wti=snapshots["wti"],
        fetch_errors=errors,
        is_holiday_warning=stale_any,
    )
