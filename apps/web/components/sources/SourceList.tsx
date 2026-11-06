"use client";

import React from "react";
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
} from "lucide-react";
import { Source, SourceType } from "../../lib/types";

interface SourceListProps {
  sources: Source[];
  selectedSourceIds: Set<string>;
  onToggleSelect: (sourceId: string) => void;
  onSelectAll: () => void;
  onDeselectAll: () => void;
  onDeleteSource: (sourceId: string) => Promise<void>;
  onViewSource?: (source: Source) => void;
  activeSourceId?: string | null;
}

export function SourceList({
  sources,
  selectedSourceIds,
  onToggleSelect,
  onSelectAll,
  onDeselectAll,
  onDeleteSource,
  onViewSource,
  activeSourceId,
}: SourceListProps) {
  const getSourceIcon = (type: SourceType) => {
    switch (type) {
      case "pdf":
        return <FileText className="w-4 h-4 text-rose-400/90" />;
      case "docx":
      case "pptx":
        return <FileSpreadsheet className="w-4 h-4 text-blue-400/90" />;
      case "audio":
        return <FileAudio className="w-4 h-4 text-purple-400/90" />;
      case "image":
        return <ImageIcon className="w-4 h-4 text-amber-400/90" />;
      case "youtube":
        return <Youtube className="w-4 h-4 text-red-400/90" />;
      case "url":
        return <Globe className="w-4 h-4 text-emerald-400/90" />;
      case "text":
      default:
        return <FileCode className="w-4 h-4 text-cyan-400/90" />;
    }
  };

  const getStatusBadge = (source: Source) => {
    const status = source.status;
    const percent =
      source.total_units && source.total_units > 0
        ? Math.min(100, Math.round((source.processed_units / source.total_units) * 100))
        : null;

    switch (status) {
      case "ready":
        return (
          <span className="inline-flex items-center space-x-1.5 text-[11px] text-emerald-400/90">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
            <span>Ready</span>
          </span>
        );
      case "parsing":
      case "ocr":
      case "chunking":
      case "embedding":
      case "summarizing":
        return (
          <span className="inline-flex items-center space-x-1.5 text-[11px] text-blue-400/90">
            <Loader2 className="w-2.5 h-2.5 animate-spin text-blue-400" />
            <span className="capitalize">
              {status} {percent !== null ? `(${percent}%)` : ""}
            </span>
          </span>
        );
      case "queued":
      case "pending_upload":
        return (
          <span className="inline-flex items-center space-x-1.5 text-[11px] text-amber-400/90">
            <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
            <span>Queued</span>
          </span>
        );
      case "failed":
        return (
          <span
            className="inline-flex items-center space-x-1.5 text-[11px] text-rose-400/90"
            title={source.error || "Processing failed"}
          >
            <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
            <span>Failed</span>
          </span>
        );
      default:
        return null;
    }
  };

  if (sources.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-10 px-4 text-center text-slate-500 text-xs">
        <FileText className="w-7 h-7 text-slate-600 mb-2 opacity-40" />
        <p className="font-medium text-slate-400">No sources added</p>
        <p className="mt-1 text-slate-500 text-[11px] max-w-[200px]">
          Upload PDF documents, notes, or web articles to ground this notebook.
        </p>
      </div>
    );
  }

  const allSelected = sources.length > 0 && selectedSourceIds.size === sources.length;

  return (
    <div className="flex flex-col space-y-2">
      {/* Header controls: select all */}
      <div className="flex items-center justify-between px-1 text-xs text-slate-400 pb-1">
        <label className="flex items-center space-x-2 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={allSelected}
            onChange={() => (allSelected ? onDeselectAll() : onSelectAll())}
            className="w-3.5 h-3.5 rounded bg-black/40 border-white/[0.15] text-blue-600 focus:ring-0 focus:ring-offset-0 cursor-pointer"
          />
          <span className="text-xs font-medium">Select all ({sources.length})</span>
        </label>
        <span className="text-xs text-slate-500">
          {selectedSourceIds.size} active
        </span>
      </div>

      {/* Sources list */}
      <div className="space-y-1.5 overflow-y-auto max-h-[calc(100vh-240px)] pr-1">
        {sources.map((source) => {
          const isSelected = selectedSourceIds.has(source.id);
          const isActive = activeSourceId === source.id;

          return (
            <div
              key={source.id}
              className={`group relative flex items-center justify-between p-3 rounded-lg border transition-all ${
                isActive
                  ? "bg-blue-500/10 border-blue-500/30"
                  : isSelected
                  ? "bg-white/[0.02] border-white/[0.06] hover:border-white/[0.12] hover:bg-white/[0.035]"
                  : "bg-transparent border-transparent opacity-60 hover:opacity-100 hover:bg-white/[0.02]"
              }`}
            >
              <div className="flex items-center space-x-2.5 min-w-0 flex-1">
                {/* Selection checkbox */}
                <input
                  type="checkbox"
                  checked={isSelected}
                  onChange={() => onToggleSelect(source.id)}
                  className="w-3.5 h-3.5 rounded bg-black/40 border-white/[0.15] text-blue-600 focus:ring-0 focus:ring-offset-0 cursor-pointer flex-shrink-0"
                />

                {/* Source Icon */}
                <div className="flex-shrink-0">{getSourceIcon(source.type)}</div>

                {/* Title & Status */}
                <div
                  onClick={() => onViewSource && onViewSource(source)}
                  className="min-w-0 flex-1 cursor-pointer"
                >
                  <p
                    className="text-xs font-medium text-slate-200 truncate group-hover:text-blue-400 transition-colors"
                    title={source.title}
                  >
                    {source.title}
                  </p>
                  <div className="flex items-center space-x-2 mt-0.5">
                    {getStatusBadge(source)}
                    {source.meta?.size && (
                      <span className="text-[10px] text-slate-500">
                        &bull; {Math.round(source.meta.size / 1024)} KB
                      </span>
                    )}
                  </div>
                </div>
              </div>

              {/* Actions */}
              <div className="flex items-center space-x-1 pl-2 opacity-0 group-hover:opacity-100 transition-opacity">
                {onViewSource && (
                  <button
                    onClick={() => onViewSource(source)}
                    className="p-1.5 hover:bg-white/[0.06] rounded-md text-slate-400 hover:text-white transition-colors"
                    title="View source"
                  >
                    <Eye className="w-3.5 h-3.5" />
                  </button>
                )}
                <button
                  onClick={() => onDeleteSource(source.id)}
                  className="p-1.5 hover:bg-rose-500/10 rounded-md text-slate-400 hover:text-rose-400 transition-colors"
                  title="Delete source"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
