"""LLM genre routing: Decisions API first, chat model as fallback.

The rule pipeline (existing series dirs -> known_series -> episode markers ->
EPG title rules -> EPG genre words -> filename keywords) is deterministic and
decides almost everything; whatever is left lands in the review queue. When
explicit typed decision endpoints are configured,
one batched request per chunk sends rich factual metadata labels and one typed
``noul`` statement per offered target genre. The best probability >= 0.5 wins;
unresolved entries try the next Decisions endpoint before ``LLM_CHAT_*`` and,
when that hits a quota, to the explicitly configured paid chat fallback.
Verdicts are cached per model and backend in the module config dir, so
re-scans stay stable and cheap.

Nothing in here may break a run: every failure logs and yields no verdicts,
which keeps the queue as the safe fallback.
"""

from __future__ import annotations

import json
import math
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from movie_metadata.llm_provider import DECISION_PROTOCOLS, load_configured_endpoints
from movie_metadata.metadata import extract_txt_metadata
from movie_metadata.suffixes import strip_to_stem

from .config import Config, module_data_dir
from .series import normalize_name

CACHE_NAME = "llm_genre_cache.json"
UNKNOWN = "unknown"
DECISION_MAX_QUESTIONS = 255
DECISION_THRESHOLD = 0.5
DECISION_ATTEMPTS = 4
CONTEXT_DESCRIPTION_CHARS = 400
_SETTING_ENV_NAMES = (
    "API", "BASE_URL", "MODEL", "API_KEY", "NUM_CTX", "REASONING_EFFORT",
    "RESULT_CHARS", "RPM", "CHUNK_SIZE", "TIMEOUT_SECONDS", "SLOW_TIMEOUT_SECONDS",
)
USER_AGENT = "avior-dedup/0.1 (+move_transcoded)"

# What each genre means for the model. Excluded genres (filme,
# unterhaltung) are offered as well: naming them is the honest answer and the
# log then shows the true content — the caller keeps those recordings in the
# source (excluded_genres are never moved).
GENRE_MEANINGS: dict[str, str] = {
    "krimi": "Krimi-/Thriller-/Ermittlerserie (Tatort, SOKO, Polizeiruf, Mord …)",
    "serien": "fiktionale Serie, die in keine andere Kategorie passt "
              "(Drama, Familienserie, Sitcom, Arztserie)",
    "dok": "Dokumentation, Reportage, Wissen, Natur, Geschichte, Wissenschaft, Esskultur (keine Kochshow)",
    "musik": "Konzert, Oper, Ballett, Bigband, Jazz, Musiksendung",
    "unterhaltung": "Show, Quiz, Comedy, Kabarett, Talk, Reality, Kochsendung, Kochshow, Backshow, Kochwettbewerb, Backwettbewerb",
    "filme": "Spielfilm, Fernsehfilm, Kinofilm, Kurzfilm oder Animationskurzfilm jeder Länge",
}
_CONTEXT_ORDER = (
    "Titel", "Info", "Genre (Info)", "Land", "Jahr", "Laufzeit",
    "Originaltitel", "Beschreibungs-Meta", "Beschreibung", "NFO", "NFO-Genres",
)


def _nfo_context(base_path: str) -> dict[str, Any]:
    try:
        root = ET.parse(base_path + ".nfo").getroot()
    except (OSError, ET.ParseError, ValueError):
        return {}
    return {
        "title": (root.findtext("title") or "").strip(),
        "year": (root.findtext("year") or "").strip(),
        "genres": [
            (genre.text or "").strip()
            for genre in root.findall("genre")
            if (genre.text or "").strip()
        ],
    }


def _genre_context_fields(
    video_path: str | None,
    stem: str,
    epg: str = "",
    plot: str = "",
) -> dict[str, str]:
    """Factual metadata for one recording, in DVBviewer's genre-input shape."""
    fields: dict[str, str] = {}
    meta: Mapping[str, Any] = {}
    nfo: Mapping[str, Any] = {}
    path = str(video_path or "")
    if path:
        base_path = os.path.join(
            os.path.dirname(path), strip_to_stem(os.path.basename(path))
        )
        try:
            meta = extract_txt_metadata(base_path) or {}
        except Exception:  # noqa: BLE001 - metadata is optional context
            meta = {}
        nfo = _nfo_context(base_path)

    def add(key: str, value: object) -> None:
        if value is None:
            return
        text = str(value).strip()
        if text:
            fields[key] = text

    add("Titel", meta.get("title"))
    info = str(meta.get("info_line") or "").strip()
    if info:
        add("Info", info[:200])
    elif epg:
        add("Info", epg[:200])
    add("Genre (Info)", meta.get("genre"))
    countries = meta.get("countries") or []
    if isinstance(countries, (list, tuple)):
        add("Land", ", ".join(str(item) for item in countries if str(item).strip()))
    else:
        add("Land", countries)
    add("Jahr", meta.get("year"))
    if meta.get("duration") not in (None, ""):
        add("Laufzeit", f"{meta.get('duration')} min")
    add("Originaltitel", meta.get("bracketed_text_from_infoline"))
    add("Beschreibungs-Meta", meta.get("description_meta_line"))
    description = str(meta.get("description") or "") or plot
    if description:
        add("Beschreibung", " ".join(description.split())[:CONTEXT_DESCRIPTION_CHARS])
    nfo_title = str(nfo.get("title") or "").strip()
    nfo_year = str(nfo.get("year") or "").strip()
    if nfo_title or nfo_year:
        add("NFO", f"{nfo_title} ({nfo_year})" if nfo_year else nfo_title)
    nfo_genres = nfo.get("genres") or []
    if nfo_genres:
        add("NFO-Genres", ", ".join(str(item) for item in nfo_genres))
    return fields


