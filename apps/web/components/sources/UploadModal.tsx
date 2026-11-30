"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  X,
  UploadCloud,
  FileText,
  Globe,
  FileCode,
  Loader2,
  CheckCircle2,
  AlertCircle,
  FileAudio,
  Youtube,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "../../lib/api";
import {
  extractClipboardImages,
  inferMimeType,
  SOURCE_FILE_ACCEPT,
} from "../../lib/imageUtils";

interface UploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  notebookId: string;
  onUploadSuccess: () => void;
  initialFiles?: File[];
}

type TabType = "file" | "audio" | "url" | "text";

interface QueuedFileItem {
  id: string;
  file: File;
  progress: number;
  status: "queued" | "uploading" | "done" | "error";
  error?: string;
}

export function UploadModal({
  isOpen,
  onClose,
  notebookId,
  onUploadSuccess,
  initialFiles,
}: UploadModalProps) {
  const [activeTab, setActiveTab] = useState<TabType>("file");
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [fileQueue, setFileQueue] = useState<QueuedFileItem[]>([]);
  const [statusMessage, setStatusMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // URL state
  const [urlInput, setUrlInput] = useState("");

  // Text state
  const [textTitle, setTextTitle] = useState("");
  const [textContent, setTextContent] = useState("");

  const fileInputRef = useRef<HTMLInputElement>(null);
  const audioInputRef = useRef<HTMLInputElement>(null);
  const handledInitialRef = useRef<File[] | undefined>(undefined);

  const resetState = () => {
    setUploading(false);
    setFileQueue([]);
    setStatusMessage("");
    setErrorMessage(null);
    setUrlInput("");
    setTextTitle("");
    setTextContent("");
  };

  const handleClose = () => {
    if (uploading) return;
    resetState();
    onClose();
  };

  const uploadSingleFile = async (itemId: string, file: File) => {
    const updateItem = (patch: Partial<QueuedFileItem>) => {
      setFileQueue((prev) =>
        prev.map((q) => (q.id === itemId ? { ...q, ...patch } : q))
      );
    };

    if (file.size > 200 * 1024 * 1024) {
      updateItem({ status: "error", error: "Exceeds 200 MB limit" });
      return false;
    }

    try {
      updateItem({ status: "uploading", progress: 5 });
      const mimeType = inferMimeType(file);
      const { source_id, put_url, headers } = await api.getUploadUrl(notebookId, {
        filename: file.name,
        size: file.size,
        mime_type: mimeType,
      });

      await api.uploadFileToS3(put_url, file, headers, (percent) => {
        updateItem({ progress: 10 + Math.round(percent * 0.78) });
      });

      updateItem({ progress: 92 });
      await api.confirmUpload(source_id);
      updateItem({ status: "done", progress: 100 });
      return true;
    } catch (err: any) {
      updateItem({
        status: "error",
        error: err.message || "Upload failed",
      });
      return false;
    }
  };

  const uploadFilesBatch = async (files: File[]) => {
    if (!files.length) return;
    const items: QueuedFileItem[] = files.map((file, idx) => ({
      id: `${Date.now()}-${idx}-${file.name}`,
      file,
      progress: 0,
      status: "queued",
    }));

    setFileQueue(items);
    setUploading(true);
    setErrorMessage(null);
    setStatusMessage(`Uploading ${items.length} file${items.length > 1 ? "s" : ""}...`);

    let succeeded = 0;
    for (const item of items) {
      const ok = await uploadSingleFile(item.id, item.file);
      if (ok) succeeded++;
    }

    setUploading(false);
    if (succeeded > 0) {
      onUploadSuccess();
      toast.success(
        `Queued ${succeeded} source${succeeded > 1 ? "s" : ""} for ingestion`
      );
    }
    if (succeeded === items.length) {
      setTimeout(() => {
        resetState();
        onClose();
      }, 650);
    } else if (succeeded === 0) {
      setErrorMessage("All file uploads failed. Check details below.");
    }
  };

  useEffect(() => {
    if (isOpen && initialFiles && initialFiles.length > 0 && handledInitialRef.current !== initialFiles) {
      handledInitialRef.current = initialFiles;
      setActiveTab("file");
      uploadFilesBatch(initialFiles);
    }
    if (!isOpen) {
      handledInitialRef.current = undefined;
    }
  }, [isOpen, initialFiles]);

  if (!isOpen) return null;

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      uploadFilesBatch(Array.from(e.target.files));
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      uploadFilesBatch(Array.from(e.dataTransfer.files));
    }
  };

  const trimmedUrl = urlInput.trim();
  const isYoutube =
    trimmedUrl.includes("youtube.com") || trimmedUrl.includes("youtu.be");

  const handleUrlSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!trimmedUrl) return;

    try {
      setUploading(true);
      setErrorMessage(null);
      setStatusMessage(
        isYoutube ? "Queueing YouTube transcript..." : "Fetching web article..."
      );

      let label = isYoutube ? "YouTube Video" : "Web Article";
      try {
        const parsed = new URL(trimmedUrl);
        if (!isYoutube) {
          label = parsed.hostname.replace(/^www\./, "");
        }
      } catch {
        // Keep friendly label
      }

      const { source_id, put_url, headers } = await api.getUploadUrl(notebookId, {
        filename: `${label}.html`,
        size: 1024,
        mime_type: "text/html",
      });

      const blob = new Blob([trimmedUrl], { type: "text/plain" });
      await api.uploadFileToS3(put_url, blob, headers);
      await api.confirmUpload(source_id, { url: trimmedUrl });

      toast.success("Web source added to ingestion queue");
      onUploadSuccess();
      setTimeout(() => {
        resetState();
        onClose();
      }, 400);
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to add URL source");
      setUploading(false);
    }
  };

  const handleTextSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!textContent.trim()) return;

    try {
      setUploading(true);
      setErrorMessage(null);
      setStatusMessage("Saving note source...");

      const title = textTitle.trim() || "Research Note";
      const filename = `${title.replace(/\s+/g, "_")}.txt`;
      const blob = new Blob([textContent], { type: "text/plain" });

      const { source_id, put_url, headers } = await api.getUploadUrl(notebookId, {
        filename,
        size: blob.size,
        mime_type: "text/plain",
      });

      await api.uploadFileToS3(put_url, blob, headers);
      await api.confirmUpload(source_id);

      toast.success(`Added "${title}"`);
      onUploadSuccess();
      setTimeout(() => {
        resetState();
        onClose();
      }, 400);
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to save text source");
      setUploading(false);
    }
  };

  const handleModalPaste = (e: React.ClipboardEvent) => {
    if (activeTab !== "file" || uploading || fileQueue.length > 0) return;
    const pastedImages = extractClipboardImages(e.clipboardData);
    if (pastedImages.length > 0) {
      e.preventDefault();
      uploadFilesBatch(pastedImages);
    }
  };

  return (
    <div
      onClick={handleClose}
      onPaste={handleModalPaste}
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/55 backdrop-blur-sm"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="relative w-full max-w-lg rounded-2xl bg-panel border border-hairline shadow-popover overflow-hidden flex flex-col"
      >
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-hairline">
          <div>
            <h2 className="font-serif text-lg font-medium text-ink-primary">
              Add Sources
            </h2>
            <p className="text-xs text-ink-secondary mt-0.5">
              Upload one or more files, links, audio recordings, or pasted notes
            </p>
          </div>
          <button
            onClick={handleClose}
            disabled={uploading}
            className="p-1.5 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated transition-colors disabled:opacity-40"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Tab selection */}
        <div className="flex border-b border-hairline px-6 pt-2 bg-elevated/40 space-x-5 text-xs font-medium overflow-x-auto">
          {[
            { id: "file", label: "Documents", icon: UploadCloud },
            { id: "audio", label: "Audio", icon: FileAudio },
            { id: "url", label: "Web / YouTube", icon: Globe },
            { id: "text", label: "Paste Text", icon: FileCode },
          ].map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => !uploading && setActiveTab(tab.id as TabType)}
                disabled={uploading}
                className={`pb-2.5 border-b-2 flex items-center space-x-1.5 whitespace-nowrap transition-colors ${
                  active
                    ? "border-accent text-accent"
                    : "border-transparent text-ink-secondary hover:text-ink-primary"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>

        {/* Body */}
        <div className="p-6">
          {errorMessage && (
            <div className="mb-4 p-3 bg-rose-500/10 border border-rose-500/25 rounded-xl flex items-center space-x-2.5 text-rose-500 dark:text-rose-300 text-xs">
              <AlertCircle className="w-4 h-4 flex-shrink-0" />
              <span>{errorMessage}</span>
            </div>
          )}

          {fileQueue.length > 0 ? (
            <div className="space-y-3">
              <div className="text-xs font-medium text-ink-secondary flex items-center justify-between">
                <span>{statusMessage || "Upload Queue"}</span>
                {uploading && <Loader2 className="w-3.5 h-3.5 animate-spin text-accent" />}
              </div>
              <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
                {fileQueue.map((item) => (
                  <div
                    key={item.id}
                    className="p-3 rounded-xl border border-hairline bg-canvas space-y-1.5"
                  >
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-medium text-ink-primary truncate">
                        {item.file.name}
                      </span>
                      {item.status === "done" ? (
                        <span className="inline-flex items-center gap-1 text-emerald-500 font-medium flex-shrink-0">
                          <CheckCircle2 className="w-3.5 h-3.5" />
                          <span>Queued</span>
                        </span>
                      ) : item.status === "error" ? (
                        <span className="text-rose-500 text-[11px] flex-shrink-0">
                          {item.error || "Error"}
                        </span>
                      ) : (
                        <span className="font-mono text-[11px] text-ink-muted flex-shrink-0">
                          {item.progress}%
                        </span>
                      )}
                    </div>
                    <div className="h-1.5 w-full rounded-full bg-elevated overflow-hidden">
                      <div
                        className={`h-full transition-all duration-200 rounded-full ${
                          item.status === "error"
                            ? "bg-rose-500"
                            : item.status === "done"
                            ? "bg-emerald-500"
                            : "bg-accent"
                        }`}
                        style={{ width: `${item.progress}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : uploading ? (
            <div className="py-10 flex flex-col items-center justify-center space-y-3 text-ink-secondary">
              <Loader2 className="w-8 h-8 text-accent animate-spin" />
              <p className="text-xs font-medium">{statusMessage}</p>
            </div>
          ) : activeTab === "file" ? (
            <div>
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={(e) => {
                  e.preventDefault();
                  setIsDragging(false);
                }}
                onDrop={handleDrop}
                onClick={() => fileInputRef.current?.click()}
                className={`border-2 border-dashed rounded-2xl p-8 flex flex-col items-center justify-center cursor-pointer transition-all ${
                  isDragging
                    ? "border-accent bg-accent-soft/60"
                    : "border-hairline hover:border-accent/50 bg-canvas/50 hover:bg-elevated/40"
                }`}
              >
                <input
                  type="file"
                  multiple
                  ref={fileInputRef}
                  onChange={handleFileSelect}
                  className="hidden"
                  accept={SOURCE_FILE_ACCEPT}
                />

                <div className="h-11 w-11 rounded-xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent mb-3">
                  <UploadCloud className="w-5 h-5" />
                </div>

                <p className="text-sm font-medium text-ink-primary text-center">
                  Drag &amp; drop files here,{" "}
                  <span className="text-accent underline underline-offset-2">browse</span>, or paste
                  screenshots
                </p>
                <p className="text-xs text-ink-muted mt-1 text-center">
                  Supports multi-file upload up to 200 MB &bull; Ctrl+V pastes clipboard images
                </p>
              </div>

              <div className="mt-4 flex flex-wrap items-center justify-center gap-3 text-[11px] text-ink-secondary py-2 px-3 bg-elevated/50 border border-hairline rounded-xl">
                <span className="flex items-center gap-1">
                  <FileText className="w-3.5 h-3.5 text-rose-500" />
                  <span>PDF (Scanned + Text), DOCX, PPTX</span>
                </span>
                <span>&bull;</span>
                <span className="flex items-center gap-1">
                  <FileAudio className="w-3.5 h-3.5 text-purple-500" />
                  <span>Audio</span>
                </span>
                <span>&bull;</span>
                <span className="flex items-center gap-1">
                  <FileCode className="w-3.5 h-3.5 text-cyan-500" />
                  <span>TXT, MD, Images</span>
                </span>
              </div>
            </div>
          ) : activeTab === "audio" ? (
            <div>
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={(e) => {
                  e.preventDefault();
                  setIsDragging(false);
                }}
                onDrop={handleDrop}
                onClick={() => audioInputRef.current?.click()}
                className={`border-2 border-dashed rounded-2xl p-8 flex flex-col items-center justify-center cursor-pointer transition-all ${
                  isDragging
                    ? "border-purple-500 bg-purple-500/10"
                    : "border-purple-500/30 hover:border-purple-500/60 bg-purple-500/[0.03]"
                }`}
              >
                <input
                  type="file"
                  multiple
                  ref={audioInputRef}
                  onChange={handleFileSelect}
                  className="hidden"
                  accept=".mp3,.wav,.m4a,.ogg,.flac,.aac,audio/*"
                />
                <div className="h-12 w-12 rounded-xl bg-purple-500/15 border border-purple-500/25 flex items-center justify-center text-purple-500 mb-3">
                  <FileAudio className="w-6 h-6" />
                </div>
                <p className="text-sm font-medium text-ink-primary text-center">
                  Drop audio lectures or recordings, or{" "}
                  <span className="text-purple-500 underline">browse</span>
                </p>
                <p className="text-xs text-ink-muted mt-1 text-center">
                  MP3, WAV, M4A, AAC, FLAC, OGG (timestamp-aligned citations)
                </p>
              </div>
            </div>
          ) : activeTab === "url" ? (
            <form onSubmit={handleUrlSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-ink-secondary mb-1.5">
                  Web Article or YouTube URL
                </label>
                <input
                  type="url"
                  placeholder="https://arxiv.org/... or https://youtube.com/watch?v=..."
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  required
                  autoFocus
                  className="w-full bg-canvas border border-hairline rounded-xl px-3.5 py-2.5 text-sm text-ink-primary placeholder:text-ink-muted outline-none focus:border-accent"
                />
                {trimmedUrl && (
                  <div className="mt-2 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border border-hairline bg-elevated text-[11px] text-ink-secondary">
                    {isYoutube ? (
                      <>
                        <Youtube className="w-3.5 h-3.5 text-red-500" />
                        <span>YouTube Transcript Extractor</span>
                      </>
                    ) : (
                      <>
                        <Globe className="w-3.5 h-3.5 text-emerald-500" />
                        <span>SSRF-Protected Web Article Reader</span>
                      </>
                    )}
                  </div>
                )}
              </div>

              <div className="flex justify-end space-x-2 pt-2">
                <button
                  type="button"
                  onClick={handleClose}
                  className="px-3.5 py-1.5 text-xs text-ink-secondary hover:text-ink-primary"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!trimmedUrl}
                  className="px-4 py-2 bg-accent hover:opacity-95 text-white rounded-xl text-xs font-semibold disabled:opacity-50"
                >
                  Add Link
                </button>
              </div>
            </form>
          ) : (
            <form onSubmit={handleTextSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-ink-secondary mb-1.5">
                  Title
                </label>
                <input
                  type="text"
                  placeholder="e.g. Lecture Summary Notes"
                  value={textTitle}
                  onChange={(e) => setTextTitle(e.target.value)}
                  className="w-full bg-canvas border border-hairline rounded-xl px-3.5 py-2 text-sm text-ink-primary placeholder:text-ink-muted outline-none focus:border-accent"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-ink-secondary mb-1.5">
                  Notes / Markdown
                </label>
                <textarea
                  rows={6}
                  placeholder="Paste notes, excerpts, or structured Markdown..."
                  value={textContent}
                  onChange={(e) => setTextContent(e.target.value)}
                  required
                  className="w-full bg-canvas border border-hairline rounded-xl p-3 text-xs text-ink-primary placeholder:text-ink-muted outline-none focus:border-accent font-mono resize-none"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-1">
                <button
                  type="button"
                  onClick={handleClose}
                  className="px-3.5 py-1.5 text-xs text-ink-secondary hover:text-ink-primary"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!textContent.trim()}
                  className="px-4 py-2 bg-accent hover:opacity-95 text-white rounded-xl text-xs font-semibold disabled:opacity-50"
                >
                  Save Note
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
