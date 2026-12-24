"""User-facing texts for deck render failures, in the active language.

Exception details go to logs only: they are meaningless to users, may mention
configuration, and can contain characters that break Telegram HTML parsing.
"""

from __future__ import annotations

from deckview.i18n import tr


def unreadable_deck_code() -> str:
    return tr(
        "⚠️ Не удалось прочитать колоду по этому коду.\n"
        "Скопируйте код заново в клиенте Hearthstone и пришлите его ещё раз.",
        "⚠️ This deck code could not be read.\n"
        "Copy it again in the Hearthstone client and send it once more.",
    )


def card_source_unavailable() -> str:
    return tr(
        "⚠️ Сервис карт сейчас не отвечает.\n"
        "Попробуйте прислать код ещё раз через пару минут.",
        "⚠️ The card service is not responding.\n"
        "Please send the code again in a couple of minutes.",
    )


def render_failed() -> str:
    return tr(
        "⚠️ Не получилось нарисовать колоду.\n"
        "Попробуйте прислать код ещё раз через минуту.",
        "⚠️ The deck image could not be drawn.\n"
        "Please send the code again in a minute.",
    )


def render_timed_out() -> str:
    return tr(
        "⚠️ Колода рисовалась слишком долго, попытка остановлена.\n"
        "Пришлите код ещё раз.",
        "⚠️ Drawing the deck took too long and was stopped.\n"
        "Please send the code again.",
    )


def friendly_deck_error(exc: BaseException) -> str:
    """Map a render exception to a short HTML-safe message for the user."""
    err_text = str(exc)
    err_lower = err_text.lower()
    if "invalid rune costs" in err_lower:
        return tr(
            "⚠️ Этот код колоды содержит недействительные руны.\n"
            "Скорее всего, колода создана в старом патче — обновите её в клиенте и скопируйте код заново.",
            "⚠️ This deck code has invalid runes.\n"
            "The deck was probably built in an old patch: update it in the client and copy the code again.",
        )
    if "invalid hero" in err_lower:
        return tr(
            "⚠️ Герой в этом коде колоды больше не существует в API.\n"
            "Возможно, колода устарела — попробуйте обновить её в клиенте Hearthstone.",
            "⚠️ The hero in this deck code no longer exists.\n"
            "The deck may be outdated: try updating it in the Hearthstone client.",
        )
    if "unsupported string format or version" in err_lower:
        return tr(
            "⚠️ Этот формат кода колоды не поддерживается.\n"
            "Убедитесь, что код скопирован из актуальной версии Hearthstone.",
            "⚠️ This deck code format is not supported.\n"
            "Make sure the code comes from the current version of Hearthstone.",
        )
    if "BATTLE_NET_TOKEN" in err_text or "401" in err_text or "403" in err_text:
        return card_source_unavailable()
    return render_failed()
