"""
EcoMoni — 반도체 레버리지 포트폴리오 매크로 리스크 모니터
=========================================================
평일 기준 시장 체제(RISK_ON / CAUTION / RISK_OFF)를 판단하고
텔레그램으로 행동 가이드를 전달합니다.

매수/매도 추천기가 아닌, 감정 개입을 줄이기 위한 상태 알림 시스템입니다.
"""

from __future__ import annotations

import io
import logging
import math
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import config
from data_fetcher import MarketData, fetch_all_market_data
from regime_engine import RegimeResult, evaluate_regime, format_indicator_line
from telegram_sender import send_message


def setup_logging() -> Path:
    """날짜별 로그 파일 설정."""
    log_dir = Path(config.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)

    tz = ZoneInfo(config.TIMEZONE)
    today = datetime.now(tz).strftime("%Y-%m-%d")
    log_path = log_dir / f"ecomoni_{today}.log"

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)

    # Windows 콘솔(cp949)에서도 유니코드(이모지 등) 출력 가능하도록 UTF-8 래퍼 사용
    try:
        stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    except Exception:
        stdout = sys.stdout
    sh = logging.StreamHandler(stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    return log_path


def is_weekday_kst() -> bool:
    """한국 시간 기준 평일(월~금) 여부."""
    tz = ZoneInfo(config.TIMEZONE)
    wd = datetime.now(tz).weekday()
    return wd < 5


def is_morning_window_kst() -> bool:
    """
    KST 평일 발송 허용 구간 (06:00 이후 종일).
    GitHub Actions cron은 10시간 이상 지연될 수 있어(2026-12-10: 06:30 슬롯이 20:23 KST에 실행)
    상한 시각을 두지 않는다. 늦게 실행되더라도 그날 1회는 발송한다.
    같은 KST 날짜 중복 발송은 워크플로의 날짜별 cache(marker)가 막는다.
    """
    tz = ZoneInfo(config.TIMEZONE)
    now = datetime.now(tz)
    return now.weekday() < 5 and now.hour >= 6


def should_skip_execution(skip_weekday_check: bool, ci_mode: bool) -> tuple[bool, str]:
    """
    실행 건너뛰기 여부.
    CI 모드: cron이 UTC 평일 밤에만 돌도록 설계됨 → 주말 검사 생략, 아침 시간대만 확인.
    """
    if skip_weekday_check:
        return False, ""

    if ci_mode:
        if not is_morning_window_kst():
            return True, "CI: 발송 시간대 밖(주말 또는 KST 06:00 이전) — 대기"
        return False, ""

    if not is_weekday_kst():
        return True, "주말(한국 기준) — 실행 건너뜀"

    return False, ""


def build_message(data: MarketData, result: RegimeResult) -> str:
    """텔레그램 메시지 본문 생성."""
    tz = ZoneInfo(config.TIMEZONE)
    date_str = datetime.now(tz).strftime("%Y-%m-%d")

    lines = [
        "[반도체 레버리지 리스크 모니터링]",
        "",
        f"📅 {date_str}",
        "",
        f"현재 상태: {result.regime}",
        "",
        "원인:",
    ]
    for t in result.triggers[:8]:
        lines.append(f"• {t}")

    lines.extend([
        "",
        "지표 요약:",
        f"• {format_indicator_line(data.us10y)}",
    ])
    if data.real_rate and not math.isnan(data.real_rate.value):
        lines.append(f"• {format_indicator_line(data.real_rate)}")
    else:
        lines.append("• 실질금리: 데이터 없음")
    lines.extend([
        f"• {format_indicator_line(data.dxy)}",
        f"• {format_indicator_line(data.sox)}",
        f"• {format_indicator_line(data.nvda)}",
        f"• {format_indicator_line(data.wti)}",
        "",
        "시장 해석:",
        result.interpretation,
        "",
        "행동 가이드:",
    ])
    for action in result.action_guide:
        lines.append(f"• {action}")

    if data.is_holiday_warning:
        lines.extend(["", "⚠️ 일부 데이터가 오래되었을 수 있습니다(휴장·지연)."])

    if data.fetch_errors:
        lines.extend(["", "⚠️ 수집 경고:"])
        for err in data.fetch_errors[:3]:
            lines.append(f"• {err}")

    return "\n".join(lines)


def mark_sent_today() -> None:
    """텔레그램 발송 성공 시에만 호출 (GitHub Actions 중복 방지용)."""
    marker_dir = Path(".ecomoni-sent")
    marker_dir.mkdir(parents=True, exist_ok=True)
    tz = ZoneInfo(config.TIMEZONE)
    (marker_dir / "marker.txt").write_text(
        datetime.now(tz).isoformat(), encoding="utf-8"
    )


def run(
    skip_weekday_check: bool = False,
    dry_run: bool = False,
    ci_mode: bool = False,
) -> int:
    """
    메인 실행.
    Returns: 종료 코드 (0=성공, 1=실패)
    """
    log_path = setup_logging()
    logger = logging.getLogger("main")
    tz = ZoneInfo(config.TIMEZONE)
    now_kst = datetime.now(tz).strftime("%Y-%m-%d %H:%M KST")
    logger.info("EcoMoni 실행 시작 (로그: %s, 시각: %s, ci=%s)", log_path, now_kst, ci_mode)

    skip, reason = should_skip_execution(skip_weekday_check, ci_mode)
    if skip:
        logger.info(reason)
        return 0

    try:
        data = fetch_all_market_data()
        result = evaluate_regime(data)
        logger.info("체제 판단: %s (RISK_ON=%d/5, CAUTION후보=%d)",
                    result.regime, result.risk_on_score, result.caution_score)

        message = build_message(data, result)
        logger.debug("메시지:\n%s", message)

        if dry_run:
            logger.info("--- 텔레그램 메시지 미리보기 ---\n%s", message)
            logger.info("dry-run: 텔레그램 발송 생략")
        else:
            send_message(message)
            if ci_mode:
                mark_sent_today()
        logger.info("실행 완료")
        return 0

    except Exception as e:
        logger.exception("실행 실패: %s", e)
        # 실패 시에도 텔레그램 알림 시도 (설정된 경우)
        try:
            err_msg = (
                "[반도체 레버리지 리스크 모니터링]\n\n"
                f"❌ 오늘 점검 실패\n\n{e}"
            )
            send_message(err_msg)
        except Exception:
            logger.warning("실패 알림 텔레그램 발송도 불가")
        return 1


if __name__ == "__main__":
    # 로컬: python main.py --force [--dry-run]
    # CI:  python main.py --ci  (GitHub Actions, KST 아침 시간대만 발송)
    force = "--force" in sys.argv or "-f" in sys.argv
    dry = "--dry-run" in sys.argv
    ci = "--ci" in sys.argv or os.getenv("ECOMONI_CI", "").lower() == "true"
    sys.exit(run(skip_weekday_check=force, dry_run=dry, ci_mode=ci))
