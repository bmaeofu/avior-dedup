"""Configuration: dataclass Config + YAML loader.

The config file at <config_dir>/move_transcoded/config.yaml is the single
source for all paths and rules; code hardcodes no UNC paths or drive letters.
"""

from __future__ import annotations

import importlib.metadata
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

BUNDLED_CONFIG = Path(__file__).with_name("default_config.yaml")
CONFIG_ENV = "AVIOR_DEDUP_MOVE_TRANSCODED_CONFIG"


def module_data_dir() -> Path:
    """<config_dir>/move_transcoded, created on demand (relative-path base)."""
    from avior_dedup import config as app_config

    path = app_config.config_dir() / "move_transcoded"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_config_path() -> str:
    """Config path: env override, else <config_dir>/move_transcoded/config.yaml.

    Seeds the bundled default_config.yaml when the target does not exist yet.
    """
    env = os.getenv(CONFIG_ENV)
    if env:
        return env
    target = module_data_dir() / "config.yaml"
    if not target.exists():
        import shutil

        shutil.copy2(BUNDLED_CONFIG, target)
    return str(target)


def version_label() -> str:
    """Version banner shared by the CLI log and the merge/collapse reports."""
    version = importlib.metadata.version("avior-dedup")
    return f"avior-dedup {version} (commit {os.getenv('GIT_HASH', 'unknown')})"

_DEFAULT_SOURCE_DIRS = {
    "hd720": r"transcoded\HD720",
    "hd1080": r"transcoded\HD1080",
    "sd": r"transcoded\SD",
}

_DEFAULT_GENRES = {
    "krimi": "KrimiHD",
    "serien": "SerienHD",
    "filme": r"FilmeHD\FilmeHD7",
    # DokHD is organized now (DokHD5 obsolete) — same as default_config.yaml
    "dok": "DokHD",
    "musik": "MusikvideosHD",
    "unterhaltung": "Unterhaltung, Kabarret & Comedy",
}

_COOKING_FORMATS = ["kochsendung", "backsendung", "kochwettbewerb", "backwettbewerb"]
_COOKING_TITLES = [
    "zora kocht's einfach", "kochkunst mit vincent klink", "hessen à la carte",
    "das perfekte dinner", "das grosse backen",
    "weihnachtszauber mit marcus fahn - kochen mit karpfen",
]

# normalized series name -> genre key; mirrors default_config.yaml so a fresh
# Config() behaves like the bundled config even before any YAML is loaded
_DEFAULT_SERIES_GENRE_OVERRIDES: dict[str, str] = {
    "die 2010er - jahrzehnt der illusionen": "dok",
    "zora kocht's einfach": "unterhaltung",
    "kochkunst mit vincent klink": "unterhaltung",
    "hessen à la carte": "unterhaltung",
    "das perfekte dinner": "unterhaltung",
    "das grosse backen": "unterhaltung",
}

_DEFAULT_EPG_GENRE_RULES: dict[str, list[str]] = {
    "filme": ["spielfilm", "fernsehfilm", "liebesfilm", "kinofilm", "animationsfilm",
              "zeichentrickfilm", "abenteuerfilm", "melodram"],
    "dok": ["dokumentation", "doku", "reportage", "film von", "dokumentarfilm",
            "documentary"],
    "krimi": ["krimi", "thriller", "krimiserie", "polizeiserie", "mordkommission",
              "kriminalfilm", "crime"],
    "serien": ["serie"],
    "musik": ["konzert", "livekonzert", "opern", "bigband", "jazztage",
               "gesangswettbewerb", "musical", "sinfonie", "symphonie", "philharmoni",
               "liveübertragung", "rockpalast", "dirigiert", "br-klassik", "in concert",
               "last night of the proms", "new pop festival", "musik festival", "crossroads", "jazzline", "schönsten hits der"],
    "unterhaltung": ["komödie", "komoedie", "kabarett", "comedy", "show",
                     "zirkus", "quiz", "talk", "gipfeltreffen", "liveprogramm",
                     "pratersterne", "zirkusfestival", "weltfestival des zirkus",
                     *_COOKING_FORMATS],
}

