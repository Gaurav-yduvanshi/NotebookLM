/**
 * apps/web/lib/api.ts
 * ===================
 * API client for NotebookLM Clone backend and direct S3 presigned uploads.
 */

import {
  Artifact,
  ArtifactCreateResponse,
  ArtifactKind,
  AudioGenerationOptions,
  AuthResponse,
  ChatAttachment,
  ChatAttachmentUploadUrlRequest,
  ChatAttachmentUploadUrlResponse,
  ConfirmUploadRequest,
  ConfirmUploadResponse,
  DeleteResponse,
  Notebook,
  NotebookUsage,
  Source,
  SourceContentResponse,
  SourceViewUrlResponse,
  TTSModelOption,
  TTSProviderName,
  UploadUrlRequest,
  UploadUrlResponse,
} from "./types";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class UnauthorizedError extends Error {
  constructor(message = "Session expired. Please sign in again.") {
    super(message);
    this.name = "UnauthorizedError";
  }
}

class ApiClient {
  private tokenKey = "notebook_auth_token";
  private userEmailKey = "notebook_auth_email";

  getToken(): string | null {
    if (typeof window === "undefined") return null;
    return localStorage.getItem(this.tokenKey);
  }

  getStoredEmail(): string | null {
    if (typeof window === "undefined") return null;
    return localStorage.getItem(this.userEmailKey);
  }

  setToken(token: string, email?: string): void {
    if (typeof window !== "undefined") {
      localStorage.setItem(this.tokenKey, token);
      if (email) {
        localStorage.setItem(this.userEmailKey, email);
      }
    }
  }

  clearToken(): void {
    if (typeof window !== "undefined") {
      localStorage.removeItem(this.tokenKey);
      localStorage.removeItem(this.userEmailKey);
    }
  }

  private async request<T>(
    endpoint: string,
    options: RequestInit = {}
  ): Promise<T> {
    const url = `${API_BASE_URL}${endpoint}`;
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      ...(options.headers as Record<string, string>),
    };

    const token = this.getToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const res = await fetch(url, {
      ...options,
      headers,
    });

    if (!res.ok) {
      let errorDetail = "API request failed";
      try {
        const errorJson = await res.json();
        errorDetail = errorJson.detail || errorJson.message || errorDetail;
      } catch {
        errorDetail = `${res.status} ${res.statusText}`;
      }
      if (res.status === 401 && !endpoint.startsWith("/auth/")) {
        this.clearToken();
        throw new UnauthorizedError(errorDetail);
      }
      throw new Error(errorDetail);
    }

    // Return empty object for 204 No Content
    if (res.status === 204) {
      return {} as T;
    }