def build_genre_context(
    video_path: str | None,
    stem: str,
    epg: str = "",
    plot: str = "",
) -> str:
    """Build one factual input label for a Decision genre request."""
    fields = _genre_context_fields(video_path, stem, epg, plot)
    parts = [f"Aufnahme: {stem}"]
    parts.extend(f"{key}: {fields[key]}" for key in _CONTEXT_ORDER if key in fields)
    return " | ".join(parts)

SYSTEM_PROMPT = """\
Du sortierst TV-Aufnahmen aus einem Transcode-Ordner in die Genre-Ordner einer \
Mediathek. Eine Aufnahme ist genau ein Element der Liste: Dateiname (meist \
"<Serientitel> - <Episodentitel>"), optional EPG-Metadaten, die \
EPG-Beschreibung (Plot) und zusätzlicher Kontext.

Regeln:
- Ordne jede Aufnahme GENAU EINEM Genre aus der vorgegebenen Genre-Liste zu.
- Passt keine Kategorie sicher, antworte "unknown". Raten ist verboten; \
"unknown" ist ein korrektes Ergebnis.
- Richte dich am Format der Aufnahme aus: eine Serie mit Episodentitel ist eine \
Serie (krimi/dok/serien/musik), eine Einzelsendung ohne Serienbezug eher ihr \
Sachgenre.
- Eine Dokumentarserie ist "dok", auch wenn sie wie ein Spielfilm klingt. \
Auch Kurzfilme und Animationskurzfilme gehören unabhängig von der Laufzeit zu "filme".
- Nenne "filme" und "unterhaltung" ruhig dann, wenn sie zutreffen: solche \
Aufnahmen werden NICHT verschoben, aber wir wollen den wahren Inhalt wissen, \
statt sie in ein unpassendes Genre zu drängen.
- Konzert, Oper, Ballett, Bigband, Jazz, Musikdokumentation → "musik".
- Show, Quiz, Comedy, Kabarett, Talk → "unterhaltung".
- Steht das Kochen oder Backen im Mittelpunkt, auch im Wettbewerb, wähle "unterhaltung".
- Steht die Wissensvermittlung über Esskultur oder Lebensmittelproduktion im Mittelpunkt, wähle "dok".
- Die EPG-Beschreibung (Plot) ist oft der einzige Hinweis auf eine \
Dokureihe, ein Konzert oder eine Show — nutze sie, wenn der Dateiname \
nichtssagend ist.
- Erfinde keine Genres, keine Ordner, keine Seriennamen.

Antworte AUSSCHLIESSLICH mit JSON in dieser Form, ohne Text davor oder danach:
{"assignments": [{"index": 1, "genre": "dok", "grund": "Dokureihe laut EPG-Beschreibung"}]}
Genau ein Eintrag pro Element der Liste. "genre" ist ein Wert der Genre-Liste \
oder "unknown"; "grund" ist eine Begründung in höchstens 12 Wörtern auf \
Deutsch, die sich auf Dateiname oder EPG-Beschreibung bezieht."""


@dataclass(frozen=True)
class Verdict:
    """One model answer: the genre plus the short reason it gave."""

    genre: str
    reason: str = ""

    def label(self) -> str:
        """Log fragment: ``dok — Begründung`` (reason omitted when empty)."""
        return f"{self.genre} — {self.reason}" if self.reason else self.genre


def describe_paid_fallback(log: Callable[[str], None],
                           env: dict[str, str] | None = None) -> Settings:
    """Log whether the explicitly configured paid chat fallback is ready."""
    settings = Settings.for_paid(env)
    reason = _paid_skip_reason(Settings.from_env(env), settings)
    if reason:
        log(f"LLM PAID SELECTION: disabled ({reason})")
    else:
        log(f"LLM PAID SELECTION: {settings.model} — configured, standby only")
    return settings


@dataclass
class Settings:
    """``LLM_CHAT_*`` environment contract (shared with avior-mediamanagement)."""

    api: str = "openai"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    num_ctx: int | None = None
    reasoning: str = ""
    timeout: float = 15.0
    slow_timeout: float = 45.0
    result_chars: int = 4000
    # Gemini free tier allows 15 RPM; leave headroom for retries and other
    # consumers. 0 disables pacing. The pace is applied BETWEEN chunks,
    # because a scan sends one request per chunk and a burst is what gets
    # answered with 429.
    rpm: int = 10
    # Items per request. 20 is conservative; 40 halves the request count at the
    # cost of a larger prompt (Gemini free tier: 250K TPM).
    chunk_size: int = 20

    def enabled(self) -> bool:
        return bool(self.base_url.strip() and self.model.strip())

    @classmethod
    def for_paid(cls, env: dict[str, str] | None = None) -> "Settings":
        """Fallback settings from explicitly configured ``LLM_CHAT_PAID_*``.

        ``LLM_CHAT_PAID_BASE_URL`` and ``LLM_CHAT_PAID_MODEL`` are required
        together with their own ``LLM_CHAT_PAID_API_KEY``. Pacing and timeout
        defaults are inherited from ``Settings``; no free endpoint or default
        model is substituted. The free key is never reused here.
        """
        source = os.environ if env is None else env
        merged = dict(source)
        for name in ("API", "BASE_URL", "MODEL", "API_KEY"):
            merged.pop(f"LLM_CHAT_{name}", None)
        for name in _SETTING_ENV_NAMES:
            value = (source.get(f"LLM_CHAT_PAID_{name}") or "").strip()
            if value:
                merged[f"LLM_CHAT_{name}"] = value
        return cls.from_env(merged)

    def fallback_ready(self) -> bool:
        """A paid fallback needs its own endpoint, model and key."""
        return self.enabled() and bool(self.api_key.strip())

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None,
                 prefix: str = "LLM_CHAT_") -> "Settings":
        source = os.environ if env is None else env

        def text(name: str) -> str:
            return (source.get(f"{prefix}{name}") or "").strip()

        def number(name: str, default: float) -> float:
            raw = text(name)
            if not raw:
                return default
            try:
                return float(raw)
            except ValueError:
                return default

        num_ctx_raw = text("NUM_CTX")
        try:
            num_ctx = int(num_ctx_raw) if num_ctx_raw else None
        except ValueError:
            num_ctx = None
        return cls(
            api=(text("API") or "openai").lower(),
            base_url=text("BASE_URL"),
            model=text("MODEL"),
            api_key=text("API_KEY"),
            num_ctx=num_ctx,
            reasoning=text("REASONING_EFFORT").lower(),
            timeout=number("TIMEOUT_SECONDS", 15.0),
            slow_timeout=number("SLOW_TIMEOUT_SECONDS", 45.0),
            result_chars=int(number("RESULT_CHARS", 4000)),
            rpm=int(number("RPM", 10)),
            chunk_size=max(1, min(50, int(number("CHUNK_SIZE", 20)))),
        )


