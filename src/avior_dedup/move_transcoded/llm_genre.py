"""LLM fallback: let a chat model pick the genre of otherwise unclassifiable recordings.

The rule pipeline (existing series dirs -> known_series -> episode markers ->
EPG title rules -> EPG genre words -> filename keywords) is deterministic and
decides almost everything; whatever is left lands in the review queue. When a
chat endpoint is configured (``LLM_CHAT_*``), ONE batched request asks for a
genre per queued recording. The answers are validated against the configured
genres and cached in the module config dir, so re-scans stay stable and cheap.

Nothing in here may break a run: every failure logs and yields no verdicts,
which keeps the queue as the safe fallback.
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from .config import Config, module_data_dir
from .series import normalize_name

CACHE_NAME = "llm_genre_cache.json"
UNKNOWN = "unknown"
_SETTING_ENV_NAMES = (
    "API", "BASE_URL", "MODEL", "API_KEY", "NUM_CTX", "REASONING_EFFORT",
    "RESULT_CHARS", "RPM", "CHUNK_SIZE", "TIMEOUT_SECONDS", "SLOW_TIMEOUT_SECONDS",
)
GO_MODELS_URL = "https://opencode.ai/inference/go/v1/models"
USER_AGENT = "avior-dedup/0.1 (+move_transcoded)"
GO_SESSION = os.getenv("AVIOR_DEDUP_RUN_ID") or str(uuid.uuid4())
# Used only when the live catalog is unreachable. The current best value there
# is hy4-flash: a Go chat model with a high allowance and low token prices.
_PAID_DEFAULTS = {
    "API": "openai",
    "BASE_URL": "https://opencode.ai/inference/go/openai/v1",
    "MODEL": "hy4-flash",
}

# What each genre means for the model. Excluded genres (filme,
# unterhaltung) are offered as well: naming them is the honest answer and the
# log then shows the true content — the caller keeps those recordings in the
# source (excluded_genres are never moved).
GENRE_MEANINGS: dict[str, str] = {
    "krimi": "Krimi-/Thriller-/Ermittlerserie (Tatort, SOKO, Polizeiruf, Mord …)",
    "serien": "fiktionale Serie, die in keine andere Kategorie passt "
              "(Drama, Familienserie, Sitcom, Arztserie)",
    "dok": "Dokumentation, Reportage, Wissen, Natur, Geschichte, Wissenschaft",
    "musik": "Konzert, Oper, Ballett, Bigband, Jazz, Musiksendung",
    "unterhaltung": "Show, Quiz, Comedy, Kabarett, Talk, Reality",
    "filme": "Spielfilm / Fernsehfilm / Kinofilm",
}

SYSTEM_PROMPT = """\
Du sortierst TV-Aufnahmen aus einem Transcode-Ordner in die Genre-Ordner einer \
Mediathek. Eine Aufnahme ist genau ein Element der Liste: Dateiname (meist \
"<Serientitel> - <Episodentitel>"), optional EPG-Metadaten und die \
EPG-Beschreibung (Plot).

Regeln:
- Ordne jede Aufnahme GENAU EINEM Genre aus der vorgegebenen Genre-Liste zu.
- Passt keine Kategorie sicher, antworte "unknown". Raten ist verboten; \
"unknown" ist ein korrektes Ergebnis.
- Richte dich am Format der Aufnahme aus: eine Serie mit Episodentitel ist eine \
Serie (krimi/dok/serien/musik), eine Einzelsendung ohne Serienbezug eher ihr \
Sachgenre.
- Eine Dokumentarserie ist "dok", auch wenn sie wie ein Spielfilm klingt. \
"filme" nur bei einem echten Spielfilm/Fernsehfilm.
- Nenne "filme" und "unterhaltung" ruhig dann, wenn sie zutreffen: solche \
Aufnahmen werden NICHT verschoben, aber wir wollen den wahren Inhalt wissen, \
statt sie in ein unpassendes Genre zu drängen.
- Konzert, Oper, Ballett, Bigband, Jazz, Musikdokumentation → "musik".
- Show, Quiz, Comedy, Kabarett, Talk → "unterhaltung".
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


