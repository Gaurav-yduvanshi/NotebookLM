"use client";

import React, { useState, useEffect } from "react";
import dynamic from "next/dynamic";
import { Source } from "../../lib/types";
import { api } from "../../lib/api";
import { Loader2, AlertCircle, FileText, ExternalLink, FileAudio, Volume2 } from "lucide-react";
import type { BoundingBoxHighlight } from "./PdfCanvas";

// Dynamically import PdfCanvas with SSR disabled to prevent server-side canvas/window errors
const DynamicPdfCanvas = dynamic(
  () => import("./PdfCanvas").then((mod) => mod.PdfCanvas),
  {
    ssr: false,
    loading: () => (
      <div className="h-full flex flex-col items-center justify-center space-y-2 text-slate-400">
        <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
        <span className="text-xs">Initializing PDF engine...</span>
      </div>
    ),
  }
);

interface DocumentViewerProps {
  source: Source | null;
  highlights?: BoundingBoxHighlight[];
  initialPage?: number;
}

export function DocumentViewer({
  source,
  highlights = [],
  initialPage = 1,
}: DocumentViewerProps) {
  const [viewUrl, setViewUrl] = useState<string | null>(null);
  const [loadingUrl, setLoadingUrl] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let isCancelled = false;

    async function fetchViewUrl() {
      if (!source || (source.type !== "pdf" && source.type !== "audio")) {
        setViewUrl(null);
        setError(null);
        return;
      }

      setLoadingUrl(true);
      setError(null);

      try {
        const res = await api.getSourceViewUrl(source.id);
        if (!isCancelled) {
          setViewUrl(res.get_url);
        }
      } catch (err: any) {
        if (!isCancelled) {
          console.error("Failed to get source view URL:", err);
          setError(err.message || "Failed to load document view URL");
        }
      } finally {
        if (!isCancelled) {
          setLoadingUrl(false);
        }
      }
    }

    fetchViewUrl();

    return () => {
      isCancelled = true;
    };
  }, [source?.id, source?.type]);

  if (!source) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-500">
        <FileText className="w-8 h-8 text-slate-600 mb-2 opacity-40" />
        <p className="text-xs font-medium text-slate-400">No source selected</p>
        <p className="text-[11px] text-slate-500 mt-1 max-w-[200px]">
          Click on a source in the left panel to inspect and preview.
        </p>
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col">
      {/* ── Document Header ─────────────────────────────────────────────────── */}
      <div className="flex items-center justify-between pb-2 mb-2 border-b border-white/[0.08] flex-shrink-0">
        <div className="min-w-0 flex-1 pr-2">
          <span
            className="text-xs font-semibold text-slate-200 truncate block"
            title={source.title}
          >
            {source.title}
          </span>
          <span className="text-[10px] text-slate-400">
            Status: <span className="text-emerald-400 capitalize">{source.status}</span>
          </span>
        </div>
        <span className="text-[10px] uppercase font-semibold text-slate-400 bg-white/[0.06] px-2 py-0.5 rounded">
          {source.type}
        </span>
      </div>

      {/* ── Document Viewer Content ─────────────────────────────────────────── */}
      <div className="flex-1 min-h-0 overflow-hidden">
        {source.type === "pdf" ? (
          loadingUrl ? (
            <div className="h-full flex flex-col items-center justify-center space-y-2 text-slate-400">
              <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
              <span className="text-xs">Preparing document viewer...</span>
            </div>
          ) : error ? (
            <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-400">
              <AlertCircle className="w-8 h-8 text-rose-400 mb-2 opacity-80" />
              <p className="text-xs font-semibold text-rose-300">Unable to load document</p>
              <p className="text-[11px] text-slate-500 mt-1">{error}</p>
            </div>
          ) : (
            <DynamicPdfCanvas
              fileUrl={viewUrl}
              highlights={highlights}
              initialPage={initialPage}
            />
          )
        ) : source.type === "audio" ? (
          loadingUrl ? (
            <div className="h-full flex flex-col items-center justify-center space-y-2 text-slate-400">
              <Loader2 className="w-6 h-6 animate-spin text-purple-400" />
              <span className="text-xs">Preparing audio stream...</span>
            </div>
          ) : error ? (
            <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-400">
              <AlertCircle className="w-8 h-8 text-rose-400 mb-2 opacity-80" />
              <p className="text-xs font-semibold text-rose-300">Unable to load audio</p>
              <p className="text-[11px] text-slate-500 mt-1">{error}</p>
            </div>
          ) : (
            <div className="h-full flex flex-col justify-center items-center p-6 max-w-md mx-auto text-center space-y-6">
              <div className="w-20 h-20 rounded-2xl bg-gradient-to-br from-purple-500/20 to-indigo-500/10 border border-purple-500/30 flex items-center justify-center text-purple-400 shadow-xl shadow-purple-500/5">
                <FileAudio className="w-10 h-10" />
              </div>

              <div>
                <h3 className="text-sm font-semibold text-slate-100 truncate max-w-xs">{source.title}</h3>
                <p className="text-[11px] text-slate-400 mt-1 flex items-center justify-center space-x-1.5">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                  <span>Transcribed with faster-whisper</span>
                </p>
              </div>

              {viewUrl && (
                <div className="w-full bg-black/40 border border-white/[0.1] rounded-xl p-3 shadow-lg">
                  <audio
                    controls
                    src={viewUrl}
                    className="w-full h-10 rounded focus:outline-none"
                  />
                </div>
              )}

              <div className="p-3 bg-purple-500/5 border border-purple-500/15 rounded-xl text-left w-full space-y-1">
                <div className="flex items-center space-x-1.5 text-xs font-medium text-purple-300">
                  <Volume2 className="w-3.5 h-3.5 text-purple-400" />
                  <span>Interactive Audio Grounding</span>
                </div>
                <p className="text-[11px] text-slate-400 leading-relaxed">
                  When asking questions in Chat, generated responses include second-level citations like <code className="bg-black/30 px-1 py-0.5 rounded text-purple-300">[01:42]</code> that link to exact timestamps in this recording.
                </p>
              </div>
            </div>
          )
        ) : (
          /* Fallback non-PDF card (Week 3 multi-format viewer) */
          <div className="h-full rounded-xl bg-black/30 border border-white/[0.06] p-6 flex flex-col items-center justify-center text-center">
            <FileText className="w-10 h-10 text-slate-600 mb-3 opacity-60" />
            <p className="text-xs font-medium text-slate-300">{source.title}</p>
            <p className="text-[11px] text-slate-500 mt-1 max-w-[220px]">
              Type: {source.type.toUpperCase()} &bull; Specialized viewer for this format arrives in Week 3.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}

