"""Unit tests for the WaniKani API v2 client and audio downloader."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from wanikani_exporter.models import VocabRecord
from wanikani_exporter.wk_client import (
    WaniKaniAPIError,
    WaniKaniClient,
    _SimpleResponse,
)


def _mock_response(
    status_code: int = 200,
    json_data: dict | None = None,
    headers: dict[str, str] | None = None,
    content: bytes | None = None,
) -> _SimpleResponse:
    text = json.dumps(json_data or {}) if content is None else ""
    return _SimpleResponse(
        status_code=status_code,
        text=text,
        content=content if content is not None else text.encode("utf-8"),
        headers=headers or {},
    )


class TestWaniKaniClient(unittest.TestCase):
    def test_rejects_empty_token(self) -> None:
        with self.assertRaises(ValueError):
            WaniKaniClient("   ")

    def test_fetch_paginated_follows_next_url(self) -> None:
        session = MagicMock()
        session.headers = {}
        page1 = _mock_response(
            200,
            {
                "object": "collection",
                "data_updated_at": "2026-01-01T00:00:00.000000Z",
                "pages": {
                    "next_url": "https://api.wanikani.com/v2/subjects?page_after_id=10"
                },
                "data": [{"id": 10, "object": "vocabulary", "data": {"level": 1, "characters": "一"}}],
            },
        )
        page2 = _mock_response(
            200,
            {
                "object": "collection",
                "data_updated_at": "2026-01-02T00:00:00.000000Z",
                "pages": {"next_url": None},
                "data": [{"id": 11, "object": "vocabulary", "data": {"level": 1, "characters": "二"}}],
            },
        )
        session.get.side_effect = [page1, page2]

        client = WaniKaniClient("test-token", session=session)
        items, updated_at = client.fetch_paginated(
            "/subjects", params={"types": "vocabulary"}
        )

        self.assertEqual(len(items), 2)
        self.assertEqual([item["id"] for item in items], [10, 11])
        self.assertEqual(updated_at, "2026-01-02T00:00:00.000000Z")
        self.assertEqual(session.get.call_count, 2)
        self.assertEqual(
            session.get.call_args_list[0].kwargs["params"], {"types": "vocabulary"}
        )
        self.assertIsNone(session.get.call_args_list[1].kwargs["params"])

    def test_retries_on_429_rate_limit(self) -> None:
        session = MagicMock()
        session.headers = {}
        rate_limited = _mock_response(
            429,
            {"error": "Rate limit exceeded"},
            headers={"Retry-After": "2"},
        )
        success = _mock_response(
            200,
            {
                "object": "collection",
                "pages": {"next_url": None},
                "data": [{"id": 2467, "object": "vocabulary", "data": {"level": 1, "characters": "大人"}}],
            },
        )
        session.get.side_effect = [rate_limited, success]
        slept: list[float] = []

        client = WaniKaniClient(
            "test-token",
            session=session,
            sleep_fn=slept.append,
        )
        items, _ = client.fetch_paginated("/subjects")
        self.assertEqual(len(items), 1)
        self.assertEqual(slept, [2.0])

    def test_raises_api_error_on_unauthorized(self) -> None:
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _mock_response(401, {"error": "Unauthorized"})

        client = WaniKaniClient("bad-token", session=session)
        with self.assertRaises(WaniKaniAPIError) as ctx:
            client.fetch_paginated("/subjects")
        self.assertEqual(ctx.exception.status_code, 401)

    def test_fetch_subjects_uses_incremental_cache_and_upgrades_legacy_vocab_cache(self) -> None:
        session = MagicMock()
        session.headers = {}
        # First call returns both kanji and vocabulary for level 1
        kanji_and_vocab_resp = _mock_response(
            200,
            {
                "object": "collection",
                "data_updated_at": "2026-01-05T00:00:00Z",
                "pages": {"next_url": None},
                "data": [
                    {
                        "id": 440,
                        "object": "kanji",
                        "data": {"level": 1, "characters": "一", "hidden_at": None},
                    },
                    {
                        "id": 2467,
                        "object": "vocabulary",
                        "data": {"level": 1, "characters": "大人", "hidden_at": None},
                    },
                ],
            },
        )
        incremental_resp = _mock_response(
            200,
            {
                "object": "collection",
                "data_updated_at": "2026-01-06T00:00:00Z",
                "pages": {"next_url": None},
                "data": [
                    {
                        "id": 2468,
                        "object": "vocabulary",
                        "data": {"level": 1, "characters": "一人", "hidden_at": None},
                    }
                ],
            },
        )
        session.get.side_effect = [kanji_and_vocab_resp, incremental_resp]

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "cache.json"
            # Seed a legacy vocab-only cache (no subject_types key, no kanji)
            cache_path.write_text(
                json.dumps(
                    {
                        "data_updated_at": "2026-01-01T00:00:00Z",
                        "all_levels": False,
                        "subjects": [
                            {
                                "id": 2467,
                                "object": "vocabulary",
                                "data": {"level": 1, "characters": "大人", "hidden_at": None},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            client = WaniKaniClient("test-token", session=session)
            # Requesting kanji+vocabulary must NOT do updated_after because kanji wasn't cached
            first = client.fetch_subjects(
                levels=[1], use_cache=True, cache_path=cache_path
            )
            self.assertEqual(len(first), 2)
            first_call_params = session.get.call_args_list[0].kwargs["params"]
            self.assertNotIn("updated_after", first_call_params)
            self.assertEqual(
                first_call_params["types"], "kanji,vocabulary,kana_vocabulary"
            )

            # Second call SHOULD use updated_after because kanji+vocabulary are now cached
            second = client.fetch_subjects(
                levels=[1], use_cache=True, cache_path=cache_path
            )
            self.assertEqual(len(second), 3)
            second_call_params = session.get.call_args_list[1].kwargs["params"]
            self.assertEqual(
                second_call_params.get("updated_after"), "2026-01-05T00:00:00Z"
            )

    def test_fetch_assignments_filters_by_min_srs_stage(self) -> None:
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _mock_response(
            200,
            {
                "object": "collection",
                "pages": {"next_url": None},
                "data": [
                    {
                        "id": 999,
                        "data": {"subject_id": 2467, "srs_stage": 5},
                    }
                ],
            },
        )

        client = WaniKaniClient("test-token", session=session)
        assignments = client.fetch_assignments(
            levels=[1, 2], unlocked_only=True, min_srs_stage=5
        )
        self.assertIn(2467, assignments)
        self.assertEqual(assignments[2467]["srs_stage"], 5)
        call_params = session.get.call_args.kwargs["params"]
        self.assertEqual(call_params["subject_types"], "kanji,vocabulary,kana_vocabulary")
        self.assertEqual(call_params["srs_stages"], "5,6,7,8,9")
        self.assertEqual(call_params["unlocked"], "true")

    def test_download_vocab_audios_caches_existing_files(self) -> None:
        session = MagicMock()
        session.headers = {}
        session.get.return_value = _mock_response(200, content=b"ID3_FAKE_MP3")

        records = [
            VocabRecord(
                vocab_id="wk_vocab_2467",
                subject_id=2467,
                characters="一",
                level=1,
                primary_meaning="One",
                primary_reading="いち",
                audio_url="https://files.wanikani.com/abc123",
                vocab_audio="[sound:wk_vocab_2467.mp3]",
            )
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_dir = Path(tmpdir) / "audio"
            client = WaniKaniClient("test-token", session=session)

            first_paths = client.download_vocab_audios(records, audio_dir=audio_dir)
            self.assertEqual(len(first_paths), 1)
            self.assertEqual(first_paths[0].read_bytes(), b"ID3_FAKE_MP3")
            self.assertEqual(session.get.call_count, 1)

            # Second call should skip downloading since the file already exists
            second_paths = client.download_vocab_audios(records, audio_dir=audio_dir)
            self.assertEqual(len(second_paths), 1)
            self.assertEqual(session.get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