def _fetch_go_models(timeout: float = 10.0) -> dict[str, Any] | None:
    """Fetch OpenCode Go's public model catalog; None means 'use defaults'."""
    try:
        request = urllib.request.Request(
            GO_MODELS_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _go_model_entries(catalog: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Eligible Go chat models: OpenAI Chat Completions, allowance, no region/training block."""
    models = catalog.get("data", []) if isinstance(catalog, dict) else []
    entries: dict[str, dict[str, Any]] = {}
    for model in models:
        if not isinstance(model, dict) or model.get("type") != "chat":
            continue
        base = ((model.get("api") or {}).get("chat-completions") or {}).get("base_url", "")
        go = model.get("go") or {}
        allowance = (go.get("monthly_usage") or {}).get("go", 0)
        if not base or not isinstance(allowance, (int, float)) or allowance <= 0:
            continue
        if go.get("limited_regions") or go.get("training"):
            continue
        cost = ((model.get("cost") or {}).get("text") or {})
        input_price = (cost.get("input") or {}).get("price")
        output_price = (cost.get("output") or {}).get("price")
        if not isinstance(input_price, (int, float)) or not isinstance(output_price, (int, float)):
            continue
        if input_price < 0 or output_price < 0:
            continue
        # Our prompts are long and the JSON answers short: input dominates.
        score = allowance / (input_price + 0.25 * output_price)
        entries[str(model.get("id", ""))] = {
            "base_url": str(base), "allowance": allowance, "score": score,
        }
    return entries


def choose_go_model(catalog: dict[str, Any] | None) -> tuple[str, str] | None:
    """Return (base_url, model id) of the most allowance-efficient Go model."""
    entries = _go_model_entries(catalog)
    if not entries:
        return None
    model_id = min(entries, key=lambda key: (-entries[key]["score"],
                                            -entries[key]["allowance"], key))
    return entries[model_id]["base_url"], model_id


def go_model_choice(env: dict[str, str] | None = None) -> dict[str, Any]:
    """Resolve the cheapest Go model once; never trust a stale env model."""
    source = os.environ if env is None else env
    catalog = _fetch_go_models()
    entries = _go_model_entries(catalog)
    selected = choose_go_model(catalog)
    if selected is not None:
        base_url, model = selected
        entry = entries[model]
        return {
            "base_url": base_url, "model": model,
            "allowance": entry["allowance"], "score": entry["score"],
            "source": "catalog",
        }
    configured = (source.get("LLM_CHAT_PAID_MODEL") or "").strip()
    if configured.lower() == "auto":
        # compose's default sentinel: an unset value, never a real model id
        configured = ""
    model = configured or _PAID_DEFAULTS["MODEL"]
    return {
        "base_url": _PAID_DEFAULTS["BASE_URL"], "model": model,
        "allowance": 0, "score": 0, "source": "default",
    }


def describe_paid_fallback(log: Callable[[str], None],
                           env: dict[str, str] | None = None) -> dict[str, Any]:
    """Log the run's paid-model choice (called once at run start)."""
    choice = go_model_choice(env)
    log(f"LLM PAID SELECTION: {choice['model']} — {choice['source']} "
        f"(allowance={choice['allowance']}, score={choice['score']:.1f}, "
        f"base={choice['base_url']})")
    return choice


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
    # Requests per minute the host allows (Gemini free tier: 15). 0 disables
    # pacing. The pace is applied BETWEEN chunks, because a scan sends one
    # request per chunk and a burst is what gets answered with 429.
    rpm: int = 15
    # Items per request. 20 is conservative; 40 halves the request count at the
    # cost of a larger prompt (Gemini free tier: 250K TPM).
    chunk_size: int = 20

    def enabled(self) -> bool:
        return bool(self.base_url.strip() and self.model.strip())

    @classmethod
    def for_paid(cls, env: dict[str, str] | None = None) -> "Settings":
        """OpenCode Go fallback settings from ``LLM_CHAT_PAID_*``.

        Only pacing/timeouts inherit from ``LLM_CHAT_*``. The model and its
        base URL are resolved from the live Go catalog: an explicitly named
        eligible Go model is kept, anything else is replaced by the most
        allowance-efficient chat model. The free key is never reused here.
        """
        source = os.environ if env is None else env
        merged = dict(source)
        for name in ("API", "BASE_URL", "MODEL", "API_KEY"):
            merged.pop(f"LLM_CHAT_{name}", None)
        for name in _SETTING_ENV_NAMES:
            value = (source.get(f"LLM_CHAT_PAID_{name}") or "").strip()
            if value:
                merged[f"LLM_CHAT_{name}"] = value

        choice = go_model_choice(source)
        merged["LLM_CHAT_BASE_URL"] = choice["base_url"]
        merged["LLM_CHAT_MODEL"] = choice["model"]
        for name, default in _PAID_DEFAULTS.items():
            if not (merged.get(f"LLM_CHAT_{name}") or "").strip():
                merged[f"LLM_CHAT_{name}"] = default
        return cls.from_env(merged)

    def fallback_ready(self) -> bool:
        """A paid fallback needs its own key; Go rejects unauthenticated calls."""
        return self.enabled() and bool(self.api_key.strip())

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None,
                 prefix: str = "LLM_CHAT_") -> "Settings":
        source = os.environ if env is None else env

        def text(name: str) -> str:
            value = (source.get(f"{prefix}{name}") or "").strip()
            if name in ("BASE_URL", "MODEL") and value.lower() == "auto":
                # compose's default sentinel: an unset value, not a real name
                return ""
            return value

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
            rpm=int(number("RPM", 15)),
            chunk_size=max(1, min(50, int(number("CHUNK_SIZE", 20)))),
        )