def _paid_skip_reason(chat: Settings, paid: Settings) -> str:
    if not paid.fallback_ready():
        return "requires LLM_CHAT_PAID_BASE_URL, LLM_CHAT_PAID_MODEL and LLM_CHAT_PAID_API_KEY"
    if paid.model == chat.model:
        return f"same model as chat: {chat.model}"
    return ""


def fallback_settings(settings: Settings,
                      env: dict[str, str] | None = None) -> Settings | None:
    """Explicitly configured paid model when it differs from the current model."""
    paid = Settings.for_paid(env)
    return None if _paid_skip_reason(settings, paid) else paid


def aborted_seen(stats: dict[str, int] | None) -> bool:
    """Whether a previous chunk hit a quota abort."""
    return bool(stats and stats.get("aborted"))


def _fallback_cache_name(name: str) -> str:
    """Keep the free and paid verdicts in separate cache files."""
    return name[:-5] + "_paid.json" if name.endswith(".json") else name + "_paid"


def _cache_path(cache_name: str = CACHE_NAME) -> str:
    return str(module_data_dir() / cache_name)


def _decode_cache_entries(entries: Any) -> dict[str, Verdict]:
    if not isinstance(entries, dict):
        return {}
    verdicts: dict[str, Verdict] = {}
    for key, value in entries.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, str):
            verdicts[key] = Verdict(value)
        elif isinstance(value, dict) and isinstance(value.get("genre"), str):
            verdicts[key] = Verdict(value["genre"], str(value.get("reason") or ""))
    return verdicts


def _encode_cache_entries(entries: dict[str, Verdict]) -> dict[str, dict[str, str]]:
    return {
        key: {"genre": verdict.genre, "reason": verdict.reason}
        for key, verdict in entries.items()
    }


def _read_cache_models(cache_name: str = CACHE_NAME) -> dict[str, dict[str, Verdict]]:
    try:
        with open(_cache_path(cache_name), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    models: dict[str, dict[str, Verdict]] = {}
    raw_models = data.get("models")
    if isinstance(raw_models, dict):
        for model, entries in raw_models.items():
            if isinstance(model, str):
                models[model] = _decode_cache_entries(entries)
    # Backwards compatibility with the old single-model file shape.
    model = data.get("model")
    if isinstance(model, str) and isinstance(data.get("genres"), dict):
        models.setdefault(model, _decode_cache_entries(data["genres"]))
    return models


def _load_cache(model: str, cache_name: str = CACHE_NAME) -> dict[str, Verdict]:
    """Cached verdicts for THIS model; a model change invalidates them.

    Accepts the older shape (``{key: "dok"}`` without a reason) so an existing
    cache keeps working after the rationale was added.
    """
    return _read_cache_models(cache_name).get(model, {})


def _store_cache(model: str, entries: dict[str, Verdict],
                 cache_name: str = CACHE_NAME) -> None:
    path = _cache_path(cache_name)
    models = _read_cache_models(cache_name)
    models[model] = entries
    try:
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(
                {
                    "model": model,
                    "genres": _encode_cache_entries(entries),
                    "models": {
                        name: _encode_cache_entries(values)
                        for name, values in sorted(models.items())
                    },
                },
                fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(temporary, path)
    except OSError:
        # A read-only config dir must not break the run; the next scan simply
        # asks again.
        pass


def _request_interval(settings: Settings) -> float:
    """Seconds between two requests so the host's requests-per-minute fit."""
    return 60.0 / settings.rpm if settings.rpm > 0 else 0.0


def _pace(interval: float, last_request: float) -> float:
    """Sleep until the interval has passed; returns the new timestamp."""
    if interval > 0 and last_request:
        wait = interval - (time.monotonic() - last_request)
        if wait > 0:
            time.sleep(wait)
    return time.monotonic()


def _endpoint_base(settings: Settings) -> str:
    base = settings.base_url.rstrip("/")
    if settings.api == "ollama":
        # The native API lives one level above /v1: both forms are accepted so
        # a base URL can be shared with the OpenAI-compatible path.
        return base[: -len("/v1")] if base.endswith("/v1") else base
    if base.count("/") <= 2:  # "http://host:11434" carries no path
        return base + "/v1"
    return base


def _http_post(url: str, payload: dict[str, Any], headers: dict[str, str],
               timeout: float) -> tuple[int, str]:
    """POST JSON and return (status, body). Module-level so tests can stub it."""
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json",
                 "User-Agent": USER_AGENT, **headers},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def _post_with_timeouts(url: str, payload: dict[str, Any], headers: dict[str, str],
                        settings: Settings) -> tuple[int, str]:
    """One request; a slow model gets a single retry with the long timeout."""
    try:
        return _http_post(url, payload, headers, settings.timeout)
    except (socket.timeout, TimeoutError):
        if settings.slow_timeout <= settings.timeout:
            raise
        return _http_post(url, payload, headers, settings.slow_timeout)


class RequestError(RuntimeError):
    """A request that produced a non-2xx answer; ``status`` drives the retry."""

    def __init__(self, status: int, detail: str) -> None:
        # Keep the body for quota detection, never echo it into run history.
        super().__init__(f"HTTP {status}")
        self.status = status
        self.detail = detail


# One retry for transient answers (rate limit, overload); anything else fails
# the chunk immediately.
TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
RETRY_DELAY_SECONDS = 2.0
# An exhausted quota does not recover inside a run: Google answers 429 with
# "... exceeded your current quota ... check your plan and billing ...". Stop
# asking instead of burning minutes per chunk; the verdicts of the finished
# chunks are cached, so the next run continues where this one stopped.
QUOTA_HINTS = ("quota", "billing", "rate-limits")


def _ask(settings: Settings, messages: Sequence[dict[str, str]]) -> str:
    """One chat turn; returns the assistant text (or raises)."""
    headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
    headers["User-Agent"] = USER_AGENT
    if settings.api == "ollama":
        options: dict[str, Any] = {"temperature": 0}
        if settings.num_ctx:
            options["num_ctx"] = settings.num_ctx
        payload: dict[str, Any] = {
            "model": settings.model,
            "messages": list(messages),
            "stream": False,
            "options": options,
        }
        if settings.reasoning:
            # Native Ollama knows only on/off; "none" is the off switch.
            payload["think"] = settings.reasoning != "none"
        status, body = _post_with_timeouts(
            _endpoint_base(settings) + "/api/chat", payload, headers, settings
        )
        if status >= 400:
            raise RequestError(status, body[:300])
        return str(json.loads(body)["message"].get("content") or "")

    payload = {
        "model": settings.model,
        "messages": list(messages),
        "temperature": 0,
    }
    if settings.reasoning:
        payload["reasoning_effort"] = settings.reasoning
    status, body = _post_with_timeouts(
        _endpoint_base(settings) + "/chat/completions", payload, headers, settings
    )
    if status == 400 and "reasoning_effort" in payload:
        # The field is our own addition and optional; Google rejects the OpenAI
        # spelling with a bare "invalid argument", so any 400 drops it.
        payload.pop("reasoning_effort", None)
        status, body = _post_with_timeouts(
            _endpoint_base(settings) + "/chat/completions", payload, headers, settings
        )
    if status >= 400:
        raise RequestError(status, body[:300])
    return str(json.loads(body)["choices"][0]["message"].get("content") or "")


_REASON_KEYS = ("grund", "reason", "begruendung", "begründung", "rationale")


def _reason_of(item: dict[str, Any]) -> str:
    """First non-empty reason field of one assignment (the prompt asks 'grund')."""
    for key in _REASON_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:200]
    return ""


