"use client";

import React, { useState, useRef } from "react";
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
} from "lucide-react";
import { api } from "../../lib/api";

interface UploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  notebookId: string;
  onUploadSuccess: () => void;
}

type TabType = "file" | "audio" | "url" | "text";

export function UploadModal({
  isOpen,
  onClose,
  notebookId,
  onUploadSuccess,
}: UploadModalProps) {
  const [activeTab, setActiveTab] = useState<TabType>("file");
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [statusMessage, setStatusMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // URL state
  const [urlInput, setUrlInput] = useState("");

  // Text state
  const [textTitle, setTextTitle] = useState("");
  const [textContent, setTextContent] = useState("");

  const fileInputRef = useRef<HTMLInputElement>(null);
  const audioInputRef = useRef<HTMLInputElement>(null);

  if (!isOpen) return null;

  const resetState = () => {
    setUploading(false);
    setProgress(0);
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

  // ── S3 Direct Presigned Upload Pipeline ─────────────────────────────────────
  const uploadFile = async (file: File) => {
    if (file.size > 200 * 1024 * 1024) {
      setErrorMessage("File exceeds 200 MB maximum size limit.");
      return;
    }

    try {
      setUploading(true);
      setErrorMessage(null);
      setProgress(5);
      setStatusMessage("Requesting presigned upload URL from storage...");

      // 1. Get presigned upload URL
      const mimeType = file.type || "application/octet-stream";
      const { source_id, put_url, headers } = await api.getUploadUrl(
        notebookId,
        {
          filename: file.name,
          size: file.size,
          mime_type: mimeType,
        }
      );

      // 2. Direct S3 presigned PUT upload with progress tracking
      setStatusMessage("Uploading directly to storage...");
      await api.uploadFileToS3(put_url, file, headers, (percent) => {
        // Map 0-100% S3 upload to 10-85% overall progress
        setProgress(10 + Math.round(percent * 0.75));
      });

      // 3. Confirm upload & queue ingestion
      setProgress(90);
      setStatusMessage("Confirming upload and queueing ingestion pipeline...");
      await api.confirmUpload(source_id);

      setProgress(100);
      setStatusMessage("Upload successful! Document is queued for processing.");

      setTimeout(() => {
        onUploadSuccess();
        handleClose();
      }, 700);
    } catch (err: any) {
      console.error("Upload error:", err);
      setErrorMessage(err.message || "Failed to upload file. Please try again.");
      setUploading(false);
    }
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      uploadFile(e.target.files[0]);
    }
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      uploadFile(e.dataTransfer.files[0]);
    }
  };

  // ── URL Source ─────────────────────────────────────────────────────────────
  const handleUrlSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!urlInput.trim()) return;

    try {
      setUploading(true);
      setErrorMessage(null);
      setStatusMessage("Registering web source...");
      setProgress(20);

      const url = urlInput.trim();
      const isYoutube = url.includes("youtube.com") || url.includes("youtu.be");
      const filename = isYoutube ? "YouTube Video" : "Web Article";
      const mime = isYoutube ? "text/html" : "text/html";

      const { source_id, put_url, headers } = await api.getUploadUrl(
        notebookId,
        {
          filename: `${filename}.html`,
          size: 1024,
          mime_type: mime,
        }
      );

      setProgress(60);
      const blob = new Blob([url], { type: "text/plain" });
      await api.uploadFileToS3(put_url, blob, headers);

      setProgress(90);
      await api.confirmUpload(source_id, { url });

      setProgress(100);
      setStatusMessage("Web source registered!");
      setTimeout(() => {
        onUploadSuccess();
        handleClose();
      }, 700);
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to add URL source");
      setUploading(false);
    }
  };

  // ── Paste Text Source ──────────────────────────────────────────────────────
  const handleTextSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!textContent.trim()) return;

    try {
      setUploading(true);
      setErrorMessage(null);
      setStatusMessage("Saving text source...");
      setProgress(20);

      const title = textTitle.trim() || "Pasted Note";
      const filename = `${title.replace(/\s+/g, "_")}.txt`;
      const blob = new Blob([textContent], { type: "text/plain" });

      const { source_id, put_url, headers } = await api.getUploadUrl(
        notebookId,
        {
          filename,
          size: blob.size,
          mime_type: "text/plain",
        }
      );

      setProgress(60);
      await api.uploadFileToS3(put_url, blob, headers);

      setProgress(90);
      await api.confirmUpload(source_id);

      setProgress(100);
      setStatusMessage("Text source saved!");
      setTimeout(() => {
        onUploadSuccess();
        handleClose();
      }, 700);
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to save text source");
      setUploading(false);
    }
  };

  return (
    <div
      onClick={handleClose}
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm animate-in fade-in duration-150"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="relative w-full max-w-lg rounded-xl bg-[#0f1117] border border-white/[0.08] shadow-2xl overflow-hidden flex flex-col"
      >
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-white/[0.08]">
          <div>
            <h2 className="text-sm font-semibold text-white">Add Sources</h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Sources ground your citations, synthesis, and studio overviews
            </p>
          </div>
          <button
            onClick={handleClose}
            disabled={uploading}
            className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors disabled:opacity-50"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Tab selection */}
        <div className="flex border-b border-white/[0.08] px-6 pt-2 bg-black/20 space-x-6 text-xs font-medium">
          <button
            onClick={() => setActiveTab("file")}
            disabled={uploading}
            className={`pb-2.5 border-b-2 flex items-center space-x-2 transition-colors ${
              activeTab === "file"
                ? "border-blue-500 text-blue-400"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <UploadCloud className="w-3.5 h-3.5" />
            <span>Documents</span>
          </button>
          <button
            onClick={() => setActiveTab("audio")}
            disabled={uploading}
            className={`pb-2.5 border-b-2 flex items-center space-x-2 transition-colors ${
              activeTab === "audio"
                ? "border-purple-500 text-purple-400"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileAudio className="w-3.5 h-3.5" />
            <span>Audio (.mp3, .wav)</span>
          </button>
          <button
            onClick={() => setActiveTab("url")}
            disabled={uploading}
            className={`pb-2.5 border-b-2 flex items-center space-x-2 transition-colors ${
              activeTab === "url"
                ? "border-blue-500 text-blue-400"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <Globe className="w-3.5 h-3.5" />
            <span>Web Link / YouTube</span>
          </button>
          <button
            onClick={() => setActiveTab("text")}
            disabled={uploading}
            className={`pb-2.5 border-b-2 flex items-center space-x-2 transition-colors ${
              activeTab === "text"
                ? "border-blue-500 text-blue-400"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            <FileCode className="w-3.5 h-3.5" />
            <span>Paste Text</span>
          </button>
        </div>

        {/* Modal Body */}
        <div className="p-6">
          {errorMessage && (
            <div className="mb-4 p-3 bg-rose-500/10 border border-rose-500/20 rounded-lg flex items-center space-x-2.5 text-rose-300 text-xs">
              <AlertCircle className="w-4 h-4 flex-shrink-0 text-rose-400" />
              <span>{errorMessage}</span>
            </div>
          )}

          {uploading ? (
            <div className="py-8 flex flex-col items-center justify-center space-y-4">
              <div className="relative flex items-center justify-center">
                {progress < 100 ? (
                  <Loader2 className="w-8 h-8 text-blue-500 animate-spin" />
                ) : (
                  <CheckCircle2 className="w-8 h-8 text-emerald-400 animate-in zoom-in" />
                )}
              </div>
              <div className="w-full max-w-xs space-y-2">
                <div className="h-1.5 w-full bg-white/[0.08] rounded-full overflow-hidden">
                  <div
                    className="h-full bg-blue-500 transition-all duration-300 ease-out rounded-full"
                    style={{ width: `${progress}%` }}
                  />
                </div>
                <div className="flex justify-between text-[11px] text-slate-400">
                  <span className="truncate max-w-[200px]">{statusMessage}</span>
                  <span className="font-medium text-slate-200 ml-2">{progress}%</span>
                </div>
              </div>
            </div>
          ) : activeTab === "file" ? (
            /* ── File Upload Dropzone ── */
            <div>
              <div
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                onClick={() => fileInputRef.current?.click()}
                className={`border border-dashed rounded-xl p-8 flex flex-col items-center justify-center cursor-pointer transition-all ${
                  isDragging
                    ? "border-blue-500 bg-blue-500/10"
                    : "border-white/[0.12] hover:border-white/[0.2] bg-white/[0.01] hover:bg-white/[0.025]"
                }`}
              >
                <input
                  type="file"
                  ref={fileInputRef}
                  onChange={handleFileSelect}
                  className="hidden"
                  accept=".pdf,.docx,.doc,.pptx,.txt,.md,.csv,.mp3,.wav,.m4a,.ogg,.png,.jpg,.jpeg"
                />

                <div className="h-10 w-10 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 mb-3">
                  <UploadCloud className="w-5 h-5" />
                </div>

                <p className="text-xs font-medium text-slate-200 text-center">
                  Drag and drop files here, or{" "}
                  <span className="text-blue-400 hover:underline">
                    browse
                  </span>
                </p>

                <p className="text-[11px] text-slate-500 mt-1.5 text-center">
                  Direct S3 Presigned Upload (Max 200 MB)
                </p>
              </div>

              {/* Supported icons row */}
              <div className="mt-4 flex items-center justify-center space-x-4 text-[11px] text-slate-400 py-1.5 px-3 bg-white/[0.02] border border-white/[0.04] rounded-lg">
                <span className="flex items-center space-x-1">
                  <FileText className="w-3 h-3 text-rose-400" />
                  <span>PDF & Docs</span>
                </span>
                <span className="text-slate-600">&bull;</span>
                <span className="flex items-center space-x-1">
                  <FileAudio className="w-3 h-3 text-purple-400" />
                  <span>Audio (.mp3, .wav)</span>
                </span>
                <span className="text-slate-600">&bull;</span>
                <span className="flex items-center space-x-1">
                  <Globe className="w-3 h-3 text-emerald-400" />
                  <span>Web & Media</span>
                </span>
              </div>
            </div>
          ) : activeTab === "audio" ? (
            /* ── Dedicated Audio Upload Dropzone ── */
            <div>
              <div
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                onClick={() => audioInputRef.current?.click()}
                className={`border border-dashed rounded-xl p-8 flex flex-col items-center justify-center cursor-pointer transition-all ${
                  isDragging
                    ? "border-purple-500 bg-purple-500/10"
                    : "border-purple-500/30 hover:border-purple-500/60 bg-purple-500/[0.02] hover:bg-purple-500/[0.05]"
                }`}
              >
                <input
                  type="file"
                  ref={audioInputRef}
                  onChange={handleFileSelect}
                  className="hidden"
                  accept=".mp3,.wav,.m4a,.ogg,.flac,.aac,audio/*"
                />

                <div className="h-12 w-12 rounded-xl bg-purple-500/15 border border-purple-500/30 flex items-center justify-center text-purple-400 mb-3 shadow-sm">
                  <FileAudio className="w-6 h-6" />
                </div>

                <p className="text-xs font-semibold text-slate-100 text-center">
                  Drag and drop audio file here, or{" "}
                  <span className="text-purple-400 hover:underline">
                    browse
                  </span>
                </p>

                <p className="text-[11px] text-slate-400 mt-1 text-center">
                  Supports MP3, WAV, M4A, AAC, FLAC, OGG (Max 200 MB)
                </p>
              </div>

              {/* Speech-to-text info badge */}
              <div className="mt-4 p-3 bg-purple-500/10 border border-purple-500/20 rounded-lg flex items-start space-x-2.5 text-xs text-purple-200">
                <FileAudio className="w-4 h-4 text-purple-400 flex-shrink-0 mt-0.5" />
                <div className="text-[11px] leading-relaxed">
                  <span className="font-semibold text-purple-300">Local Speech-to-Text: </span>
                  Transcribed directly with <code className="bg-black/30 px-1 py-0.5 rounded text-purple-300">faster-whisper</code> (GPU/CPU). No external YouTube IP rate limits. Citations link to exact second-level timestamps.
                </div>
              </div>
            </div>
          ) : activeTab === "url" ? (
            /* ── URL Source ── */
            <form onSubmit={handleUrlSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Web Page or YouTube Link
                </label>
                <input
                  type="url"
                  placeholder="https://example.com/article or https://youtube.com/watch?v=..."
                  value={urlInput}
                  onChange={(e) => setUrlInput(e.target.value)}
                  required
                  className="w-full bg-black/40 border border-white/[0.1] rounded-lg px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-blue-500 transition-colors"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-2">
                <button
                  type="button"
                  onClick={handleClose}
                  className="px-3 py-1.5 text-xs text-slate-400 hover:text-slate-200 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!urlInput.trim()}
                  className="px-3.5 py-1.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-medium transition-colors disabled:opacity-50 shadow-sm"
                >
                  Add Link
                </button>
              </div>
            </form>
          ) : (
            /* ── Paste Text Source ── */
            <form onSubmit={handleTextSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Source Title
                </label>
                <input
                  type="text"
                  placeholder="e.g. Project Notes"
                  value={textTitle}
                  onChange={(e) => setTextTitle(e.target.value)}
                  className="w-full bg-black/40 border border-white/[0.1] rounded-lg px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-blue-500 transition-colors"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Content / Markdown
                </label>
                <textarea
                  rows={5}
                  placeholder="Paste research text, raw notes, or transcripts..."
                  value={textContent}
                  onChange={(e) => setTextContent(e.target.value)}
                  required
                  className="w-full bg-black/40 border border-white/[0.1] rounded-lg p-2.5 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-blue-500 font-mono resize-none transition-colors"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-2">
                <button
                  type="button"
                  onClick={handleClose}
                  className="px-3 py-1.5 text-xs text-slate-400 hover:text-slate-200 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!textContent.trim()}
                  className="px-3.5 py-1.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-medium transition-colors disabled:opacity-50 shadow-sm"
                >
                  Save Text
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
