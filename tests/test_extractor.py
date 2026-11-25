"""Unit tests for kanji, vocabulary, and sentence extraction and JSON/CSV serialization."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from wanikani_exporter.extractor import (
    extract_kanji_records,
    extract_sentence_records,
    extract_vocab_records,
    load_existing_audio_map,
    load_existing_kanji_audio_map,
    load_kanji,
    load_sentences,
    load_vocab,
    save_kanji_csv,
    save_kanji_json,
    save_sentences_csv,
    save_sentences_json,
    save_vocab_csv,
    save_vocab_json,
    select_vocab_audio,
)


def _sample_subjects() -> list[dict]:
    return [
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
                    {"meaning": "Over", "primary": False, "accepted_answer": True},
                ],
                "auxiliary_meanings": [
                    {"meaning": "Top", "type": "whitelist"},
                    {"meaning": "Down", "type": "blacklist"},
                ],
                "readings": [
                    {
                        "type": "onyomi",
                        "reading": "じょう",
                        "primary": True,
                        "accepted_answer": True,
                    },
                    {
                        "type": "onyomi",
                        "reading": "しょう",
                        "primary": True,
                        "accepted_answer": True,
                    },
                    {
                        "type": "kunyomi",
                        "reading": "うえ",
                        "primary": False,
                        "accepted_answer": False,
                    },
                    {
                        "type": "kunyomi",
                        "reading": "あ",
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
                "characters": "七",
                "hidden_at": None,
                "document_url": "https://www.wanikani.com/vocabulary/%E4%B8%83",
                "meanings": [
                    {"meaning": "Seven", "primary": True, "accepted_answer": True},
                    {"meaning": "Lucky Seven", "primary": False, "accepted_answer": True},
                ],
                "auxiliary_meanings": [
                    {"meaning": "7", "type": "whitelist"},
                ],
                "readings": [
                    {"reading": "なな", "primary": True, "accepted_answer": True},
                    {"reading": "しち", "primary": False, "accepted_answer": True},
                ],
                "parts_of_speech": ["numeral", "ichidan verb"],
                "pronunciation_audios": [
                    {
                        "url": "https://files.wanikani.com/female-mp3-nana",
                        "content_type": "audio/mpeg",
                        "metadata": {"gender": "female", "pronunciation": "なな"},
                    },
                    {
                        "url": "https://files.wanikani.com/male-webm-nana",
                        "content_type": "audio/webm",
                        "metadata": {"gender": "male", "pronunciation": "なな"},
                    },
                    {
                        "url": "https://files.wanikani.com/male-mp3-shichi",
                        "content_type": "audio/mpeg",
                        "metadata": {"gender": "male", "pronunciation": "しち"},
                    },
                    {
                        "url": "https://files.wanikani.com/male-mp3-nana",
                        "content_type": "audio/mpeg",
                        "metadata": {"gender": "male", "pronunciation": "なな"},
                    },
                ],
                "context_sentences": [
                    {
                        "ja": "七時に起きます。",
                        "en": "I wake up at seven o'clock.",
                    },
                ],
            },
        },
        {
            "id": 9200,
            "object": "kana_vocabulary",
            "data": {
                "level": 2,
                "characters": "これ",
                "hidden_at": None,
                "document_url": "https://www.wanikani.com/vocabulary/%E3%81%93%E3%82%8C",
                "meanings": [
                    {"meaning": "This", "primary": True, "accepted_answer": True},
                ],
                "parts_of_speech": ["pronoun"],
                "pronunciation_audios": [
                    {
                        "url": "https://files.wanikani.com/male-webm-kore",
                        "content_type": "audio/webm",
                        "metadata": {"gender": "male", "pronunciation": "これ"},
                    },
                    {
                        "url": "https://files.wanikani.com/female-mp3-kore",
                        "content_type": "audio/mpeg",
                        "metadata": {"gender": "female", "pronunciation": "これ"},
                    },
                ],
                "context_sentences": [
                    {
                        "ja": "これはペンです。",
                        "en": "This is a pen.",
                    }
                ],
            },
        },
    ]


class TestExtractor(unittest.TestCase):
    def test_extracts_kanji_with_multiple_primary_readings_and_official_meanings_only(self) -> None:
        records = extract_kanji_records(
            _sample_subjects(),
            assignments_by_subject={440: {"subject_id": 440, "srs_stage": 5}},
            existing_audio_by_id={"wk_kanji_440": "[sound:wk_kanji_440.mp3]"},
        )
        self.assertEqual(len(records), 1)
        kanji = records[0]
        self.assertEqual(kanji.kanji_id, "wk_kanji_440")
        self.assertEqual(kanji.characters, "上")
        self.assertEqual(kanji.primary_meaning, "Above")
        # Excludes auxiliary_meanings ("Top", "Down")
        self.assertEqual(kanji.alternate_meanings, ["Up", "Over"])
        # First primary accepted reading vs remaining accepted readings vs full accepted list
        self.assertEqual(kanji.main_reading, "じょう")
        self.assertEqual(kanji.additional_accepted_readings, ["しょう"])
        self.assertEqual(kanji.accepted_readings, ["じょう", "しょう"])
        # On'yomi & Kun'yomi include both accepted and non-accepted readings
        self.assertEqual(kanji.onyomi_readings, ["じょう", "しょう"])
        self.assertEqual(kanji.kunyomi_readings, ["うえ", "あ"])
        self.assertEqual(kanji.srs_stage, 5)
        self.assertEqual(kanji.kanji_audio, "[sound:wk_kanji_440.mp3]")

    def test_select_vocab_audio_priority_order(self) -> None:
        # 1. Male audio/mpeg matching primary_reading beats male mpeg other reading, male webm, female mp3
        url, ext = select_vocab_audio(
            [
                {"url": "u_fem_webm", "content_type": "audio/webm", "metadata": {"gender": "female", "pronunciation": "なな"}},
                {"url": "u_fem_mp3", "content_type": "audio/mpeg", "metadata": {"gender": "female", "pronunciation": "なな"}},
                {"url": "u_male_webm", "content_type": "audio/webm", "metadata": {"gender": "male", "pronunciation": "なな"}},
                {"url": "u_male_mp3_other", "content_type": "audio/mpeg", "metadata": {"gender": "male", "pronunciation": "しち"}},
                {"url": "u_male_mp3_primary", "content_type": "audio/mpeg", "metadata": {"gender": "male", "pronunciation": "なな"}},
            ],
            primary_reading="なな",
        )
        self.assertEqual((url, ext), ("u_male_mp3_primary", ".mp3"))

        # 2. Male non-mp3 beats female mp3
        url, ext = select_vocab_audio(
            [
                {"url": "u_fem_mp3", "content_type": "audio/mpeg", "metadata": {"gender": "female", "pronunciation": "これ"}},
                {"url": "u_male_webm", "content_type": "audio/webm", "metadata": {"gender": "male", "pronunciation": "これ"}},
            ],
            primary_reading="これ",
        )
        self.assertEqual((url, ext), ("u_male_webm", ".webm"))

        # 3. Female mp3 beats female non-mp3
        url, ext = select_vocab_audio(
            [
                {"url": "u_fem_webm", "content_type": "audio/webm", "metadata": {"gender": "female", "pronunciation": "これ"}},
                {"url": "u_fem_mp3", "content_type": "audio/mpeg", "metadata": {"gender": "female", "pronunciation": "これ"}},
            ],
            primary_reading="これ",
        )
        self.assertEqual((url, ext), ("u_fem_mp3", ".mp3"))

        # 4. Female non-mp3 used if it is the only option
        url, ext = select_vocab_audio(
            [
                {"url": "u_fem_ogg", "content_type": "audio/ogg", "metadata": {"gender": "female", "pronunciation": "これ"}},
            ],
            primary_reading="これ",
        )
        self.assertEqual((url, ext), ("u_fem_ogg", ".ogg"))

        # 5. Empty list returns empty strings
        self.assertEqual(select_vocab_audio([], "これ"), ("", ""))

    def test_extracts_vocab_and_sentences_ignoring_kanji(self) -> None:
        vocab_records = extract_vocab_records(_sample_subjects())
        self.assertEqual(len(vocab_records), 2)

        first = vocab_records[0]
        self.assertEqual(first.vocab_id, "wk_vocab_2467")
        self.assertEqual(first.primary_meaning, "Seven")
        self.assertEqual(first.alternate_meanings, ["Lucky Seven"])
        self.assertEqual(first.primary_reading, "なな")
        self.assertEqual(first.all_readings, ["なな", "しち"])
        self.assertEqual(first.audio_url, "https://files.wanikani.com/male-mp3-nana")
        self.assertEqual(first.vocab_audio, "[sound:wk_vocab_2467.mp3]")

        kana_vocab = vocab_records[1]
        self.assertEqual(kana_vocab.vocab_id, "wk_vocab_9200")
        self.assertEqual(kana_vocab.primary_reading, "これ")
        self.assertEqual(kana_vocab.all_readings, ["これ"])
        # Prefers male webm over female mp3 per 4-tier priority
        self.assertEqual(kana_vocab.audio_url, "https://files.wanikani.com/male-webm-kore")
        self.assertEqual(kana_vocab.vocab_audio, "[sound:wk_vocab_9200.webm]")

        sentence_records = extract_sentence_records(_sample_subjects())
        self.assertEqual(len(sentence_records), 2)
        self.assertEqual(sentence_records[0].sentence_id, "wk_2467_0")
        self.assertEqual(sentence_records[1].sentence_id, "wk_9200_0")

    def test_json_and_csv_round_trips_for_all_three_types(self) -> None:
        kanji = extract_kanji_records(
            _sample_subjects(),
            existing_audio_by_id={"wk_kanji_440": "[sound:wk_kanji_440.mp3]"},
        )
        vocab = extract_vocab_records(_sample_subjects())
        sentences = extract_sentence_records(
            _sample_subjects(),
            existing_audio_by_id={"wk_2467_0": "[sound:wk_2467_0.mp3]"},
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            save_kanji_json(kanji, tmp / "kanji.json")
            save_kanji_csv(kanji, tmp / "kanji.csv")
            save_vocab_json(vocab, tmp / "vocab.json")
            save_vocab_csv(vocab, tmp / "vocab.csv")
            save_sentences_json(sentences, tmp / "sentences.json")
            save_sentences_csv(sentences, tmp / "sentences.csv")

            self.assertEqual(load_kanji(tmp / "kanji.json"), kanji)
            self.assertEqual(load_kanji(tmp / "kanji.csv"), kanji)
            self.assertEqual(
                load_existing_kanji_audio_map(tmp / "kanji.json"),
                {"wk_kanji_440": "[sound:wk_kanji_440.mp3]"},
            )

            self.assertEqual(load_vocab(tmp / "vocab.json"), vocab)
            self.assertEqual(load_vocab(tmp / "vocab.csv"), vocab)

            self.assertEqual(load_sentences(tmp / "sentences.json"), sentences)
            self.assertEqual(load_sentences(tmp / "sentences.csv"), sentences)
            self.assertEqual(
                load_existing_audio_map(tmp / "sentences.json"),
                {"wk_2467_0": "[sound:wk_2467_0.mp3]"},
            )


if __name__ == "__main__":
    unittest.main()