def _parse_assignments(text: str, count: int) -> dict[int, tuple[str, str]]:
    """Lenient JSON parsing: documented shape, plain index map, optional reason."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the answer")
    data = json.loads(cleaned[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("answer is not a JSON object")

    result: dict[int, tuple[str, str]] = {}
    assignments = data.get("assignments")
    if isinstance(assignments, list):
        for item in assignments:
            if not isinstance(item, dict):
                continue
            index, genre = item.get("index"), item.get("genre")
            if isinstance(index, int) and isinstance(genre, str):
                result[index] = (genre.strip().lower(), _reason_of(item))
    if not result:
        # Fallback shape: {"1": "dok", "2": "unknown"}
        for key, value in data.items():
            if isinstance(key, str) and key.isdigit() and isinstance(value, str):
                result[int(key)] = (value.strip().lower(), "")
    return {index: pair for index, pair in result.items() if 1 <= index <= count}


def _genre_menu(allowed: Sequence[str]) -> str:
    lines = []
    for key in allowed:
        meaning = GENRE_MEANINGS.get(key)
        lines.append(f"- {key}: {meaning}" if meaning else f"- {key}")
    return "\n".join(lines)


def _user_message(
    items: Sequence[tuple[str, ...]],
    allowed: Sequence[str],
    context_for: Callable[[Sequence[str]], str | None],
) -> str:
    """``items`` is (stem, epg metadata[, plot text]) per recording."""
    payload = []
    for index, item in enumerate(items, start=1):
        stem = item[0]
        epg = item[1] if len(item) > 1 else ""
        description = item[2] if len(item) > 2 else ""
        entry = {
            "index": index,
            "dateiname": stem,
            "epg": epg[:300],
            "beschreibung": description[:400],
        }
        context = context_for(item)
        if context:
            entry["kontext"] = context
        payload.append(entry)
    return (
        "Genre-Liste:\n"
        f"{_genre_menu(allowed)}\n\n"
        "Aufnahmen:\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=1)}\n\n"
        "Antworte mit dem JSON-Objekt aus der Anweisung."
    )


def _decision_endpoints() -> tuple[list[Any], list[str]]:
    """Keep every usable typed endpoint, even if its sibling is invalid."""
    errors: list[str] = []
    try:
        endpoints = load_configured_endpoints(
            os.environ, on_error=lambda role, reason: errors.append(f"{role} skipped: {reason}"),
        )
    except Exception as exc:
        # Never log unexpected exception text: it can include a URL or key.
        errors.append(type(exc).__name__)
        return [], errors
    return [ep for ep in endpoints or () if ep.api in DECISION_PROTOCOLS], errors


def _genre_preflight(endpoints, chat: Settings, paid: Settings | None,
                     use_paid: bool, log: Callable[[str], None]) -> None:
    """Report configured routing without spending a request on cached items."""
    chain = [f"decision {getattr(ep, 'role', i)}: {ep.model} ({ep.api})"
             for i, ep in enumerate(endpoints, 1)]
    chain.append(f"chat: {chat.model} ({chat.api})" if chat.enabled() else "chat: disabled")
    if not use_paid or not chat.enabled():
        chain.append("paid: disabled")
    elif paid is not None:
        chain.append(f"paid: {paid.model} ({paid.api})")
    else:
        paid = Settings.for_paid()
        reason = _paid_skip_reason(chat, paid)
        chain.append(f"paid: disabled ({reason})" if reason else f"paid: {paid.model} ({paid.api})")
    log("LLM GENRE PREFLIGHT: configured order (no network probe): " + " -> ".join(chain))


def _decision_cache_identity(endpoint: Any) -> str:
    return f"{endpoint.api}:{endpoint.model}"


def _decision_question_spec(genre: str, cfg: Config, index: int) -> dict[str, Any]:
    meaning = GENRE_MEANINGS.get(genre, genre)
    target = str(cfg.genres.get(genre, genre)).replace("\\", "/")
    destination = "bleibt in Quelle" if genre in cfg.excluded_genres else f"Ziel: {target}"
    return {
        "type": "noul",
        "instructions": f"Eintrag {index}: {meaning}? ({destination})",
        "criteria": {
            "true_description": f"Eintrag {index} passt zum Genre.",
            "false_description": f"Eintrag {index} passt nicht zum Genre.",
        },
    }


def _decision_genre_code(genre: str, offered: Sequence[str]) -> str:
    """Three-letter code; fall back to the full key only on collisions."""
    short = genre[:3]
    if sum(1 for other in offered if other[:3] == short) == 1:
        return short
    return genre


def _decision_question_key(
    index: int,
    genre: str,
    count: int,
    offered: Sequence[str],
) -> str:
    """Readable Decision ID; the entry prefix is needed only for multi-item chunks."""
    code = _decision_genre_code(genre, offered)
    return code if count == 1 else f"{index}_{code}"


def _decision_questions(
    offered: Sequence[str],
    cfg: Config,
    count: int,
) -> dict[str, dict[str, Any]]:
    questions: dict[str, dict[str, Any]] = {}
    for index in range(1, count + 1):
        for genre in offered:
            questions[_decision_question_key(index, genre, count, offered)] = (
                _decision_question_spec(genre, cfg, index)
            )
    return questions


def _decision_probability(answer: Any) -> float | None:
    if not isinstance(answer, dict) or answer.get("type") != "noul":
        return None
    value = answer.get("noul")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    probability = float(value)
    if not math.isfinite(probability) or not 0.0 <= probability <= 1.0:
        return None
    return probability


def _decision_assignments(
    answers: Any,
    count: int,
    offered: Sequence[str],
) -> dict[int, tuple[str, str]]:
    if not isinstance(answers, dict):
        raise ValueError("Decisions response is not an object")
    assignments: dict[int, tuple[str, str]] = {}
    for index in range(1, count + 1):
        scored: list[tuple[float, int, str]] = []
        for genre_index, genre in enumerate(offered):
            key = _decision_question_key(index, genre, count, offered)
            probability = _decision_probability(answers.get(key))
            if probability is not None:
                scored.append((probability, -genre_index, genre))
        if not scored:
            raise ValueError(f"missing valid genre answer for entry {index}")
        best_probability, _negative_index, genre = max(scored)
        if best_probability < DECISION_THRESHOLD:
            assignments[index] = (
                UNKNOWN,
                f"Decision max p={best_probability:.2f}",
            )
        else:
            assignments[index] = (genre, f"Decision p={best_probability:.2f}")
    return assignments


def _decision_item_context(
    item: Sequence[str],
    context_for: Callable[[Sequence[str]], str | None],
) -> str:
    stem = item[0]
    context = context_for(item)
    if context:
        return context
    epg = item[1] if len(item) > 1 else ""
    plot = item[2] if len(item) > 2 else ""
    return build_genre_context(None, stem, epg, plot)


def _decision_request(
    endpoint: Any,
    chunk: Sequence[tuple[str, ...]],
    context_for: Callable[[Sequence[str]], str | None],
    offered: Sequence[str],
    cfg: Config,
    log: Callable[[str], None],
    *,
    can_fail_over: bool,
) -> dict[int, tuple[str, str]]:
    if can_fail_over and not endpoint.available():
        raise RuntimeError("HTTP 429 cooldown active for all keys")
    input_text = "\n".join(
        f"{index}. {_decision_item_context(item, context_for)}"
        for index, item in enumerate(chunk, start=1)
    )
    questions = _decision_questions(offered, cfg, len(chunk))
    answers = endpoint.decisions_batch(
        input_text,
        questions,
        wait=True,
        # When another model can answer, try each project but don't wait out
        # a provider cooldown. Local RPM/TPM pacing still applies.
        attempts=1 if can_fail_over else DECISION_ATTEMPTS,
        log=log,
    )
    return _decision_assignments(answers, len(chunk), offered)


def _suggest_genres_decisions(
    items: Sequence[tuple[str, ...]],
    context_for: Callable[[Sequence[str]], str | None],
    cfg: Config,
    offered: Sequence[str],
    log: Callable[[str], None],
    endpoints: Sequence[Any],
    cache_name: str,
    settings: Settings,
    on_unresolved: Callable[[list[tuple[str, ...]]], None],
) -> dict[str, Verdict]:
    verdicts: dict[str, Verdict] = {}
    cache_ids = [_decision_cache_identity(endpoint) for endpoint in endpoints]
    caches = {identity: _load_cache(identity, cache_name) for identity in dict.fromkeys(cache_ids)}
    pending: list[tuple[str, ...]] = []
    for item in items:
        key = normalize_name(item[0])
        cached = None
        for cache in caches.values():
            candidate = cache.get(key)
            if candidate is not None and candidate.genre in offered:
                cached = candidate
                break
        if cached is not None:
            verdicts[key] = cached
        else:
            pending.append(tuple(item))
    if verdicts:
        log(f"LLM GENRE CACHE: {len(verdicts)} verdict(s) reused "
            f"({', '.join(cache_ids)})")
    if not pending:
        log("LLM GENRE ROUTE: all items resolved by decision cache; no model request")
        return verdicts

    log(f"LLM GENRE ROUTE: model={endpoints[0].model} items={len(pending)} "
        f"reason=first configured decision model, cache miss; threshold={DECISION_THRESHOLD:g}")
    max_chunk = max(1, DECISION_MAX_QUESTIONS // max(1, len(offered)))
    requested_chunk = int(getattr(settings, "chunk_size", 20) or 20)
    chunk_size = max(1, min(requested_chunk, max_chunk))
    primary_count = math.ceil(len(pending) / chunk_size)
    parallel = len(endpoints) > 1 and os.getenv("LLM_DECISION_INDEPENDENT_QUOTAS", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    models = ", ".join(endpoint.model for endpoint in endpoints)
    protocols = ",".join(dict.fromkeys(endpoint.api for endpoint in endpoints))
    log(f"LLM GENRE REQUEST: items={len(pending)} chunks={primary_count} "
        f"chunk_size={chunk_size} model={models} api={protocols} parallel={parallel} genres={offered}")
    unknown = rejected = failed_chunks = 0
    # Only network/budget waits overlap. Serialize log output and cache writes:
    # both models share one cache file and each update reads then replaces it.
    lock = threading.Lock()

    def classify(endpoint_index: int, chunk: list[tuple[str, ...]], label: str) -> list[tuple[str, ...]]:
        nonlocal unknown, rejected, failed_chunks
        endpoint = endpoints[endpoint_index]
        cache_id = cache_ids[endpoint_index]

        def emit(message: str) -> None:
            with lock:
                log(f"LLM GENRE BUDGET: {label} model={endpoint.model} {message}")

        started = time.perf_counter()
        try:
            assignments = _decision_request(
                endpoint, chunk, context_for, offered, cfg, emit,
                can_fail_over=endpoint_index + 1 < len(endpoints) or settings.enabled(),
            )
        except Exception as exc:
            with lock:
                failed_chunks += 1
                log(f"LLM GENRE DECISION ERROR: {label} model={endpoint.model} {exc}")
            return chunk
        elapsed = time.perf_counter() - started
        unresolved = []
        chunk_unknown = chunk_rejected = 0
        with lock:
            for index, (genre, reason) in assignments.items():
                item = chunk[index - 1]
                stem = item[0]
                if genre == UNKNOWN:
                    chunk_unknown += 1
                    unresolved.append(item)
                    log(f"LLM GENRE UNKNOWN: {stem} — {reason} ({endpoint.model})")
                elif genre not in offered:
                    chunk_rejected += 1
                    unresolved.append(item)
                    log(f"LLM GENRE REJECTED: {stem} -> {genre!r} is not an offered genre")
                else:
                    key = normalize_name(stem)
                    verdict = Verdict(genre, reason)
                    verdicts[key] = verdict
                    caches[cache_id][key] = verdict
                    log(f"LLM GENRE: {stem} -> {verdict.label()} ({endpoint.model})")
            if len(unresolved) < len(chunk):
                _store_cache(cache_id, caches[cache_id], cache_name)
            unknown += chunk_unknown
            rejected += chunk_rejected
            log(f"LLM GENRE RESPONSE: {label} {elapsed:.2f}s answers={len(assignments)} "
                f"unknown={chunk_unknown} rejected={chunk_rejected} model={endpoint.model}")
        return unresolved

    fallback_count = 0
    backlog: list[tuple[str, ...]] = []
    with ThreadPoolExecutor(max_workers=1) if parallel else nullcontext() as worker:
        # At most one fallback in flight. Consume it on the scanning thread
        # before starting another, so chat and Decisions never race cache writes.
        previous = None
        for number, start in enumerate(range(0, len(pending), chunk_size), 1):
            chunk = pending[start:start + chunk_size]
            unresolved = classify(0, chunk, f"chunk={number}/{primary_count}")
            if len(endpoints) < 2:
                on_unresolved(unresolved)
                continue
            if previous is not None and previous.done():
                on_unresolved(previous.result())
                previous = None
            backlog.extend(unresolved)
            while len(backlog) >= chunk_size or (backlog and number == primary_count):
                batch, backlog = backlog[:chunk_size], backlog[chunk_size:]
                fallback_count += 1
                label = f"fallback_chunk={fallback_count}"
                with lock:
                    log(f"LLM GENRE ROUTE: {label} model={endpoints[1].model} items={len(batch)} "
                        f"reason=unresolved by {endpoints[0].model} (see UNKNOWN, REJECTED or ERROR)")
                if worker is None:
                    on_unresolved(classify(1, batch, label))
                else:
                    if previous is not None:
                        on_unresolved(previous.result())
                    previous = worker.submit(classify, 1, batch, label)
        if previous is not None:
            on_unresolved(previous.result())
    log(f"LLM GENRE SUMMARY: chunks={primary_count} fallback_chunks={fallback_count} "
        f"failed_chunks={failed_chunks} verdicts={len(verdicts)} unknown={unknown} rejected={rejected}")
    return verdicts


@dataclass
class _ChatSession:
    """One chat model's state across successive Decisions fallback batches."""

    cache: dict[str, Verdict]
    last_request: float = 0.0
    exhausted: bool = False


