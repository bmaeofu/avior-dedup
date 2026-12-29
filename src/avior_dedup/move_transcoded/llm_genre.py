"""LLM genre routing: Decisions API first, chat model as fallback.

The rule pipeline (existing series dirs -> known_series -> episode markers ->
EPG title rules -> EPG genre words -> filename keywords) is deterministic and
decides almost everything; whatever is left lands in the review queue. When
explicit typed decision endpoints are configured,
each pending batch sends rich factual metadata labels and one typed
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
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from movie_metadata import llm_classification as classification, llm_client, llm_router
from movie_metadata.llm_chat import Settings
from movie_metadata.metadata import extract_txt_metadata
from movie_metadata.suffixes import strip_to_stem

from .config import Config, module_data_dir
from .series import normalize_name

CACHE_NAME = "llm_genre_cache.json"
UNKNOWN = "unknown"
DECISION_THRESHOLD = 0.5
CONTEXT_DESCRIPTION_CHARS = 400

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


def _genre_menu(allowed: Sequence[str]) -> str:
    lines = []
    for key in allowed:
        meaning = GENRE_MEANINGS.get(key)
        lines.append(f"- {key}: {meaning}" if meaning else f"- {key}")
    return "\n".join(lines)


def _decision_question_spec(genre: str, cfg: Config, index: int | str) -> dict[str, Any]:
    meaning = GENRE_MEANINGS.get(genre, genre)
    target = str(cfg.genres.get(genre, genre)).replace("\\", "/").rstrip("/").split("/")[-1]
    destination = "bleibt in Quelle" if genre in cfg.excluded_genres else f"Ziel: {target}"
    return {
        "type": "noul",
        "instructions": f"Eintrag {index}: {meaning}? ({destination})",
        "criteria": {
            "true_description": f"Eintrag {index} passt zum Genre.",
            "false_description": f"Eintrag {index} passt nicht zum Genre.",
        },
    }


def _question_templates(offered: Sequence[str], cfg: Config) -> dict[str, dict[str, Any]]:
    return {genre: _decision_question_spec(genre, cfg, "{index}") for genre in offered}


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
    offered = [key for key in cfg.genres if key in allowed]
    if not items or not offered:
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

    def record(item: tuple[str, ...]) -> dict[str, str]:
        data = {
            "dateiname": item[0],
            "epg": item[1][:300] if len(item) > 1 else "",
            "beschreibung": item[2][:400] if len(item) > 2 else "",
        }
        context = context_for(item)
        if context:
            data["kontext"] = context
        return data

    templates = _question_templates(offered, cfg)
    menu = "Genre-Liste:\n" + _genre_menu(offered)
    task = llm_router.ClassificationTask(
        name="GENRE", choices=offered, unknown=UNKNOWN, confidence_threshold=DECISION_THRESHOLD,
        key=normalize_name, make_result=Verdict, category=lambda verdict: verdict.genre,
        decision_text=lambda item: _decision_item_context(item, context_for),
        questions=lambda count: classification.questions_for(templates, count),
        parse_decisions=lambda answers, count, threshold: classification._decision_assignments(
            answers, count, offered, threshold),
        messages=lambda batch: classification._messages(SYSTEM_PROMPT, menu, [record(item) for item in batch]),
        parse_chat=classification._parse_assignments,
        load_cache=_load_cache, store_cache=_store_cache, cache_name=cache_name,
        paid_cache_name=_fallback_cache_name(cache_name),
    )
    catalog = None
    if llm_client.enabled():
        try:
            catalog = llm_client.discover()
        except (RuntimeError, ValueError):
            if stats is not None:
                stats.update(failed_chunks=1, aborted=1)
            log("LLM GENRE ERROR: service discovery failed; recordings stay unresolved")
            return {}
    return llm_router.classify(items, task, log, settings=settings, stats=stats,
                               fallback=fallback, use_paid_fallback=use_paid_fallback,
                               remote_catalog=catalog)
