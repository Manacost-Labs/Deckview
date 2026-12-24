"""The sample deck shown in the settings, drawn with the chosen look."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from io import BytesIO
from typing import Any

from db.dust_catalog import dust_catalog_revision
from deckview.i18n import tr
from deckview.services.bot_settings import Scope
from deckview.services.image_theme import (
    render_options,
    theme_for_context,
    theme_for_user,
)
from image_creator import create_picture

_SAMPLE_CODE = (
    "AAECAa0GDqn1BsP/BvKDB4OKB6iWB4KYB/ypB4CqB4SqB4utB+SyB+eyB4O/"
    "B8nHBwjwnwSg+wb3gQeFhgedrQeixAeyxQeW/AcAAA=="
)
_CACHE_SIZE = 24
_cache: OrderedDict[tuple[str, ...], bytes] = OrderedDict()


def _encode(image: Any) -> bytes:
    output = BytesIO()
    # A preview is thrown away after a look, so speed matters more than size.
    image.convert("RGB").save(output, format="JPEG", quality=88)
    return output.getvalue()


async def render_preview(scope: Scope) -> bytes:
    """Draw the sample deck exactly as the next deck of this scope will look."""
    theme = (
        theme_for_context(scope.user_id, scope.chat_id)
        if scope.is_chat
        else theme_for_user(scope.user_id)
    )
    title = tr("Контроль Жрец", "Control Priest")
    key = (
        theme["cache_style"],
        theme["card_language"],
        title,
        dust_catalog_revision(),
    )
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    timings: dict[str, Any] = {}
    image, *_ = await create_picture(
        _SAMPLE_CODE, deck_name=title, timings=timings, **render_options(theme)
    )
    if image is None:
        raise RuntimeError("The sample deck was not drawn")
    preview = await asyncio.to_thread(_encode, image)
    if timings.get("hq_fallback"):
        return preview  # Some cards will look better soon; draw it again then.
    _cache[key] = preview
    while len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return preview