_DEFAULT_FILENAME_KEYWORD_RULES: dict[str, list[str]] = {
    "krimi": ["tatort", "soko", "polizeiruf", "kommissar", "mord", "verbrechen",
              "detektiv", "ermittler", "tote", "inspector"],
    "dok": ["terra x", "quarks", "geo", "nordstory", "planet", "universum", "wildnis",
            "ozean", "expedition", "reportage", "wissen", "natur", "traum", "garten",
            "mythen", "momente der geschichte", "spiele der welt", "schnittgut",
            "mit offenen karten", "wanderparadies", "konquistadoren", "frontmen",
            "stille wasser", "faszination", "unentdeckt", "puls reportage", "schätze der",
            # -- harvest from Script_using_old_searchmove_cli (Dok title list) --
            "wissen aktuell", "thomas junker", "kesslers exp", "traumhäuser", "trauminseln",
            "traumrouten", "traumorte", "traumseen", "traumstrände", "traumgärten",
            "traumziele", "total phänomenal", "die pioniere amerikas", "verrückt nach camping",
            "jung & hungrig", "mein darm", "meilensteine", "mein körper", "gut zu wissen",
            "gernstl", "erlebnisreisen", "die entstehung der erde", "down the road",
            "das war dann mal weg", "criminal planet", "aufgedeckt", "mysterien",
            "rätselhafte phänomene", "zahlen schreiben geschichte", "taylors welt der tiere",
            "wissen macht ah", "planet schule", "scobel", "österreichs bergdörfer",
            "länder-menschen-abenteuer", "afrika von oben", "erlebnis erde",
            "die ernährungs-docs", "die sieben grossten", "die alpen", "campus talks",
            "der untergang antiker völker", "der blaue planet", "aus dem feuer geboren",
            "verschwörungen", "von wurzeln und stämmen", "the true story of",
            "handwerkskunst", "dinge erklärt", "die nordreportage", "die glorreichen 10",
            "die grossen rätsel", "die grossen mythen", "das universum",
            "berühmt und berüchtigt", "ancient apocalypse", "aktiv und gesund",
            "alpha-centauri", "zu tisch", "welt der tiere", "wasserparadiese in europa",
            "into the blue", "telekolleg", "täterjagd", "streetphilosophy", "space night",
            "schätze der welt", "sagenhaft", "planet e.", "plan b:", "mythos",
            "mysterien des altertums", "mit offenen augen", "mit dem zug", "mit dem rad",
            "medizin in fernen ländern", "leschs kosmos", "stadt land kunst"],
    "musik": ["konzert", "livekonzert", "opern", "bigband", "jazztage", "rockpalast",
               "gesang", "lieder", "crossroads", "in concert", "sinfonie", "symphonie",
               "philharmoni", "last night of the proms", "dirigiert", "br-klassik",
               "jazzline", "back on stage", "heimatsound", "new pop", "jazz",
               "orchestra", "orchester", "jazzwoche"],
    "unterhaltung": ["comedy", "kabarett", "show", "zirkus", "sketch", "quiz", "talk",
                     "gala", "gipfeltreffen",
                     "liveprogramm", "pratersterne", "zirkusfestival", "weltfestival",
                     *_COOKING_FORMATS, *_COOKING_TITLES],
    "filme": [],
}