def _suggest_genres_chat(
    items: Sequence[tuple[str, ...]],
    cfg: Config,
    allowed: set[str],
    log: Callable[[str], None],
    settings: Settings | None = None,
    cache_name: str = CACHE_NAME,
    stats: dict[str, int] | None = None,
    fallback: Settings | None = None,
    use_paid_fallback: bool = True,
    *,
    context_for: Callable[[Sequence[str]], str | None],
    sessions: dict[str, _ChatSession],
) -> dict[str, Verdict]:
    """Genre per queued recording: ``{normalized stem: Verdict}``.

    ``items`` is (stem, epg metadata, plot text); the third element is optional
    so older callers keep working. Cached verdicts for the configured model
    answer first, so a re-scan asks nothing new; only the unresolved remainder
    goes out as ONE request. Returns ``{}`` when the feature is off or fails.
    ``cache_name`` allows a separate cache (e.g. for a read-only audit);
    ``stats`` receives ``failed_chunks`` and ``aborted`` when supplied. After a
    quota stop or failed chunk, ``fallback`` (default: cheapest configured paid
    model) answers the remaining items.
    """
    if not items:
        return {}
    settings = settings or Settings.from_env()
    if not settings.enabled():
        return {}

    # Excluded genres (films, shows) are offered as well: naming them is the
    # honest answer and keeps the model from forcing a concert into "musik" or
    # a film into a series. The caller keeps those recordings in the queue.
    offered = [key for key in cfg.genres if key in allowed]
    if not offered:
        return {}

    if cache_name not in sessions:
        sessions[cache_name] = _ChatSession(_load_cache(settings.model, cache_name))
    session = sessions[cache_name]
    cache = session.cache
    verdicts: dict[str, Verdict] = {}
    pending: list[tuple[str, ...]] = []
    for item in items:
        key = normalize_name(item[0])
        cached = cache.get(key)
        if cached is not None and cached.genre in offered:
            verdicts[key] = cached
        else:
            pending.append(tuple(item))
    if verdicts:
        log(f"LLM GENRE CACHE: {len(verdicts)} verdict(s) reused ({settings.model})")
    if not pending:
        log(f"LLM GENRE ROUTE: model={settings.model} all items resolved by chat cache; no chat request")
        return verdicts

    chunks = [
        pending[i:i + settings.chunk_size]
        for i in range(0, len(pending), settings.chunk_size)
    ]
    interval = _request_interval(settings)
    action = "SKIP (quota exhausted)" if session.exhausted else "REQUEST"
    log(f"LLM GENRE {action}: items={len(pending)} chunks={len(chunks)} "
        f"chunk_size={settings.chunk_size} rpm={settings.rpm} model={settings.model} "
        f"api={settings.api} genres={offered}")
    unknown = 0
    rejected = 0
    failed_chunks = 0
    for number, chunk in enumerate(chunks, start=1):
        started = time.perf_counter()
        assignments: dict[int, tuple[str, str]] = {}
        for attempt in (() if session.exhausted else (1, 2)):
            session.last_request = _pace(interval, session.last_request)
            try:
                answer = _ask(
                    settings,
                    [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": _user_message(
                            chunk, offered, context_for
                        )},
                    ],
                )
                if len(answer) > settings.result_chars:
                    # Never cut the JSON in the middle: at chunk_size=40 a
                    # normal answer is ~5-6k characters and slicing at 4000
                    # cost the whole chunk (measured: char 3998, 40 items
                    # dropped). The threshold is informational now.
                    log(f"LLM GENRE LONG ANSWER: {len(answer)} chars > "
                        f"{settings.result_chars} (parsed in full)")
                assignments = _parse_assignments(answer, len(chunk))
                break
            except RequestError as exc:
                if exc.status == 429 and any(
                    hint in exc.detail.lower() for hint in QUOTA_HINTS
                ):
                    session.exhausted = True
                    metric = re.search(
                        r"quota exceeded for metric\s+([^,\n]+)", exc.detail, re.I
                    )
                    limit = re.search(r"limit[:=]\s*([0-9]+)", exc.detail, re.I)
                    log(f"LLM GENRE QUOTA: metric={metric.group(1).strip() if metric else '?'} "
                        f"limit={limit.group(1) if limit else '?'} "
                        f"model={settings.model}")
                    break
                if exc.status in TRANSIENT_STATUS and attempt == 1:
                    log(f"LLM GENRE RETRY: chunk={number}/{len(chunks)} model={settings.model} "
                        f"{exc} — transient error, retrying same model")
                    # a rate limit needs at least one full interval, not just 2s
                    time.sleep(max(RETRY_DELAY_SECONDS, interval))
                    continue
                assignments = {}
                failed_chunks += 1
                if stats is not None:
                    stats["failed_chunks"] += 1
                log(f"LLM GENRE ERROR: chunk={number}/{len(chunks)} model={settings.model} "
                    f"{exc} — {len(chunk)} unresolved recording(s)")
                break
            except Exception as exc:  # noqa: BLE001 - the queue is the safe fallback
                assignments = {}
                failed_chunks += 1
                if stats is not None:
                    stats["failed_chunks"] += 1
                log(f"LLM GENRE ERROR: chunk={number}/{len(chunks)} model={settings.model} "
                    f"{type(exc).__name__} — {len(chunk)} unresolved recording(s)")
                break
        elapsed = time.perf_counter() - started
        if session.exhausted:
            remaining = len(chunks) - number + 1
            if stats is not None:
                stats["aborted"] = 1
                stats["failed_chunks"] += remaining
            log(f"LLM GENRE ABORT: quota exhausted at chunk={number}/{len(chunks)} — "
                f"{remaining} chunk(s) skipped, {len(verdicts)} verdict(s) cached, "
                "re-run later to continue")
            failed_chunks += remaining
            break

        chunk_unknown = 0
        chunk_rejected = 0
        for index, (genre, reason) in assignments.items():
            stem = chunk[index - 1][0]
            key = normalize_name(stem)
            if genre == UNKNOWN:
                unknown += 1
                chunk_unknown += 1
                verdicts[key] = Verdict(UNKNOWN, reason)  # never cached
                log(f"LLM GENRE UNKNOWN: {stem}"
                    + (f" — {reason}" if reason else "")
                    + " (stays in the queue)")
                continue
            if genre not in offered:
                rejected += 1
                chunk_rejected += 1
                log(f"LLM GENRE REJECTED: {stem} -> {genre!r} is not an offered genre")
                continue
            verdicts[key] = Verdict(genre, reason)
            cache[key] = Verdict(genre, reason)
            log(f"LLM GENRE: {stem} -> {Verdict(genre, reason).label()} ({settings.model})")
        # Persist per chunk: a later failing chunk must not lose these verdicts.
        _store_cache(settings.model, dict(cache), cache_name)
        log(f"LLM GENRE RESPONSE: chunk={number}/{len(chunks)} {elapsed:.2f}s "
            f"answers={len(assignments)} unknown={chunk_unknown} "
            f"rejected={chunk_rejected} model={settings.model}")

    log(f"LLM GENRE SUMMARY: chunks={len(chunks)} failed_chunks={failed_chunks} "
        f"verdicts={len(verdicts)} unknown={unknown} rejected={rejected}")

    if use_paid_fallback and (failed_chunks or aborted_seen(stats)):
        paid = fallback or fallback_settings(settings)
        remaining = [
            item for item in items
            if normalize_name(item[0]) not in verdicts
        ]
        if paid is not None and remaining:
            log(f"LLM GENRE FALLBACK: {settings.model} -> {paid.model} after chat failure or quota stop — "
                f"{len(remaining)} remaining item(s), cache "
                f"{_fallback_cache_name(cache_name)}")
            paid_stats: dict[str, int] = {}
            more = _suggest_genres_chat(
                remaining, cfg, allowed, log, settings=paid,
                cache_name=_fallback_cache_name(cache_name), stats=paid_stats,
                fallback=None, use_paid_fallback=False, context_for=context_for, sessions=sessions,
            )
            verdicts.update(more)
            if stats is not None:
                stats["fallback_failed_chunks"] = paid_stats.get("failed_chunks", 0)
                stats["fallback_aborted"] = paid_stats.get("aborted", 0)
                if all(normalize_name(item[0]) in verdicts for item in remaining):
                    # The paid model finished the work; a caller must not treat
                    # this as a failed run.
                    stats["aborted"] = 0
                    stats["failed_chunks"] = 0
                    log(f"LLM GENRE FALLBACK COMPLETE: {len(more)} verdict(s) "
                        f"recovered by {paid.model}")
    return verdicts