    return res.json();
  }

  // ── Auth ───────────────────────────────────────────────────────────────────
  async register(email: string, password: string): Promise<AuthResponse> {
    const data = await this.request<AuthResponse>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    this.setToken(data.token, data.user?.email || email);
    return data;
  }

  async login(email: string, password: string): Promise<AuthResponse> {
    const data = await this.request<AuthResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    this.setToken(data.token, data.user?.email || email);
    return data;
  }

  logout(): void {
    this.clearToken();
  }

  // ── Notebooks ──────────────────────────────────────────────────────────────
  async getNotebooks(): Promise<Notebook[]> {
    return this.request<Notebook[]>("/notebooks");
  }

  async getNotebook(id: string): Promise<Notebook> {
    return this.request<Notebook>(`/notebooks/${id}`);
  }

  async createNotebook(title: string): Promise<Notebook> {
    return this.request<Notebook>("/notebooks", {
      method: "POST",
      body: JSON.stringify({ title }),
    });
  }

  async updateNotebook(id: string, title: string): Promise<Notebook> {
    return this.request<Notebook>(`/notebooks/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
  }

  async deleteNotebook(id: string): Promise<DeleteResponse> {
    return this.request<DeleteResponse>(`/notebooks/${id}`, {
      method: "DELETE",
    });
  }

  async getNotebookUsage(notebookId: string): Promise<NotebookUsage> {
    return this.request<NotebookUsage>(`/notebooks/${notebookId}/usage`);
  }

  // ── Sources ────────────────────────────────────────────────────────────────
  async getSources(notebookId: string): Promise<Source[]> {
    return this.request<Source[]>(`/notebooks/${notebookId}/sources`);
  }

  async getSource(sourceId: string): Promise<Source> {
    return this.request<Source>(`/sources/${sourceId}`);
  }

  async getUploadUrl(
    notebookId: string,
    req: UploadUrlRequest
  ): Promise<UploadUrlResponse> {
    return this.request<UploadUrlResponse>(
      `/notebooks/${notebookId}/sources/upload-url`,
      {
        method: "POST",
        body: JSON.stringify(req),
      }
    );
  }

  /**
   * Directly upload file binary to S3/MinIO using presigned PUT URL.
   * Tracks upload progress via XMLHttpRequest.
   */
  async uploadFileToS3(
    putUrl: string,
    file: File | Blob,
    headers: Record<string, string> = {},
    onProgress?: (percent: number) => void
  ): Promise<void> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", putUrl, true);

      // Apply required headers (e.g., Content-Type)
      for (const [key, value] of Object.entries(headers)) {
        xhr.setRequestHeader(key, value);
      }

      if (xhr.upload && onProgress) {
        xhr.upload.onprogress = (event) => {
          if (event.lengthComputable) {
            const pct = Math.round((event.loaded / event.total) * 100);
            onProgress(pct);
          }
        };
      }

      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve();
        } else {
          reject(
            new Error(
              `S3 upload failed with status ${xhr.status}: ${xhr.statusText}`
            )
          );
        }
      };

      xhr.onerror = () => {
        reject(new Error("Network error during direct S3 upload"));
      };

      xhr.send(file);
    });
  }

  async confirmUpload(
    sourceId: string,
    data: ConfirmUploadRequest = {}
  ): Promise<ConfirmUploadResponse> {
    return this.request<ConfirmUploadResponse>(`/sources/${sourceId}/confirm`, {
      method: "POST",
      body: JSON.stringify(data),
    });
  }

  async deleteSource(sourceId: string): Promise<DeleteResponse> {
    return this.request<DeleteResponse>(`/sources/${sourceId}`, {
      method: "DELETE",
    });
  }

  async reingestSource(sourceId: string): Promise<ConfirmUploadResponse> {
    return this.request<ConfirmUploadResponse>(`/sources/${sourceId}/reingest`, {
      method: "POST",
    });
  }

  async getSourceViewUrl(sourceId: string): Promise<SourceViewUrlResponse> {
    return this.request<SourceViewUrlResponse>(`/sources/${sourceId}/view-url`);
  }

  async getSourceContent(sourceId: string): Promise<SourceContentResponse> {
    return this.request<SourceContentResponse>(`/sources/${sourceId}/content`);
  }

  getSourceEventsUrl(sourceId: string): string {
    const token = this.getToken();
    const query = token ? `?token=${encodeURIComponent(token)}` : "";
    return `${API_BASE_URL}/sources/${sourceId}/events${query}`;
  }

  // ── Chat & Messages ────────────────────────────────────────────────────────
  async getChatAttachmentUploadUrl(
    notebookId: string,
    req: ChatAttachmentUploadUrlRequest
  ): Promise<ChatAttachmentUploadUrlResponse> {
    return this.request<ChatAttachmentUploadUrlResponse>(
      `/notebooks/${notebookId}/chat/attachments/upload-url`,
      {
        method: "POST",
        body: JSON.stringify(req),
      }
    );
  }

  async getMessages(
    notebookId: string,
    conversationId?: string
  ): Promise<any[]> {
    const query = conversationId
      ? `?conversation_id=${encodeURIComponent(conversationId)}`
      : "";
    return this.request<any[]>(`/notebooks/${notebookId}/messages${query}`);
  }

  async streamChat(
    notebookId: string,
    req: {
      question: string;
      conversation_id?: string;
      source_ids?: string[];
      tts_provider?: TTSProviderName;
      attachments?: ChatAttachment[];
    },
    callbacks: {
      onStreamStart?: (data: {
        message_id: string;
        conversation_id: string;
        attachments?: ChatAttachment[];
      }) => void;
      onToken?: (text: string) => void;
      onCitationVerify?: (citation: any) => void;
      onArtifactCreated?: (data: {
        artifact_id: string;
        kind: ArtifactKind;
        status: string;
        options?: AudioGenerationOptions;
      }) => void;
      onDone?: (data: { message_id: string; usage: any }) => void;
      onError?: (error: any) => void;
    },
    signal?: AbortSignal
  ): Promise<void> {
    const url = `${API_BASE_URL}/notebooks/${notebookId}/chat`;
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    const token = this.getToken();
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const res = await fetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify(req),
      signal,
    });

    if (!res.ok) {
      let errDetail = "Chat request failed";
      try {
        const errorJson = await res.json();
        errDetail = errorJson.detail || errorJson.message || errDetail;
      } catch {
        errDetail = `${res.status} ${res.statusText}`;
      }
      if (res.status === 401) {
        this.clearToken();
        const err = new UnauthorizedError(errDetail);
        callbacks.onError?.(err);
        throw err;
      }
      const err = new Error(errDetail);
      callbacks.onError?.(err);
      throw err;
    }

    if (!res.body) {
      throw new Error("Missing response body stream");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      let currentEvent = "message";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        if (trimmed.startsWith("event:")) {
          currentEvent = trimmed.slice(6).trim();
        } else if (trimmed.startsWith("data:")) {
          const dataStr = trimmed.slice(5).trim();
          try {
            const data = JSON.parse(dataStr);
            if (currentEvent === "stream_start") {
              callbacks.onStreamStart?.(data);
            } else if (currentEvent === "token") {
              callbacks.onToken?.(data.text);
            } else if (currentEvent === "citation_verify") {
              callbacks.onCitationVerify?.(data);
            } else if (currentEvent === "artifact_created") {
              callbacks.onArtifactCreated?.(data);
            } else if (currentEvent === "done") {
              callbacks.onDone?.(data);
            }
          } catch {
            // Partial JSON buffer ignored
          }
          currentEvent = "message";
        }
      }
    }
  }

  // ── Studio Artifacts ────────────────────────────────────────────────────────
  async getTTSModels(): Promise<TTSModelOption[]> {
    return this.request<TTSModelOption[]>("/artifacts/tts-models");
  }

  async createArtifact(
    notebookId: string,
    kind: ArtifactKind,
    sourceIds?: string[],
    options?: AudioGenerationOptions
  ): Promise<ArtifactCreateResponse> {
    return this.request<ArtifactCreateResponse>(
      `/notebooks/${notebookId}/artifacts`,
      {
        method: "POST",
        body: JSON.stringify({
          kind,
          source_ids: sourceIds || [],
          ...(options ? { options } : {}),
        }),
      }
    );
  }

  async getArtifacts(notebookId: string): Promise<Artifact[]> {
    return this.request<Artifact[]>(`/notebooks/${notebookId}/artifacts`);
  }

  async getArtifact(artifactId: string): Promise<Artifact> {
    return this.request<Artifact>(`/artifacts/${artifactId}`);
  }

  async deleteArtifact(artifactId: string): Promise<DeleteResponse> {
    return this.request<DeleteResponse>(`/artifacts/${artifactId}`, {
      method: "DELETE",
    });
  }
}

export const api = new ApiClient();