# Curated 'Title=' rules harvested from Script_using_old_searchmove_cli: terms
# matched against the .txt Title= line (casefolded substring), like the legacy
# searchandmove 'Title=X' criteria. Specific, multi-word entries only — generic
# single words ('deutschland', 'zdf', 'abenteuer'...) are deliberately absent to
# avoid flat-misrouting series episodes; their docu cases are covered by the
# whole-text epg_genre_rules.
_DEFAULT_TITLE_GENRE_RULES: dict[str, list[str]] = {
    "dok": [
        "mit offenen karten", "wissen aktuell", "thomas junker", "unentdeckt",
        "wanderparadies", "konquistadoren", "kesslers exp", "frontmen",
        "the day the rock star died", "irischer kompass", "stille wasser",
        "spiele der welt", "schnittgut", "naturparadiese", "momente der geschichte",
        "viens jouer avec nous", "traumhäuser", "trauminseln", "traumrouten",
        "traumorte", "traumseen", "traumstrände", "traumgärten", "total phänomenal",
        "puls reportage", "schätze der", "die pioniere amerikas",
        "verrückt nach camping", "jung & hungrig", "mein darm", "meilensteine",
        "mein körper", "gut zu wissen", "gernstl", "erlebnisreisen",
        "die entstehung der erde", "down the road", "das war dann mal weg",
        "criminal planet", "aufgedeckt", "rätselhafte phänomene",
        "zahlen schreiben geschichte", "totally phenomenal", "taylors welt der tiere",
        "wissen macht ah", "planet schule", "scobel", "österreichs bergdörfer",
        "länder-menschen-abenteuer", "die nordstory", "afrika von oben",
        "geo reportage", "360° geo reportage", "erlebnis erde",
        "die ernährungs-docs", "die sieben grossten", "die alpen", "campus talks",
        "der untergang antiker völker", "der blaue planet", "aus dem feuer geboren",
        "verschwörungen", "von wurzeln und stämmen", "the true story of",
        "im visier - wahre verbrechen", "handwerkskunst!", "dinge erklärt",
        "die nordreportage", "die glorreichen 10", "die grossen rätsel",
        "die grossen mythen", "die gesundmacher", "das universum",
        "berühmt und berüchtigt", "ancient apocalypse", "aktiv und gesund",
        "alpha-centauri", "zu tisch", "welt der tiere",
        "wasserparadiese in europa", "into the blue", "traumorouten", "traumziele",
        "telekolleg", "täterjagd", "streetphilosophy", "space night",
        "schätze der welt", "sagenhaft", "quarks", "planet e.", "plan b:",
        "naturwunder", "mythos", "mysterien des altertums", "mit offenen augen",
        "mit dem zug", "mit dem rad", "medizin in fernen ländern", "leschs kosmos",
        "länder - menschen - abenteuer", "terra x", "stadt land kunst",
        "cirque du soleil", "da will ich hin", "welt-städte", "die antwort auf fast alles",
        "das schaffst du nie",
        "vertreibung - odsun",
    ],
    "musik": [
        "back on stage", "br retro back on stage", "last night of the proms",
        "heimatsound concerts", "konzert",
    ],
    "krimi": [
        # series-title rules from the script's Krimi block (prefix match);
        # existing dirs win first, these cover new/unmatched variants.
        "tatort", "soko", "polizeiruf 110", "the rookie", "inspector barnaby",
        "heiter bis tödlich", "die rosenheim-cops", "mord mit aussicht",
        "der kommissar und die alpen", "der dicke", "sherlock", "dan sommerdahl",
        "die füchsin", "harry wild", "harter brocken", "ein starkes team",
        "death in paradise", "murdoch mysteries", "detektiv rockford",
        "mord auf shetland", "kommissar", "der kommissar", "kommissar wisting",
        "kommissar bäckström", "der letzte zeuge", "nord bei nordwest",
        "brokenwood", "adam dalgliesh", "signora volpe", "morden im norden",
        "hubert und staller", "agatha christie", "nordisch herb", "rentnercops",
        "wapo elbe", "wapo duisburg", "wapo berlin", "wapo bodensee",
        "watzmann ermittelt", "mord im mittsommer", "miss marple", "fuchs und gans",
        "maria wern", "miss fishers", "sister boniface mysteries",
        "the bletchley circle", "wataha", "paris police 1900", "zwischen den zeilen",
        "tschugger", "professor t", "mord in bester gesellschaft",
        "a good girl's guide to murder", "oxen", "north shore",
        "copstories",
    ],
    "serien": [
        "der tatortreiniger",
        "die bergretter",
        "der bergdoktor",
        "doktor ballouz",
        "grantchester",
        "die eifelpraxis",
        "lena lorenz",
        "ein sommer in",
        "ein sommer",
        "frühling",
        "der winzerkönig",
        "das begräbnis",
        "der herr der ringe die ringe der macht",
        "der herr der ringe: die ringe der macht",
        "weissensee",
        "diese drombuschs",
        "die kanzlei",
        "die heiland - wir sind anwalt",
        "marie fängt feuer",
        "kreuzfahrt ins glück",
        "pumuckl",
        "meister eder und sein pumuckl",
        "ku'damm",
        "bloch",
        "borders",
        "borders -",
        "charité",
        "das traumschiff",
        "das traumhotel",
        "die glückliche familie",
        "bianca - wege zum glück",
        "bettys diagnose",
        "praxis mit meerblick",
        "in aller freundschaft",
        "tierärztin dr. mertens",
        "dr. nice",
        "inga lindström",
        "daheim in den bergen",
        "rosamunde pilcher",
        "löwenzahn",
        "löwenzähnchen",
        "mit schirm, charme und melone",
        "es war einmal",
        "es war einmal ...r",
        "pan tau",
        "neues aus büttenwarder",
        "fritzie - der himmel muss warten",
        "walking on sunshine",
        "l'opéra - dancing in paris",
        "unsere wunderbaren jahre",
        "wischen ist macht",
        "vorstadtweiber",
        "die vorstadtweiber",
        "sløborn",
        "hindafing",
        "der doktor und das liebe vieh",
        "hidden agenda",
        "ostwind",
        "mister twister",
        "seaside hotel",
        "neuer wind im alten land",
    ],
    "filme": [
        # feature-film / short-film series (prefix match on Title) — routed to
        # 'filme' so excluded_genres leaves them in the source for the manual
        # post-scraping step.
        "klassixs - die grossen dramen in jungen kurzfilmen",
    ],
    "unterhaltung": _COOKING_TITLES,
}

