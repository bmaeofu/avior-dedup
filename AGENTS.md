# avior-dedup — agent instructions

> Modulbezogene Regeln der Ursprungs-Repositories sind nach `docs/archive/origin/`
> archiviert (superseded — sie beschreiben die ehemaligen Standalone-Apps);
> dieses Dokument beschreibt nur die integrierte App. Die nutzerweiten Regeln
> unter `C:/Users/MM/.omp/agent/AGENTS.md` haben weiterhin Vorrang.

## General

- Ein Image, ein Service, eine geteilte Run-History (`run_history.sqlite`).
- Jedes Modul hat einen Router unter `/api/<modul>` und eine eigene Config unter `<config_dir>/<modul>/`.
- Hintergrundjobs laufen als CLI-Subprocess; stdout geht in die Run-History und per WebSocket ans UI.

## Add Rating

Regeln des Ursprungs-Repos (superseded, Standalone-App `C:/repos/add_rating-ui`): siehe `docs/archive/origin/agents-add-rating.md`.

## Scraper

Regeln des Ursprungs-Repos (superseded, `C:/repos/movie-scraper-ui`, Vorgänger `C:/repos/scraper`): siehe `docs/archive/origin/agents-scraper.md`.

## Move Transcoded

Regeln des Ursprungs-Repos (superseded, `C:/repos/move_transcoded`, Vorgänger `mov_from_transcoded`): siehe `docs/archive/origin/agents-move-transcoded.md`.

## Search & Move

Regeln des Begleit-Tools (superseded, `C:/repos/sibling_search`): siehe `docs/archive/origin/agents-sibling-search.md`.

## Shared library (movie_nfo_lib)

Regelkopie aus dem Library-Repo — kanonisch und auto-geladen ist `C:/repos/movie_nfo_lib/AGENTS.md`; die Kopie liegt archiviert unter `docs/archive/origin/agents-movie-nfo-lib.md`.

## Timer-Verwaltung (avior-mediamanagement / DVBviewer_timer)


Externes System, nicht Teil dieses Images. Es verwaltet die Timer (der frühere
`searches.xml` von DVBViewer ist damit obsolet) und definiert das `LLM_CHAT_*`-
Umgebungsschema, das der Move-Transcoded-LLM-Fallback nutzt.


Regeln des externen Systems (superseded Kopie, `C:/repos/DVBviewer_timer`): siehe `docs/archive/origin/agents-dvbviewer-timer.md`.
