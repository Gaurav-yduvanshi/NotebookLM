/**
 * apps/web/lib/api.ts
 * ===================
 * API client for NotebookLM Clone backend and direct S3 presigned uploads.
 */

import {
  AuthResponse,
  ConfirmUploadRequest,
  ConfirmUploadResponse,
  DeleteResponse,
  Notebook,
  Source,
  SourceViewUrlResponse,
  UploadUrlRequest,
  UploadUrlResponse,
} from "./types";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

class ApiClient {
  private tokenKey = "notebook_auth_token";

  getToken(): string | null {
    if (typeof window === "undefined") return null;
    return localStorage.getItem(this.tokenKey);
  }

  setToken(token: string): void {
    if (typeof window !== "undefined") {
      localStorage.setItem(this.tokenKey, token);
    }
  }

  clearToken(): void {
    if (typeof window !== "undefined") {
      localStorage.removeItem(this.tokenKey);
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
    this.setToken(data.token);
    return data;
  }

  async login(email: string, password: string): Promise<AuthResponse> {
    const data = await this.request<AuthResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    this.setToken(data.token);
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

  async getSourceViewUrl(sourceId: string): Promise<SourceViewUrlResponse> {
    return this.request<SourceViewUrlResponse>(`/sources/${sourceId}/view-url`);
  }

  getSourceEventsUrl(sourceId: string): string {
    const token = this.getToken();
    const query = token ? `?token=${encodeURIComponent(token)}` : "";
    return `${API_BASE_URL}/sources/${sourceId}/events${query}`;
  }
}

export const api = new ApiClient();