# Description-level rules: the ONLY tokens allowed to classify from the plot
# text (everything else matches Info/Title metadata only). Specific event/
# performance phrases — a concert documentary is musik, not dok.
_DEFAULT_DESCRIPTION_GENRE_RULES: dict[str, list[str]] = {
    "musik": [
        "in concert", "livekonzert", "konzert", "jazztage", "rockpalast",
        "philharmoni", "bigband", "symphonie", "sinfonie", "dirigiert",
        "br-klassik", "liveübertragung", "last night of the proms",
        "new pop festival", "musik festival", "crossroads festival",
    ],
    "krimi": [],
    "serien": [],
    "filme": [],
    "dok": [
        "dokumentation", "dokureihe", "doku-reihe", "dokuserie",
        "doku-serie", "dokumentarfilm", "dokumentarreihe",
    ],
    "unterhaltung": [],
}

_DEFAULT_KRIMI_SERIES_KEYWORDS = [
    "tatort", "soko", "kommissar", "polizeiruf", "krimi", "mord", "detektiv",
    "ermittler", "verbrechen", "inspector", "police",
]

# Series names matching these keywords land in the musik root when they are
# only known by keyword (concerts, big bands, jazz festivals).
_DEFAULT_MUSIK_SERIES_KEYWORDS = [
    "jazz", "bigband", "orchester", "orchestra", "konzert", "jazztage",
    "philharmon", "symphonie", "sinfonie", "rockpalast", "livekonzert",
]

# Composer names for the musik performance rule: '<artist> spielt <composer>'
# (e.g. 'András Schiff spielt Bach, Beethoven und Schubert'). The bare word
# 'spielt' alone must NOT classify — it appears in unrelated titles.
_DEFAULT_MUSIK_COMPOSERS = [
    "bach", "beethoven", "mozart", "schubert", "chopin", "brahms", "haydn",
    "schumann", "liszt", "debussy", "ravel", "tschaikowsky", "händel",
    "vivaldi", "mendelssohn", "wagner", "mahler", "bruckner", "strawinsky",
    "bartok", "rachmaninow", "scarlatti", "telemann", "purcell", "grieg",
    "goldberg", "variationen",  # work terms included: '… spielt die Diabelli-Variationen'
]

