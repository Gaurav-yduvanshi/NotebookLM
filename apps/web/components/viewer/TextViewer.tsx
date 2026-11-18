"use client";

import React, { useState, useEffect, useRef, useMemo } from "react";
import {
  Search,
  ChevronUp,
  ChevronDown,
  Copy,
  Check,
  Type,
  FileText,
  Loader2,
  AlertCircle,
  ExternalLink,
  BookOpen,
  Hash,
} from "lucide-react";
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

  // Search & Font controls
  const [searchQuery, setSearchQuery] = useState("");
  const [fontSize, setFontSize] = useState<"sm" | "base" | "lg">("base");
  const [copied, setCopied] = useState(false);

  // Active highlight tracking
  const activeHighlight = highlights.find((h) => h.active) || highlights[0];
  const activeHighlightRef = useRef<HTMLSpanElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  // Fetch content from API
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
          console.error("Failed to load source content:", err);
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

  // Auto-scroll active highlight into view
  useEffect(() => {
    if (activeHighlightRef.current) {
      activeHighlightRef.current.scrollIntoView({
        behavior: "smooth",
        block: "center",
      });
    }
  }, [activeHighlight, content]);

  // Copy document text
  const handleCopy = async () => {
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (e) {
      console.error("Failed to copy:", e);
    }
  };

  // Document metrics
  const metrics = useMemo(() => {
    if (!content) return { words: 0, chars: 0, readingTimeMin: 0 };
    const words = content.trim().split(/\s+/).filter(Boolean).length;
    const chars = content.length;
    const readingTimeMin = Math.max(1, Math.ceil(words / 200));
    return { words, chars, readingTimeMin };
  }, [content]);

  // Break text into segments with character span highlights
  const renderedSegments = useMemo(() => {
    if (!content) return [];
    if (!highlights || highlights.length === 0) {
      return [{ text: content, highlight: null, isMatch: false }];
    }

    // Sort valid highlights by char_start
    const validHighlights = highlights
      .filter((h) => {
        if (h.char_start >= 0 && h.char_end > h.char_start) {
          return true;
        }
        // Fallback: locate by quote string
        if (h.quote && content.includes(h.quote)) {
          return true;
        }
        return false;
      })
      .map((h) => {
        if (h.char_start >= 0 && h.char_end > h.char_start) {
          return {
            ...h,
            start: Math.min(h.char_start, content.length),
            end: Math.min(h.char_end, content.length),
          };
        }
        const idx = content.indexOf(h.quote!);
        return {
          ...h,
          start: idx,
          end: idx + h.quote!.length,
        };
      })
      .sort((a, b) => a.start - b.start);

    if (validHighlights.length === 0) {
      return [{ text: content, highlight: null, isMatch: false }];
    }

    const segments: Array<{
      text: string;
      highlight: (typeof validHighlights)[0] | null;
      isMatch: boolean;
    }> = [];

    let cursor = 0;
    for (const hl of validHighlights) {
      if (hl.start > cursor) {
        segments.push({
          text: content.slice(cursor, hl.start),
          highlight: null,
          isMatch: false,
        });
      }
      const actualStart = Math.max(cursor, hl.start);
      if (hl.end > actualStart) {
        segments.push({
          text: content.slice(actualStart, hl.end),
          highlight: hl,
          isMatch: true,
        });
        cursor = hl.end;
      }
    }

    if (cursor < content.length) {
      segments.push({
        text: content.slice(cursor),
        highlight: null,
        isMatch: false,
      });
    }

    return segments;
  }, [content, highlights]);

  const fontSizeClass = {
    sm: "text-xs leading-relaxed",
    base: "text-sm leading-relaxed",
    lg: "text-base leading-loose",
  }[fontSize];

  if (loading) {
    return (
      <div className="h-full flex flex-col items-center justify-center space-y-2 text-slate-400">
        <Loader2 className="w-6 h-6 animate-spin text-blue-400" />
        <span className="text-xs">Loading document text...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-400">
        <AlertCircle className="w-8 h-8 text-rose-400 mb-2 opacity-80" />
        <p className="text-xs font-semibold text-rose-300">Unable to load document</p>
        <p className="text-[11px] text-slate-500 mt-1">{error}</p>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      className={`h-full flex flex-col bg-[#0b0d14] rounded-xl overflow-hidden border border-white/[0.08] ${className}`}
    >
      {/* ── Text Controls Toolbar ────────────────────────────────────────── */}
      <div className="h-11 px-3 bg-[#11131c] border-b border-white/[0.08] flex items-center justify-between text-xs text-slate-300 select-none flex-shrink-0">
        {/* Document metadata info */}
        <div className="flex items-center space-x-2 text-[11px] text-slate-400">
          <span className="font-mono">{metrics.words.toLocaleString()} words</span>
          <span className="text-slate-600">&bull;</span>
          <span>~{metrics.readingTimeMin} min read</span>
          {highlights.length > 0 && (
            <>
              <span className="text-slate-600">&bull;</span>
              <span className="text-blue-400 font-medium">
                {highlights.length} cited span{highlights.length > 1 ? "s" : ""}
              </span>
            </>
          )}
        </div>

        {/* View Controls: font size, copy */}
        <div className="flex items-center space-x-1">
          {/* Font size toggle */}
          <button
            onClick={() => {
              setFontSize((prev) =>
                prev === "sm" ? "base" : prev === "base" ? "lg" : "sm"
              );
            }}
            className="px-2 py-1 rounded hover:bg-white/[0.06] text-slate-400 hover:text-slate-200 transition-colors flex items-center space-x-1 text-[11px] font-mono"
            title="Toggle Font Size"
          >
            <Type className="w-3.5 h-3.5" />
            <span className="uppercase text-[10px]">{fontSize}</span>
          </button>

          <div className="h-3 w-px bg-white/[0.1] mx-1" />

          {/* Copy content button */}
          <button
            onClick={handleCopy}
            className="p-1.5 rounded hover:bg-white/[0.06] text-slate-400 hover:text-slate-200 transition-colors"
            title="Copy document text"
          >
            {copied ? (
              <Check className="w-3.5 h-3.5 text-emerald-400" />
            ) : (
              <Copy className="w-3.5 h-3.5" />
            )}
          </button>
        </div>
      </div>

      {/* ── Document Text Content Viewport ─────────────────────────────────── */}
      <div className="flex-1 overflow-auto p-6 relative bg-[#090a0f]/90 font-sans">
        {content ? (
          <div className={`max-w-3xl mx-auto text-slate-300 ${fontSizeClass} whitespace-pre-wrap`}>
            {renderedSegments.map((seg, idx) => {
              if (!seg.isMatch || !seg.highlight) {
                return <span key={idx}>{seg.text}</span>;
              }

              const hl = seg.highlight;
              const isActive = hl.active || hl === activeHighlight;

              return (
                <mark
                  key={idx}
                  ref={isActive ? activeHighlightRef : undefined}
                  className={`relative rounded px-1.5 py-0.5 font-medium transition-all inline cursor-pointer ${
                    isActive
                      ? "bg-blue-500/30 text-blue-100 border border-blue-400/80 shadow-[0_0_12px_rgba(59,130,246,0.5)] ring-1 ring-blue-400/50 animate-pulse"
                      : "bg-amber-400/20 text-amber-100 border border-amber-400/50 hover:bg-blue-500/20 hover:border-blue-400"
                  }`}
                  style={{ color: "inherit" }}
                >
                  {/* Citation Label Tag */}
                  {hl.label && (
                    <span
                      className={`inline-block mr-1 text-[10px] font-mono font-bold px-1 py-0.2 rounded select-none ${
                        isActive
                          ? "bg-blue-600 text-white"
                          : "bg-amber-600 text-white"
                      }`}
                    >
                      {hl.label}
                    </span>
                  )}
                  {seg.text}
                </mark>
              );
            })}
          </div>
        ) : (
          <div className="h-full flex flex-col items-center justify-center text-center p-6 text-slate-500">
            <FileText className="w-8 h-8 text-slate-600 mb-2 opacity-40" />
            <p className="text-xs font-medium text-slate-400">No content available</p>
            <p className="text-[11px] text-slate-500 mt-1 max-w-[200px]">
              This document does not contain text or is currently being ingested.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
