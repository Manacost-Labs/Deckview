from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from deckview.workers import jobs


class ApiRenderWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_cache_hit_skips_renderer(self):
        cached = {
            "deck_code": "code",
            "deck_name": "Name",
            "image_style": "parchment",
            "filename": "render-cache/aa/result.jpg",
            "artifact_path": "/cache/result.jpg",
            "cost": 100,
            "deck_class": "Маг",
            "deck_mode": "Стандарт",
            "card_dbf_ids": [1],
        }
        with (
            patch.object(jobs, "init_web_db"),
            patch.object(jobs, "lookup_render_cache", return_value=cached),
            patch.object(jobs, "create_picture", new=AsyncMock()) as create_picture,
            patch.object(jobs, "emit_render_timing"),
        ):
            result = await jobs._render_api_deck_job(
                {
                    "deck_code": "code",
                    "deck_name": "Name",
                    "image_style": "parchment",
                }
            )

        self.assertTrue(result["success"])
        self.assertTrue(result["cached"])
        create_picture.assert_not_awaited()

    async def test_invalid_style_is_rejected_before_render(self):
        with (
            patch.object(jobs, "init_web_db"),
            patch.object(jobs, "create_picture", new=AsyncMock()) as create_picture,
        ):
            result = await jobs._render_api_deck_job(
                {"deck_code": "code", "image_style": "unknown"}
            )

        self.assertEqual(result["error_code"], "INVALID_IMAGE_STYLE")
        create_picture.assert_not_awaited()

    async def test_an_unreadable_code_is_named_in_the_answer(self):
        complete = "AAECAQcBCwAAAA=="
        with (
            patch.object(jobs, "init_web_db"),
            patch.object(jobs, "lookup_render_cache", return_value=None),
            patch.object(jobs, "acquire_render_lock", return_value=None),
            patch.object(jobs, "emit_render_timing"),
            patch.object(
                jobs, "create_picture", new=AsyncMock(side_effect=ValueError("x"))
            ),
        ):
            for code, error_code in (
                ("bad", "INVALID_DECK_CODE"),
                (complete, "INTERNAL_ERROR"),
            ):
                result = await jobs._render_api_deck_job({"deck_code": code})
                self.assertEqual(result["error_code"], error_code)

    async def test_english_cards_reach_every_step(self):
        picture = (object(), 100, "Маг", "Стандарт", [1])
        with (
            patch.object(jobs, "init_web_db"),
            patch.object(jobs, "lookup_render_cache", return_value=None) as lookup,
            patch.object(jobs, "acquire_render_lock", return_value=None) as lock,
            patch.object(
                jobs, "create_picture", new=AsyncMock(return_value=picture)
            ) as create_picture,
            patch.object(jobs, "write_rendered_jpeg", return_value=True),
            patch.object(jobs, "store_render_cache", return_value=None) as store,
            patch.object(jobs, "add_generated_with_cards"),
            patch.object(jobs, "emit_render_timing"),
        ):
            result = await jobs._render_api_deck_job(
                {"deck_code": "code", "image_style": "classic", "card_language": "en"}
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["card_language"], "en")
        for step in (lookup, lock, create_picture, store):
            self.assertEqual(step.call_args.kwargs["card_language"], "en", step)


if __name__ == "__main__":
    unittest.main()
