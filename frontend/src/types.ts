export type SelectionPriority = 'multichannel' | 'resolution' | 'fewer_errors' | 'closest_duration' | 'recording_date' | 'year_match' | 'series_marker_completeness' | 'log_include'

export interface JobRequest {
  mode: 'm' | 'f'
  source: string
  target: string
  ignored_directories: string[]
  logname: string
  duptype: 'case' | 'exact' | 'semantic' | 'both' | 'all'
  error_target: string | null
  novideo_target: string | null
  max_errors_when_mc: number
  max_duration_diff_longer: number
  max_duration_diff_shorter: number
  selection_priorities: SelectionPriority[]
  keep_resolution_audio_variants: boolean
  semantic_prefixes: string[]
  remove_episode_nos: boolean
  remove_spaces: boolean
  replace_underscores: boolean
  remove_non_episode_parens: boolean
  require_identical_nfo_year: boolean
  require_identical_txt_year: boolean
  require_videoduration_match: boolean
  discard_groups_with_distinct_episodes: boolean
}

export interface RunHistoryEntry {
  id: number
  module: string
  mode: string
  params: Record<string, unknown>
  status: string
  created_at: string
  finished_at: string | null
  summary: Record<string, unknown> | null
}

export interface ProgressSnapshot {
  phase: string
  current_file: string | null
  current_dir: string | null
  dirs_completed: number
  dirs_total: number
  files_scanned: number
  groups_found: number
  files_planned: number
  files_moved: number
  total_files_to_move: number
  probe_done: number
  probe_total: number
}

export interface JobResult {
  files_scanned: number
  groups_found: number
  action_counts: Record<string, number>
  action_sizes: Record<string, number>
  log_path: string | null
}

export interface JobStatus {
  job_id: string
  state: 'pending' | 'scanning' | 'planning' | 'executing' | 'completed' | 'failed' | 'cancelled'
  progress: ProgressSnapshot | null
  result: JobResult | null
  error: string | null
}

// ---------------------------------------------------------------------------
// Search & Move
// ---------------------------------------------------------------------------

export interface SearchMoveRequest {
  mode: 'copy' | 'move' | 'delete' | 'test'
  source: string
  dest: string
  ignored_directories: string[]
  extensions: string[]
  search_expressions: string[]
  recursive: boolean
  preserve_dirs: boolean
  logname: string
}

export interface SearchMoveMatchEntry {
  file_path: string
  matched_expression: string
  found_values: string
}

export interface SearchMoveResult {
  files_scanned: number
  files_matched: number
  action_counts: Record<string, number>
  matches: SearchMoveMatchEntry[]
  log_path: string | null
}

export interface SearchMoveJobStatus {
  job_id: string
  state: 'running' | 'completed' | 'failed' | 'cancelled'
  progress: ProgressSnapshot | null
  result: SearchMoveResult | null
  error: string | null
}

// ---------------------------------------------------------------------------
// Add Rating
// ---------------------------------------------------------------------------

export interface AddRatingRequest {
  source_dir: string
  output_file: string
  flags: string[]
}

export interface AddRatingInfo {
  movie_nfo_lib: string | null
  ollama_base_url: string | null
  ollama_model: string | null
  ollama_model_fallback: string | null
  llm_models: string
}

export interface SourceDir {
  id: number
  path: string
}

// ---------------------------------------------------------------------------
// Scraper
// ---------------------------------------------------------------------------

export interface ScraperRequest {
  source_dir: string
  output_file: string
  flags: string[]
}

export interface ScraperInfo {
  movie_nfo_lib: string | null
  ollama_base_url: string | null
  ollama_model: string | null
  ollama_model_fallback: string | null
  llm_models: string
}

// ---------------------------------------------------------------------------
// Move Transcoded
// ---------------------------------------------------------------------------

export type MoveTranscodedKind =
  | 'reclassify_audit'
  | 'reclassify_apply'
  | 'reclassify_retry'
  | 'reclassify_undo'
  | 'scan'
  | 'apply'
  | 'undo'
  | 'merge_check'
  | 'merge_apply'
  | 'collapse_check'
  | 'collapse_apply'
  | 'single_movie_check'
  | 'single_movie_apply'

export interface MoveTranscodedJobRequest {
  kind: MoveTranscodedKind
  only?: string | null
  undo_file?: string | null
  targets?: Record<string, string> | null
  retry_run?: string | null
}

export interface MoveTranscodedSingleMovieDir {
  name: string
  movie: string
  movies?: string[]
  movie_count?: number
  siblings: number
  title?: string
}

export interface MoveTranscodedSingleMovieGroup {
  id: string
  root: string
  proposed_target: string
  target_exists: boolean
  target_options: string[]
  directories: MoveTranscodedSingleMovieDir[]
  llm_action?: string
  llm_reason?: string
}

export interface MoveTranscodedStatus {
  status: string
  application: string
  version: string | null
  commit: string | null
  config_path: string
  last_job: RunHistoryEntry | null
}

export interface MoveTranscodedConfig {
  data: Record<string, unknown>
  yaml: string
}

export interface MoveTranscodedPlan {
  entries: Array<Record<string, unknown>>
  transfer: number
  organize: number
}

export interface ReclassifyRow {
  id: string
  directory: string
  current_root: string
  proposed_target: string
  llm_genre: string
  reason: string
  evidence: string
  category: string
  scope: 'directory' | 'file'
  source_path: string
}

export interface ReclassifyReport {
  generated: string
  version: string
  roots: string[]
  model: string
  counts: Record<string, number>
  rows: ReclassifyRow[]
}

export interface ReclassifyErrorLog {
  name: string
  run_id: string
  datetime: string
  retries: number
}

export interface ReclassifyApproval {
  generated: string
  report_generated: string
  rows: ReclassifyRow[]
}

export interface ReclassifyReportResponse {
  report: ReclassifyReport
  approval: ReclassifyApproval
  stale: boolean
}

export interface MoveTranscodedReport {
  report_path: string
  summary_path: string
  report: string
  summary: string
}
