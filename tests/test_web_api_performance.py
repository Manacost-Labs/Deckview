"""Contract tests for the instrumented public render API."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from deckview.repositories import web as web_db
from deckview.web import application as web_app


class WebApiPerformanceTests(unittest.TestCase):
    def setUp(self):
        self.client = web_app.app.test_client()

    def test_health_offers_corresponding_source(self):
        response = self.client.get("/deckview-api/v1/health")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["license"], "AGPL-3.0-or-later")
        self.assertEqual(payload["source_code"], web_app.DECKVIEW_SOURCE_CODE_URL)

    def test_generated_render_cache_assets_are_immutable(self):
        response = self.client.get(
            "/static/generated/render-cache/missing/preview.webp",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.headers["Cache-Control"],
            "public, max-age=31536000, immutable",
        )

    def test_cache_hit_skips_generation_and_emits_timing(self):
        cached = {
            "filename": "cached.jpg",
            "cost": 100,
            "deck_code": "code",
            "deck_name": None,
        }
        with (
            patch.dict(os.environ, {"DECKVIEW_LEGACY_RENDER_CACHE_READ": "1"}),
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "find_cached", return_value=cached),
            patch.object(web_app.os.path, "isfile", return_value=True),
            patch.object(web_app, "_run_create_picture") as create_picture,
            patch.object(web_app, "emit_render_timing") as emit,
        ):
            response = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code", "image_style": "classic"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["cached"])
        create_picture.assert_not_called()
        self.assertEqual(emit.call_args.kwargs["timings"]["cache_status"], "legacy_hit")

    def test_versioned_cache_miss_skips_legacy_cache_by_default(self):
        image = MagicMock()

        with (
            patch.dict(os.environ, {}, clear=False),
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "find_cached") as legacy,
            patch.object(
                web_app,
                "_run_create_picture",
                return_value=(image, 100, "Маг", "Стандарт", [95650, 69674]),
            ),
            patch.object(web_app, "add_generated", return_value=1),
            patch.object(web_app, "add_deck_cards"),
            patch.object(web_app, "store_render_cache", return_value=None),
            patch.object(web_app, "write_rendered_jpeg", return_value=False),
            patch.object(web_app, "emit_render_timing"),
        ):
            os.environ.pop("DECKVIEW_LEGACY_RENDER_CACHE_READ", None)
            response = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["cached"])
        legacy.assert_not_called()

    def test_parchment_is_the_default_style_and_classic_stays_available(self):
        requests = (
            ("/deckview-api/v1/render", {}, "parchment"),
            ("/deckview-api/v1/decks/render", {"image_style": ""}, "parchment"),
            ("/deckview-api/v1/render", {"image_style": "classic"}, "classic"),
            ("/deckview-api/v1/render", {"style": "classic"}, "classic"),
            ("/deckview-api/v1/render?image_style=classic", {}, "classic"),
        )
        with (
            patch.dict(os.environ, {"DECKVIEW_LEGACY_RENDER_CACHE_READ": "1"}),
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None) as lookup,
            patch.object(web_app, "find_cached", return_value=None) as legacy,
            patch.object(web_app, "enqueue_api_render", return_value="job") as enqueue,
        ):
            for path, extra, style in requests:
                with self.subTest(path=path, extra=extra):
                    legacy.reset_mock()
                    response = self.client.post(
                        path,
                        headers={"Prefer": "respond-async"},
                        json={"deck_code": "code", **extra},
                    )
                    self.assertEqual(response.status_code, 202)
                    self.assertEqual(response.get_json()["image_style"], style)
                    self.assertEqual(lookup.call_args.kwargs["image_style"], style)
                    self.assertEqual(enqueue.call_args.args[0]["image_style"], style)
                    # The old cache holds classic pictures only.
                    self.assertEqual(legacy.called, style == "classic")

    def test_cache_miss_preserves_jpeg_settings(self):
        image = MagicMock()

        def create_picture(_code, _name, timings=None, *, image_style="classic"):
            self.assertEqual(image_style, "parchment")
            timings.update({"generator_total_ms": 1.0, "generator_result": "ok"})
            return image, 100, "Маг", "Стандарт", [123]

        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "find_cached", return_value=None),
            patch.object(web_app, "_run_create_picture", side_effect=create_picture),
            patch.object(web_app, "add_generated", return_value=1),
            patch.object(web_app, "add_deck_cards"),
            patch.object(web_app, "store_render_cache", return_value=None),
            patch.object(web_app, "write_rendered_jpeg", return_value=False) as write_jpeg,
            patch.object(web_app, "emit_render_timing") as emit,
        ):
            response = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["cached"])
        write_jpeg.assert_called_once()
        self.assertEqual(write_jpeg.call_args.kwargs["quality"], 90)
        self.assertFalse(write_jpeg.call_args.kwargs["optimize"])
        self.assertEqual(emit.call_args.kwargs["result"], "ok")

    def test_parchment_endpoint_uses_isolated_style_cache(self):
        image = MagicMock()

        def create_picture(_code, _name, timings=None, *, image_style="classic"):
            self.assertEqual(image_style, "parchment")
            return image, 100, "Жрец", "Стандарт", [123]

        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None) as lookup,
            patch.object(web_app, "find_cached") as legacy,
            patch.object(web_app, "_run_create_picture", side_effect=create_picture),
            patch.object(web_app, "add_generated", return_value=1),
            patch.object(web_app, "add_deck_cards"),
            patch.object(web_app, "store_render_cache", return_value=None) as store,
            patch.object(web_app, "emit_render_timing"),
        ):
            response = self.client.post(
                "/deckview-api/v1/render/parchment",
                json={"deck_code": "code", "deck_name": "Name"},
            )

        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["image_style"], "parchment")
        self.assertIn("latency_ms", payload)
        self.assertIn("Server-Timing", response.headers)
        legacy.assert_not_called()
        self.assertEqual(lookup.call_args.kwargs["image_style"], "parchment")
        self.assertEqual(store.call_args.kwargs["image_style"], "parchment")

    def test_render_rejects_unknown_style(self):
        with patch.object(web_app, "_require_deckview_api_auth", return_value=None):
            response = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code", "image_style": "wood"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "INVALID_IMAGE_STYLE")

    def test_an_incomplete_deck_code_is_the_mistake_of_the_caller(self):
        complete = (
            "AAECAea5AwjNngaDige1lwfzmweKqgeSqgeTqgf4/AcLzp4G054G3v8Gtpc"
            "H4rEHkrIHkr8H5eQHk+gHpvgHqf0HAAA="
        )
        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "_run_create_picture", side_effect=ValueError("x")),
            patch.object(web_app, "emit_render_timing"),
        ):
            for code, status, error_code in (
                ("bad", 400, "INVALID_DECK_CODE"),
                (complete[:12], 400, "INVALID_DECK_CODE"),
                (f"{complete[:12]}…", 400, "INVALID_DECK_CODE"),
                (complete, 500, "INTERNAL_ERROR"),
            ):
                with self.subTest(code=code):
                    response = self.client.post(
                        "/deckview-api/v1/render", json={"deck_code": code}
                    )
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.get_json()["error_code"], error_code)

    def test_render_rejects_unknown_language(self):
        with patch.object(web_app, "_require_deckview_api_auth", return_value=None):
            response = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code", "lang": "de"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error_code"], "INVALID_LANGUAGE")

    def test_english_cards_have_their_own_cache_and_english_labels(self):
        cached = {
            "deck_code": "code",
            "deck_name": "Name",
            "filename": "render-cache/ab/key.jpg",
            "artifact_path": "/cache/key.jpg",
            "cost": 100,
            "deck_class": "Охотник на демонов",
            "deck_mode": "Вольный",
        }
        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=cached) as lookup,
            patch.object(web_app.os.path, "isfile", return_value=True),
            patch.object(web_app, "emit_render_timing"),
        ):
            english = self.client.post(
                "/deckview-api/v1/render?lang=en-US", json={"deck_code": "code"}
            ).get_json()
            self.assertEqual(lookup.call_args.kwargs["card_language"], "en")
            russian = self.client.post(
                "/deckview-api/v1/render", json={"deck_code": "code"}
            ).get_json()
            # Russian requests keep the call of earlier releases.
            self.assertNotIn("card_language", lookup.call_args.kwargs)
        self.assertEqual(
            (english["lang"], english["deck_class"], english["deck_mode"]),
            ("en", "Demon Hunter", "Wild"),
        )
        self.assertEqual(
            (russian["lang"], russian["deck_class"], russian["deck_mode"]),
            ("ru", "Охотник на демонов", "Вольный"),
        )

    def test_an_english_miss_never_reads_the_old_cache(self):
        with (
            patch.dict(os.environ, {"DECKVIEW_LEGACY_RENDER_CACHE_READ": "1"}),
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "find_cached") as legacy,
            patch.object(web_app, "enqueue_api_render", return_value="job") as enqueue,
        ):
            response = self.client.post(
                "/deckview-api/v1/render",
                headers={"Prefer": "respond-async"},
                json={"deck_code": "code", "lang": "en"},
            )
        self.assertEqual((response.status_code, response.get_json()["lang"]), (202, "en"))
        self.assertEqual(enqueue.call_args.args[0]["card_language"], "en")
        legacy.assert_not_called()

    def test_an_english_picture_is_not_kept_for_russian_requests(self):
        picture = (MagicMock(), 100, "Маг", "Стандарт", [123])
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(web_db, "WEB_DATABASE_PATH", os.path.join(directory, "web.db")),
            patch.object(web_db, "_db_initialized", False),
            patch.dict(os.environ, {"DECKVIEW_LEGACY_RENDER_CACHE_READ": "1"}),
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "_run_create_picture", return_value=picture) as create,
            patch.object(web_app, "add_deck_cards"),
            patch.object(web_app, "store_render_cache", return_value=None),
            patch.object(web_app, "write_rendered_jpeg", return_value=False),
            patch.object(web_app, "emit_render_timing"),
        ):
            web_db.init_db()
            english = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code", "lang": "en", "image_style": "classic"},
            ).get_json()
            self.assertFalse(english["cached"])
            self.assertEqual(create.call_args.kwargs["card_language"], "en")
            # A slow English source may not hold one of the few web workers.
            self.assertLess(create.call_args.kwargs["art_budget"], 5)
            self.assertIsNone(web_db.find_cached("code", None))
            self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code", "image_style": "classic"},
            )
            self.assertNotIn("art_budget", create.call_args.kwargs)
            self.assertIsNotNone(web_db.find_cached("code", None))

    def test_render_cache_hit_precedes_legacy_cache(self):
        cached = {
            "deck_code": "code",
            "deck_name": "Name",
            "filename": "render-cache/ab/key.jpg",
            "artifact_path": "/cache/key.jpg",
            "cost": 100,
            "deck_class": "Маг",
            "deck_mode": "Стандарт",
            "preview_filename": "render-cache/ab/key.preview-v1.webp",
        }
        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=cached),
            patch.object(web_app, "find_cached") as legacy,
            patch.object(web_app.os.path, "isfile", return_value=True),
            patch.object(web_app, "_run_create_picture") as create_picture,
            patch.object(web_app, "emit_render_timing") as emit,
        ):
            response = self.client.post(
                "/deckview-api/v1/render",
                json={"deck_code": "code", "deck_name": "Name"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["cached"])
        self.assertEqual(response.get_json()["deck_class"], "Маг")
        self.assertIn(
            "/static/generated/render-cache/ab/key.preview-v1.webp",
            response.get_json()["preview_image_url"],
        )
        legacy.assert_not_called()
        create_picture.assert_not_called()
        self.assertEqual(emit.call_args.kwargs["timings"]["cache_status"], "render_cache_hit")

    def test_async_cache_miss_queues_without_blocking_http_worker(self):
        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=None),
            patch.object(web_app, "find_cached", return_value=None),
            patch.object(web_app, "build_render_cache_key", return_value="a" * 64),
            patch.object(web_app, "enqueue_api_render", return_value=f"api-render-{'a' * 64}") as enqueue,
            patch.object(web_app, "_run_create_picture") as create_picture,
        ):
            response = self.client.post(
                "/deckview-api/v1/render/parchment",
                headers={"Prefer": "respond-async"},
                json={"deck_code": "code", "deck_name": "Name"},
            )

        payload = response.get_json()
        self.assertEqual(response.status_code, 202)
        self.assertFalse(payload["ready"])
        self.assertEqual(payload["state"], "queued")
        self.assertTrue(payload["status_url"].endswith(payload["job_id"]))
        self.assertEqual(enqueue.call_args.args[0]["image_style"], "parchment")
        create_picture.assert_not_called()

    def test_async_request_still_returns_cache_hit_immediately(self):
        cached = {
            "deck_code": "code",
            "deck_name": "Name",
            "filename": "render-cache/ab/key.jpg",
            "artifact_path": "/cache/key.jpg",
            "cost": 100,
            "deck_class": "Маг",
            "deck_mode": "Стандарт",
        }
        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(web_app, "lookup_render_cache", return_value=cached),
            patch.object(web_app.os.path, "isfile", return_value=True),
            patch.object(web_app, "enqueue_api_render") as enqueue,
            patch.object(web_app, "emit_render_timing"),
        ):
            response = self.client.post(
                "/deckview-api/v1/render/parchment",
                headers={"Prefer": "respond-async"},
                json={"deck_code": "code", "deck_name": "Name"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["cached"])
        enqueue.assert_not_called()

    def test_async_job_status_returns_finished_image(self):
        job_id = f"api-render-{'b' * 64}"
        with (
            patch.object(web_app, "_require_deckview_api_auth", return_value=None),
            patch.object(
                web_app,
                "api_render_job_snapshot",
                return_value={
                    "job_id": job_id,
                    "state": "finished",
                    "result": {
                        "success": True,
                        "filename": "render-cache/bb/result.jpg",
                        "image_style": "parchment",
                        "deck_code": "code",
                        "cost": 100,
                        "preview_filename": "render-cache/bb/result.preview-v1.webp",
                    },
                },
            ),
        ):
            response = self.client.get(f"/deckview-api/v1/render/jobs/{job_id}")

        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["state"], "done")
        self.assertIn("/static/generated/render-cache/bb/result.jpg", payload["image_url"])
        self.assertIn(
            "/static/generated/render-cache/bb/result.preview-v1.webp",
            payload["preview_image_url"],
        )


if __name__ == "__main__":
    unittest.main()
