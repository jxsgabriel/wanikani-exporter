"""Extract kanji, vocabulary, and context sentences from WaniKani payloads and read/write JSON & CSV."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from wanikani_exporter.models import (
    KanjiRecord,
    VocabRecord,
    VocabSentenceRecord,
    make_kanji_id,
    make_sentence_id,
    make_vocab_id,
)


KANJI_CSV_FIELDNAMES = [
    "kanji_id",
    "subject_id",
    "characters",
    "level",
    "primary_meaning",
    "alternate_meanings",
    "main_reading",
    "additional_accepted_readings",
    "accepted_readings",
    "onyomi_readings",
    "kunyomi_readings",
    "document_url",
    "srs_stage",
    "kanji_audio",
]

VOCAB_CSV_FIELDNAMES = [
    "vocab_id",
    "subject_id",
    "characters",
    "level",
    "primary_meaning",
    "alternate_meanings",
    "primary_reading",
    "all_readings",
    "parts_of_speech",
    "audio_url",
    "vocab_audio",
    "document_url",
    "srs_stage",
]

CSV_FIELDNAMES = [
    "sentence_id",
    "subject_id",
    "sentence_index",
    "characters",
    "primary_reading",
    "all_readings",
    "primary_meaning",
    "all_meanings",
    "parts_of_speech",
    "level",
    "sentence_ja",
    "sentence_en",
    "document_url",
    "srs_stage",
    "sentence_audio",
]

_AUDIO_EXTENSIONS: dict[str, str] = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/mp4": ".m4a",
}


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _extract_official_meanings(meanings_raw: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Extract primary meaning and official WaniKani alternate meanings from `data.meanings`.

    Intentionally excludes `auxiliary_meanings` and does not read user study materials,
    so only official WaniKani meanings are included.
    """
    primary_list = _dedupe_preserve_order(
        [
            str(m["meaning"]).strip()
            for m in meanings_raw
            if m.get("primary") and m.get("meaning")
        ]
    )
    non_primary_list = _dedupe_preserve_order(
        [
            str(m["meaning"]).strip()
            for m in meanings_raw
            if not m.get("primary") and m.get("meaning")
        ]
    )
    if primary_list:
        primary_meaning = primary_list[0]
        alternate_meanings = _dedupe_preserve_order(primary_list[1:] + non_primary_list)
    elif non_primary_list:
        primary_meaning = non_primary_list[0]
        alternate_meanings = non_primary_list[1:]
    else:
        primary_meaning = ""
        alternate_meanings = []
    return primary_meaning, alternate_meanings


def select_vocab_audio(
    pronunciation_audios: list[dict[str, Any]],
    primary_reading: str = "",
) -> tuple[str, str]:
    """Select the best vocabulary pronunciation audio URL and file extension.

    Priority order:
      1. Male `audio/mpeg` (.mp3)
      2. Male non-`audio/mpeg` (e.g. .webm / .ogg)
      3. Female `audio/mpeg` (.mp3)
      4. Female non-`audio/mpeg`
      5. Any other available audio

    Within each tier, prefers an entry whose `metadata.pronunciation` matches `primary_reading`.
    """
    candidates: list[tuple[tuple[int, int, int], str, str]] = []
    for idx, entry in enumerate(pronunciation_audios):
        url = str(entry.get("url") or "").strip()
        if not url:
            continue
        content_type = str(entry.get("content_type") or "").strip().lower()
        metadata = entry.get("metadata") or {}
        gender = str(metadata.get("gender") or "").strip().lower()
        pronunciation = str(metadata.get("pronunciation") or "").strip()

        is_mpeg = content_type in ("audio/mpeg", "audio/mp3")
        if gender == "male" and is_mpeg:
            tier = 0
        elif gender == "male":
            tier = 1
        elif gender == "female" and is_mpeg:
            tier = 2
        elif gender == "female":
            tier = 3
        else:
            tier = 4

        reading_mismatch = 0 if (primary_reading and pronunciation == primary_reading) else 1
        ext = _AUDIO_EXTENSIONS.get(content_type, ".mp3")
        candidates.append(((tier, reading_mismatch, idx), url, ext))

    if not candidates:
        return "", ""

    candidates.sort(key=lambda item: item[0])
    _, best_url, best_ext = candidates[0]
    return best_url, best_ext


