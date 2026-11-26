"""Unit tests for the multi-subdeck Anki `.apkg` deck builder."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile

from wanikani_exporter.anki_builder import (
    BACK_TEMPLATE,
    CARD_CSS,
    FRONT_TEMPLATE,
    KANJI_BACK_TEMPLATE,
    KANJI_FRONT_TEMPLATE,
    KANJI_MODEL_FIELDS,
    MODEL_FIELDS,
    VOCAB_FRONT_TEMPLATE,
    VOCAB_MODEL_FIELDS,
    WANIKANI_KANJI_MODEL_ID,
    WANIKANI_SENTENCE_MODEL_ID,
    WANIKANI_VOCAB_MODEL_ID,
    build_anki_deck,
    build_kanji_note_fields,
    build_kanji_note_tags,
    build_note_fields,
    build_note_tags,
    build_vocab_note_fields,
    build_vocab_note_tags,
    deterministic_guid,
)
from wanikani_exporter.models import KanjiRecord, VocabRecord, VocabSentenceRecord


def _sample_kanji() -> list[KanjiRecord]:
    return [
        KanjiRecord(
            kanji_id="wk_kanji_440",
            subject_id=440,
            characters="上",
            level=1,
            primary_meaning="Above",
            alternate_meanings=["Up", "Over"],
            main_reading="じょう",
            additional_accepted_readings=["しょう"],
            accepted_readings=["じょう", "しょう"],
            onyomi_readings=["じょう", "しょう"],
            kunyomi_readings=["うえ", "あ"],
            document_url="https://www.wanikani.com/kanji/%E4%B8%8A",
            srs_stage=5,
            kanji_audio="",
        )
    ]


def _sample_vocab() -> list[VocabRecord]:
    return [
        VocabRecord(
            vocab_id="wk_vocab_2467",
            subject_id=2467,
            characters="大人",
            level=1,
            primary_meaning="Adult",
            alternate_meanings=["Mature"],
            primary_reading="おとな",
            all_readings=["おとな"],
            parts_of_speech=["noun", "ichidan verb"],
            audio_url="https://files.wanikani.com/male-mp3",
            vocab_audio="[sound:wk_vocab_2467.mp3]",
            document_url="https://www.wanikani.com/vocabulary/%E5%A4%A7%E4%BA%BA",
            srs_stage=5,
        )
    ]


def _sample_sentences() -> list[VocabSentenceRecord]:
    return [
        VocabSentenceRecord(
            sentence_id="wk_2467_0",
            subject_id=2467,
            sentence_index=0,
            characters="大人",
            primary_reading="おとな",
            all_readings=["おとな"],
            primary_meaning="Adult",
            all_meanings=["Adult", "Mature"],
            parts_of_speech=["noun", "godan verb"],
            level=1,
            sentence_ja="もう大人なんだから、ちゃんとしなさい。",
            sentence_en="You are an adult now, so behave yourself.",
            document_url="https://www.wanikani.com/vocabulary/%E5%A4%A7%E4%BA%BA",
            srs_stage=5,
            sentence_audio="[sound:wk_2467_0.mp3]",
        ),
        VocabSentenceRecord(
            sentence_id="wk_9200_0",
            subject_id=9200,
            sentence_index=0,
            characters="これ",
            primary_reading="これ",
            all_readings=["これ"],
            primary_meaning="This",
            all_meanings=["This"],
            parts_of_speech=["pronoun"],
            level=2,
            sentence_ja="これはペンです。",
            sentence_en="This is a pen.",
            document_url="https://www.wanikani.com/vocabulary/%E3%81%93%E3%82%8C",
            srs_stage=None,
            sentence_audio="",
        ),
    ]


class TestAnkiBuilder(unittest.TestCase):
    def test_deterministic_guid_is_stable(self) -> None:
        guid1 = deterministic_guid("wk_2467_0")
        guid2 = deterministic_guid("wk_2467_0")
        guid_other = deterministic_guid("wk_2467_1")
        self.assertEqual(guid1, guid2)
        self.assertNotEqual(guid1, guid_other)
        self.assertTrue(len(guid1) > 5)

    def test_kanji_fields_templates_and_tags(self) -> None:
        rec = _sample_kanji()[0]
        fields = build_kanji_note_fields(rec)
        self.assertEqual(len(fields), len(KANJI_MODEL_FIELDS))
        self.assertEqual(fields[0], "wk_kanji_440")
        self.assertEqual(fields[1], "上")
        self.assertEqual(fields[2], "1")
        self.assertEqual(fields[3], "Above")
        self.assertEqual(fields[4], "Up, Over")
        self.assertEqual(fields[5], "じょう")
        self.assertEqual(fields[6], "しょう")
        self.assertEqual(fields[7], "じょう, しょう")
        self.assertEqual(fields[8], "じょう, しょう")
        self.assertEqual(fields[9], "うえ, あ")
        self.assertEqual(fields[10], "")

        # Audio field must only appear on Back, not Front
        self.assertNotIn("KanjiAudio", KANJI_FRONT_TEMPLATE)
        self.assertIn("{{KanjiAudio}}", KANJI_BACK_TEMPLATE)
        self.assertIn("{{AcceptedReadings}}", KANJI_BACK_TEMPLATE)
        # Card type & level badges with WaniKani colors
        self.assertIn(">KANJI<", KANJI_FRONT_TEMPLATE)
        self.assertIn("wk-badge-kanji", KANJI_FRONT_TEMPLATE)
        self.assertIn(">VOCABULARY<", VOCAB_FRONT_TEMPLATE)
        self.assertIn("wk-badge-vocab", VOCAB_FRONT_TEMPLATE)
        self.assertIn(">SENTENCE<", FRONT_TEMPLATE)
        self.assertIn("wk-badge-sentence", FRONT_TEMPLATE)
        self.assertIn("#ff00aa", CARD_CSS)
        self.assertIn("#aa00ff", CARD_CSS)
        self.assertIn("#0b3d24", CARD_CSS)

        tags = build_kanji_note_tags(rec)
        self.assertEqual(tags, ["wanikani_kanji", "kanji", "wk::level::01", "wk::srs::guru"])

    def test_vocab_fields_and_tags(self) -> None:
        rec = _sample_vocab()[0]
        fields = build_vocab_note_fields(rec)
        self.assertEqual(len(fields), len(VOCAB_MODEL_FIELDS))
        self.assertEqual(fields[0], "wk_vocab_2467")
        self.assertEqual(fields[1], "大人")
        self.assertEqual(fields[3], "Adult")
        self.assertEqual(fields[4], "Mature")
        self.assertEqual(fields[5], "おとな")
        self.assertEqual(fields[6], "おとな")
        self.assertEqual(fields[7], "noun, ichidan verb")
        self.assertEqual(fields[8], "[sound:wk_vocab_2467.mp3]")

        tags = build_vocab_note_tags(rec)
        self.assertEqual(
            tags,
            ["wanikani_vocabulary", "wk::level::01", "wk::srs::guru", "noun", "ichidan_verb"],
        )

    def test_sentence_fields_and_listening_templates_and_tags(self) -> None:
        rec = _sample_sentences()[0]
        fields = build_note_fields(rec, highlight_vocab=True)
        self.assertEqual(len(fields), len(MODEL_FIELDS))
        self.assertEqual(fields[0], "wk_2467_0")
        self.assertEqual(fields[1], "もう大人なんだから、ちゃんとしなさい。")
        self.assertNotIn("<span", fields[1])
        self.assertIn('<span class="vocab-hl">大人</span>', fields[2])
        self.assertEqual(fields[4], "[sound:wk_2467_0.mp3]")

        # Listening focus: audio on Front only, Back avoids {{FrontSide}} / duplicate audio
        self.assertIn("{{SentenceAudio}}", FRONT_TEMPLATE)
        self.assertNotIn("{{SentenceAudio}}", BACK_TEMPLATE)
        self.assertNotIn("{{FrontSide}}", BACK_TEMPLATE)

        tags = build_note_tags(rec)
        self.assertEqual(
            tags,
            [
                "wanikani",
                "wanikani_sentences",
                "wk::level::01",
                "wk::srs::guru",
                "noun",
                "godan_verb",
            ],
        )

    def test_build_anki_deck_creates_three_subdecks_models_and_media(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            vocab_audio_dir = tmp_path / "vocab_audio"
            vocab_audio_dir.mkdir()
            (vocab_audio_dir / "wk_vocab_2467.mp3").write_bytes(b"FAKE_VOCAB_MP3")

            tts_media_dir = tmp_path / "tts_audio"
            tts_media_dir.mkdir()
            (tts_media_dir / "wk_2467_0.mp3").write_bytes(b"FAKE_SENTENCE_MP3")

            apkg_path = tmp_path / "output" / "wanikani.apkg"
            build_anki_deck(
                kanji_records=_sample_kanji(),
                vocab_records=_sample_vocab(),
                sentence_records=_sample_sentences(),
                output_path=apkg_path,
                deck_name="WaniKani",
                vocab_audio_dir=vocab_audio_dir,
                media_dir=tts_media_dir,
            )

            self.assertTrue(apkg_path.is_file())
            with zipfile.ZipFile(apkg_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("media", names)
                media_map = json.loads(zf.read("media").decode("utf-8"))
                self.assertIn("wk_vocab_2467.mp3", media_map.values())
                self.assertIn("wk_2467_0.mp3", media_map.values())

                db_member = (
                    "collection.anki2"
                    if "collection.anki2" in names
                    else "collection.anki21"
                )
                extracted_db = tmp_path / "collection.anki2"
                extracted_db.write_bytes(zf.read(db_member))

                conn = sqlite3.connect(str(extracted_db))
                try:
                    cursor = conn.cursor()
                    cursor.execute("SELECT mid, guid, flds, tags FROM notes ORDER BY id")
                    note_rows = cursor.fetchall()
                    # 1 kanji + 1 vocab + 2 sentences = 4 notes
                    self.assertEqual(len(note_rows), 4)
                    self.assertEqual(note_rows[0][0], WANIKANI_KANJI_MODEL_ID)
                    self.assertEqual(note_rows[0][1], deterministic_guid("wk_kanji_440"))
                    self.assertEqual(note_rows[1][0], WANIKANI_VOCAB_MODEL_ID)
                    self.assertEqual(note_rows[1][1], deterministic_guid("wk_vocab_2467"))
                    self.assertEqual(note_rows[2][0], WANIKANI_SENTENCE_MODEL_ID)
                    self.assertEqual(note_rows[2][1], deterministic_guid("wk_2467_0"))

                    cursor.execute("SELECT models, decks FROM col")
                    models_str, decks_str = cursor.fetchone()
                    models_dict = json.loads(models_str)
                    self.assertIn(str(WANIKANI_KANJI_MODEL_ID), models_dict)
                    self.assertIn(str(WANIKANI_VOCAB_MODEL_ID), models_dict)
                    self.assertIn(str(WANIKANI_SENTENCE_MODEL_ID), models_dict)

                    decks_dict = json.loads(decks_str)
                    deck_names = {d["name"] for d in decks_dict.values()}
                    self.assertIn("WaniKani::Level 01::01 Kanji", deck_names)
                    self.assertIn("WaniKani::Level 01::02 Vocabulary", deck_names)
                    self.assertIn("WaniKani::Level 01::03 Sentences", deck_names)
                    self.assertIn("WaniKani::Level 02::03 Sentences", deck_names)
                finally:
                    conn.close()


if __name__ == "__main__":
    unittest.main()