def fallback_settings(settings: Settings,
                      env: dict[str, str] | None = None) -> Settings | None:
    """Cheapest configured paid model when it differs from the current model."""
    paid = Settings.for_paid(env)
    if paid.fallback_ready() and paid.model != settings.model:
        return paid
    return None


def aborted_seen(stats: dict[str, int] | None) -> bool:
    """Whether a previous chunk hit a quota abort."""
    return bool(stats and stats.get("aborted"))


def _fallback_cache_name(name: str) -> str:
    """Keep the free and paid verdicts in separate cache files."""
    return name[:-5] + "_paid.json" if name.endswith(".json") else name + "_paid"


def _cache_path(cache_name: str = CACHE_NAME) -> str:
    return str(module_data_dir() / cache_name)


def _load_cache(model: str, cache_name: str = CACHE_NAME) -> dict[str, Verdict]:
    """Cached verdicts for THIS model; a model change invalidates them.

    Accepts the older shape (``{key: "dok"}`` without a reason) so an existing
    cache keeps working after the rationale was added.
    """
    try:
        with open(_cache_path(cache_name), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("model") != model:
        return {}
    entries = data.get("genres")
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


def _store_cache(model: str, entries: dict[str, Verdict],
                 cache_name: str = CACHE_NAME) -> None:
    path = _cache_path(cache_name)
    try:
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(
                {
                    "model": model,
                    "genres": {
                        key: {"genre": v.genre, "reason": v.reason}
                        for key, v in entries.items()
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
        super().__init__(f"HTTP {status}: {detail[:1000]}")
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
    if "/inference/go/" in _endpoint_base(settings):
        # Go requires a stable session id per conversation for routing and
        # prompt caching; the run id is stable for the whole CLI process.
        headers["x-opencode-session"] = GO_SESSION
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


def _user_message(items: Sequence[tuple[str, ...]], allowed: Sequence[str]) -> str:
    """``items`` is (stem, epg metadata[, plot text]) per recording."""
    payload = []
    for index, item in enumerate(items, start=1):
        stem, epg = item[0], item[1]
        description = item[2] if len(item) > 2 else ""
        payload.append({
            "index": index,
            "dateiname": stem,
            "epg": epg[:300],
            "beschreibung": description[:400],
        })
    return (
        "Genre-Liste:\n"
        f"{_genre_menu(allowed)}\n\n"
        "Aufnahmen:\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=1)}\n\n"
        "Antworte mit dem JSON-Objekt aus der Anweisung."
    )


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
    if stats is not None:
        stats["failed_chunks"] = 0
        stats["aborted"] = 0
    if not settings.enabled():
        return {}

    # Excluded genres (films, shows) are offered as well: naming them is the
    # honest answer and keeps the model from forcing a concert into "musik" or
    # a film into a series. The caller keeps those recordings in the queue.
    offered = [key for key in cfg.genres if key in allowed]
    if not offered:
        return {}

    cache = _load_cache(settings.model, cache_name)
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
        return verdicts

    chunks = [
        pending[i:i + settings.chunk_size]
        for i in range(0, len(pending), settings.chunk_size)
    ]
    interval = _request_interval(settings)
    last_request = 0.0
    log(f"LLM GENRE REQUEST: items={len(pending)} chunks={len(chunks)} "
        f"chunk_size={settings.chunk_size} rpm={settings.rpm} model={settings.model} "
        f"api={settings.api} genres={offered}")
    unknown = 0
    rejected = 0
    failed_chunks = 0
    for number, chunk in enumerate(chunks, start=1):
        started = time.perf_counter()
        assignments: dict[int, tuple[str, str]] = {}
        quota_exhausted = False
        for attempt in (1, 2):
            last_request = _pace(interval, last_request)
            try:
                answer = _ask(
                    settings,
                    [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": _user_message(chunk, offered)},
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
                    quota_exhausted = True
                    metric = re.search(
                        r"quota exceeded for metric\s+([^,\n]+)", exc.detail, re.I
                    )
                    limit = re.search(r"limit[:=]\s*([0-9]+)", exc.detail, re.I)
                    log(f"LLM GENRE QUOTA: metric={metric.group(1).strip() if metric else '?'} "
                        f"limit={limit.group(1) if limit else '?'} "
                        f"model={settings.model}")
                    break
                if exc.status in TRANSIENT_STATUS and attempt == 1:
                    log(f"LLM GENRE RETRY: chunk={number}/{len(chunks)} {exc}")
                    # a rate limit needs at least one full interval, not just 2s
                    time.sleep(max(RETRY_DELAY_SECONDS, interval))
                    continue
                assignments = {}
                failed_chunks += 1
                if stats is not None:
                    stats["failed_chunks"] += 1
                log(f"LLM GENRE ERROR: chunk={number}/{len(chunks)} {exc} — "
                    f"{len(chunk)} recording(s) stay in the queue")
                break
            except Exception as exc:  # noqa: BLE001 - the queue is the safe fallback
                assignments = {}
                failed_chunks += 1
                if stats is not None:
                    stats["failed_chunks"] += 1
                log(f"LLM GENRE ERROR: chunk={number}/{len(chunks)} {exc} — "
                    f"{len(chunk)} recording(s) stay in the queue")
                break
        elapsed = time.perf_counter() - started
        if quota_exhausted:
            if stats is not None:
                stats["aborted"] = 1
            remaining = len(chunks) - number + 1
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
            log(f"LLM GENRE FALLBACK: {settings.model} -> {paid.model} — "
                f"{len(remaining)} remaining item(s), cache "
                f"{_fallback_cache_name(cache_name)}")
            paid_stats: dict[str, int] = {}
            more = suggest_genres(
                remaining, cfg, allowed, log, settings=paid,
                cache_name=_fallback_cache_name(cache_name), stats=paid_stats,
                fallback=None, use_paid_fallback=False,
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