def extract_kanji_records(
    subjects: list[dict[str, Any]],
    assignments_by_subject: dict[int, dict[str, Any]] | None = None,
    filter_by_assignments: bool = False,
    existing_audio_by_id: dict[str, str] | None = None,
) -> list[KanjiRecord]:
    """Convert raw WaniKani kanji subject objects into `KanjiRecord` entries."""
    records: list[KanjiRecord] = []
    audio_map = existing_audio_by_id or {}

    for subject in subjects:
        if subject.get("object") != "kanji":
            continue

        subject_id = int(subject["id"])
        if filter_by_assignments:
            if not assignments_by_subject or subject_id not in assignments_by_subject:
                continue

        data = subject.get("data") or {}
        if data.get("hidden_at") is not None:
            continue

        characters = str(data.get("characters") or "").strip()
        if not characters:
            continue

        level = int(data.get("level", 1))
        document_url = str(data.get("document_url") or "").strip()
        primary_meaning, alternate_meanings = _extract_official_meanings(
            data.get("meanings") or []
        )

        readings_raw = data.get("readings") or []
        primary_accepted = _dedupe_preserve_order(
            [
                str(r["reading"]).strip()
                for r in readings_raw
                if r.get("primary") and r.get("accepted_answer") and r.get("reading")
            ]
        )
        other_accepted = _dedupe_preserve_order(
            [
                str(r["reading"]).strip()
                for r in readings_raw
                if not r.get("primary") and r.get("accepted_answer") and r.get("reading")
            ]
        )
        accepted_readings = _dedupe_preserve_order(primary_accepted + other_accepted)
        if not accepted_readings:
            fallback_readings = _dedupe_preserve_order(
                [
                    str(r["reading"]).strip()
                    for r in readings_raw
                    if r.get("reading")
                ]
            )
            accepted_readings = fallback_readings[:1]

        main_reading = accepted_readings[0] if accepted_readings else ""
        additional_accepted_readings = accepted_readings[1:]

        # Include both accepted and non-accepted on'yomi and kun'yomi readings
        onyomi_readings = _dedupe_preserve_order(
            [
                str(r["reading"]).strip()
                for r in readings_raw
                if r.get("type") == "onyomi" and r.get("reading")
            ]
        )
        kunyomi_readings = _dedupe_preserve_order(
            [
                str(r["reading"]).strip()
                for r in readings_raw
                if r.get("type") == "kunyomi" and r.get("reading")
            ]
        )

        srs_stage: int | None = None
        if assignments_by_subject and subject_id in assignments_by_subject:
            raw_stage = assignments_by_subject[subject_id].get("srs_stage")
            if raw_stage is not None:
                srs_stage = int(raw_stage)

        kanji_id = make_kanji_id(subject_id)
        records.append(
            KanjiRecord(
                kanji_id=kanji_id,
                subject_id=subject_id,
                characters=characters,
                level=level,
                primary_meaning=primary_meaning,
                alternate_meanings=alternate_meanings,
                main_reading=main_reading,
                additional_accepted_readings=additional_accepted_readings,
                accepted_readings=accepted_readings,
                onyomi_readings=onyomi_readings,
                kunyomi_readings=kunyomi_readings,
                document_url=document_url,
                srs_stage=srs_stage,
                kanji_audio=audio_map.get(kanji_id, ""),
            )
        )

    return records


