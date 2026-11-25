"""Command-line interface for downloading WaniKani data and building multi-subdeck Anki decks."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import sys
from typing import Sequence

from wanikani_exporter.anki_builder import build_anki_deck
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
)
from wanikani_exporter.models import KanjiRecord, VocabRecord, VocabSentenceRecord
from wanikani_exporter.wk_client import (
    DEFAULT_CACHE_PATH,
    DEFAULT_SUBJECT_TYPES,
    DEFAULT_VOCAB_AUDIO_DIR,
    WaniKaniAPIError,
    WaniKaniClient,
)


@dataclass
class DownloadedData:
    """Container for all three WaniKani datasets produced by `run_download`."""

    kanji: list[KanjiRecord]
    vocabulary: list[VocabRecord]
    sentences: list[VocabSentenceRecord]


def _load_dotenv_file(dotenv_path: Path = Path(".env")) -> None:
    """Load key=value pairs from `.env` into `os.environ` if not already set."""
    try:
        from dotenv import load_dotenv  # type: ignore[import-not-found]

        load_dotenv(dotenv_path=dotenv_path, override=False)
        return
    except ImportError:
        pass

    if not dotenv_path.is_file():
        return

    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def parse_levels(levels_arg: str | None) -> list[int] | None:
    """Parse a level specification such as '1-10' or '1,3,5-7' into a sorted list of ints."""
    if not levels_arg or not levels_arg.strip():
        return None

    levels: set[int] = set()
    for part in levels_arg.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start_str, _, end_str = token.partition("-")
            try:
                start = int(start_str.strip())
                end = int(end_str.strip())
            except ValueError as exc:
                raise ValueError(f"Invalid level range '{token}'.") from exc
            if start > end:
                raise ValueError(f"Invalid level range '{token}': start > end.")
            for lvl in range(start, end + 1):
                if lvl < 1 or lvl > 60:
                    raise ValueError(f"WaniKani level {lvl} out of range (1-60).")
                levels.add(lvl)
        else:
            try:
                lvl = int(token)
            except ValueError as exc:
                raise ValueError(f"Invalid level number '{token}'.") from exc
            if lvl < 1 or lvl > 60:
                raise ValueError(f"WaniKani level {lvl} out of range (1-60).")
            levels.add(lvl)

    return sorted(levels) if levels else None


def _add_download_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--api-token",
        default=None,
        help="WaniKani API v2 token (defaults to WANIKANI_API_TOKEN env var or .env).",
    )
    parser.add_argument(
        "--levels",
        default=None,
        help="Filter by WaniKani levels, e.g. '1-10' or '1,2,5-8' (default: all 1-60).",
    )
    parser.add_argument(
        "--unlocked-only",
        action="store_true",
        help="Only export items unlocked by the user (queries /v2/assignments).",
    )
    parser.add_argument(
        "--min-srs-stage",
        type=int,
        default=None,
        help="Only export items at or above this SRS stage (1=Apprentice 1, 5=Guru 1, 9=Burned).",
    )
    parser.add_argument(
        "--kanji-json-out",
        type=Path,
        default=Path("data/kanji.json"),
        help="Output path for the JSON kanji list (default: data/kanji.json).",
    )
    parser.add_argument(
        "--kanji-csv-out",
        type=Path,
        default=Path("data/kanji.csv"),
        help="Output path for the CSV kanji list (default: data/kanji.csv).",
    )
    parser.add_argument(
        "--vocab-json-out",
        type=Path,
        default=Path("data/vocabulary.json"),
        help="Output path for the JSON vocabulary list (default: data/vocabulary.json).",
    )
    parser.add_argument(
        "--vocab-csv-out",
        type=Path,
        default=Path("data/vocabulary.csv"),
        help="Output path for the CSV vocabulary list (default: data/vocabulary.csv).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=Path("data/sentences.json"),
        help="Output path for the JSON sentence list (default: data/sentences.json).",
    )
    parser.add_argument(
        "--csv-out",
        type=Path,
        default=Path("data/sentences.csv"),
        help="Output path for the CSV sentence list (default: data/sentences.csv).",
    )
    parser.add_argument(
        "--vocab-audio-dir",
        type=Path,
        default=DEFAULT_VOCAB_AUDIO_DIR,
        help=f"Directory to cache downloaded vocabulary audio files (default: {DEFAULT_VOCAB_AUDIO_DIR}).",
    )
    parser.add_argument(
        "--skip-audio-download",
        action="store_true",
        help="Skip downloading WaniKani vocabulary pronunciation audio files.",
    )
    parser.add_argument(
        "--cache-file",
        type=Path,
        default=DEFAULT_CACHE_PATH,
        help=f"Path to raw subjects cache file (default: {DEFAULT_CACHE_PATH}).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable reading/writing the local WaniKani subjects cache.",
    )


def _add_build_deck_arguments(
    parser: argparse.ArgumentParser,
    include_input_args: bool = True,
) -> None:
    if include_input_args:
        parser.add_argument(
            "--kanji-input",
            type=Path,
            default=None,
            help="Path to input kanji list (.json or .csv, default: data/kanji.json if present).",
        )
        parser.add_argument(
            "--vocab-input",
            type=Path,
            default=None,
            help="Path to input vocabulary list (.json or .csv, default: data/vocabulary.json if present).",
        )
        parser.add_argument(
            "--input",
            "--sentences-input",
            dest="input",
            type=Path,
            default=None,
            help="Path to input sentence list (.json or .csv, default: data/sentences.json if present).",
        )
        parser.add_argument(
            "--vocab-audio-dir",
            type=Path,
            default=DEFAULT_VOCAB_AUDIO_DIR,
            help=f"Directory containing downloaded vocabulary audio files (default: {DEFAULT_VOCAB_AUDIO_DIR}).",
        )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("output/wanikani.apkg"),
        help="Output path for the generated Anki package (default: output/wanikani.apkg).",
    )
    parser.add_argument(
        "--deck-name",
        default="WaniKani",
        help="Base Anki deck name (default: 'WaniKani').",
    )
    parser.add_argument(
        "--group-by-level",
        action="store_true",
        default=True,
        help="Organize cards into Level -> {Kanji, Vocabulary, Sentences} subdecks (always enabled).",
    )
    parser.add_argument(
        "--highlight-vocab",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Highlight target vocabulary word on the Sentences card (default: enabled).",
    )
    parser.add_argument(
        "--media-dir",
        type=Path,
        default=None,
        help="Optional directory containing TTS audio files referenced by sentence_audio or kanji_audio tags.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="wk-export",
        description="Download WaniKani Kanji, Vocabulary, and Context Sentences and generate Anki decks.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    download_parser = subparsers.add_parser(
        "download",
        help="Download Kanji, Vocabulary (with audio), and Sentences from WaniKani API v2.",
    )
    _add_download_arguments(download_parser)

    build_parser_sub = subparsers.add_parser(
        "build-deck",
        help="Generate an Anki .apkg deck from exported JSON or CSV files.",
    )
    _add_build_deck_arguments(build_parser_sub, include_input_args=True)

    all_parser = subparsers.add_parser(
        "all",
        help="Download Kanji, Vocabulary, and Sentences from WaniKani and immediately build the Anki deck.",
    )
    _add_download_arguments(all_parser)
    _add_build_deck_arguments(all_parser, include_input_args=False)

    return parser


def run_download(
    args: argparse.Namespace,
    client: WaniKaniClient | None = None,
) -> DownloadedData:
    """Execute the `download` step and write Kanji, Vocabulary, and Sentences files."""
    levels = parse_levels(args.levels)

    if client is None:
        _load_dotenv_file()
        token = args.api_token or os.environ.get("WANIKANI_API_TOKEN", "")
        if not token.strip():
            raise ValueError(
                "Missing WaniKani API token. Pass --api-token or set WANIKANI_API_TOKEN."
            )
        client = WaniKaniClient(api_token=token)

    subjects = client.fetch_subjects(
        subject_types=DEFAULT_SUBJECT_TYPES,
        levels=levels,
        use_cache=not args.no_cache,
        cache_path=args.cache_file,
    )

    filter_by_assignments = bool(args.unlocked_only or args.min_srs_stage is not None)
    assignments_by_subject = None
    if filter_by_assignments:
        assignments_by_subject = client.fetch_assignments(
            levels=levels,
            unlocked_only=args.unlocked_only,
            min_srs_stage=args.min_srs_stage,
            subject_types=DEFAULT_SUBJECT_TYPES,
        )

    existing_kanji_audio = load_existing_kanji_audio_map(args.kanji_json_out)
    if not existing_kanji_audio and args.kanji_csv_out:
        existing_kanji_audio = load_existing_kanji_audio_map(args.kanji_csv_out)

    existing_sentence_audio = load_existing_audio_map(args.json_out)
    if not existing_sentence_audio and args.csv_out:
        existing_sentence_audio = load_existing_audio_map(args.csv_out)

    kanji_records = extract_kanji_records(
        subjects=subjects,
        assignments_by_subject=assignments_by_subject,
        filter_by_assignments=filter_by_assignments,
        existing_audio_by_id=existing_kanji_audio,
    )
    vocab_records = extract_vocab_records(
        subjects=subjects,
        assignments_by_subject=assignments_by_subject,
        filter_by_assignments=filter_by_assignments,
    )
    sentence_records = extract_sentence_records(
        subjects=subjects,
        assignments_by_subject=assignments_by_subject,
        filter_by_assignments=filter_by_assignments,
        existing_audio_by_id=existing_sentence_audio,
    )

    if not args.skip_audio_download and vocab_records:
        downloaded_paths = client.download_vocab_audios(
            vocab_records,
            audio_dir=args.vocab_audio_dir,
        )
        print(
            f"Prepared {len(downloaded_paths)} vocabulary audio files in {args.vocab_audio_dir}"
        )

    if args.kanji_json_out:
        save_kanji_json(kanji_records, args.kanji_json_out)
        print(f"Saved {len(kanji_records)} kanji to {args.kanji_json_out}")
    if args.kanji_csv_out:
        save_kanji_csv(kanji_records, args.kanji_csv_out)
        print(f"Saved {len(kanji_records)} kanji to {args.kanji_csv_out}")

    if args.vocab_json_out:
        save_vocab_json(vocab_records, args.vocab_json_out)
        print(f"Saved {len(vocab_records)} vocabulary items to {args.vocab_json_out}")
    if args.vocab_csv_out:
        save_vocab_csv(vocab_records, args.vocab_csv_out)
        print(f"Saved {len(vocab_records)} vocabulary items to {args.vocab_csv_out}")

    if args.json_out:
        save_sentences_json(sentence_records, args.json_out)
        print(f"Saved {len(sentence_records)} context sentences to {args.json_out}")
    if args.csv_out:
        save_sentences_csv(sentence_records, args.csv_out)
        print(f"Saved {len(sentence_records)} context sentences to {args.csv_out}")

    return DownloadedData(
        kanji=kanji_records,
        vocabulary=vocab_records,
        sentences=sentence_records,
    )


def run_build_deck(
    args: argparse.Namespace,
    data: DownloadedData | None = None,
) -> Path:
    """Execute the `build-deck` step from in-memory data or exported JSON/CSV files."""
    if data is not None:
        kanji_records = data.kanji
        vocab_records = data.vocabulary
        sentence_records = data.sentences
    else:
        kanji_records = []
        vocab_records = []
        sentence_records = []

        explicit_any = any(
            x is not None for x in (args.kanji_input, args.vocab_input, args.input)
        )
        kanji_path = args.kanji_input if args.kanji_input is not None else (
            None if explicit_any else Path("data/kanji.json")
        )
        vocab_path = args.vocab_input if args.vocab_input is not None else (
            None if explicit_any else Path("data/vocabulary.json")
        )
        sentences_path = args.input if args.input is not None else (
            None if explicit_any else Path("data/sentences.json")
        )

        if args.kanji_input is not None and not args.kanji_input.exists():
            raise FileNotFoundError(f"Kanji list file not found: {args.kanji_input}")
        if args.vocab_input is not None and not args.vocab_input.exists():
            raise FileNotFoundError(f"Vocabulary list file not found: {args.vocab_input}")
        if args.input is not None and not args.input.exists():
            raise FileNotFoundError(f"Sentence list file not found: {args.input}")

        found_any = False
        if kanji_path and kanji_path.exists():
            kanji_records = load_kanji(kanji_path)
            found_any = True
        if vocab_path and vocab_path.exists():
            vocab_records = load_vocab(vocab_path)
            found_any = True
        if sentences_path and sentences_path.exists():
            sentence_records = load_sentences(sentences_path)
            found_any = True

        if not found_any:
            raise FileNotFoundError(
                "No input data files found (expected data/kanji.json, data/vocabulary.json, "
                "or data/sentences.json). Run 'wk-export download' first."
            )

    output_path = build_anki_deck(
        kanji_records=kanji_records,
        vocab_records=vocab_records,
        sentence_records=sentence_records,
        output_path=args.output,
        deck_name=args.deck_name,
        group_by_level=args.group_by_level,
        highlight_vocab=args.highlight_vocab,
        vocab_audio_dir=args.vocab_audio_dir,
        media_dir=args.media_dir,
    )
    total_cards = len(kanji_records) + len(vocab_records) + len(sentence_records)
    print(
        f"Built Anki deck with {total_cards} cards "
        f"({len(kanji_records)} kanji, {len(vocab_records)} vocab, {len(sentence_records)} sentences) "
        f"at {output_path}"
    )
    return output_path


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "download":
            run_download(args)
        elif args.command == "build-deck":
            run_build_deck(args)
        elif args.command == "all":
            downloaded = run_download(args)
            run_build_deck(args, data=downloaded)
        else:
            parser.print_help()
            return 1
    except (ValueError, FileNotFoundError, WaniKaniAPIError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
