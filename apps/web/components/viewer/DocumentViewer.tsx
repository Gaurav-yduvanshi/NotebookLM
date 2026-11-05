"use client";

import React, { useState, useEffect } from "react";
import dynamic from "next/dynamic";
import { Source } from "../../lib/types";
import { api } from "../../lib/api";
import { Loader2, AlertCircle, FileText, ExternalLink } from "lucide-react";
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
      if (!source || source.type !== "pdf") {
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