def extract_vocab_records(
    subjects: list[dict[str, Any]],
    assignments_by_subject: dict[int, dict[str, Any]] | None = None,
    filter_by_assignments: bool = False,
) -> list[VocabRecord]:
    """Convert raw WaniKani vocabulary / kana_vocabulary subjects into `VocabRecord` entries."""
    records: list[VocabRecord] = []

    for subject in subjects:
        obj_type = subject.get("object")
        if obj_type and obj_type not in ("vocabulary", "kana_vocabulary"):
            continue

        subject_id = int(subject["id"])
        if filter_by_assignments:
            if not assignments_by_subject or subject_id not in assignments_by_subject:
                continue

        data = subject.get("data") or {}
        if data.get("hidden_at") is not None:
            continue

        characters = str(data.get("characters") or "").strip()
        if not characters:
            continue

        level = int(data.get("level", 1))
        document_url = str(data.get("document_url") or "").strip()
        parts_of_speech = [
            str(pos).strip()
            for pos in (data.get("parts_of_speech") or [])
            if str(pos).strip()
        ]
        primary_meaning, alternate_meanings = _extract_official_meanings(
            data.get("meanings") or []
        )

        readings_raw = data.get("readings") or []
        if readings_raw:
            primary_readings = _dedupe_preserve_order(
                [
                    str(r["reading"]).strip()
                    for r in readings_raw
                    if r.get("primary") and r.get("reading")
                ]
            )
            secondary_readings = _dedupe_preserve_order(
                [
                    str(r["reading"]).strip()
                    for r in readings_raw
                    if not r.get("primary")
                    and r.get("accepted_answer", True)
                    and r.get("reading")
                ]
            )
            all_readings = _dedupe_preserve_order(primary_readings + secondary_readings)
            primary_reading = (
                primary_readings[0]
                if primary_readings
                else (all_readings[0] if all_readings else characters)
            )
        else:
            primary_reading = characters
            all_readings = [characters]

        audio_url, audio_ext = select_vocab_audio(
            data.get("pronunciation_audios") or [],
            primary_reading=primary_reading,
        )
        vocab_id = make_vocab_id(subject_id)
        vocab_audio = f"[sound:{vocab_id}{audio_ext}]" if audio_url else ""

        srs_stage: int | None = None
        if assignments_by_subject and subject_id in assignments_by_subject:
            raw_stage = assignments_by_subject[subject_id].get("srs_stage")
            if raw_stage is not None:
                srs_stage = int(raw_stage)

        records.append(
            VocabRecord(
                vocab_id=vocab_id,
                subject_id=subject_id,
                characters=characters,
                level=level,
                primary_meaning=primary_meaning,
                alternate_meanings=alternate_meanings,
                primary_reading=primary_reading,
                all_readings=all_readings,
                parts_of_speech=parts_of_speech,
                audio_url=audio_url,
                vocab_audio=vocab_audio,
                document_url=document_url,
                srs_stage=srs_stage,
            )
        )

    return records