# Series names matching these keywords land in the dok genre root when they are
# only known by keyword (harvested from the legacy UNRAID script).
_DEFAULT_DOK_SERIES_KEYWORDS = [
    "terra", "quarks", "geo", "planet", "universum", "natur", "wildnis", "ozean",
    "traum", "garten", "abenteuer", "expedition", "wissen", "reportage", "welt der",
    "erlebnis", "schätze", "nordstory", "mythen", "faszination", "wunder", "frontmen",
    "puls", "stille wasser", "konquistadoren", "wanderparadies", "kesslers",
    "schnittgut", "mit offenen karten", "geschichte der", "spiele der welt",
    "momente der geschichte", "arktis", "eisige welten",
]


@dataclass
class Config:
    """All tunables of the tool. Loaded from config.yaml; missing keys get defaults."""

    media_root: str = r"\\192.168.178.75\media"
    log_file: str = "transfer.log"
    plan_file: str = "moveplan.txt"
    undo_file: str = "undo.txt"
    source_dirs: dict[str, str] = field(default_factory=lambda: dict(_DEFAULT_SOURCE_DIRS))
    active_sources: list[str] = field(default_factory=lambda: ["hd720"])
    # Series identity for files that match no existing dir and carry no
    # episode marker: name -> genre key ("" derives the root from
    # override/EPG/keywords/pool presence). Replaces the DVBViewer searches.xml.
    known_series: dict[str, str] = field(default_factory=dict)
    # What to do with a genre that only a KEYWORD heuristic decided and the LLM
    # did not confirm: "rule" keeps the keyword guess (logged as unverified),
    # "queue" leaves the file in the review queue (very conservative — needs a
    # configured LLM, otherwise every keyword decision ends up queued).
    weak_genre_fallback: str = "rule"
    genres: dict[str, str] = field(default_factory=lambda: dict(_DEFAULT_GENRES))
    organize_dirs: list[str] = field(
        default_factory=lambda: ["KrimiHD", "SerienHD", "DokHD"]
    )
    series_genre_overrides: dict[str, str] = field(
        default_factory=lambda: dict(_DEFAULT_SERIES_GENRE_OVERRIDES)
    )
    krimi_series_keywords: list[str] = field(
        default_factory=lambda: list(_DEFAULT_KRIMI_SERIES_KEYWORDS)
    )
    dok_series_keywords: list[str] = field(
        default_factory=lambda: list(_DEFAULT_DOK_SERIES_KEYWORDS)
    )
    musik_series_keywords: list[str] = field(
        default_factory=lambda: list(_DEFAULT_MUSIK_SERIES_KEYWORDS)
    )
    musik_composers: list[str] = field(
        default_factory=lambda: list(_DEFAULT_MUSIK_COMPOSERS)
    )
    # minimum pool occurrences for the presence fallback to decide a genre
    # root ("vornehmlich" — a single stray file must not misroute a series).
    pool_min_occurrences: int = 3
    flat_series_genres: list[str] = field(default_factory=lambda: ["musik"])
    # Genres that are NEVER moved by this tool: recognized, logged as EXCLUDED,
    # and left in the source dir. The user processes them in a separate step
    # after successful scraping (feature films) or because the classification
    # is unreliable (Unterhaltung/Kabarett & Comedy).
    # Films need scraping first and stay in the source; shows/entertainment are
    # movable since the LLM confirms keyword-only genre guesses.
    excluded_genres: list[str] = field(default_factory=lambda: ["filme"])
    epg_genre_rules: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in _DEFAULT_EPG_GENRE_RULES.items()}
    )
    title_genre_rules: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in _DEFAULT_TITLE_GENRE_RULES.items()}
    )
    description_genre_rules: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in _DEFAULT_DESCRIPTION_GENRE_RULES.items()}
    )
    filename_keyword_rules: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in _DEFAULT_FILENAME_KEYWORD_RULES.items()}
    )

    @property
    def tv_dir(self) -> str:
        return os.path.join(self.media_root, "tv")


