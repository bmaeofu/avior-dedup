# TMDb Artwork in neu erzeugten NFOs

## Ziel
Beim erstmaligen Erzeugen einer NFO sollen Poster- und Fanart-URLs aus TMDb in Kodi-kompatiblen XML-Elementen gespeichert werden, damit Kodi sie bei einem Local-Info-Only-Scan selbst lokal anlegen kann.

## Umfang
- `poster_path` aus dem TMDb-Movie-Detail wird als `<thumb aspect="poster">` geschrieben.
- `backdrop_path` aus dem TMDb-Movie-Detail wird als `<fanart><thumb>` geschrieben.
- `preview` verwendet TMDb `w500` für Poster und `w780` für Fanart.
- Der Elementinhalt verwendet die TMDb-URL mit `/original`.
- Fehlende Bildpfade erzeugen keine leeren oder ungültigen URLs.
- Die Änderung betrifft ausschließlich den Pfad, der eine neue NFO aus dem Template erzeugt.
- Bestehende NFO-Dateien werden nicht gelesen, aktualisiert oder überschrieben.
- Die Template-Reihenfolge bleibt erhalten; vorhandene Platzhalter werden im neu aufgebauten XML-Baum befüllt.

## Beispiel
```xml
<thumb aspect="poster" preview="https://image.tmdb.org/t/p/w500/abc.jpg">https://image.tmdb.org/t/p/original/abc.jpg</thumb>
<fanart><thumb preview="https://image.tmdb.org/t/p/w780/xyz.jpg">https://image.tmdb.org/t/p/original/xyz.jpg</thumb></fanart>
```

## Technischer Ablauf
`fetch_tmdb_bundle` liefert die TMDb-Detaildaten inklusive `poster_path` und `backdrop_path`. `load_and_populate_nfo_from_template` setzt daraus beim Aufbau des neuen XML-Baums die Artwork-Knoten. Der bestehende Persistenzpfad schreibt diesen Baum als neue NFO.

## Verifikation
- Unit-Test für Poster- und Fanart-Elemente einschließlich URL-Formate.
- Unit-Test ohne einen oder beide Bildpfade: keine ungültigen leeren Artwork-URLs.
- Bestehende Library-Test-Suite bleibt grün.
- Scraper-Smoke-Test erzeugt eine neue NFO und prüft Poster/Fanart.
