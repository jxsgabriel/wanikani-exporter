"""Unit tests for the CLI argument parser and end-to-end command execution."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from wanikani_exporter.cli import build_parser, main, parse_levels, run_download
from wanikani_exporter.wk_client import WaniKaniClient


class TestCLI(unittest.TestCase):
    def test_parse_levels(self) -> None:
        self.assertIsNone(parse_levels(None))
        self.assertIsNone(parse_levels("  "))
        self.assertEqual(parse_levels("1-3,5,8-9"), [1, 2, 3, 5, 8, 9])

        with self.assertRaises(ValueError):
            parse_levels("0-5")
        with self.assertRaises(ValueError):
            parse_levels("10-5")
        with self.assertRaises(ValueError):
            parse_levels("61")

    def test_download_and_build_deck_end_to_end(self) -> None:
        mock_client = MagicMock(spec=WaniKaniClient)
        mock_client.fetch_subjects.return_value = [
            {
                "id": 440,
                "object": "kanji",
                "data": {
                    "level": 1,
                    "characters": "上",
                    "hidden_at": None,
                    "document_url": "https://www.wanikani.com/kanji/%E4%B8%8A",
                    "meanings": [
                        {"meaning": "Above", "primary": True, "accepted_answer": True},
                        {"meaning": "Up", "primary": False, "accepted_answer": True},
                    ],
                    "readings": [
                        {
                            "type": "onyomi",
                            "reading": "じょう",
                            "primary": True,
                            "accepted_answer": True,
                        },
                        {
                            "type": "kunyomi",
                            "reading": "うえ",
                            "primary": False,
                            "accepted_answer": False,
                        },
                    ],
                },
            },
            {
                "id": 2467,
                "object": "vocabulary",
                "data": {
                    "level": 1,
                    "characters": "大人",
                    "hidden_at": None,
                    "document_url": "https://www.wanikani.com/vocabulary/%E5%A4%A7%E4%BA%BA",
                    "meanings": [
                        {"meaning": "Adult", "primary": True, "accepted_answer": True}
                    ],
                    "readings": [
                        {"reading": "おとな", "primary": True, "accepted_answer": True}
                    ],
                    "parts_of_speech": ["noun"],
                    "pronunciation_audios": [
                        {
                            "url": "https://files.wanikani.com/male-mp3",
                            "content_type": "audio/mpeg",
                            "metadata": {"gender": "male", "pronunciation": "おとな"},
                        }
                    ],
                    "context_sentences": [
                        {
                            "ja": "もう大人なんだから、ちゃんとしなさい。",
                            "en": "You are an adult now, so behave yourself.",
                        }
                    ],
                },
            },
        ]
        mock_client.download_vocab_audios.return_value = []

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            kanji_json = tmp_path / "kanji.json"
            kanji_csv = tmp_path / "kanji.csv"
            vocab_json = tmp_path / "vocab.json"
            vocab_csv = tmp_path / "vocab.csv"
            sentences_json = tmp_path / "sentences.json"
            sentences_csv = tmp_path / "sentences.csv"
            vocab_audio_dir = tmp_path / "audio"
            apkg_out = tmp_path / "wanikani.apkg"

            parser = build_parser()
            dl_args = parser.parse_args(
                [
                    "download",
                    "--levels",
                    "1-3",
                    "--kanji-json-out",
                    str(kanji_json),
                    "--kanji-csv-out",
                    str(kanji_csv),
                    "--vocab-json-out",
                    str(vocab_json),
                    "--vocab-csv-out",
                    str(vocab_csv),
                    "--json-out",
                    str(sentences_json),
                    "--csv-out",
                    str(sentences_csv),
                    "--vocab-audio-dir",
                    str(vocab_audio_dir),
                    "--no-cache",
                ]
            )
            downloaded = run_download(dl_args, client=mock_client)
            self.assertEqual(len(downloaded.kanji), 1)
            self.assertEqual(len(downloaded.vocabulary), 1)
            self.assertEqual(len(downloaded.sentences), 1)
            self.assertTrue(kanji_json.is_file())
            self.assertTrue(vocab_json.is_file())
            self.assertTrue(sentences_json.is_file())
            mock_client.download_vocab_audios.assert_called_once()

            exit_code = main(
                [
                    "build-deck",
                    "--kanji-input",
                    str(kanji_json),
                    "--vocab-input",
                    str(vocab_json),
                    "--input",
                    str(sentences_json),
                    "--vocab-audio-dir",
                    str(vocab_audio_dir),
                    "--output",
                    str(apkg_out),
                ]
            )
            self.assertEqual(exit_code, 0)
            self.assertTrue(apkg_out.is_file())


if __name__ == "__main__":
    unittest.main()
