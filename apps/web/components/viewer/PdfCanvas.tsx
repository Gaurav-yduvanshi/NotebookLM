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
  Maximize2,
  Loader2,
  AlertCircle,
  FileText,
} from "lucide-react";

// Configure pdfjs worker to local public path with unpkg fallback
if (typeof window !== "undefined" && !pdfjs.GlobalWorkerOptions.workerSrc) {
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
}

export interface BoundingBoxHighlight {
  id?: string;
  page: number;
  rect: [number, number, number, number]; // [x0, y0, x1, y1] in normalized [0, 1] visual space
  color?: string; // Tailwind color or hex
  label?: string;
}

interface PdfCanvasProps {
  fileUrl: string | null;
  highlights?: BoundingBoxHighlight[];
  initialPage?: number;
  onPageChange?: (page: number, total: number) => void;
  className?: string;
}

export function PdfCanvas({
  fileUrl,
  highlights = [],
  initialPage = 1,
  onPageChange,
  className = "",
}: PdfCanvasProps) {
  const [numPages, setNumPages] = useState<number | null>(null);
  const [pageNumber, setPageNumber] = useState<number>(initialPage);
  const [scale, setScale] = useState<number>(1.0);
  const [rotation, setRotation] = useState<number>(0);
  const [containerWidth, setContainerWidth] = useState<number>(600);
  const [loadError, setLoadError] = useState<string | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);

  // Responsive container width tracking
  useEffect(() => {
    const updateWidth = () => {
      if (containerRef.current) {
        // Leave room for padding
        const newWidth = Math.max(300, containerRef.current.clientWidth - 48);
        setContainerWidth(newWidth);
      }
    };

    updateWidth();
    window.addEventListener("resize", updateWidth);
    return () => window.removeEventListener("resize", updateWidth);
  }, []);

  // Update page when initialPage prop changes
  useEffect(() => {
    if (initialPage && (!numPages || (initialPage >= 1 && initialPage <= numPages))) {
      setPageNumber(initialPage);
    }
  }, [initialPage, numPages]);

  const onDocumentLoadSuccess = ({ numPages }: { numPages: number }) => {
    setNumPages(numPages);
    setLoadError(null);
    const validPage = Math.min(Math.max(1, pageNumber), numPages);
    setPageNumber(validPage);
    if (onPageChange) {
      onPageChange(validPage, numPages);
    }
  };

  const onDocumentLoadError = (error: Error) => {
    console.error("PDF load error:", error);
    setLoadError(error.message || "Failed to load PDF document");
  };

  const handlePrevPage = () => {
    if (pageNumber > 1) {
      const newPage = pageNumber - 1;
      setPageNumber(newPage);
      if (onPageChange && numPages) onPageChange(newPage, numPages);
    }
  };

  const handleNextPage = () => {
    if (numPages && pageNumber < numPages) {
      const newPage = pageNumber + 1;
      setPageNumber(newPage);
      if (onPageChange && numPages) onPageChange(newPage, numPages);
    }
  };

  const handleZoomIn = () => {
    setScale((prev) => Math.min(prev + 0.15, 2.5));
  };

  const handleZoomOut = () => {
    setScale((prev) => Math.max(prev - 0.15, 0.5));
  };

  const handleResetZoom = () => {
    setScale(1.0);
  };

  const handleRotate = () => {
    setRotation((prev) => (prev + 90) % 360);
  };

  // Filter highlights applicable to the current page
  const currentPageHighlights = highlights.filter((h) => h.page === pageNumber);

  if (!fileUrl) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-500">
        <FileText className="w-8 h-8 text-slate-600 mb-2 opacity-40" />
        <p className="text-xs font-medium text-slate-400">No document URL provided</p>
        <p className="text-[11px] text-slate-500 mt-1 max-w-[200px]">
          Select or upload a PDF document to begin previewing.
        </p>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className={`h-full flex flex-col bg-[#0b0d14] rounded-xl overflow-hidden border border-white/[0.08] ${className}`}
    >
      {/* ── PDF Controls Toolbar ────────────────────────────────────────────── */}
      <div className="h-11 px-3 bg-[#11131c] border-b border-white/[0.08] flex items-center justify-between text-xs text-slate-300 select-none flex-shrink-0">
        {/* Page navigation */}
        <div className="flex items-center space-x-1.5">
          <button
            onClick={handlePrevPage}
            disabled={pageNumber <= 1}
            className="p-1 rounded hover:bg-white/[0.06] disabled:opacity-30 disabled:hover:bg-transparent transition-colors"
            title="Previous Page"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <div className="flex items-center space-x-1 font-mono text-[11px]">
            <span>{pageNumber}</span>
            <span className="text-slate-500">/</span>
            <span>{numPages || "–"}</span>
          </div>
          <button
            onClick={handleNextPage}
            disabled={!numPages || pageNumber >= numPages}
            className="p-1 rounded hover:bg-white/[0.06] disabled:opacity-30 disabled:hover:bg-transparent transition-colors"
            title="Next Page"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>

        {/* Zoom & View Controls */}
        <div className="flex items-center space-x-1">
          <button
            onClick={handleZoomOut}
            className="p-1 rounded hover:bg-white/[0.06] transition-colors"
            title="Zoom Out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <button
            onClick={handleResetZoom}
            className="px-1.5 py-0.5 rounded text-[11px] font-mono hover:bg-white/[0.06] text-slate-400 hover:text-slate-200 transition-colors"
            title="Reset Zoom (100%)"
          >
            {Math.round(scale * 100)}%
          </button>
          <button
            onClick={handleZoomIn}
            className="p-1 rounded hover:bg-white/[0.06] transition-colors"
            title="Zoom In"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>

          <div className="h-3 w-px bg-white/[0.1] mx-1" />

          <button
            onClick={handleRotate}
            className="p-1 rounded hover:bg-white/[0.06] transition-colors"
            title="Rotate 90° Clockwise"
          >
            <RotateCw className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* ── Document Viewport & Canvas Area ─────────────────────────────────── */}
      <div className="flex-1 overflow-auto p-4 flex justify-center items-start relative bg-[#090a0f]/90">
        {loadError ? (
          <div className="my-auto flex flex-col items-center justify-center text-center p-6 max-w-sm">
            <AlertCircle className="w-8 h-8 text-rose-400 mb-2 opacity-80" />
            <p className="text-xs font-semibold text-rose-300">Failed to render PDF</p>
            <p className="text-[11px] text-slate-400 mt-1">{loadError}</p>
          </div>
        ) : (
          <Document
            file={fileUrl}
            onLoadSuccess={onDocumentLoadSuccess}
            onLoadError={onDocumentLoadError}
            loading={
              <div className="my-24 flex flex-col items-center justify-center space-y-2 text-slate-400">
                <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
                <span className="text-xs">Rendering document pages...</span>
              </div>
            }
            className="flex flex-col items-center"
          >
            <div className="relative shadow-2xl rounded overflow-hidden border border-white/[0.06] bg-white">
              <Page
                pageNumber={pageNumber}
                width={containerWidth * scale}
                rotate={rotation}
                renderTextLayer={true}
                renderAnnotationLayer={true}
                className="max-w-none"
              />

              {/* ── Normalized Bounding Box Highlight Overlay Layer ───────────── */}
              {currentPageHighlights.length > 0 && (
                <div
                  className="absolute inset-0 pointer-events-none z-10"
                  style={{ width: "100%", height: "100%" }}
                >
                  {currentPageHighlights.map((hl, idx) => {
                    const [x0, y0, x1, y1] = hl.rect;
                    const left = `${Math.max(0, Math.min(100, x0 * 100))}%`;
                    const top = `${Math.max(0, Math.min(100, y0 * 100))}%`;
                    const width = `${Math.max(0, Math.min(100, (x1 - x0) * 100))}%`;
                    const height = `${Math.max(0, Math.min(100, (y1 - y0) * 100))}%`;

                    return (
                      <div
                        key={hl.id || `hl-${idx}`}
                        className="absolute rounded border border-blue-400/80 bg-blue-500/25 transition-all animate-pulse"
                        style={{
                          left,
                          top,
                          width,
                          height,
                          boxShadow: "0 0 10px rgba(59, 130, 246, 0.4)",
                        }}
                      >
                        {hl.label && (
                          <span className="absolute -top-4 left-0 text-[9px] font-mono font-semibold bg-blue-600 text-white px-1 rounded shadow">
                            {hl.label}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </Document>
        )}
      </div>
    </div>
  );
}

