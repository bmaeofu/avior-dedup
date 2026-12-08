# Aufrufparameter historischer Läufe anzeigen

## Ziel
Bei jedem bestehenden Scraper-Lauf sollen die beim Start verwendeten Aufrufparameter sichtbar sein.

## Verhalten
- Die gespeicherten Werte aus `jobs.flags` werden in der Laufübersicht angezeigt.
- Die gespeicherten Werte aus `jobs.flags` werden zusätzlich auf der Laufdetailseite angezeigt.
- `source_dir` und `output_file` bleiben ebenfalls sichtbar.
- Die Anzeige verwendet ausschließlich die historischen Jobdaten, niemals aktuelle Formular-Defaults.
- Das bestehende JSON-Format von `jobs.flags` bleibt unverändert.
- Alte oder ungültige Flag-Werte werden als Rohtext angezeigt, ohne die Seite unbrauchbar zu machen.

## Darstellung
Die Flags werden als lesbarer, umbrechbarer Parametertext angezeigt, z. B.:

```text
--recursive --scan-all --use-runtime-to-validate
--runtime-upper-pct=10 --low-score-threshold=12
```

## Technischer Umfang
- `client/src/pages/JobListPage.tsx`: Flags-Spalte ergänzen.
- `client/src/pages/JobDetailPage.tsx`: formatierte Aufrufparameter ergänzen.
- Gemeinsame Formatierungsfunktion im Frontend verwenden oder lokal konsistent implementieren.
- Keine Backend- oder Datenbankschemaänderung erforderlich, da `jobs.flags` bereits gespeichert wird.

## Verifikation
- Frontend-Build.
- Bestehende Server-Tests bleiben grün.
- UI zeigt JSON-Flags korrekt und behandelt Legacy-Rohtext ohne Fehler.
