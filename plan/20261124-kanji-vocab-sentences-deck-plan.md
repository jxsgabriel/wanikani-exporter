# WaniKani Multi-Subdeck Anki Exporter (Kanji, Vocabulary & Listening Sentences) — Implementation Plan

## Goal Description
Expand `wanikani-exporter` so that for each requested WaniKani level it fetches **Kanji** and **Vocabulary** (`vocabulary` + `kana_vocabulary`) data from WaniKani API v2, downloads WaniKani's official male MP3 pronunciation audio for vocabulary items, and builds an Anki `.apkg` organized by level into three subdecks:

- `WaniKani::Level XX::Kanji`
- `WaniKani::Level XX::Vocabulary`
- `WaniKani::Level XX::Sentences`

Additionally, update the **Sentences** card template so `SentenceAudio` plays on the **Front** card (for listening-focused study) without auto-replaying when flipped to the Back.

---

## Architecture & Data Flow

```mermaid
flowchart TD
    WK["WaniKani API v2\n/v2/subjects?types=kanji,vocabulary,kana_vocabulary\n& /v2/assignments"]
    CDN["WaniKani Media CDN\n(files.wanikani.com male audio/mpeg)"]
    Client["WaniKaniClient\n(wk_client.py)"]
    Cache["Local Cache\n(data/raw_subjects_cache.json\n& data/audio/vocab/*.mp3)"]
    Extractor["Extractors\n(extractor.py)"]
    DataFiles["Structured Exports\ndata/kanji.{json,csv}\ndata/vocabulary.{json,csv}\ndata/sentences.{json,csv}"]
    Builder["Multi-Model Anki Builder\n(anki_builder.py)"]
    Apkg["Anki Package (output/wanikani.apkg)\nWaniKani::Level XX::Kanji\nWaniKani::Level XX::Vocabulary\nWaniKani::Level XX::Sentences"]

    WK --> Client
    CDN --> Client
    Client <--> Cache
    Client --> Extractor
    Extractor --> DataFiles
    DataFiles --> Builder
    Cache -->|"Bundle male MP3s"| Builder
    Builder --> Apkg
```

---

## Card & Note Model Designs

### 1. Kanji Note Model (`WaniKani Kanji`, Model ID `1607392320`)
- **GUID**: `deterministic_guid(f"wk_kanji_{subject_id}")`
- **Tags**: `wanikani_kanji`, `kanji`, `wk::level::XX` (+ `wk::srs::<stage>` if assignments fetched)
- **Fields (12)**:
  1. `KanjiID` — deterministic ID (`wk_kanji_<subject_id>`)
  2. `Kanji` — kanji character (e.g., `上`)
  3. `Level` — WaniKani level (`1`–`60`)
  4. `PrimaryMeaning` — primary official WaniKani meaning
  5. `AlternateMeanings` — official non-primary meanings from `data.meanings` only (excludes user-entered synonyms & `auxiliary_meanings`)
  6. `MainReading` — first primary accepted reading (ideal clean single-reading source field for future TTS)
  7. `AdditionalAcceptedReadings` — any remaining accepted readings (`accepted_answer: true`), comma-separated
  8. `AcceptedReadings` — full comma-separated list of all accepted readings (`MainReading` + `AdditionalAcceptedReadings`)
  9. `OnReadings` — all `onyomi` readings (both accepted and non-accepted)
  10. `KunReadings` — all `kunyomi` readings (both accepted and non-accepted)
  11. `KanjiAudio` — empty field reserved for future TTS `[sound:...]` tags (rendered on **Back only**)
  12. `DocumentURL` — permalink to WaniKani kanji page
- **Front**: WaniKani Level badge + large Kanji character.
- **Back**: Front + `<hr id="answer">` + emphasized `{{PrimaryMeaning}}` and `{{AcceptedReadings}}` + conditional `{{#KanjiAudio}}{{KanjiAudio}}{{/KanjiAudio}}` + **Kanji Box** listing Alternate Meanings, On'yomi, Kun'yomi, and `View on WaniKani` link.

