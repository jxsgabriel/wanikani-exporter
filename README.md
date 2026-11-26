# WaniKani Exporter

Download **Kanji**, **Vocabulary** (with pronunciation audio), and **Context Sentences** from the [WaniKani API v2](https://docs.api.wanikani.com/20170710/) into structured local files (`JSON` / `CSV`) and generate a multi-subdeck Anki package (`.apkg`).

## Features

- **Per-Level 3-Subdeck Hierarchy**:
  - `WaniKani::Level XX::01 Kanji`
  - `WaniKani::Level XX::02 Vocabulary`
  - `WaniKani::Level XX::03 Sentences`
- **Two-Stage Pipeline**:
  1. `download`: Fetches `kanji`, `vocabulary`, and `kana_vocabulary` from WaniKani API v2, downloads vocabulary pronunciation audio (preferring male `audio/mpeg` → male non-mpeg → female `audio/mpeg` → female non-mpeg), and saves `data/kanji.{json,csv}`, `data/vocabulary.{json,csv}`, and `data/sentences.{json,csv}`.
  2. `build-deck`: Builds a native `.apkg` Anki package from the exported files and local audio directories.
  3. `all`: Runs both steps in one command.
- **Zero Third-Party Runtime Dependencies**: Works out of the box on Python 3.10+ using standard-library fallbacks (`urllib.request`, `sqlite3`, `zipfile`) if `requests`, `genanki`, or `python-dotenv` are not installed.
- **Idempotent Re-Imports**: Every card uses a deterministic Anki Note GUID (`wk_kanji_<id>`, `wk_vocab_<id>`, `wk_<id>_<idx>`), updating cards in place without wiping review history.
- **TTS-Ready Design**:
  - Kanji cards include `MainReading` (first primary accepted reading), `AdditionalAcceptedReadings`, `AcceptedReadings`, and an empty `KanjiAudio` field (Back only) for future TTS.
  - Sentences cards keep `SentenceJA` as pure plain text and play `SentenceAudio` on the **Front** card (without replaying on the Back) for listening-focused study.

## Setup

1. Copy `.env.example` to `.env` and add your WaniKani v2 Personal Access Token:
   ```bash
   cp .env.example .env
   ```
2. Run directly with Python (or install via `pip install -e ".[dev]"`):
   ```bash
   PYTHONPATH=src python3 -m wanikani_exporter all --levels 1-3
   ```

## Usage

### 1. Download Kanji, Vocabulary (with Audio), and Sentences

```bash
# Download all levels
PYTHONPATH=src python3 -m wanikani_exporter download

# Download specific levels
PYTHONPATH=src python3 -m wanikani_exporter download --levels 1-10

# Download only items you have unlocked or reached Guru I (stage 5+) on WaniKani
PYTHONPATH=src python3 -m wanikani_exporter download --unlocked-only
PYTHONPATH=src python3 -m wanikani_exporter download --min-srs-stage 5
```

### 2. Build an Anki Deck (`.apkg`)

```bash
# Build WaniKani::Level XX::{Kanji, Vocabulary, Sentences} -> output/wanikani.apkg
PYTHONPATH=src python3 -m wanikani_exporter build-deck

# Bundle future TTS audio files referenced by sentence_audio / kanji_audio tags
PYTHONPATH=src python3 -m wanikani_exporter build-deck --media-dir data/audio/tts
```

### 3. Run Both Steps End-to-End

```bash
PYTHONPATH=src python3 -m wanikani_exporter all --levels 1-5
```

## Anki Note Types & Fields

### 1. `WaniKani Kanji` (`wanikani_kanji`, `kanji`, `wk::level::XX`)
- **Front**: WaniKani Level + Kanji character
- **Back**: Primary Meaning + all Accepted Readings + optional `KanjiAudio` + **Kanji Box** (Official Alternate Meanings, all On'yomi readings, all Kun'yomi readings, WaniKani link)
- **Fields (12)**: `KanjiID`, `Kanji`, `Level`, `PrimaryMeaning`, `AlternateMeanings`, `MainReading`, `AdditionalAcceptedReadings`, `AcceptedReadings`, `OnReadings`, `KunReadings`, `KanjiAudio`, `DocumentURL`

### 2. `WaniKani Vocabulary` (`wanikani_vocabulary`, `wk::level::XX`, `<part_of_speech>`)
- **Front**: WaniKani Level + Vocabulary characters
- **Back**: Primary Meaning + Primary Reading + Pronunciation Audio + **Vocab Box** (Official Alternate Meanings, Kana Readings, Parts of Speech, WaniKani link)
- **Fields (10)**: `VocabID`, `Vocabulary`, `Level`, `PrimaryMeaning`, `AlternateMeanings`, `PrimaryReading`, `KanaReadings`, `PartsOfSpeech`, `VocabAudio`, `DocumentURL`

### 3. `WaniKani Context Sentence` (`wanikani`, `wanikani_sentences`, `wk::level::XX`, `<part_of_speech>`)
- **Front**: WaniKani Level + `SentenceAudio` (plays on Front for listening practice) + Japanese Context Sentence
- **Back**: Japanese Context Sentence (without replaying audio) + English Translation + **Vocab Box**
- **Fields (11)**: `SentenceID`, `SentenceJA`, `SentenceJAHighlighted`, `SentenceEN`, `SentenceAudio`, `Vocabulary`, `Reading`, `Meaning`, `PartsOfSpeech`, `Level`, `DocumentURL`

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
