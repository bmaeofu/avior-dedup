# Migration: mov_from_transcoded → move_transcoded (Komodo-Stack)

Datum: 2026-08-16
Status: Umgesetzt (2026-08-20)

## Ziel

Das Projekt von der Robocopy-basierten UNRAID-Deployment-Pipeline auf einen **Komodo-Stack** umstellen. Code-Quelle wird ein Git-Repo (GitHub, privat); Komodo pulled und baut den Container. Deployment-Weg danach: `git push` → Komodo Pull & Deploy.

## Ausgangslage (altes Repo `C:\repos\mov_from_transcoded`)

- Ein Container (Python 3.12 / FastAPI / uvicorn) + Vue-Frontend (Vite), Port `8082`
- Dockerfile: multi-stage, Vue-Build (node:22-alpine) → python:3.12-slim
- docker-compose.yml: `/media`, `/config`, `/state` Volumes
- Deployment: `deploy-mov-from-transcoded.ps1` (robocopy → `\\192.168.178.75\appdata\mov_from_transcoded` + Update-Marker) → `unraid-user-script-update.sh` + `deploy.sh` auf UNRAID
- `searches.xml` wird live vom `\\dvbms\Config`-Share kopiert (DVBviewer-Export)
- `config.yaml` liegt im Repo und wird zusätzlich als `/config`-Volume gemountet
- Kein Git-Remote (nur lokaler `main`-Branch)

## Freigegebene Entscheidungen

| Thema | Entscheidung |
|---|---|
| Repo | Neues Repo `C:\repos\move_transcoded` (kein Branch im alten) |
| Git-Erbe | Frisches Git-Repo, keine History vom alten, kein OMP-Verlauf |
| `searches.xml` | Host-Volume `/config/searches.xml:ro`, NICHT in Git |
| `config.yaml` | Ins Image gebacken, Rebuild bei Änderung |
| GitHub | Lokal vorbereiten, GitHub-Repo danach anlegen (wie Referenz) |
| Umfang | Volle Web-UI übernehmen (FastAPI + Vue) |
| Package | `mov_from_transcoded` → `move_transcoded` |
| Alte Skripte | Entfernen (`deploy-*.ps1`, `unraid-*.sh`, `deploy.sh`) |
| Analyse-Skripte | Nicht übernehmen (`analyze_hd720.py`, `hd720_review_plan.py`) |
| AppData-Basis | Wechselt auf `move_transcoded` (neuer Container-Name) |

## Referenz

`C:\repos\movie-scraper-ui` — funktionierender Komodo-Stack desselben Musters:
- privates GitHub-Repo + `GIT_TOKEN` Build-Arg (URL-encoded, nur Build-Zeit)
- `compose.yaml` als Komodo-Standarddatei
- Env-Variablen in Komodo-Stack-Einstellungen
- Media-Volume read/write
- Fallback bei „Resource is busy": stop + rm, dann `up -d --build --force-recreate`

## Umsetzungsschritte

1. Quellcode aus altem Repo kopieren (nur funktionale Dateien).
2. Package umbenennen `mov_from_transcoded` → `move_transcoded`:
   - Verzeichnis `src/mov_from_transcoded/` → `src/move_transcoded/`
   - alle `from mov_from_transcoded` / `import mov_from_transcoded` Imports
   - `pyproject.toml` name + package find
   - Frontend-API-Basis (vite proxy / fetch-Basis)
   - `.venv` nicht mitkopieren (frisch aufsetzen)
3. Dockerfile: Python-first, `COPY config.yaml`, `ENV MOV_FROM_TRANSCODED_CONFIG=/app/config.yaml`, Port 8080, USER 99:100.
4. compose.yaml nach Zielvorlage.
5. Alte Deploy-Skripte entfernen.
6. `searches.xml.example` (Platzhalter) anlegen.
7. README mit Komodo-Setup schreiben.
8. Tests im neuen Repo: `python -m unittest discover -s tests -v` (143 erwartet).
9. Frontend-Build verifizieren (`npm run build` in `frontend/`).
10. `git init` + initialer Commit.
11. GitHub-Repo anlegen (z. B. `bmaeofu/move_transcoded`), push.
12. Komodo-Stack: compose.yaml, Env (GIT_TOKEN falls nötig), Media-Volume, `searches.xml` Volume, Port `8082`.

## Risiken / Hinweise

- `searches.xml` muss auf dem Host unter `/mnt/user/appdata/move_transcoded/searches.xml` existieren, sonst startet der Container nicht (oder leerer Mount). Vor Setup bereitstellen.
- `config.yaml` im Image: jede Regeländerung = Push + Rebuild. Bewusst so gewählt.
- Konfiguration `dok: "DokHD"` (nicht mehr `DokHD/DokHD5`), `organize_dirs` enthält `DokHD`, `flat_series_genres` nur noch `musik` — diese Werte müssen im Image-`config.yaml` stimmen.
