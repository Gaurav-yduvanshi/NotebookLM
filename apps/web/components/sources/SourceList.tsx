"use client";

import React, { useMemo, useState } from "react";
import {
  FileText,
  FileCode,
  Globe,
  Youtube,
  FileAudio,
  Image as ImageIcon,
  FileSpreadsheet,
  Trash2,
  Loader2,
  Eye,
  Search,
  RotateCw,
  UploadCloud,
} from "lucide-react";
import { Source, SourceType } from "../../lib/types";
import { ConfirmDialog } from "../ui/ConfirmDialog";

interface SourceListProps {
  sources: Source[];
  selectedSourceIds: Set<string>;
  onToggleSelect: (sourceId: string) => void;
  onSelectAll: () => void;
  onDeselectAll: () => void;
  onDeleteSource: (sourceId: string) => Promise<void>;
  onReingestSource?: (sourceId: string) => Promise<void>;
  onViewSource?: (source: Source) => void;
  onDropFiles?: (files: File[]) => void;
  activeSourceId?: string | null;
}

type FilterState = "all" | "ready" | "processing" | "failed";

const PROCESSING_STATUSES = new Set([
  "pending_upload",
  "queued",
  "parsing",
  "ocr",
  "chunking",
  "embedding",
  "summarizing",
]);