### 2. Vocabulary Note Model (`WaniKani Vocabulary`, Model ID `1607392321`)
- **GUID**: `deterministic_guid(f"wk_vocab_{subject_id}")`
- **Tags**: `wanikani_vocabulary`, `wk::level::XX` (+ `wk::srs::<stage>` if assignments fetched), plus sanitized parts of speech (`ichidan verb` → `ichidan_verb`)
- **Fields (10)**:
  1. `VocabID` — deterministic ID (`wk_vocab_<subject_id>`)
  2. `Vocabulary` — vocabulary characters
  3. `Level` — WaniKani level (`1`–`60`)
  4. `PrimaryMeaning` — primary official WaniKani meaning
  5. `AlternateMeanings` — official non-primary meanings from `data.meanings`
  6. `PrimaryReading` — primary kana reading (or `characters` for `kana_vocabulary`)
  7. `KanaReadings` — all accepted kana readings (comma-separated)
  8. `PartsOfSpeech` — comma-separated parts of speech
  9. `VocabAudio` — `[sound:wk_vocab_<subject_id>.<ext>]` selected by priority:
     1. Male `audio/mpeg` (`.mp3`)
     2. Male non-`audio/mpeg` (e.g. `.webm` / `.ogg`)
     3. Female `audio/mpeg` (`.mp3`)
     4. Female non-`audio/mpeg`
     *(Within each tier, prefer an entry whose `metadata.pronunciation` matches `primary_reading`.)*
  10. `DocumentURL` — permalink to WaniKani vocabulary page
- **Front**: WaniKani Level badge + large Vocabulary characters.
- **Back**: Front + `<hr id="answer">` + emphasized `{{PrimaryMeaning}}`, `{{PrimaryReading}}`, and `{{#VocabAudio}}{{VocabAudio}}{{/VocabAudio}}` + **Vocab Box** listing Alternate Meanings, Kana Reading, Parts of Speech, and `View on WaniKani` link.

### 3. Sentences Note Model (`WaniKani Context Sentence`, Model ID `1607392319`)
- **Fields**: Unchanged (11 fields: `SentenceID`, `SentenceJA`, `SentenceJAHighlighted`, `SentenceEN`, `SentenceAudio`, `Vocabulary`, `Reading`, `Meaning`, `PartsOfSpeech`, `Level`, `DocumentURL`).
- **Front**: WaniKani Level badge + `{{#SentenceAudio}}<div class="sentence-audio">{{SentenceAudio}}</div>{{/SentenceAudio}}` + `{{SentenceJAHighlighted}}`.
- **Back**: Re-renders the Level badge + `{{SentenceJAHighlighted}}` **without** `{{FrontSide}}` (so Anki does not auto-replay the audio upon flipping), followed by `<hr id="answer">`, `{{SentenceEN}}`, and the existing **Vocab Box**.
- **Tags**: `wanikani`, `wk::level::XX`, optional `wk::srs::<stage>`, plus sanitized parts of speech.

---

## Proposed Changes

1. **`src/wanikani_exporter/models.py`**: Add `KanjiRecord` and `VocabRecord` dataclasses alongside `VocabSentenceRecord`.
2. **`src/wanikani_exporter/wk_client.py`**: Fetch `kanji`, `vocabulary`, and `kana_vocabulary` subjects and assignments; track `subject_types` in cache so existing vocab-only caches automatically fetch Kanji; add `download_file` / `download_vocab_audios` for male MP3 caching in `data/audio/vocab/`.
3. **`src/wanikani_exporter/extractor.py`**: Add `extract_kanji_records`, `extract_vocab_records`, `select_vocab_audio` (4-tier priority: male mp3 → male non-mp3 → female mp3 → female non-mp3, with content-type-aware extension), and JSON/CSV read/write helpers for `kanji` and `vocabulary`.
4. **`src/wanikani_exporter/anki_builder.py`**: Support all 3 note models (`WaniKani Kanji`, `WaniKani Vocabulary`, `WaniKani Context Sentence`), level subdecks (`Level XX::{Kanji, Vocabulary, Sentences}`), listening-focused Sentences front audio, and bundling both vocabulary MP3s and sentence/kanji TTS media files.
5. **`src/wanikani_exporter/cli.py`**: Wire `download`, `build-deck`, and `all` to handle Kanji, Vocabulary (with male MP3 downloads), and Sentences.
6. **`tests/` & `README.md`**: Add comprehensive unit/integration tests and update documentation.

---

## Verification Plan

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -S -m unittest discover -s tests -v
```
