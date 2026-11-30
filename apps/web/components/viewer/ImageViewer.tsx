"use client";

import React, { useEffect, useState } from "react";
import {
  ZoomIn,
  ZoomOut,
  RotateCw,
  Maximize2,
  Loader2,
  AlertCircle,
  Image as ImageIcon,
  FileText,
  X,
} from "lucide-react";
import { Source } from "../../lib/types";
import { HighlightLayer, type BoundingBoxHighlight } from "./HighlightLayer";
import { TextViewer } from "./TextViewer";

interface ImageViewerProps {
  source: Source;
  fileUrl: string | null;
  loadingUrl: boolean;
  error: string | null;
  highlights?: BoundingBoxHighlight[];
  onClearHighlights?: () => void;
}

type ImageViewTab = "visual" | "ocr";

export function ImageViewer({
  source,
  fileUrl,
  loadingUrl,
  error,
  highlights = [],
  onClearHighlights,
}: ImageViewerProps) {
  const [tab, setTab] = useState<ImageViewTab>("visual");
  const [scale, setScale] = useState<number>(1.0);
  const [rotation, setRotation] = useState<number>(0);
  const [naturalDims, setNaturalDims] = useState<{ width: number; height: number } | null>(() => {
    const w = Number(source.meta?.width);
    const h = Number(source.meta?.height);
    return w > 0 && h > 0 ? { width: w, height: h } : null;
  });

  useEffect(() => {
    setScale(1.0);
    setRotation(0);
    const w = Number(source.meta?.width);
    const h = Number(source.meta?.height);
    setNaturalDims(w > 0 && h > 0 ? { width: w, height: h } : null);
  }, [source.id, source.meta?.width, source.meta?.height]);

  useEffect(() => {
    if (highlights.length > 0) {
      setTab("visual");
    }
  }, [highlights]);

  return (
    <div className="h-full flex flex-col bg-canvas rounded-xl border border-hairline overflow-hidden relative">
      {/* Toolbar */}
      <div className="flex items-center justify-between gap-2 px-3 py-2 border-b border-hairline bg-panel flex-shrink-0 text-xs">
        <div className="flex items-center p-0.5 rounded-lg bg-elevated border border-hairline">
          <button
            type="button"
            onClick={() => setTab("visual")}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors ${
              tab === "visual"
                ? "bg-panel text-ink-primary shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <ImageIcon className="w-3 h-3 text-amber-500" />
            <span>Image</span>
          </button>
          <button
            type="button"
            onClick={() => setTab("ocr")}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors ${
              tab === "ocr"
                ? "bg-panel text-ink-primary shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <FileText className="w-3 h-3 text-accent" />
            <span>Extracted Text</span>
          </button>
        </div>

        {tab === "visual" && (
          <div className="flex items-center space-x-1">
            {naturalDims && (
              <span className="hidden sm:inline-block mr-1.5 text-[10px] font-mono px-1.5 py-0.5 rounded bg-elevated border border-hairline text-ink-muted">
                {naturalDims.width} &times; {naturalDims.height}
              </span>
            )}
            <button
              type="button"
              onClick={() => setScale((prev) => Math.max(0.5, Number((prev - 0.2).toFixed(2))))}
              className="p-1.5 rounded-lg hover:bg-subtle transition-colors"
              title="Zoom Out"
            >
              <ZoomOut className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setScale(1.0)}
              className="px-1.5 py-0.5 rounded-md text-[11px] font-mono hover:bg-subtle text-ink-secondary hover:text-ink-primary transition-colors inline-flex items-center gap-1"
              title="Reset Zoom (100%)"
            >
              <Maximize2 className="w-3 h-3" />
              <span>{Math.round(scale * 100)}%</span>
            </button>
            <button
              type="button"
              onClick={() => setScale((prev) => Math.min(3.0, Number((prev + 0.2).toFixed(2))))}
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
        )}
      </div>

      {/* Body */}
      {tab === "ocr" ? (
        <div className="flex-1 min-h-0 overflow-hidden">
          <TextViewer source={source} />
        </div>
      ) : (
        <div className="flex-1 overflow-auto p-4 flex items-center justify-center bg-elevated/45">
          {loadingUrl ? (
            <div className="flex flex-col items-center justify-center space-y-2 text-ink-muted">
              <Loader2 className="w-6 h-6 animate-spin text-accent" />
              <span className="text-xs">Loading image preview...</span>
            </div>
          ) : error || !fileUrl ? (
            <div className="flex flex-col items-center justify-center text-center p-6 max-w-sm">
              <AlertCircle className="w-8 h-8 text-rose-500 mb-2" />
              <p className="text-xs font-semibold text-rose-500">Unable to load image</p>
              <p className="text-[11px] text-ink-muted mt-1">
                {error || "Image view URL is unavailable."}
              </p>
            </div>
          ) : (
            <div
              className="relative inline-block shadow-panel rounded-lg border border-hairline bg-white overflow-hidden transition-transform duration-150"
              style={{
                transform: `scale(${scale}) rotate(${rotation}deg)`,
                transformOrigin: "center center",
              }}
            >
              <img
                src={fileUrl}
                alt={source.title}
                onLoad={(e) => {
                  const target = e.currentTarget;
                  if (target.naturalWidth > 0 && target.naturalHeight > 0) {
                    setNaturalDims({
                      width: target.naturalWidth,
                      height: target.naturalHeight,
                    });
                  }
                }}
                className="max-w-full max-h-[68vh] object-contain block select-none"
              />
              {highlights.length > 0 && <HighlightLayer highlights={highlights} />}
            </div>
          )}
        </div>
      )}

      {/* Floating Citation Match Bar */}
      {tab === "visual" && highlights.length > 0 && (
        <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-20 flex items-center gap-2 px-3 py-1.5 rounded-full border border-accent/35 bg-panel/95 backdrop-blur-md shadow-popover text-[11px]">
          <span className="font-mono font-semibold text-accent">
            {highlights[0].label || "Evidence"} &bull; Image Region
          </span>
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
