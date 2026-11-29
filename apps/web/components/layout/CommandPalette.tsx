"use client";

import React, { useEffect, useState } from "react";
import { Command } from "cmdk";
import {
  FileText,
  Sparkles,
  Plus,
  Search,
  SunMoon,
  Headphones,
  BookOpen,
  FileQuestion,
  Clock,
  MessageSquarePlus,
  PanelLeft,
  PanelRight,
} from "lucide-react";
import { ArtifactKind, Source } from "../../lib/types";

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  sources: Source[];
  onSelectSource: (source: Source) => void;
  onOpenUpload: () => void;
  onGenerateArtifact: (kind: ArtifactKind) => void;
  onNewThread: () => void;
  onToggleLeft: () => void;
  onToggleRight: () => void;
  onToggleTheme: () => void;
}

export function CommandPalette({
  open,
  onOpenChange,
  sources,
  onSelectSource,
  onOpenUpload,
  onGenerateArtifact,
  onNewThread,
  onToggleLeft,
  onToggleRight,
  onToggleTheme,
}: CommandPaletteProps) {
  const [search, setSearch] = useState("");

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        onOpenChange(!open);
      } else if (open && e.key === "Escape") {
        e.preventDefault();
        onOpenChange(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  useEffect(() => {
    if (!open) setSearch("");
  }, [open]);

  if (!open) return null;

  const runAction = (fn: () => void) => {
    onOpenChange(false);
    fn();
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/55 backdrop-blur-sm flex items-start justify-center pt-[14vh] px-4"
      onClick={() => onOpenChange(false)}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-hairline bg-panel shadow-popover overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <Command label="Workspace command palette" className="flex flex-col">
          <div className="flex items-center border-b border-hairline px-3.5">
            <Search className="w-4 h-4 text-ink-muted mr-2.5 flex-shrink-0" />
            <Command.Input
              autoFocus
              value={search}
              onValueChange={setSearch}
              placeholder="Jump to a source, generate Study Guide, or run command..."
              className="w-full py-3.5 text-sm bg-transparent text-ink-primary placeholder:text-ink-muted outline-none"
            />
            <kbd className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-elevated border border-hairline text-ink-muted">
              ESC
            </kbd>
          </div>

          <Command.List className="max-h-80 overflow-y-auto p-2 space-y-2 text-xs">
            <Command.Empty className="py-8 text-center text-ink-muted text-xs">
              No matching commands or sources.
            </Command.Empty>

            <Command.Group heading="Workspace Actions" className="text-[10px] font-semibold uppercase tracking-wider text-ink-muted px-2 py-1">
              <Command.Item
                onSelect={() => runAction(onOpenUpload)}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Add Sources (PDF, Audio, URL, Text)</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(onNewThread)}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <MessageSquarePlus className="w-3.5 h-3.5" />
                <span>Start Fresh Chat Thread</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(onToggleLeft)}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <PanelLeft className="w-3.5 h-3.5" />
                <span>Toggle Sources Sidebar</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(onToggleRight)}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <PanelRight className="w-3.5 h-3.5" />
                <span>Toggle Studio / Source Viewer</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(onToggleTheme)}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <SunMoon className="w-3.5 h-3.5" />
                <span>Switch Light / Dark Theme</span>
              </Command.Item>
            </Command.Group>

            <Command.Group heading="Studio Synthesis" className="text-[10px] font-semibold uppercase tracking-wider text-ink-muted px-2 py-1">
              <Command.Item
                onSelect={() => runAction(() => onGenerateArtifact("study_guide"))}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <BookOpen className="w-3.5 h-3.5 text-emerald-500" />
                <span>Generate Study Guide (Quiz &amp; Flashcards)</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(() => onGenerateArtifact("summary"))}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <Sparkles className="w-3.5 h-3.5 text-cyan-500" />
                <span>Generate Briefing Doc</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(() => onGenerateArtifact("faq"))}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <FileQuestion className="w-3.5 h-3.5 text-amber-500" />
                <span>Generate FAQ Guide</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(() => onGenerateArtifact("timeline"))}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <Clock className="w-3.5 h-3.5 text-rose-500" />
                <span>Generate Chronological Timeline</span>
              </Command.Item>
              <Command.Item
                onSelect={() => runAction(() => onGenerateArtifact("audio"))}
                className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
              >
                <Headphones className="w-3.5 h-3.5 text-violet-500" />
                <span>Generate Two-Host Audio Overview</span>
              </Command.Item>
            </Command.Group>

            {sources.length > 0 && (
              <Command.Group heading="Inspect Source" className="text-[10px] font-semibold uppercase tracking-wider text-ink-muted px-2 py-1">
                {sources.map((src) => (
                  <Command.Item
                    key={src.id}
                    value={`${src.title} ${src.type}`}
                    onSelect={() => runAction(() => onSelectSource(src))}
                    className="flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg text-ink-primary aria-selected:bg-accent-soft aria-selected:text-accent cursor-pointer"
                  >
                    <span className="flex items-center gap-2 min-w-0">
                      <FileText className="w-3.5 h-3.5 text-ink-muted flex-shrink-0" />
                      <span className="truncate">{src.title}</span>
                    </span>
                    <span className="text-[10px] uppercase font-mono text-ink-muted">
                      {src.type}
                    </span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}
          </Command.List>
        </Command>
      </div>
    </div>
  );
}
