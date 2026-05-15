"""
텔레그램 메시지 발송 모듈
-------------------------
python-telegram-bot(v21) 비동기 API를 동기 스크립트에서 사용합니다.
"""

from __future__ import annotations

import asyncio
import logging

import config

logger = logging.getLogger(__name__)


def _validate_credentials() -> None:
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID 가 설정되지 않았습니다. "
            "config.py 또는 환경 변수를 확인하세요."
        )


async def _send_async(text: str) -> None:
    from telegram import Bot
    from telegram.error import TelegramError

    bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
    try:
        await bot.send_message(
            chat_id=config.TELEGRAM_CHAT_ID,
            text=text,
            disable_web_page_preview=True,
        )
    except TelegramError as e:
        raise RuntimeError(f"텔레그램 발송 실패: {e}") from e


def send_message(text: str) -> None:
    """텔레그램으로 메시지를 발송합니다."""
    _validate_credentials()
    logger.info("텔레그램 메시지 발송 시작 (길이=%d)", len(text))
    asyncio.run(_send_async(text))
    logger.info("텔레그램 메시지 발송 완료")
