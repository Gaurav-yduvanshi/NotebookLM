"use client";

import React, { useState, useEffect, useRef } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import {
  ChevronLeft,
  ChevronRight,
  ZoomIn,
  ZoomOut,
  RotateCw,
  Loader2,
  AlertCircle,
  FileText,
  X,
  Maximize2,
} from "lucide-react";
import { HighlightLayer, type BoundingBoxHighlight } from "./HighlightLayer";

if (typeof window !== "undefined" && !pdfjs.GlobalWorkerOptions.workerSrc) {
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
}

export type { BoundingBoxHighlight };

interface PdfCanvasProps {
  fileUrl: string | null;
  highlights?: BoundingBoxHighlight[];
  initialPage?: number;
  onPageChange?: (page: number, total: number) => void;
  onClearHighlights?: () => void;
  className?: string;
}

export function PdfCanvas({
  fileUrl,
  highlights = [],
  initialPage = 1,
  onPageChange,
  onClearHighlights,
  className = "",
}: PdfCanvasProps) {
  const [numPages, setNumPages] = useState<number | null>(null);
  const [pageNumber, setPageNumber] = useState<number>(initialPage);
  const [pageInput, setPageInput] = useState<string>(String(initialPage));
  const [scale, setScale] = useState<number>(1.0);
  const [rotation, setRotation] = useState<number>(0);
  const [containerWidth, setContainerWidth] = useState<number>(560);
  const [loadError, setLoadError] = useState<string | null>(null);

  const viewportRef = useRef<HTMLDivElement>(null);

  // ResizeObserver ensures PDF automatically refits when split panes drag or sidebars toggle
  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;

    const updateWidth = () => {
      const next = Math.max(280, el.clientWidth - 40);
      setContainerWidth(next);
    };
    updateWidth();

    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(updateWidth);
      observer.observe(el);
      return () => observer.disconnect();
    }

    window.addEventListener("resize", updateWidth);
    return () => window.removeEventListener("resize", updateWidth);
  }, []);

  useEffect(() => {
    if (initialPage && (!numPages || (initialPage >= 1 && initialPage <= numPages))) {
      setPageNumber(initialPage);
      setPageInput(String(initialPage));
    }
  }, [initialPage, numPages]);

  const goToPage = (target: number) => {
    if (!numPages) return;
    const clamped = Math.min(Math.max(1, target), numPages);
    setPageNumber(clamped);
    setPageInput(String(clamped));
    onPageChange?.(clamped, numPages);
  };

  const onDocumentLoadSuccess = ({ numPages: total }: { numPages: number }) => {
    setNumPages(total);
    setLoadError(null);
    const valid = Math.min(Math.max(1, pageNumber), total);
    setPageNumber(valid);
    setPageInput(String(valid));
    onPageChange?.(valid, total);
  };

  const onDocumentLoadError = (error: Error) => {
    setLoadError(error.message || "Failed to load PDF document");
  };

  const currentPageHighlights = highlights.filter((h) => h.page === pageNumber);

  if (!fileUrl) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-ink-muted">
        <FileText className="w-8 h-8 mb-2 opacity-40" />
        <p className="text-xs font-medium text-ink-secondary">No document URL provided</p>
        <p className="text-[11px] text-ink-muted mt-1 max-w-[220px]">
          Select or upload a PDF document to begin previewing.
        </p>
      </div>
    );
  }

  return (
    <div
      className={`h-full flex flex-col bg-panel rounded-xl overflow-hidden border border-hairline relative ${className}`}
    >
      {/* PDF Controls Toolbar */}
      <div className="h-11 px-3 bg-elevated/70 border-b border-hairline flex items-center justify-between text-xs text-ink-secondary select-none flex-shrink-0">
        <div className="flex items-center space-x-1.5">
          <button
            type="button"
            onClick={() => goToPage(pageNumber - 1)}
            disabled={pageNumber <= 1}
            className="p-1.5 rounded-lg hover:bg-subtle disabled:opacity-30 transition-colors"
            title="Previous Page"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              const parsed = parseInt(pageInput, 10);
              if (!Number.isNaN(parsed)) goToPage(parsed);
            }}
            className="flex items-center space-x-1 font-mono text-[11px]"
          >
            <input
              type="text"
              inputMode="numeric"
              aria-label="Page number"
              value={pageInput}
              onChange={(e) => setPageInput(e.target.value)}
              onBlur={() => {
                const parsed = parseInt(pageInput, 10);
                if (!Number.isNaN(parsed)) goToPage(parsed);
                else setPageInput(String(pageNumber));
              }}
              className="w-9 text-center rounded-md border border-hairline bg-canvas py-0.5 text-ink-primary outline-none focus:border-accent"
            />
            <span className="text-ink-muted">/</span>
            <span className="text-ink-secondary">{numPages || "–"}</span>
          </form>

          <button
            type="button"
            onClick={() => goToPage(pageNumber + 1)}
            disabled={!numPages || pageNumber >= numPages}
            className="p-1.5 rounded-lg hover:bg-subtle disabled:opacity-30 transition-colors"
            title="Next Page"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>

        <div className="flex items-center space-x-1">
          <button
            type="button"
            onClick={() => setScale((prev) => Math.max(prev - 0.15, 0.5))}
            className="p-1.5 rounded-lg hover:bg-subtle transition-colors"
            title="Zoom Out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setScale(1.0)}
            className="px-1.5 py-0.5 rounded-md text-[11px] font-mono hover:bg-subtle text-ink-secondary hover:text-ink-primary transition-colors inline-flex items-center gap-1"
            title="Fit Width (100%)"
          >
            <Maximize2 className="w-3 h-3" />
            <span>{Math.round(scale * 100)}%</span>
          </button>
          <button
            type="button"
            onClick={() => setScale((prev) => Math.min(prev + 0.15, 2.5))}
            className="p-1.5 rounded-lg hover:bg-subtle transition-colors"
            title="Zoom In"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>

          <div className="h-3.5 w-px bg-hairline mx-1" />

          <button
            type="button"
            onClick={() => setRotation((prev) => (prev + 90) % 360)}
            className="p-1.5 rounded-lg hover:bg-subtle transition-colors"
            title="Rotate 90° Clockwise"
          >
            <RotateCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Document Canvas Viewport */}
      <div
        ref={viewportRef}
        className="flex-1 overflow-auto p-4 flex justify-center items-start relative bg-elevated/45"
      >
        {loadError ? (
          <div className="my-auto flex flex-col items-center justify-center text-center p-6 max-w-sm">
            <AlertCircle className="w-8 h-8 text-rose-500 mb-2" />
            <p className="text-xs font-semibold text-rose-500">Failed to render PDF</p>
            <p className="text-[11px] text-ink-muted mt-1">{loadError}</p>
          </div>
        ) : (
          <Document
            file={fileUrl}
            onLoadSuccess={onDocumentLoadSuccess}
            onLoadError={onDocumentLoadError}
            loading={
              <div className="my-24 flex flex-col items-center justify-center space-y-2 text-ink-muted">
                <Loader2 className="w-6 h-6 animate-spin text-accent" />
                <span className="text-xs">Rendering document pages...</span>
              </div>
            }
            className="flex flex-col items-center"
          >
            <div className="relative shadow-panel rounded-lg overflow-hidden border border-hairline bg-white">
              <Page
                pageNumber={pageNumber}
                width={Math.round(containerWidth * scale)}
                rotate={rotation}
                renderTextLayer={true}
                renderAnnotationLayer={true}
                className="max-w-none"
              />
              <HighlightLayer highlights={currentPageHighlights} />
            </div>
          </Document>
        )}
      </div>

      {/* Floating Citation Match Bar */}
      {highlights.length > 0 && (
        <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-20 flex items-center gap-2 px-3 py-1.5 rounded-full border border-accent/35 bg-panel/95 backdrop-blur-md shadow-popover text-[11px]">
          <span className="font-mono font-semibold text-accent">
            {highlights[0].label || "Evidence"} &bull; Page {highlights[0].page}
          </span>
          {highlights[0].page !== pageNumber && (
            <button
              type="button"
              onClick={() => goToPage(highlights[0].page)}
              className="px-2 py-0.5 rounded-full bg-accent text-white font-medium hover:opacity-90"
            >
              Jump back
            </button>
          )}
          {onClearHighlights && (
            <button
              type="button"
              onClick={onClearHighlights}
              className="p-0.5 rounded-full text-ink-muted hover:text-ink-primary hover:bg-elevated"
              title="Clear evidence highlights"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      )}
    </div>
  );
}
