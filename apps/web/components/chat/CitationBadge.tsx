"use client";

import React from "react";
import { Citation } from "../../lib/types";

export type CitationStatus = "verified" | "unverified" | "pending";

interface CitationBadgeProps {
  marker: number;
  citations: Citation[];
  onCitationClick: (citation: Citation, markerNum: number) => void;
}

export const CitationBadge: React.FC<CitationBadgeProps> = ({
  marker,
  citations,
  onCitationClick,
}) => {
  const cite = citations.find((c) => c.marker === marker);

  // 1. Pending state: citation marker rendered in text, but SSE verification metadata has not arrived yet
  if (!cite) {
    return (
      <span
        className="relative inline-block mx-0.5 align-baseline select-none"
        title={`Citation [${marker}] (Verifying...)`}
      >
        <span className="inline-flex items-center px-1.5 py-0.2 rounded font-mono text-[10px] font-medium bg-slate-800/40 text-slate-400 border border-slate-700/50 cursor-default animate-pulse">
          [{marker}]
        </span>
      </span>
    );
  }

  // 2. Verified vs. Unverified states
  const isVerified = cite.verified !== false;
  const status: CitationStatus = isVerified ? "verified" : "unverified";

  return (
    <span className="relative inline-block group mx-0.5 align-baseline select-none">
      <button
        type="button"
        onClick={() => onCitationClick(cite, marker)}
        className={`inline-flex items-center px-1.5 py-0.2 rounded font-mono text-[10px] font-bold transition-all shadow-sm ${
          status === "unverified"
            ? "bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 hover:border-amber-400 cursor-pointer"
            : "bg-blue-500/20 hover:bg-blue-500/30 text-blue-300 border border-blue-500/40 hover:border-blue-400 cursor-pointer"
        }`}
        title={
          status === "unverified"
            ? cite.reason || "Low empirical support"
            : `View source evidence [${marker}]`
        }
      >
        [{marker}]
      </button>

      {/* Tooltip on hover */}
      <span className="pointer-events-none absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 hidden group-hover:flex flex-col z-30 w-64 p-2.5 rounded-lg bg-slate-900 border border-white/10 shadow-2xl text-[11px] font-sans text-slate-200">
        <span className="font-mono text-[10px] font-semibold text-blue-400 mb-1">
          {status === "unverified" ? "⚠️ Low Support Warning" : `Evidence Block [${marker}]`}
          {cite.page ? ` • Page ${cite.page}` : ""}
        </span>
        {cite.quote ? (
          <span className="line-clamp-3 text-slate-300 italic text-[10px] leading-tight">
            &ldquo;{cite.quote}&rdquo;
          </span>
        ) : status === "unverified" ? (
          <span className="text-amber-300 text-[10px]">
            {cite.reason || "Claim confidence is below threshold"}
          </span>
        ) : (
          <span className="text-slate-400 text-[10px]">
            Click to view highlighted passage in source viewer
          </span>
        )}
      </span>
    </span>
  );
};
