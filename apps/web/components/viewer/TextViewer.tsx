"use client";

import React, { useState, useEffect, useRef, useMemo } from "react";
import {
  Copy,
  Check,
  Type,
  FileText,
  Loader2,
  AlertCircle,
  Search,
} from "lucide-react";
import { toast } from "sonner";
import { Source, TextHighlight } from "../../lib/types";
import { api } from "../../lib/api";

interface TextViewerProps {
  source: Source;
  highlights?: TextHighlight[];
  className?: string;
}

export function TextViewer({
  source,
  highlights = [],
  className = "",
}: TextViewerProps) {
  const [content, setContent] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [fontSize, setFontSize] = useState<"sm" | "base" | "lg">("base");
  const [copied, setCopied] = useState(false);

  const activeHighlight = highlights.find((h) => h.active) || highlights[0];
  const activeHighlightRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    let isCancelled = false;

    async function loadContent() {
      setLoading(true);
      setError(null);
      try {
        const res = await api.getSourceContent(source.id);
        if (!isCancelled) {
          setContent(res.content || "");
        }
      } catch (err: any) {
        if (!isCancelled) {
          setError(err.message || "Failed to load document content");
        }
      } finally {
        if (!isCancelled) {
          setLoading(false);
        }
      }
    }

    loadContent();

    return () => {
      isCancelled = true;
    };
  }, [source.id]);

  useEffect(() => {
    if (activeHighlightRef.current) {
      activeHighlightRef.current.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
    }
  }, [activeHighlight, content]);

  const handleCopy = async () => {
    if (!content) return;
    await navigator.clipboard.writeText(content);
    setCopied(true);
    toast.success("Source text copied");
    setTimeout(() => setCopied(false), 1800);
  };

  const metrics = useMemo(() => {
    if (!content) return { words: 0, readingTimeMin: 0 };
    const words = content.trim().split(/\s+/).filter(Boolean).length;
    return { words, readingTimeMin: Math.max(1, Math.ceil(words / 200)) };
  }, [content]);

  const renderedSegments = useMemo(() => {
    if (!content) return [];
    const spans: Array<{
      start: number;
      end: number;
      highlight: TextHighlight | null;
      isSearch: boolean;
    }> = [];

    for (const h of highlights || []) {
      if (h.char_start >= 0 && h.char_end > h.char_start) {
        spans.push({
          start: Math.min(h.char_start, content.length),
          end: Math.min(h.char_end, content.length),
          highlight: h,
          isSearch: false,
        });
      } else if (h.quote && content.includes(h.quote)) {
        const idx = content.indexOf(h.quote);
        spans.push({
          start: idx,
          end: idx + h.quote.length,
          highlight: h,
          isSearch: false,
        });
      }
    }

    const q = searchQuery.trim();
    if (q.length >= 2) {
      const lowerContent = content.toLowerCase();
      const lowerQ = q.toLowerCase();
      let from = 0;
      while (from < lowerContent.length) {
        const idx = lowerContent.indexOf(lowerQ, from);
        if (idx === -1) break;
        spans.push({
          start: idx,
          end: idx + q.length,
          highlight: null,
          isSearch: true,
        });
        from = idx + q.length;
      }
    }

    if (spans.length === 0) {
      return [{ text: content, highlight: null, isSearch: false }];
    }

    spans.sort((a, b) => a.start - b.start);
    const segments: Array<{
      text: string;
      highlight: TextHighlight | null;
      isSearch: boolean;
    }> = [];
    let cursor = 0;

    for (const sp of spans) {
      if (sp.start > cursor) {
        segments.push({
          text: content.slice(cursor, sp.start),
          highlight: null,
          isSearch: false,
        });
      }
      const actualStart = Math.max(cursor, sp.start);
      if (sp.end > actualStart) {
        segments.push({
          text: content.slice(actualStart, sp.end),
          highlight: sp.highlight,
          isSearch: sp.isSearch,
        });
        cursor = sp.end;
      }
    }

    if (cursor < content.length) {
      segments.push({
        text: content.slice(cursor),
        highlight: null,
        isSearch: false,
      });
    }

    return segments;
  }, [content, highlights, searchQuery]);

  const fontSizeClass = {
    sm: "text-xs leading-relaxed",
    base: "text-sm leading-[1.7]",
    lg: "text-base leading-[1.75]",
  }[fontSize];

  if (loading) {
    return (
      <div className="h-full flex flex-col items-center justify-center space-y-2 text-ink-muted">
        <Loader2 className="w-6 h-6 animate-spin text-accent" />
        <span className="text-xs">Loading document text...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-ink-secondary">
        <AlertCircle className="w-8 h-8 text-rose-500 mb-2" />
        <p className="text-xs font-semibold text-rose-500">Unable to load document</p>
        <p className="text-[11px] text-ink-muted mt-1">{error}</p>
      </div>
    );
  }

  return (
    <div
      className={`h-full flex flex-col bg-panel rounded-xl overflow-hidden border border-hairline ${className}`}
    >
      {/* Toolbar */}
      <div className="h-11 px-3 bg-elevated/70 border-b border-hairline flex items-center justify-between gap-2 text-xs text-ink-secondary select-none flex-shrink-0">
        <div className="flex items-center space-x-2 text-[11px] text-ink-muted whitespace-nowrap">
          <span className="font-mono">{metrics.words.toLocaleString()} words</span>
          <span>&bull;</span>
          <span>~{metrics.readingTimeMin}m</span>
        </div>

        <div className="flex items-center space-x-1.5">
          <div className="relative w-32 sm:w-44">
            <Search className="w-3 h-3 text-ink-muted absolute left-2 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder="Find..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full h-7 rounded-md border border-hairline bg-canvas pl-6 pr-2 text-[11px] text-ink-primary placeholder:text-ink-muted outline-none focus:border-accent"
            />
          </div>

          <button
            type="button"
            onClick={() =>
              setFontSize((prev) =>
                prev === "sm" ? "base" : prev === "base" ? "lg" : "sm"
              )
            }
            className="px-2 py-1 rounded-md hover:bg-subtle text-ink-secondary hover:text-ink-primary transition-colors flex items-center space-x-1 text-[11px] font-mono"
            title="Toggle Font Size"
          >
            <Type className="w-3.5 h-3.5" />
            <span className="uppercase text-[10px]">{fontSize}</span>
          </button>

          <button
            type="button"
            onClick={handleCopy}
            className="p-1.5 rounded-md hover:bg-subtle text-ink-secondary hover:text-ink-primary transition-colors"
            title="Copy document text"
          >
            {copied ? (
              <Check className="w-3.5 h-3.5 text-emerald-500" />
            ) : (
              <Copy className="w-3.5 h-3.5" />
            )}
          </button>
        </div>
      </div>

      {/* Document Text Viewport */}
      <div className="flex-1 overflow-auto p-5 sm:p-6 bg-canvas/55">
        {content ? (
          <div className={`max-w-[68ch] mx-auto text-ink-primary ${fontSizeClass} whitespace-pre-wrap`}>
            {renderedSegments.map((seg, idx) => {
              if (seg.highlight) {
                const hl = seg.highlight;
                const isActive = hl.active || hl === activeHighlight;
                return (
                  <mark
                    key={idx}
                    ref={isActive ? activeHighlightRef : undefined}
                    className={`rounded px-1.5 py-0.5 font-medium inline cursor-pointer ${
                      isActive
                        ? "bg-accent/25 text-ink-primary border border-accent ring-1 ring-accent/40"
                        : "bg-amber-500/20 text-ink-primary border border-amber-500/40"
                    }`}
                  >
                    {hl.label && (
                      <span
                        className={`inline-block mr-1 text-[10px] font-mono font-bold px-1 rounded select-none text-white ${
                          isActive ? "bg-accent" : "bg-amber-600"
                        }`}
                      >
                        {hl.label}
                      </span>
                    )}
                    {seg.text}
                  </mark>
                );
              }
              if (seg.isSearch) {
                return (
                  <mark
                    key={idx}
                    className="rounded px-0.5 bg-amber-400/35 text-ink-primary"
                  >
                    {seg.text}
                  </mark>
                );
              }
              return <span key={idx}>{seg.text}</span>;
            })}
          </div>
        ) : (
          <div className="h-full flex flex-col items-center justify-center text-center p-6 text-ink-muted">
            <FileText className="w-8 h-8 mb-2 opacity-40" />
            <p className="text-xs font-medium text-ink-secondary">No content available</p>
            <p className="text-[11px] text-ink-muted mt-1 max-w-[200px]">
              This document contains no extracted text yet.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