def suggest_genres(
    items: Sequence[tuple[str, ...]],
    cfg: Config,
    allowed: set[str],
    log: Callable[[str], None],
    settings: Settings | None = None,
    cache_name: str = CACHE_NAME,
    stats: dict[str, int] | None = None,
    fallback: Settings | None = None,
    use_paid_fallback: bool = True,
    video_paths: Mapping[str, str] | None = None,
) -> dict[str, Verdict]:
    """Genre per queued recording: ``{normalized stem: Verdict}``.

    Configured typed decision endpoints run
    first with rich factual labels and one typed statement per offered genre.
    Only items unresolved by all Decisions endpoints reach the configured
    ``LLM_CHAT_*`` model; its paid fallback still handles quota failures.
    Without a Decisions endpoint the existing chat path is unchanged.
    """
    if not items:
        return {}
    settings = settings or Settings.from_env()
    if stats is not None:
        stats["failed_chunks"] = 0
        stats["aborted"] = 0
    offered = [key for key in cfg.genres if key in allowed]
    if not offered:
        return {}

    contexts: dict[str, str] = {}

    def context_for(item: Sequence[str]) -> str | None:
        if not video_paths:
            return None
        stem = item[0]
        key = normalize_name(stem)
        path = video_paths.get(key)
        if not path:
            return None
        if key not in contexts:
            epg = item[1] if len(item) > 1 else ""
            plot = item[2] if len(item) > 2 else ""
            contexts[key] = build_genre_context(path, stem, epg, plot)
        return contexts[key]

    endpoints, decision_errors = _decision_endpoints()
    for error in decision_errors:
        log(f"LLM GENRE DECISION CONFIG ERROR: {error}")
    _genre_preflight(endpoints, settings, fallback, use_paid_fallback, log)
    verdicts: dict[str, Verdict] = {}
    sessions: dict[str, _ChatSession] = {}

    def route_chat(remaining: Sequence[tuple[str, ...]]) -> None:
        if not remaining:
            return
        if endpoints:
            reason = "unresolved after all usable decision models"
        elif decision_errors:
            reason = "decision configuration error"
        else:
            reason = "no typed decision endpoint configured"
        if not settings.enabled():
            log(f"LLM GENRE ROUTE: {reason}; chat disabled, items={len(remaining)} unresolved")
            return
        log(f"LLM GENRE ROUTE: chat model={settings.model} items={len(remaining)} reason={reason}; "
            "checking cache first")
        batch_stats = {"failed_chunks": 0, "aborted": 0}
        verdicts.update(_suggest_genres_chat(
            remaining, cfg, allowed, log, settings=settings,
            cache_name=cache_name, stats=batch_stats, fallback=fallback,
            use_paid_fallback=use_paid_fallback, context_for=context_for, sessions=sessions,
        ))
        if stats is not None:
            for key, count in batch_stats.items():
                if key.endswith("aborted"):
                    stats[key] = max(stats.get(key, 0), count)
                else:
                    stats[key] = stats.get(key, 0) + count

    if not endpoints:
        route_chat(items)
        return verdicts

    # Keep small unresolved subsets pooled, but process full chat batches now,
    # without turning a temporary endpoint failure into a run-wide switch.
    pending_chat: list[tuple[str, ...]] = []
    chat_size = max(1, settings.chunk_size)

    def enqueue(batch: list[tuple[str, ...]]) -> None:
        pending_chat.extend(batch)
        if len(pending_chat) >= chat_size:
            route_chat(pending_chat[:chat_size])
            del pending_chat[:chat_size]

    decisions = _suggest_genres_decisions(
        items, context_for, cfg, offered, log, endpoints, cache_name, settings, enqueue,
    )
    route_chat(pending_chat)
    verdicts.update(decisions)
    return verdicts

