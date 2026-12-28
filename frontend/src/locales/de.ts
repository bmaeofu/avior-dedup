// German defines the structure; en.ts is typed against it, so a missing
// translation breaks the build. `@ | { }` are special characters in vue-i18n
// messages and must be written as {'@'} etc.
const de = {
  common: {
    save: 'Speichern',
    discard: 'Verwerfen',
    saved: 'Gespeichert',
  },
  nav: {
    newRun: 'Neuer Lauf',
    runs: 'Läufe',
    runDetail: 'Laufdetails',
    settings: 'Einstellungen',
    results: 'Ergebnisse',
    genres: 'Genres',
    ignoredDirs: 'Ignorierte Verzeichnisse',
    plan: 'Plan',
    duplicates: 'Duplikate',
    audit: 'Audit',
    notFound: 'Nicht gefunden',
  },
  subtitle: {
    dedup: 'Duplikate finden und aufräumen',
    searchmove: 'Inhaltsbasierte Dateioperationen',
    addrating: 'NFO-Bewertungen und Plots aktualisieren',
    scraper: 'NFOs für fehlende Metadaten erzeugen',
    movetranscoded: 'Transcodes in den TV-Pool verschieben und Serien gruppieren',
  },
  shell: {
    language: 'Sprache',
    toggleNavigation: 'Navigation ein- und ausklappen',
    changeTheme: 'Farbschema wechseln',
  },
  confirm: {
    cancel: 'Abbrechen',
    source: 'Quelle',
    target: 'Ziel',
    action: 'Aktion',
    only: 'Nur Gruppen',
    undoFile: 'Undo-Datei',
    retryRun: 'Fehler von Lauf',
    options: 'Optionen',
    rating: {
      title: 'Lauf mit Änderungen an Dateien starten?',
      removeRatings: 'Bewertungen werden entfernt.',
      removeOrphans: 'Verwaiste Metadaten werden entfernt.',
      rescrape: 'NFOs können neu geschrieben werden. Wird dabei ein anderer Film erkannt, werden vorhandene Bilder gelöscht.',
      rename: 'NFOs mit unsauberen Namen werden samt zugehöriger Dateien (auch Video) umbenannt.',
      label: 'Entfernen',
    },
    delete: {
      title: 'Dateien löschen?',
      text: 'Alle Treffer werden samt zugehöriger Dateien (Video, NFO, Bilder, Untertitel) endgültig gelöscht.',
      label: 'Löschen',
    },
    move: {
      title: 'Dateien verschieben?',
      textDedup: 'Gefundene Duplikate werden in das Zielverzeichnis verschoben.',
      textSearch: 'Alle Treffer werden samt zugehöriger Dateien (Video, NFO, Bilder, Untertitel) in das Zielverzeichnis verschoben.',
      label: 'Verschieben',
    },
    undo: {
      title: 'Verschiebungen rückgängig machen?',
      text: 'Die Dateien werden an ihren vorherigen Ort zurückverschoben.',
      label: 'Rückgängig machen',
    },
    run: {
      title: 'Aktion ausführen?',
      text: 'Dieser Lauf verändert Dateien oder Verzeichnisse.',
      textCollapse: 'Episoden-Ordner werden für alle Gruppen aufgelöst. Der Gruppenfilter gilt nur für Merge.',
      label: 'Ausführen',
    },
    discard: {
      title: 'Ungespeicherte Änderungen verwerfen?',
      textReload: 'Es gibt ungespeicherte Änderungen. Neu laden verwirft sie.',
      textLeave: 'Es gibt ungespeicherte Änderungen. Beim Verlassen der Seite gehen sie verloren.',
      textMode: 'Es gibt ungespeicherte Änderungen. Beim Moduswechsel werden sie verworfen.',
      label: 'Verwerfen',
    },
    kind: {
      apply: 'Plan anwenden',
      undo: 'Plan-Lauf rückgängig machen',
      merge_apply: 'Merge anwenden',
      collapse_apply: 'Collapse anwenden',
      single_movie_apply: 'Einzel-Film-Ordner zusammenfassen',
      reclassify_apply: 'Freigegebene Moves ausführen',
      reclassify_retry: 'Fehlgeschlagene Moves erneut ausführen',
      reclassify_undo: 'Audit-Moves rückgängig machen',
    },
  },
  run: {
    status: {
      running: 'Läuft',
      completed: 'Abgeschlossen',
      failed: 'Fehlgeschlagen',
      cancelled: 'Abgebrochen',
    },
    noOutputYet: 'Noch keine Ausgabe.',
    noOutput: 'Keine Ausgabe.',
    toEnd: 'Zum Ende',
  },
  job: {
    cancelFailed: 'Der Abbruch hat den Server nicht erreicht. Der Job läuft möglicherweise weiter.',
    reconnecting: 'Verbindung unterbrochen, wird wiederhergestellt …',
    unknown: 'Der Job ist auf dem Server nicht mehr bekannt. Das Ergebnis steht ggf. unter „Läufe“.',
  },
  notFound: {
    title: 'Seite nicht gefunden',
    subtitle: 'Die aufgerufene Adresse existiert nicht.',
    text: 'gehört zu keiner Ansicht dieser Anwendung.',
    home: 'Zur Startseite',
  },
}

export type Messages = typeof de
export default de