def load_config(path: str) -> Config:
    """Load a YAML config file into a Config, rejecting unknown keys.

    Raises ValueError on unknown top-level keys or rule keys that are not
    genre keys (misconfiguration protection).
    """
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}

    # The DVBViewer searches.xml series list was dropped: its timers are
    # managed by avior-mediamanagement now, so the file carries no series
    # identity. The old key is dropped silently to keep migrated configs
    # loadable (series identity comes from existing dirs and episode markers).
    data.pop("searches_xml", None)

    valid = {f.name for f in fields(Config)}
    unknown = set(data) - valid
    if unknown:
        raise ValueError(f"Unknown config keys: {sorted(unknown)}")

    cfg = Config()
    for key, value in data.items():
        setattr(cfg, key, value)

    # Previously seeded YAML replaces whole rule tables. Upgrade only the old
    # defaults in memory, leaving customized rules and the file untouched.
    legacy_overrides = {"die 2010er - jahrzehnt der illusionen": "dok", "zora kocht's einfach": "dok"}
    if (cfg.series_genre_overrides == legacy_overrides and "unterhaltung" in cfg.genres
            and cfg.title_genre_rules.get("unterhaltung") == []
            and "zora kocht's einfach" in cfg.title_genre_rules.get("dok", [])):
        cfg.series_genre_overrides = dict(_DEFAULT_SERIES_GENRE_OVERRIDES)
        cfg.title_genre_rules["dok"].remove("zora kocht's einfach")
        cfg.title_genre_rules["unterhaltung"] = list(_COOKING_TITLES)
        for rules, defaults, additions in (
            (cfg.epg_genre_rules, _DEFAULT_EPG_GENRE_RULES, len(_COOKING_FORMATS)),
            (cfg.filename_keyword_rules, _DEFAULT_FILENAME_KEYWORD_RULES,
             len(_COOKING_FORMATS) + len(_COOKING_TITLES)),
        ):
            if rules.get("unterhaltung") == defaults["unterhaltung"][:-additions]:
                rules["unterhaltung"] = list(defaults["unterhaltung"])

    for rules_name in ("epg_genre_rules", "filename_keyword_rules", "title_genre_rules", "description_genre_rules"):
        rules = getattr(cfg, rules_name)
        bad = set(rules) - set(cfg.genres)
        if bad:
            raise ValueError(f"{rules_name} keys not in genres: {sorted(bad)}")

    bad_flat = set(cfg.flat_series_genres) - set(cfg.genres)
    if bad_flat:
        raise ValueError(f"flat_series_genres not in genres: {sorted(bad_flat)}")

    bad_excluded = set(cfg.excluded_genres) - set(cfg.genres)
    if bad_excluded:
        raise ValueError(f"excluded_genres not in genres: {sorted(bad_excluded)}")

    # organize_dirs names directories under tv/, not genre keys - a wrong value
    # ('unterhaltung' instead of 'Unterhaltung, Kabarret & Comedy') silently
    # produced 'cannot list' errors in the organize phase.
    genre_roots = {
        value.replace("\\", "/").split("/")[0] for value in cfg.genres.values()
    }
    bad_roots = [
        d for d in cfg.organize_dirs
        if d.replace("\\", "/").split("/")[0] not in genre_roots
    ]
    if bad_roots:
        raise ValueError(
            f"organize_dirs are directory names under media_root/tv, not genre "
            f"keys: {bad_roots}; available: {sorted(genre_roots)}"
        )

    raw_known = data.get("known_series") or {}
    if isinstance(raw_known, list):
        raw_known = {str(name): "" for name in raw_known}
    elif not isinstance(raw_known, dict):
        raise ValueError("known_series must be a mapping 'Name: genre' or a list of names")
    known: dict[str, str] = {}
    for name, genre in raw_known.items():
        spelling = str(name).strip()
        if not spelling:
            continue
        value = "" if genre is None else str(genre).strip()
        if value and value not in cfg.genres:
            raise ValueError(f"known_series genre not in genres: {value!r} for {spelling!r}")
        known[spelling] = value
    cfg.known_series = known

    if cfg.weak_genre_fallback not in ("rule", "queue"):
        raise ValueError(
            "weak_genre_fallback must be 'rule' or 'queue', got "
            f"{cfg.weak_genre_fallback!r}"
        )

    return cfg
