"use client";

import React, { useState } from "react";
import * as Popover from "@radix-ui/react-popover";
import { ArrowUpRight, CheckCircle2, AlertTriangle } from "lucide-react";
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
  const [open, setOpen] = useState(false);
  const cite = citations.find((c) => c.marker === marker);

  if (!cite) {
    return (
      <span
        className="relative inline-block mx-0.5 align-baseline select-none"
        title={`Citation [${marker}] (Verifying...)`}
      >
        <span className="inline-flex items-center px-1.5 py-0.5 rounded-md font-mono text-[11px] font-medium bg-elevated text-ink-muted border border-hairline cursor-default animate-pulse">
          [{marker}]
        </span>
      </span>
    );
  }

  const isVerified = cite.verified !== false;
  const status: CitationStatus = isVerified ? "verified" : "unverified";
  const pageNum = cite.page || cite.locator?.page;
  const confidencePct =
    typeof cite.confidence === "number"
      ? `${Math.round(cite.confidence * 100)}%`
      : null;

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        <button
          type="button"
          onMouseEnter={() => setOpen(true)}
          onMouseLeave={() => setOpen(false)}
          onClick={() => {
            setOpen(false);
            onCitationClick(cite, marker);
          }}
          className={`inline-flex items-center mx-0.5 px-1.5 py-0.5 rounded-md font-mono text-[11px] font-semibold transition-all align-baseline select-none cursor-pointer ${
            status === "unverified"
              ? "bg-amber-500/15 hover:bg-amber-500/25 text-amber-700 dark:text-amber-300 border border-amber-500/35"
              : "bg-accent-soft hover:bg-accent/20 text-accent border border-accent/35"
          }`}
          title={
            status === "unverified"
              ? cite.reason || "Low empirical support"
              : `View source evidence [${marker}]`
          }
        >
          [{marker}]
        </button>
      </Popover.Trigger>

      <Popover.Portal>
        <Popover.Content
          side="top"
          sideOffset={6}
          onMouseEnter={() => setOpen(true)}
          onMouseLeave={() => setOpen(false)}
          className="z-50 w-72 rounded-xl border border-hairline bg-panel p-3.5 shadow-popover text-left space-y-2 focus:outline-none"
        >
          <div className="flex items-center justify-between gap-2 text-[11px]">
            <span
              className={`inline-flex items-center gap-1 font-semibold ${
                status === "unverified"
                  ? "text-amber-600 dark:text-amber-300"
                  : "text-emerald-600 dark:text-emerald-400"
              }`}
            >
              {status === "unverified" ? (
                <AlertTriangle className="w-3 h-3" />
              ) : (
                <CheckCircle2 className="w-3 h-3" />
              )}
              <span>
                {status === "unverified" ? "Low Support" : `Verified [${marker}]`}
              </span>
            </span>
            <div className="flex items-center gap-1.5 font-mono text-[10px] text-ink-muted">
              {cite.locator?.type === "image" ? (
                <span>Image</span>
              ) : pageNum ? (
                <span>Page {pageNum}</span>
              ) : null}
              {confidencePct ? (
                <span className="px-1.5 py-0.5 rounded bg-elevated border border-hairline text-ink-secondary">
                  {confidencePct}
                </span>
              ) : null}
            </div>
          </div>

          {cite.quote ? (
            <p className="text-xs italic text-ink-secondary leading-relaxed line-clamp-4 border-l-2 border-accent/40 pl-2.5">
              &ldquo;{cite.quote}&rdquo;
            </p>
          ) : status === "unverified" ? (
            <p className="text-xs text-amber-600 dark:text-amber-300">
              {cite.reason || "Claim support fell below empirical confidence threshold."}
            </p>
          ) : (
            <p className="text-xs text-ink-muted">
              Verified passage aligned in source document.
            </p>
          )}

          <button
            type="button"
            onClick={() => {
              setOpen(false);
              onCitationClick(cite, marker);
            }}
            className="w-full flex items-center justify-center gap-1 py-1.5 rounded-lg bg-accent-soft hover:bg-accent/20 text-accent text-[11px] font-semibold transition-colors"
          >
            <span>Jump to Source Highlight</span>
            <ArrowUpRight className="w-3 h-3" />
          </button>
          <Popover.Arrow className="fill-panel" />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
};
