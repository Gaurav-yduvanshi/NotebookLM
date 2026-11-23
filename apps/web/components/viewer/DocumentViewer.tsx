"use client";

import React, { useState, useEffect } from "react";
import dynamic from "next/dynamic";
import { Source, TextHighlight, MediaSeek } from "../../lib/types";
import { api } from "../../lib/api";
import {
  Loader2,
  AlertCircle,
  FileText,
  ExternalLink,
  FileAudio,
  Volume2,
  Image as ImageIcon,
} from "lucide-react";
import type { BoundingBoxHighlight } from "./PdfCanvas";
import { TextViewer } from "./TextViewer";
import { MediaViewer } from "./MediaViewer";

// Dynamically import PdfCanvas with SSR disabled to prevent server-side canvas/window errors
// Includes retry logic for transient dynamic chunk loading failures
const DynamicPdfCanvas = dynamic(
  () =>
    import("./PdfCanvas")
      .then((mod) => mod.PdfCanvas)
      .catch((err) => {
        console.warn("Retrying PdfCanvas chunk import...", err);
        return import("./PdfCanvas").then((mod) => mod.PdfCanvas);
      }),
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

class PdfErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { hasError: boolean; error: any }
> {
  constructor(props: any) {
    super(props);
    this.state = { hasError: false, error: null };
  }
  static getDerivedStateFromError(error: any) {
    return { hasError: true, error };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="h-full flex flex-col items-center justify-center p-6 text-center text-slate-400">
          <AlertCircle className="w-8 h-8 text-amber-400 mb-2 opacity-80" />
          <p className="text-xs font-semibold text-amber-300">PDF Viewer Notice</p>
          <p className="text-[11px] text-slate-500 mt-1 max-w-sm">
            {this.state.error?.message?.includes("chunk")
              ? "A fresh version of the PDF engine was compiled. Please refresh to load."
              : this.state.error?.message || "Failed to load PDF engine."}
          </p>
          <button
            onClick={() => {
              this.setState({ hasError: false, error: null });
              window.location.reload();
            }}
            className="mt-3 px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs rounded-md border border-slate-700 transition-colors"
          >
            Refresh Viewer
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

interface DocumentViewerProps {
  source: Source | null;
  highlights?: BoundingBoxHighlight[];
  textHighlights?: TextHighlight[];
  mediaSeek?: MediaSeek | null;
  initialPage?: number;
}

export function DocumentViewer({
  source,
  highlights = [],
  textHighlights = [],
  mediaSeek = null,
  initialPage = 1,
}: DocumentViewerProps) {
  const [viewUrl, setViewUrl] = useState<string | null>(null);
  const [loadingUrl, setLoadingUrl] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Fetch viewUrl for PDF and Image sources that require presigned S3 URLs
  useEffect(() => {
    let isCancelled = false;

    async function fetchViewUrl() {
      if (!source || (source.type !== "pdf" && source.type !== "image")) {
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

  // Type badge color styling
  const typeBadgeColors: Record<string, string> = {
    pdf: "bg-red-500/10 text-red-400 border border-red-500/20",
    docx: "bg-blue-500/10 text-blue-400 border border-blue-500/20",
    pptx: "bg-orange-500/10 text-orange-400 border border-orange-500/20",
    url: "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20",
    youtube: "bg-red-500/10 text-red-400 border border-red-500/20",
    audio: "bg-purple-500/10 text-purple-400 border border-purple-500/20",
    text: "bg-slate-500/10 text-slate-400 border border-slate-500/20",
    image: "bg-teal-500/10 text-teal-400 border border-teal-500/20",
  };

  return (
    <div className="h-full flex flex-col">
      {/* ── Unified Document Header ─────────────────────────────────────────── */}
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
        <span
          className={`text-[10px] uppercase font-semibold px-2 py-0.5 rounded font-mono ${
            typeBadgeColors[source.type] || "bg-white/[0.06] text-slate-400"
          }`}
        >
          {source.type}
        </span>
      </div>

      {/* ── Multi-Format Viewer Body ─────────────────────────────────────────── */}
      <div className="flex-1 min-h-0 overflow-hidden">
        {/* PDF Viewer */}
        {source.type === "pdf" && (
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
            <PdfErrorBoundary>
              <DynamicPdfCanvas
                fileUrl={viewUrl}
                highlights={highlights}
                initialPage={initialPage}
              />
            </PdfErrorBoundary>
          )
        )}

        {/* Text / DOCX / URL / PPTX Viewer with Character-Span Highlighting */}
        {(source.type === "docx" ||
          source.type === "url" ||
          source.type === "text" ||
          source.type === "pptx") && (
          <TextViewer
            source={source}
            highlights={textHighlights}
          />
        )}

        {/* YouTube & Audio Player with Timestamp Seeking */}
        {(source.type === "youtube" || source.type === "audio") && (
          <MediaViewer
            source={source}
            seek={mediaSeek}
          />
        )}

        {/* Image Viewer */}
        {source.type === "image" && (
          loadingUrl ? (
            <div className="h-full flex flex-col items-center justify-center space-y-2 text-slate-400">
              <Loader2 className="w-6 h-6 animate-spin text-teal-400" />
              <span className="text-xs">Loading image...</span>
            </div>
          ) : error ? (
            <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-400">
              <AlertCircle className="w-8 h-8 text-rose-400 mb-2 opacity-80" />
              <p className="text-xs font-semibold text-rose-300">Unable to load image</p>
              <p className="text-[11px] text-slate-500 mt-1">{error}</p>
            </div>
          ) : (
            <div className="h-full flex items-center justify-center p-4 bg-[#090a0f]/90 overflow-auto">
              {viewUrl ? (
                <img
                  src={viewUrl}
                  alt={source.title}
                  className="max-h-full max-w-full object-contain rounded-lg shadow-2xl border border-white/[0.08]"
                />
              ) : (
                <div className="text-center p-6 text-slate-500">
                  <ImageIcon className="w-12 h-12 text-slate-600 mx-auto mb-2 opacity-40" />
                  <p className="text-xs font-medium text-slate-400">No image URL available</p>
                </div>
              )}
            </div>
          )
        )}
      </div>
    </div>
  );
}
