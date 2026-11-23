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

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at?: string;
  citations?: Citation[];
  status?: MessageStatus;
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

