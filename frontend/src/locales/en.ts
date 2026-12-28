import type { Messages } from './de'

const en: Messages = {
  common: {
    save: 'Save',
    discard: 'Discard',
    saved: 'Saved',
  },
  nav: {
    newRun: 'New run',
    runs: 'Runs',
    runDetail: 'Run details',
    settings: 'Settings',
    results: 'Results',
    genres: 'Genres',
    ignoredDirs: 'Ignored directories',
    plan: 'Plan',
    duplicates: 'Duplicates',
    audit: 'Audit',
    notFound: 'Not found',
  },
  subtitle: {
    dedup: 'Find and clean up duplicates',
    searchmove: 'Content-based file operations',
    addrating: 'Update NFO ratings and plots',
    scraper: 'Create NFOs for missing metadata',
    movetranscoded: 'Move transcodes into the TV pool and group series',
  },
  shell: {
    language: 'Language',
    toggleNavigation: 'Expand or collapse navigation',
    changeTheme: 'Change color scheme',
  },
  confirm: {
    cancel: 'Cancel',
    source: 'Source',
    target: 'Target',
    action: 'Action',
    only: 'Only groups',
    undoFile: 'Undo file',
    retryRun: 'Failures of run',
    options: 'Options',
    rating: {
      title: 'Start a run that changes files?',
      removeRatings: 'Ratings will be removed.',
      removeOrphans: 'Orphaned metadata will be removed.',
      rescrape: 'NFOs may be rewritten. If a different film is detected, existing images will be deleted.',
      rename: 'NFOs with untidy names will be renamed along with their associated files (including the video).',
      label: 'Remove',
    },
    delete: {
      title: 'Delete files?',
      text: 'All matches will be permanently deleted, including associated files (video, NFO, images, subtitles).',
      label: 'Delete',
    },
    move: {
      title: 'Move files?',
      textDedup: 'Duplicates found will be moved to the target directory.',
      textSearch: 'All matches will be moved to the target directory, including associated files (video, NFO, images, subtitles).',
      label: 'Move',
    },
    undo: {
      title: 'Undo moves?',
      text: 'The files will be moved back to their previous location.',
      label: 'Undo',
    },
    run: {
      title: 'Run this action?',
      text: 'This run changes files or directories.',
      textCollapse: 'Episode folders of all groups will be collapsed. The group filter applies to merge only.',
      label: 'Run',
    },
    discard: {
      title: 'Discard unsaved changes?',
      textReload: 'There are unsaved changes. Reloading discards them.',
      textLeave: 'There are unsaved changes. Leaving the page discards them.',
      textMode: 'There are unsaved changes. Switching the mode discards them.',
      label: 'Discard',
    },
    kind: {
      apply: 'Apply plan',
      undo: 'Undo plan run',
      merge_apply: 'Apply merge',
      collapse_apply: 'Apply collapse',
      single_movie_apply: 'Combine single-movie folders',
      reclassify_apply: 'Run approved moves',
      reclassify_retry: 'Retry failed moves',
      reclassify_undo: 'Undo audit moves',
    },
  },
  job: {
    cancelFailed: 'The cancel request did not reach the server. The job may still be running.',
    reconnecting: 'Connection lost, reconnecting …',
    unknown: 'The server no longer knows this job. Its result may be listed under “Runs”.',
  },
  notFound: {
    title: 'Page not found',
    subtitle: 'The requested address does not exist.',
    text: 'does not belong to any view of this application.',
    home: 'Back to start',
  },
}

export default en