export function SourceList({
  sources,
  selectedSourceIds,
  onToggleSelect,
  onSelectAll,
  onDeselectAll,
  onDeleteSource,
  onReingestSource,
  onViewSource,
  onDropFiles,
  activeSourceId,
}: SourceListProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<FilterState>("all");
  const [isDragging, setIsDragging] = useState(false);
  const [reingestingId, setReingestingId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Source | null>(null);
  const [deleting, setDeleting] = useState(false);

  const getSourceIcon = (type: SourceType) => {
    switch (type) {
      case "pdf":
        return <FileText className="w-4 h-4 text-rose-500 dark:text-rose-400" />;
      case "docx":
      case "pptx":
        return <FileSpreadsheet className="w-4 h-4 text-blue-500 dark:text-blue-400" />;
      case "audio":
        return <FileAudio className="w-4 h-4 text-purple-500 dark:text-purple-400" />;
      case "image":
        return <ImageIcon className="w-4 h-4 text-amber-500 dark:text-amber-400" />;
      case "youtube":
        return <Youtube className="w-4 h-4 text-red-500 dark:text-red-400" />;
      case "url":
        return <Globe className="w-4 h-4 text-emerald-500 dark:text-emerald-400" />;
      case "text":
      default:
        return <FileCode className="w-4 h-4 text-cyan-500 dark:text-cyan-400" />;
    }
  };

  const getStatusDisplay = (source: Source) => {
    const status = source.status;
    const percent =
      source.total_units && source.total_units > 0
        ? Math.min(100, Math.round((source.processed_units / source.total_units) * 100))
        : null;

    if (status === "ready") {
      return {
        badge: (
          <span className="inline-flex items-center space-x-1.5 text-[11px] text-emerald-600 dark:text-emerald-400 font-medium">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
            <span>Ready</span>
          </span>
        ),
        percent: null,
      };
    }

    if (status === "failed") {
      return {
        badge: (
          <span
            className="inline-flex items-center space-x-1.5 text-[11px] text-rose-600 dark:text-rose-400 font-medium"
            title={source.error || "Processing failed"}
          >
            <span className="w-1.5 h-1.5 rounded-full bg-rose-500" />
            <span>Failed</span>
          </span>
        ),
        percent: null,
      };
    }

    if (status === "queued" || status === "pending_upload") {
      return {
        badge: (
          <span className="inline-flex items-center space-x-1.5 text-[11px] text-amber-600 dark:text-amber-400 font-medium">
            <span className="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse" />
            <span>{status === "pending_upload" ? "Uploading" : "Queued"}</span>
          </span>
        ),
        percent: null,
      };
    }

    const stageLabel = status === "ocr" ? "VLM OCR" : status;
    return {
      badge: (
        <span className="inline-flex items-center space-x-1.5 text-[11px] text-accent font-medium">
          <Loader2 className="w-2.5 h-2.5 animate-spin" />
          <span className="capitalize">
            {stageLabel}
            {percent !== null ? ` • ${percent}%` : ""}
          </span>
        </span>
      ),
      percent,
    };
  };

  const filteredSources = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return sources.filter((src) => {
      if (q && !src.title.toLowerCase().includes(q)) return false;
      if (statusFilter === "ready") return src.status === "ready";
      if (statusFilter === "failed") return src.status === "failed";
      if (statusFilter === "processing") return PROCESSING_STATUSES.has(src.status);
      return true;
    });
  }, [sources, searchQuery, statusFilter]);

  const counts = useMemo(() => {
    let processing = 0;
    let failed = 0;
    for (const s of sources) {
      if (s.status === "failed") failed++;
      else if (PROCESSING_STATUSES.has(s.status)) processing++;
    }
    return { processing, failed };
  }, [sources]);

  const handleDragOver = (e: React.DragEvent) => {
    if (!onDropFiles) return;
    e.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    if (!onDropFiles) return;
    e.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    if (!onDropFiles) return;
    e.preventDefault();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      onDropFiles(Array.from(e.dataTransfer.files));
    }
  };

  const allSelected = sources.length > 0 && selectedSourceIds.size === sources.length;

  return (
    <div
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className="relative flex flex-col h-full min-h-0"
    >
      {/* Sidebar Drag-Drop Overlay */}
      {isDragging && (
        <div className="absolute inset-0 z-20 rounded-xl border-2 border-dashed border-accent bg-accent-soft/90 backdrop-blur-sm flex flex-col items-center justify-center p-4 text-center pointer-events-none">
          <UploadCloud className="w-8 h-8 text-accent mb-2" />
          <p className="text-xs font-semibold text-ink-primary">Drop files to add sources</p>
          <p className="text-[11px] text-ink-secondary mt-0.5">
            PDF, DOCX, PPTX, Images, Audio, Markdown
          </p>
        </div>
      )}

      {sources.length === 0 ? (
        <div className="flex-1 flex flex-col items-center justify-center py-10 px-4 text-center">
          <div className="h-11 w-11 rounded-xl bg-elevated border border-hairline flex items-center justify-center text-ink-muted mb-3">
            <FileText className="w-5 h-5" />
          </div>
          <p className="text-xs font-semibold text-ink-primary">No sources yet</p>
          <p className="mt-1 text-ink-muted text-[11px] max-w-[210px] leading-relaxed">
            Drag PDFs, slides, audio, or web links here to ground every answer.
          </p>
        </div>
      ) : (
        <div className="flex flex-col h-full min-h-0 space-y-2.5">
          {/* Compact Search & Filter Bar */}
          <div className="space-y-2 flex-shrink-0">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-ink-muted absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Filter sources..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full h-8 rounded-lg border border-hairline bg-canvas pl-8 pr-2.5 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent"
              />
            </div>

            <div className="flex items-center justify-between gap-1 text-[11px]">
              <div className="flex items-center gap-1 flex-wrap">
                {(["all", "ready", ...(counts.processing ? ["processing"] : []), ...(counts.failed ? ["failed"] : [])] as FilterState[]).map(
                  (f) => (
                    <button
                      key={f}
                      type="button"
                      onClick={() => setStatusFilter(f)}
                      className={`px-2 py-0.5 rounded-full capitalize font-medium border transition-colors ${
                        statusFilter === f
                          ? "bg-accent-soft text-accent border-accent/35"
                          : "bg-elevated/50 text-ink-muted border-transparent hover:text-ink-primary"
                      }`}
                    >
                      {f}
                    </button>
                  )
                )}
              </div>
            </div>

            <div className="flex items-center justify-between px-1 text-[11px] text-ink-secondary pt-0.5">
              <label className="flex items-center space-x-2 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={allSelected}
                  onChange={() => (allSelected ? onDeselectAll() : onSelectAll())}
                  className="w-3.5 h-3.5 rounded border-hairline accent-accent cursor-pointer"
                />
                <span className="font-medium">Select all ({sources.length})</span>
              </label>
              <span className="text-ink-muted font-mono">
                {selectedSourceIds.size} active
              </span>
            </div>
          </div>

          {/* Scrollable List */}
          <div className="flex-1 min-h-0 overflow-y-auto space-y-1.5 pr-1">
            {filteredSources.map((source) => {
              const isSelected = selectedSourceIds.has(source.id);
              const isActive = activeSourceId === source.id;
              const statusDisplay = getStatusDisplay(source);
              const isReingesting = reingestingId === source.id;

              return (
                <div
                  key={source.id}
                  className={`group relative flex flex-col p-2.5 rounded-xl border transition-all ${
                    isActive
                      ? "bg-accent-soft/75 border-accent/40 shadow-subtle"
                      : isSelected
                      ? "bg-canvas/70 border-hairline hover:border-accent/30 hover:bg-elevated/50"
                      : "bg-transparent border-transparent opacity-65 hover:opacity-100 hover:bg-elevated/40"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center space-x-2.5 min-w-0 flex-1">
                      <input
                        type="checkbox"
                        checked={isSelected}
                        onChange={() => onToggleSelect(source.id)}
                        className="w-3.5 h-3.5 rounded border-hairline accent-accent cursor-pointer flex-shrink-0"
                        aria-label={`Include ${source.title} in grounding`}
                      />
                      <div className="flex-shrink-0">{getSourceIcon(source.type)}</div>
                      <div
                        onClick={() => onViewSource?.(source)}
                        className="min-w-0 flex-1 cursor-pointer"
                      >
                        <p
                          className="text-xs font-medium text-ink-primary truncate group-hover:text-accent transition-colors"
                          title={source.title}
                        >
                          {source.title}
                        </p>
                        <div className="flex items-center space-x-2 mt-0.5">
                          {statusDisplay.badge}
                          {source.meta?.size ? (
                            <span className="text-[10px] text-ink-muted font-mono">
                              &bull; {Math.max(1, Math.round(source.meta.size / 1024))} KB
                            </span>
                          ) : null}
                          {source.type === "image" &&
                          source.meta?.width &&
                          source.meta?.height ? (
                            <span className="text-[10px] text-ink-muted font-mono">
                              &bull; {source.meta.width}&times;{source.meta.height}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    </div>

                    {/* Hover / Focus Actions */}
                    <div className="flex items-center space-x-0.5 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity flex-shrink-0">
                      {onViewSource && (
                        <button
                          type="button"
                          onClick={() => onViewSource(source)}
                          className="p-1.5 hover:bg-elevated rounded-lg text-ink-muted hover:text-ink-primary transition-colors"
                          title="Inspect source"
                        >
                          <Eye className="w-3.5 h-3.5" />
                        </button>
                      )}
                      {onReingestSource && (
                        <button
                          type="button"
                          disabled={isReingesting || PROCESSING_STATUSES.has(source.status)}
                          onClick={async (e) => {
                            e.stopPropagation();
                            setReingestingId(source.id);
                            try {
                              await onReingestSource(source.id);
                            } finally {
                              setReingestingId(null);
                            }
                          }}
                          className="p-1.5 hover:bg-elevated rounded-lg text-ink-muted hover:text-accent transition-colors disabled:opacity-40"
                          title="Re-ingest source (e.g., Vision OCR)"
                        >
                          <RotateCw className={`w-3.5 h-3.5 ${isReingesting ? "animate-spin text-accent" : ""}`} />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setDeleteTarget(source);
                        }}
                        className="p-1.5 hover:bg-rose-500/10 rounded-lg text-ink-muted hover:text-rose-500 transition-colors"
                        title="Delete source"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Live Segmented Progress Bar during Processing */}
                  {statusDisplay.percent !== null && (
                    <div className="mt-2 h-1 w-full rounded-full bg-subtle overflow-hidden">
                      <div
                        className="h-full bg-accent transition-all duration-300 rounded-full"
                        style={{ width: `${Math.max(8, statusDisplay.percent)}%` }}
                      />
                    </div>
                  )}
                </div>
              );
            })}

            {filteredSources.length === 0 && (
              <p className="py-8 text-center text-xs text-ink-muted">
                No sources match your filter.
              </p>
            )}
          </div>
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={`Remove "${deleteTarget?.title || "Source"}"?`}
        description="This deletes the uploaded file, extracted chunks, and vector embeddings from this notebook."
        confirmLabel="Remove Source"
        loading={deleting}
        onConfirm={async () => {
          if (!deleteTarget) return;
          setDeleting(true);
          try {
            await onDeleteSource(deleteTarget.id);
            setDeleteTarget(null);
          } finally {
            setDeleting(false);
          }
        }}
      />
    </div>
  );
}
