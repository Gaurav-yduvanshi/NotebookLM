"use client";

import React, { useState } from "react";

export interface BoundingBoxHighlight {
  id?: string;
  page: number;
  rect: [number, number, number, number]; // [x0, y0, x1, y1] normalized in [0, 1]
  color?: string;
  label?: string;
  quote?: string;
  active?: boolean;
}

interface HighlightLayerProps {
  highlights: BoundingBoxHighlight[];
  activeHighlightId?: string | null;
  onSelectHighlight?: (highlight: BoundingBoxHighlight) => void;
}

export function HighlightLayer({
  highlights,
  activeHighlightId,
  onSelectHighlight,
}: HighlightLayerProps) {
  const [hoveredId, setHoveredId] = useState<string | null>(null);

  if (!highlights || highlights.length === 0) {
    return null;
  }

  return (
    <div
      className="absolute inset-0 pointer-events-none z-10"
      style={{ width: "100%", height: "100%" }}
    >
      {highlights.map((hl, idx) => {
        const id = hl.id || `hl-${idx}`;
        const isActive = hl.active || id === activeHighlightId;
        const isHovered = id === hoveredId;

        const [x0, y0, x1, y1] = hl.rect;
        const left = `${Math.max(0, Math.min(100, x0 * 100))}%`;
        const top = `${Math.max(0, Math.min(100, y0 * 100))}%`;
        const width = `${Math.max(0, Math.min(100, (x1 - x0) * 100))}%`;
        const height = `${Math.max(0, Math.min(100, (y1 - y0) * 100))}%`;

        return (
          <div
            key={id}
            onMouseEnter={() => setHoveredId(id)}
            onMouseLeave={() => setHoveredId(null)}
            onClick={() => onSelectHighlight?.(hl)}
            className={`absolute rounded transition-all pointer-events-auto cursor-pointer ${
              isActive
                ? "border-2 border-blue-400 bg-blue-500/30 ring-2 ring-blue-400/40 animate-pulse shadow-lg"
                : "border border-amber-400/70 bg-amber-400/20 hover:border-blue-400 hover:bg-blue-400/25"
            }`}
            style={{
              left,
              top,
              width,
              height,
              boxShadow: isActive
                ? "0 0 16px rgba(59, 130, 246, 0.6), inset 0 0 8px rgba(59, 130, 246, 0.3)"
                : undefined,
            }}
          >
            {/* ── Citation Label Badge Tag ──────────────────────────────────── */}
            {hl.label && (
              <span
                className={`absolute -top-4 left-0 text-[10px] font-mono font-bold px-1.5 py-0.2 rounded shadow-md select-none transition-colors ${
                  isActive
                    ? "bg-blue-600 text-white ring-1 ring-blue-300"
                    : "bg-amber-600 text-white"
                }`}
              >
                {hl.label}
              </span>
            )}

            {/* ── Tooltip Quote Preview on Hover ────────────────────────────── */}
            {(isHovered || isActive) && hl.quote && (
              <div
                className="absolute left-1/2 -bottom-2 transform -translate-x-1/2 translate-y-full z-30 pointer-events-none w-64 max-w-xs bg-slate-900/95 border border-slate-700/80 rounded-lg p-2.5 shadow-2xl backdrop-blur-sm text-left"
              >
                <div className="flex items-center space-x-1.5 mb-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-blue-400 animate-ping" />
                  <span className="text-[10px] font-mono font-semibold text-blue-300">
                    Source Evidence {hl.label ? `[${hl.label}]` : ""} &bull; Page {hl.page}
                  </span>
                </div>
                <p className="text-[11px] text-slate-200 line-clamp-3 leading-relaxed font-sans">
                  &ldquo;{hl.quote}&rdquo;
                </p>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