def extract_sentence_records(
    subjects: list[dict[str, Any]],
    assignments_by_subject: dict[int, dict[str, Any]] | None = None,
    filter_by_assignments: bool = False,
    existing_audio_by_id: dict[str, str] | None = None,
) -> list[VocabSentenceRecord]:
    """Convert raw WaniKani subject objects into flat `VocabSentenceRecord` entries."""
    records: list[VocabSentenceRecord] = []
    audio_map = existing_audio_by_id or {}

    for subject in subjects:
        obj_type = subject.get("object")
        if obj_type and obj_type not in ("vocabulary", "kana_vocabulary"):
            continue

        subject_id = int(subject["id"])
        if filter_by_assignments:
            if not assignments_by_subject or subject_id not in assignments_by_subject:
                continue

        data = subject.get("data") or {}
        if data.get("hidden_at") is not None:
            continue

        context_sentences = data.get("context_sentences") or []
        if not context_sentences:
            continue

        characters = str(data.get("characters") or "").strip()
        level = int(data.get("level", 1))
        document_url = str(data.get("document_url") or "").strip()
        parts_of_speech = [
            str(pos).strip()
            for pos in (data.get("parts_of_speech") or [])
            if str(pos).strip()
        ]

        meanings_raw = data.get("meanings") or []
        primary_meanings = [
            str(m["meaning"]).strip()
            for m in meanings_raw
            if m.get("primary") and m.get("meaning")
        ]
        secondary_meanings = [
            str(m["meaning"]).strip()
            for m in meanings_raw
            if not m.get("primary")
            and m.get("accepted_answer", True)
            and m.get("meaning")
        ]
        all_meanings = primary_meanings + secondary_meanings
        primary_meaning = (
            primary_meanings[0]
            if primary_meanings
            else (all_meanings[0] if all_meanings else "")
        )

        readings_raw = data.get("readings") or []
        if readings_raw:
            primary_readings = [
                str(r["reading"]).strip()
                for r in readings_raw
                if r.get("primary") and r.get("reading")
            ]
            secondary_readings = [
                str(r["reading"]).strip()
                for r in readings_raw
                if not r.get("primary")
                and r.get("accepted_answer", True)
                and r.get("reading")
            ]
            all_readings = primary_readings + secondary_readings
            primary_reading = (
                primary_readings[0]
                if primary_readings
                else (all_readings[0] if all_readings else characters)
            )
        else:
            primary_reading = characters
            all_readings = [characters] if characters else []

        srs_stage: int | None = None
        if assignments_by_subject and subject_id in assignments_by_subject:
            raw_stage = assignments_by_subject[subject_id].get("srs_stage")
            if raw_stage is not None:
                srs_stage = int(raw_stage)

        for idx, ctx in enumerate(context_sentences):
            sentence_ja = str(ctx.get("ja") or "").strip()
            sentence_en = str(ctx.get("en") or "").strip()
            if not sentence_ja and not sentence_en:
                continue

            sentence_id = make_sentence_id(subject_id, idx)
            sentence_audio = audio_map.get(sentence_id, "")

            records.append(
                VocabSentenceRecord(
                    sentence_id=sentence_id,
                    subject_id=subject_id,
                    sentence_index=idx,
                    characters=characters,
                    primary_reading=primary_reading,
                    all_readings=all_readings,
                    primary_meaning=primary_meaning,
                    all_meanings=all_meanings,
                    parts_of_speech=parts_of_speech,
                    level=level,
                    sentence_ja=sentence_ja,
                    sentence_en=sentence_en,
                    document_url=document_url,
                    srs_stage=srs_stage,
                    sentence_audio=sentence_audio,
                )
            )

    return records


# --- Kanji JSON/CSV helpers ---


def save_kanji_json(records: list[KanjiRecord], path: Path) -> None:
    """Write kanji records to a UTF-8 JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [record.to_dict() for record in records]
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_kanji_json(path: Path) -> list[KanjiRecord]:
    """Load kanji records from a UTF-8 JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array of kanji records in {path}")
    return [KanjiRecord.from_dict(item) for item in raw]


def save_kanji_csv(records: list[KanjiRecord], path: Path) -> None:
    """Write kanji records to a UTF-8 CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=KANJI_CSV_FIELDNAMES)
        writer.writeheader()
        for record in records:
            row = record.to_dict()
            row["alternate_meanings"] = "; ".join(record.alternate_meanings)
            row["additional_accepted_readings"] = "; ".join(record.additional_accepted_readings)
            row["accepted_readings"] = "; ".join(record.accepted_readings)
            row["onyomi_readings"] = "; ".join(record.onyomi_readings)
            row["kunyomi_readings"] = "; ".join(record.kunyomi_readings)
            row["srs_stage"] = "" if record.srs_stage is None else str(record.srs_stage)
            writer.writerow(row)


def load_kanji_csv(path: Path) -> list[KanjiRecord]:
    """Load kanji records from a UTF-8 CSV file."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        return [KanjiRecord.from_dict(row) for row in reader]


