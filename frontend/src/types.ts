export interface ModelInfo {
  id: string;
  repo_id: string;
  kind: "base" | "custom_voice";
  backend?: "qwen3_tts" | "voxcpm" | string;
  experimental?: boolean;
  available?: boolean;
  engine_package_installed?: boolean;
  size: string;
  supports_clone: boolean;
  supports_instruct: boolean;
  default: boolean;
  approx_download_mb: number;
  approx_ram_gb: number;
  approx_rtf: number | null;
  label: string;
  description: string;
  path: string;
  installed: boolean;
  is_default?: boolean;
  downloaded_size_mb: number;
  download_command: string;
}

export interface DirectionOption {
  id: string;
  label: string;
  instruction: string;
}

export interface SpeakerInfo {
  id: string;
  description: string;
  native_language: string;
}

export interface STTModelInfo {
  id: string;
  repo_id: string;
  size: string;
  label: string;
  description: string;
  default: boolean;
  approx_download_mb: number;
  approx_ram_gb: number;
  path: string;
  installed: boolean;
  downloaded_size_mb: number;
  engine_package_installed: boolean;
  available: boolean;
  download_command: string;
}

export interface STTLanguageInfo {
  code: string;
  name: string;
}

export interface WordTimestamp {
  word: string;
  start: number;
  end: number;
  probability: number | null;
}

export interface TranscriptionSegment {
  start: number;
  end: number;
  text: string;
  words: WordTimestamp[] | null;
}

export interface Transcription {
  text: string;
  alignment_mode: "recognition" | "forced" | null;
  provided_text: string | null;
  language: string;
  language_probability: number | null;
  duration_sec: number | null;
  segments: TranscriptionSegment[];
  words: WordTimestamp[] | null;
  model_id: string;
  load_ms: number | null;
  transcribe_ms: number | null;
  peak_rss_mb: number | null;
  source_type: string | null;
  source_id: string | null;
  applied_to_reference: boolean | null;
}

export interface Options {
  emotions: DirectionOption[];
  deliveries: DirectionOption[];
  languages: string[];
  speakers: SpeakerInfo[];
  default_params: Record<string, any>;
  param_limits: Record<string, [number, number]>;
  models: ModelInfo[];
  default_base_model: string;
  custom_voice_model: string;
  max_text_chars: number;
  threads: number;
  device: string;
  models_dir: string;
  stt_models?: STTModelInfo[];
  default_stt_model?: string;
  stt_languages?: STTLanguageInfo[];
}

export interface VoiceReference {
  id: string;
  voice_id: string;
  original_filename: string;
  duration_sec: number;
  sample_rate: number;
  transcript: string;
  emotion_tag: string;
  delivery_tag: string;
  is_default: boolean;
  x_vector_only: boolean;
  created_at: string;
  audio_url: string;
  download_url: string;
  voice_name?: string;
}

export interface Voice {
  id: string;
  name: string;
  description: string;
  speaker_name: string;
  language: string;
  created_at: string;
  updated_at: string;
  references: VoiceReference[];
  reference_count: number;
}

export interface Generation {
  id: string;
  kind: string;
  project_id: string | null;
  line_id: string | null;
  voice_id: string | null;
  reference_id: string | null;
  preset_speaker: string;
  model_id: string;
  device: string;
  text: string;
  language: string;
  emotion: string;
  delivery: string;
  effective_instruction: string;
  params: Record<string, any>;
  status: "queued" | "generating" | "done" | "error";
  progress: number;
  stage: string;
  error: string | null;
  audio_path: string | null;
  duration_sec: number | null;
  load_ms: number | null;
  prompt_ms: number | null;
  talker_ms: number | null;
  decode_ms: number | null;
  total_ms: number | null;
  rtf: number | null;
  tokens: number | null;
  peak_rss_mb: number | null;
  seed: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  audio_url: string | null;
  download_url: string | null;
  model_label: string;
  model_kind: string;
  voice_name?: string | null;
}

export interface Character {
  id: string;
  project_id: string;
  name: string;
  voice_id: string | null;
  preset_speaker: string;
  color: string;
  created_at: string;
}

export interface Line {
  id: string;
  project_id: string;
  position: number;
  character_id: string | null;
  text: string;
  language: string;
  emotion: string;
  delivery: string;
  params: Record<string, any>;
  model_id: string;
  status: "pending" | "queued" | "generating" | "done" | "error";
  progress: number;
  stage: string;
  current_generation_id: string | null;
  current_generation: Generation | null;
  audio_url: string | null;
  download_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectExport {
  id: string;
  project_id: string;
  file_path: string;
  zip_path: string;
  silence_sec: number;
  duration_sec: number;
  manifest: any;
  created_at: string;
  audio_url: string;
  download_url: string;
  zip_url: string;
}

export interface ProjectSummary {
  id: string;
  title: string;
  description: string;
  base_model_id: string;
  silence_sec: number;
  created_at: string;
  updated_at: string;
  character_count: number;
  line_count: number;
  done_count: number;
}

export interface ProjectDetail extends Omit<ProjectSummary, "character_count" | "line_count" | "done_count"> {
  characters: Character[];
  lines: Line[];
  exports: ProjectExport[];
}

export const STAGE_LABELS: Record<string, string> = {
  queued: "Queued",
  starting: "Starting worker job",
  loading_model: "Loading model into RAM",
  preparing: "Preparing",
  preparing_voice: "Encoding reference voice",
  generating: "Generating speech tokens",
  decoding: "Decoding audio",
  done: "Done",
  error: "Error",
  interrupted: "Interrupted",
  idle: "Not generated",
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "Not generated",
  queued: "Queued",
  generating: "Generating",
  done: "Done",
  error: "Error",
};
