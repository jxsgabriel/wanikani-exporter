"""WaniKani API v2 client with pagination, rate-limit handling, caching, and audio download."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.parse
import urllib.request

from wanikani_exporter.models import VocabRecord

try:
    import requests  # type: ignore[import-not-found]
except ImportError:
    requests = None

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.wanikani.com/v2"
WANIKANI_REVISION = "20170710"
DEFAULT_CACHE_PATH = Path("data/raw_subjects_cache.json")
DEFAULT_VOCAB_AUDIO_DIR = Path("data/audio/vocab")
DEFAULT_SUBJECT_TYPES: tuple[str, ...] = ("kanji", "vocabulary", "kana_vocabulary")

_SOUND_TAG_RE = re.compile(r"\[sound:([^\]]+)\]")


class WaniKaniAPIError(Exception):
    """Raised when the WaniKani API returns an unrecoverable error."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"WaniKani API error ({status_code}): {message}")
        self.status_code = status_code
        self.message = message


@dataclass
class _SimpleResponse:
    """Lightweight HTTP response compatible with the subset of `requests.Response` used."""

    status_code: int
    text: str = ""
    content: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self) -> dict[str, Any]:
        return json.loads(self.text)


class _UrllibSession:
    """Standard-library HTTP session fallback when `requests` is not installed."""

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
        headers: dict[str, str] | None = None,
    ) -> _SimpleResponse:
        full_url = url
        if params:
            query_string = urllib.parse.urlencode(params)
            separator = "&" if "?" in full_url else "?"
            full_url = f"{full_url}{separator}{query_string}"

        req_headers = dict(self.headers) if headers is None else dict(headers)
        req = urllib.request.Request(full_url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                resp_headers = {k: v for k, v in resp.headers.items()}
                return _SimpleResponse(
                    status_code=resp.status,
                    text=raw_bytes.decode("utf-8", errors="replace"),
                    content=raw_bytes,
                    headers=resp_headers,
                )
        except urllib.error.HTTPError as exc:
            raw_bytes = exc.read() if exc.fp is not None else str(exc).encode("utf-8")
            resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
            return _SimpleResponse(
                status_code=exc.code,
                text=raw_bytes.decode("utf-8", errors="replace"),
                content=raw_bytes,
                headers=resp_headers,
            )


class WaniKaniClient:
    """Client for interacting with WaniKani API v2 endpoints and media CDN."""

    def __init__(
        self,
        api_token: str,
        base_url: str = DEFAULT_BASE_URL,
        session: Any | None = None,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] = time.sleep,
        timeout: float = 30.0,
    ) -> None:
        token = api_token.strip()
        if not token:
            raise ValueError("A valid WaniKani API v2 token is required.")
        self.api_token = token
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.sleep_fn = sleep_fn
        self.timeout = timeout
        if session is not None:
            self.session = session
        elif requests is not None:
            self.session = requests.Session()
        else:
            self.session = _UrllibSession()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {self.api_token}",
                "Wanikani-Revision": WANIKANI_REVISION,
                "Accept": "application/json",
            }
        )

    def _request_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Perform a GET request with automatic retry on HTTP 429 rate limits."""
        attempt = 0
        while True:
            response = self.session.get(url, params=params, timeout=self.timeout)
            if response.status_code == 429 and attempt < self.max_retries:
                attempt += 1
                wait_seconds = self._compute_rate_limit_wait(response)
                logger.warning(
                    "Rate limit reached (HTTP 429). Sleeping %.1fs before retry %d/%d...",
                    wait_seconds,
                    attempt,
                    self.max_retries,
                )
                self.sleep_fn(wait_seconds)
                continue

            if not response.ok:
                try:
                    err_payload = response.json()
                    err_msg = err_payload.get("error", response.text)
                except ValueError:
                    err_msg = response.text
                raise WaniKaniAPIError(response.status_code, str(err_msg))

            return response.json()

    @staticmethod
    def _compute_rate_limit_wait(response: Any) -> float:
        """Determine how many seconds to wait from RateLimit-Reset or Retry-After headers."""
        headers = getattr(response, "headers", {}) or {}
        lower_headers = {str(k).lower(): v for k, v in headers.items()}

        retry_after = lower_headers.get("retry-after")
        if retry_after:
            try:
                return max(1.0, float(retry_after))
            except ValueError:
                pass

        reset_ts = lower_headers.get("ratelimit-reset")
        if reset_ts:
            try:
                delta = float(reset_ts) - time.time()
                return max(1.0, delta + 0.5)
            except ValueError:
                pass

        return 5.0

    def fetch_paginated(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch all pages of a WaniKani collection endpoint.

        Returns a tuple of (items_list, collection_data_updated_at).
        """
        url: str | None = (
            endpoint
            if endpoint.startswith("http://") or endpoint.startswith("https://")
            else f"{self.base_url}/{endpoint.lstrip('/')}"
        )
        current_params = dict(params) if params else None
        results: list[dict[str, Any]] = []
        latest_updated_at: str | None = None

        while url:
            payload = self._request_json(url, params=current_params)
            current_params = None

            data_updated_at = payload.get("data_updated_at")
            if data_updated_at and (
                latest_updated_at is None or data_updated_at > latest_updated_at
            ):
                latest_updated_at = data_updated_at

            page_data = payload.get("data", [])
            if isinstance(page_data, list):
                results.extend(page_data)

            pages = payload.get("pages") or {}
            url = pages.get("next_url")

        return results, latest_updated_at

    def fetch_subjects(
        self,
        subject_types: Sequence[str] = DEFAULT_SUBJECT_TYPES,
        levels: list[int] | None = None,
        use_cache: bool = True,
        cache_path: Path | None = DEFAULT_CACHE_PATH,
    ) -> list[dict[str, Any]]:
        """Fetch subjects of the given types from WaniKani API v2 with local caching.

        Cache coverage tracks both levels and subject types so legacy vocab-only caches
        automatically fetch newly requested types (e.g. `kanji`).
        """
        requested_types = tuple(dict.fromkeys(t.strip() for t in subject_types if t.strip()))
        requested_type_set = set(requested_types)
        requested_levels = sorted(set(levels)) if levels else None

        cached_subjects: dict[int, dict[str, Any]] = {}
        cached_updated_at: str | None = None
        cached_all_levels = False
        cached_types: set[str] = set()

        if use_cache and cache_path and cache_path.exists():
            try:
                raw_cache = json.loads(cache_path.read_text(encoding="utf-8"))
                cached_updated_at = raw_cache.get("data_updated_at")
                cached_all_levels = bool(raw_cache.get("all_levels", False))
                raw_types = raw_cache.get("subject_types")
                if isinstance(raw_types, list):
                    cached_types = {str(t) for t in raw_types if t}
                for item in raw_cache.get("subjects", []):
                    subj_id = int(item["id"])
                    cached_subjects[subj_id] = item
                if not cached_types and cached_subjects:
                    # Legacy cache format without explicit subject_types metadata
                    cached_types = {
                        str(item.get("object", ""))
                        for item in cached_subjects.values()
                        if item.get("object")
                    }
            except (OSError, ValueError, KeyError) as exc:
                logger.warning("Ignoring unreadable cache file %s: %s", cache_path, exc)
                cached_subjects = {}
                cached_updated_at = None
                cached_all_levels = False
                cached_types = set()

        params: dict[str, Any] = {
            "types": ",".join(requested_types),
            "hidden": "false",
        }

        types_covered = requested_type_set.issubset(cached_types)
        can_incremental_sync = bool(
            use_cache
            and cached_subjects
            and cached_updated_at
            and types_covered
            and (
                cached_all_levels
                or (
                    requested_levels
                    and self._cache_covers_levels(
                        cached_subjects, requested_levels, requested_type_set
                    )
                )
            )
        )

        if can_incremental_sync:
            params["updated_after"] = cached_updated_at
            if requested_levels and not cached_all_levels:
                params["levels"] = ",".join(str(lvl) for lvl in requested_levels)
            new_items, new_updated_at = self.fetch_paginated("/subjects", params=params)
            for item in new_items:
                cached_subjects[int(item["id"])] = item
            final_updated_at = new_updated_at or cached_updated_at
            is_all_levels = cached_all_levels
            final_types = cached_types | requested_type_set
        else:
            if requested_levels:
                params["levels"] = ",".join(str(lvl) for lvl in requested_levels)
            fetched_items, final_updated_at = self.fetch_paginated(
                "/subjects", params=params
            )
            for item in fetched_items:
                cached_subjects[int(item["id"])] = item
            if requested_levels is None:
                is_all_levels = True
                final_types = cached_types | requested_type_set
            else:
                # Only preserve all_levels if we didn't add a previously uncached type partially
                is_all_levels = cached_all_levels and types_covered
                final_types = cached_types | requested_type_set

        if use_cache and cache_path:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_payload = {
                "data_updated_at": final_updated_at,
                "all_levels": is_all_levels,
                "subject_types": sorted(final_types),
                "subjects": list(cached_subjects.values()),
            }
            cache_path.write_text(
                json.dumps(cache_payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        subjects = [
            item
            for item in cached_subjects.values()
            if item.get("data", {}).get("hidden_at") is None
            and (
                not item.get("object")
                or item.get("object") in requested_type_set
            )
        ]
        if requested_levels:
            level_set = set(requested_levels)
            subjects = [
                item
                for item in subjects
                if int(item.get("data", {}).get("level", 0)) in level_set
            ]

        subjects.sort(
            key=lambda s: (
                int(s.get("data", {}).get("level", 0)),
                int(s.get("id", 0)),
            )
        )
        return subjects

    def fetch_vocabulary_subjects(
        self,
        levels: list[int] | None = None,
        use_cache: bool = True,
        cache_path: Path | None = DEFAULT_CACHE_PATH,
    ) -> list[dict[str, Any]]:
        """Backwards-compatible wrapper to fetch vocabulary and kana_vocabulary subjects."""
        return self.fetch_subjects(
            subject_types=("vocabulary", "kana_vocabulary"),
            levels=levels,
            use_cache=use_cache,
            cache_path=cache_path,
        )

    @staticmethod
    def _cache_covers_levels(
        cached_subjects: dict[int, dict[str, Any]],
        requested_levels: list[int],
        requested_types: set[str],
    ) -> bool:
        """Verify that every requested level has cached entries for the requested primary types."""
        # Note: not every individual level is guaranteed to have `kana_vocabulary`,
        # so check required presence for `kanji` and `vocabulary` when requested.
        required_types = requested_types & {"kanji", "vocabulary"}
        if not required_types:
            present_levels = {
                int(item.get("data", {}).get("level", 0))
                for item in cached_subjects.values()
            }
            return all(lvl in present_levels for lvl in requested_levels)

        levels_by_type: dict[str, set[int]] = {t: set() for t in required_types}
        for item in cached_subjects.values():
            obj_type = str(item.get("object") or "")
            lvl = int(item.get("data", {}).get("level", 0))
            if obj_type in levels_by_type:
                levels_by_type[obj_type].add(lvl)
            elif not obj_type and "vocabulary" in levels_by_type:
                levels_by_type["vocabulary"].add(lvl)

        return all(
            all(lvl in levels_by_type[t] for lvl in requested_levels)
            for t in required_types
        )

    def fetch_assignments(
        self,
        levels: list[int] | None = None,
        unlocked_only: bool = False,
        min_srs_stage: int | None = None,
        subject_types: Sequence[str] = DEFAULT_SUBJECT_TYPES,
    ) -> dict[int, dict[str, Any]]:
        """Fetch user assignments for the requested subject types.

        Returns a dictionary mapping `subject_id -> assignment["data"]`.
        """
        params: dict[str, Any] = {
            "subject_types": ",".join(subject_types),
            "hidden": "false",
        }
        if levels:
            params["levels"] = ",".join(str(lvl) for lvl in sorted(set(levels)))
        if unlocked_only:
            params["unlocked"] = "true"
        if min_srs_stage is not None:
            if min_srs_stage < 0 or min_srs_stage > 9:
                raise ValueError("min_srs_stage must be between 0 and 9.")
            stages = list(range(min_srs_stage, 10))
            params["srs_stages"] = ",".join(str(stage) for stage in stages)

        raw_assignments, _ = self.fetch_paginated("/assignments", params=params)
        assignments_by_subject: dict[int, dict[str, Any]] = {}
        for item in raw_assignments:
            data = item.get("data") or {}
            subject_id = data.get("subject_id")
            if subject_id is not None:
                assignments_by_subject[int(subject_id)] = data
        return assignments_by_subject

    def download_file(
        self,
        url: str,
        dest_path: Path,
        overwrite: bool = False,
    ) -> Path:
        """Download a binary file (e.g. WaniKani pronunciation audio) to `dest_path`.

        Skips downloading if `dest_path` already exists and is non-empty unless `overwrite=True`.
        Does not send WaniKani API Authorization headers to CDN URLs.
        """
        if not overwrite and dest_path.is_file() and dest_path.stat().st_size > 0:
            return dest_path

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        attempt = 0
        while True:
            if isinstance(self.session, _UrllibSession):
                response = self.session.get(
                    url,
                    timeout=self.timeout,
                    headers={"User-Agent": "wanikani-exporter/0.1"},
                )
            elif requests is not None and isinstance(self.session, requests.Session):
                response = requests.get(
                    url,
                    timeout=self.timeout,
                    headers={"User-Agent": "wanikani-exporter/0.1"},
                )
            else:
                # Custom/mocked session injected in tests
                response = self.session.get(url, timeout=self.timeout)

            if response.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                attempt += 1
                wait_seconds = self._compute_rate_limit_wait(response)
                logger.warning(
                    "Transient HTTP %d downloading %s. Sleeping %.1fs before retry %d/%d...",
                    response.status_code,
                    url,
                    wait_seconds,
                    attempt,
                    self.max_retries,
                )
                self.sleep_fn(wait_seconds)
                continue

            if not response.ok:
                raise WaniKaniAPIError(
                    response.status_code,
                    f"Failed to download media file {url}",
                )

            data = getattr(response, "content", None)
            if data is None:
                data = str(getattr(response, "text", "")).encode("utf-8")
            dest_path.write_bytes(data)
            return dest_path

    def download_vocab_audios(
        self,
        records: list[VocabRecord],
        audio_dir: Path = DEFAULT_VOCAB_AUDIO_DIR,
        overwrite: bool = False,
    ) -> list[Path]:
        """Download pronunciation audio files for all `VocabRecord` items with an `audio_url`."""
        downloaded: list[Path] = []
        audio_dir.mkdir(parents=True, exist_ok=True)
        for record in records:
            if not record.audio_url or not record.vocab_audio:
                continue
            match = _SOUND_TAG_RE.search(record.vocab_audio)
            if not match:
                continue
            filename = Path(match.group(1)).name
            dest_path = audio_dir / filename
            self.download_file(record.audio_url, dest_path, overwrite=overwrite)
            downloaded.append(dest_path)
        return downloaded