def load_kanji(path: Path) -> list[KanjiRecord]:
    """Load kanji records from either a `.json` or `.csv` file based on suffix."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        return load_kanji_json(path)
    if suffix in (".csv", ".tsv"):
        return load_kanji_csv(path)
    raise ValueError(
        f"Unsupported kanji list file format '{path.suffix}'. Use .json or .csv."
    )


def load_existing_kanji_audio_map(path: Path | None) -> dict[str, str]:
    """Load any existing `kanji_id -> kanji_audio` mappings from an existing kanji file."""
    if path is None or not path.exists():
        return {}
    try:
        records = load_kanji(path)
        return {rec.kanji_id: rec.kanji_audio for rec in records if rec.kanji_audio}
    except Exception:
        return {}


# --- Vocabulary JSON/CSV helpers ---


def save_vocab_json(records: list[VocabRecord], path: Path) -> None:
    """Write vocabulary records to a UTF-8 JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [record.to_dict() for record in records]
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_vocab_json(path: Path) -> list[VocabRecord]:
    """Load vocabulary records from a UTF-8 JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array of vocabulary records in {path}")
    return [VocabRecord.from_dict(item) for item in raw]


def save_vocab_csv(records: list[VocabRecord], path: Path) -> None:
    """Write vocabulary records to a UTF-8 CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=VOCAB_CSV_FIELDNAMES)
        writer.writeheader()
        for record in records:
            row = record.to_dict()
            row["alternate_meanings"] = "; ".join(record.alternate_meanings)
            row["all_readings"] = "; ".join(record.all_readings)
            row["parts_of_speech"] = "; ".join(record.parts_of_speech)
            row["srs_stage"] = "" if record.srs_stage is None else str(record.srs_stage)
            writer.writerow(row)


def load_vocab_csv(path: Path) -> list[VocabRecord]:
    """Load vocabulary records from a UTF-8 CSV file."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        return [VocabRecord.from_dict(row) for row in reader]


def load_vocab(path: Path) -> list[VocabRecord]:
    """Load vocabulary records from either a `.json` or `.csv` file based on suffix."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        return load_vocab_json(path)
    if suffix in (".csv", ".tsv"):
        return load_vocab_csv(path)
    raise ValueError(
        f"Unsupported vocabulary list file format '{path.suffix}'. Use .json or .csv."
    )


# --- Sentences JSON/CSV helpers ---


def save_sentences_json(records: list[VocabSentenceRecord], path: Path) -> None:
    """Write sentence records to a UTF-8 JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [record.to_dict() for record in records]
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_sentences_json(path: Path) -> list[VocabSentenceRecord]:
    """Load sentence records from a UTF-8 JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON array of sentence records in {path}")
    return [VocabSentenceRecord.from_dict(item) for item in raw]


def save_sentences_csv(records: list[VocabSentenceRecord], path: Path) -> None:
    """Write sentence records to a UTF-8 CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        for record in records:
            row = record.to_dict()
            row["all_readings"] = "; ".join(record.all_readings)
            row["all_meanings"] = "; ".join(record.all_meanings)
            row["parts_of_speech"] = "; ".join(record.parts_of_speech)
            row["srs_stage"] = "" if record.srs_stage is None else str(record.srs_stage)
            writer.writerow(row)


def load_sentences_csv(path: Path) -> list[VocabSentenceRecord]:
    """Load sentence records from a UTF-8 CSV file."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        return [VocabSentenceRecord.from_dict(row) for row in reader]


def load_sentences(path: Path) -> list[VocabSentenceRecord]:
    """Load sentence records from either a `.json` or `.csv` file based on suffix."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        return load_sentences_json(path)
    if suffix in (".csv", ".tsv"):
        return load_sentences_csv(path)
    raise ValueError(
        f"Unsupported sentence list file format '{path.suffix}'. Use .json or .csv."
    )


def load_existing_audio_map(path: Path | None) -> dict[str, str]:
    """Load any existing `sentence_id -> sentence_audio` mappings from an existing output file."""
    if path is None or not path.exists():
        return {}
    try:
        records = load_sentences(path)
        return {
            rec.sentence_id: rec.sentence_audio
            for rec in records
            if rec.sentence_audio
        }
    except Exception:
        return {}
