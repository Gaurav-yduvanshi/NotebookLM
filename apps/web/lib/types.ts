/**
 * apps/web/lib/types.ts
 * =====================
 * TypeScript types and interfaces matching the API models and domain entities.
 */

export type SourceType =
  | "pdf"
  | "docx"
  | "pptx"
  | "url"
  | "youtube"
  | "text"
  | "image"
  | "audio";

export type SourceStatus =
  | "pending_upload"
  | "queued"
  | "parsing"
  | "ocr"
  | "chunking"
  | "embedding"
  | "summarizing"
  | "ready"
  | "failed";

export interface Source {
  id: string;
  notebook_id: string;
  type: SourceType;
  title: string;
  status: SourceStatus;
  total_units: number;
  processed_units: number;
  storage_key?: string | null;
  meta?: Record<string, any>;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface Notebook {
  id: string;
  title: string;
  notebook_version: number;
  created_at: string;
  updated_at: string;
  sources_count?: number;
}

export interface User {
  id: string;
  email: string;
  created_at: string;
}

export interface AuthResponse {
  token: string;
  token_type: string;
  user: User;
}

export interface UploadUrlRequest {
  filename: string;
  size: number;
  mime_type: string;
}

export interface UploadUrlResponse {
  source_id: string;
  put_url: string;
  headers: Record<string, string>;
}

export interface ConfirmUploadRequest {
  url?: string;
}

export interface ConfirmUploadResponse {
  status: string;
}

export interface SourceViewUrlResponse {
  get_url: string;
}

export interface SourceContentResponse {
  id: string;
  title: string;
  type: SourceType;
  content: string;
  meta: Record<string, any>;
}

export interface DeleteResponse {
  success: boolean;
}

export type MessageStatus = "pending" | "streaming" | "completed" | "error";

export type ChatImageMimeType =
  | "image/png"
  | "image/jpeg"
  | "image/webp"
  | "image/gif";

export interface ChatAttachmentUploadUrlRequest {
  filename: string;
  size: number;
  mime_type: ChatImageMimeType;
}

export interface ChatAttachmentUploadUrlResponse {
  attachment_id: string;
  storage_key: string;
  put_url: string;
  view_url: string;
  headers: Record<string, string>;
}

export interface ChatAttachment {
  id: string;
  storage_key: string;
  mime_type: ChatImageMimeType;
  filename: string;
  size?: number;
  width?: number;
  height?: number;
  view_url?: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at?: string;
  citations?: Citation[];
  attachments?: ChatAttachment[];
  status?: MessageStatus;
  artifact_id?: string;
  artifact_kind?: ArtifactKind;
}

export interface CitationLocator {
  type: SourceType;
  page?: number;
  bboxes?: any;
  char_start?: number;
  char_end?: number;
  timestamp_start?: number;
  timestamp_end?: number;
}

export interface Citation {
  marker: number;
  verified: boolean;
  confidence?: number;
  source_id?: string;
  parent_chunk_id?: string;
  child_chunk_id?: string;
  quote?: string;
  reason?: string;
  page?: number;
  bboxes?: any;
  char_start?: number;
  char_end?: number;
  timestamp_start?: number;
  timestamp_end?: number;
  locator?: CitationLocator;
}

export interface TextHighlight {
  id?: string;
  char_start: number;
  char_end: number;
  quote?: string;
  label?: string;
  active?: boolean;
}

export interface MediaSeek {
  id?: string;
  timestamp_start: number;
  timestamp_end?: number;
  label?: string;
  quote?: string;
  autoPlay?: boolean;
}

// ── Studio Artifacts ──────────────────────────────────────────────────────────

export type ArtifactKind =
  | "summary"
  | "faq"
  | "study_guide"
  | "timeline"
  | "audio";

export type ArtifactStatus = "queued" | "running" | "ready" | "failed";

export interface SourceAttribution {
  source_id: string;
  title: string;
  contribution: string;
}

// Executive Summary (Briefing Doc)
export interface ExecutiveSummaryTheme {
  theme: string;
  summary: string;
  bullet_points: string[];
  source_titles?: string[];
}

export interface ExecutiveSummaryContent {
  title: string;
  executive_overview: string;
  key_takeaways: string[];
  themes: ExecutiveSummaryTheme[];
  entities: string[];
  source_attributions: SourceAttribution[];
  token_count?: number;
}

// FAQ
export interface FAQItem {
  question: string;
  answer: string;
  category: string;
  source_titles: string[];
}

export interface FAQContent {
  title: string;
  overview: string;
  faqs: FAQItem[];
  total_questions: number;
  source_attributions?: SourceAttribution[];
  token_count?: number;
}

// Study Guide
export interface StudyGuideGlossaryTerm {
  term: string;
  definition: string;
  source_titles: string[];
}

export interface StudyGuideConcept {
  concept: string;
  explanation: string;
  key_takeaways: string[];
  source_titles: string[];
}

export interface StudyGuideQuizQuestion {
  question: string;
  options: string[];
  correct_answer: string;
  explanation: string;
  source_titles: string[];
}

export interface StudyGuideEssayPrompt {
  prompt: string;
  guidance: string;
  source_titles: string[];
}

export interface StudyGuideContent {
  title: string;
  overview: string;
  glossary: StudyGuideGlossaryTerm[];
  core_concepts: StudyGuideConcept[];
  quiz_questions: StudyGuideQuizQuestion[];
  essay_prompts: StudyGuideEssayPrompt[];
  source_attributions: SourceAttribution[];
  token_count?: number;
}

// Timeline
export interface TimelineEra {
  name: string;
  time_range: string;
  summary: string;
}

export interface TimelineEvent {
  date: string;
  title: string;
  description: string;
  significance: string;
  era: string;
  source_titles: string[];
}

export interface TimelineContent {
  title: string;
  overview: string;
  eras: TimelineEra[];
  events: TimelineEvent[];
  total_events: number;
  source_attributions: SourceAttribution[];
  token_count?: number;
}

export type TTSProviderName = "kokoro" | "openai" | "edge" | "nvidia" | "mock";

export interface TTSModelOption {
  provider: TTSProviderName;
  model: string;
  label: string;
  description: string;
  runtime: string;
  available: boolean;
  unavailable_reason?: string | null;
  is_default: boolean;
  voices: Record<string, string>;
}

export interface AudioGenerationOptions {
  tts_provider?: TTSProviderName;
  tts_model?: string;
  target_duration_minutes?: number;
  custom_instructions?: string;
  style?: string;
  rules?: string[];
}

export interface PodcastProsody {
  pace: "slow" | "normal" | "fast";
  tone: string;
  pause_after_ms: number;
}

export interface DialogueTurn {
  index: number;
  speaker: "host_1" | "host_2";
  speaker_name: string;
  text: string;
  prosody?: PodcastProsody;
  start_sec: number;
  end_sec: number;
  duration_sec: number;
  source_titles?: string[];
}

export interface PodcastHostProfile {
  id: "host_1" | "host_2";
  name: string;
  role: string;
  voice_id: string;
}

export interface PodcastContent {
  title: string;
  overview: string;
  hosts: PodcastHostProfile[];
  script: DialogueTurn[];
  word_count?: number;
  target_duration_seconds?: number;
  total_duration_seconds: number;
  target_wpm?: number;
  measured_wpm?: number | null;
  loudness_lufs?: number;
  tts_provider?: string;
  tts_model?: string;
  runtime_device?: string;
  applied_rules?: string[];
  source_attributions?: SourceAttribution[];
  token_count?: number;
}

export interface Artifact {
  id: string;
  notebook_id: string;
  kind: ArtifactKind;
  source_ids: string[];
  content?: any;
  audio_url?: string | null;
  status: ArtifactStatus;
  error?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ArtifactCreateRequest {
  kind: ArtifactKind;
  source_ids?: string[];
  options?: AudioGenerationOptions;
}

export interface ArtifactCreateResponse {
  artifact_id: string;
  status: string;
}

export interface NotebookUsage {
  notebook_id?: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  assistant_messages: number;
  cache_hits: number;
  avg_ttft_ms?: number | null;
}

