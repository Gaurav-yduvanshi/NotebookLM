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
} from "lucide-react";
import type { BoundingBoxHighlight } from "./PdfCanvas";
import { TextViewer } from "./TextViewer";
import { MediaViewer } from "./MediaViewer";

const DynamicPdfCanvas = dynamic(
  () =>
    import("./PdfCanvas")
      .then((mod) => mod.PdfCanvas)
      .catch(() => import("./PdfCanvas").then((mod) => mod.PdfCanvas)),
  {
    ssr: false,
    loading: () => (
      <div className="h-full flex flex-col items-center justify-center space-y-2 text-ink-muted">
        <Loader2 className="w-6 h-6 animate-spin text-accent" />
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
        <div className="h-full flex flex-col items-center justify-center p-6 text-center text-ink-secondary">
          <AlertCircle className="w-8 h-8 text-amber-500 mb-2" />
          <p className="text-xs font-semibold text-ink-primary">PDF Viewer Notice</p>
          <p className="text-[11px] text-ink-muted mt-1 max-w-sm">
            {this.state.error?.message?.includes("chunk")
              ? "A fresh version of the PDF engine was compiled. Please refresh to load."
              : this.state.error?.message || "Failed to load PDF engine."}
          </p>
          <button
            onClick={() => {
              this.setState({ hasError: false, error: null });
              window.location.reload();
            }}
            className="mt-3 px-3 py-1.5 bg-elevated hover:bg-subtle text-ink-primary text-xs rounded-lg border border-hairline transition-colors"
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
  onClearHighlights?: () => void;
}

export function DocumentViewer({
  source,
  highlights = [],
  textHighlights = [],
  mediaSeek = null,
  initialPage = 1,
  onClearHighlights,
}: DocumentViewerProps) {
  const [viewUrl, setViewUrl] = useState<string | null>(null);
  const [loadingUrl, setLoadingUrl] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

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
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-ink-muted">
        <div className="h-11 w-11 rounded-xl bg-elevated border border-hairline flex items-center justify-center mb-3">
          <FileText className="w-5 h-5" />
        </div>
        <p className="text-xs font-semibold text-ink-primary">No source selected</p>
        <p className="text-[11px] text-ink-muted mt-1 max-w-[220px]">
          Click any source in the left dock or any citation pill in chat to inspect evidence.
        </p>
      </div>
    );
  }

  const typeBadgeColors: Record<string, string> = {
    pdf: "bg-rose-500/10 text-rose-600 dark:text-rose-400 border border-rose-500/20",
    docx: "bg-blue-500/10 text-blue-600 dark:text-blue-400 border border-blue-500/20",
    pptx: "bg-orange-500/10 text-orange-600 dark:text-orange-400 border border-orange-500/20",
    url: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20",
    youtube: "bg-red-500/10 text-red-600 dark:text-red-400 border border-red-500/20",
    audio: "bg-purple-500/10 text-purple-600 dark:text-purple-400 border border-purple-500/20",
    text: "bg-elevated text-ink-secondary border border-hairline",
    image: "bg-teal-500/10 text-teal-600 dark:text-teal-400 border border-teal-500/20",
  };

  return (
    <div className="h-full flex flex-col">
      {/* Document Header */}
      <div className="flex items-center justify-between pb-2.5 mb-2.5 border-b border-hairline flex-shrink-0 gap-2">
        <div className="min-w-0 flex-1">
          <span
            className="text-xs font-semibold text-ink-primary truncate block"
            title={source.title}
          >
            {source.title}
          </span>
          <span className="text-[11px] text-ink-muted capitalize">
            Status: <span className="text-emerald-600 dark:text-emerald-400 font-medium">{source.status}</span>
          </span>
        </div>

        <div className="flex items-center gap-1.5 flex-shrink-0">
          {viewUrl && (
            <a
              href={viewUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="p-1.5 rounded-lg border border-hairline bg-elevated/60 hover:bg-elevated text-ink-secondary hover:text-ink-primary transition-colors"
              title="Open raw source in new tab"
            >
              <ExternalLink className="w-3.5 h-3.5" />
            </a>
          )}
          <span
            className={`text-[10px] uppercase font-semibold px-2 py-0.5 rounded-md font-mono ${
              typeBadgeColors[source.type] || "bg-elevated text-ink-secondary"
            }`}
          >
            {source.type}
          </span>
        </div>
      </div>

      {/* Viewer Body */}
      <div className="flex-1 min-h-0 overflow-hidden">
        {source.type === "pdf" &&
          (loadingUrl ? (
            <div className="h-full flex flex-col items-center justify-center space-y-2 text-ink-muted">
              <Loader2 className="w-6 h-6 animate-spin text-accent" />
              <span className="text-xs">Preparing document viewer...</span>
            </div>
          ) : error ? (
            <div className="h-full flex flex-col items-center justify-center text-center p-6 text-ink-secondary">
              <AlertCircle className="w-8 h-8 text-rose-500 mb-2" />
              <p className="text-xs font-semibold text-rose-500">Unable to load document</p>
              <p className="text-[11px] text-ink-muted mt-1">{error}</p>
            </div>
          ) : (
            <PdfErrorBoundary>
              <DynamicPdfCanvas
                fileUrl={viewUrl}
                highlights={highlights}
                initialPage={initialPage}
                onClearHighlights={onClearHighlights}
              />
            </PdfErrorBoundary>
          ))}

        {source.type === "image" &&
          (loadingUrl ? (
            <div className="h-full flex items-center justify-center text-ink-muted">
              <Loader2 className="w-6 h-6 animate-spin text-accent" />
            </div>
          ) : viewUrl ? (
            <div className="h-full flex flex-col items-center justify-center bg-elevated/50 rounded-xl border border-hairline p-4 overflow-auto">
              <img
                src={viewUrl}
                alt={source.title}
                className="max-w-full max-h-full object-contain rounded-lg shadow-panel"
              />
            </div>
          ) : (
            <div className="h-full flex flex-col items-center justify-center text-ink-muted text-xs">
              Unable to load image preview
            </div>
          ))}

        {(source.type === "docx" ||
          source.type === "pptx" ||
          source.type === "url" ||
          source.type === "text") && (
          <TextViewer source={source} highlights={textHighlights} />
        )}

        {(source.type === "youtube" || source.type === "audio") && (
          <MediaViewer source={source} seek={mediaSeek} />
        )}
      </div>
    </div>
  );
}
