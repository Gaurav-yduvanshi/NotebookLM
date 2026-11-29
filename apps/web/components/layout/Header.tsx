"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import * as Dialog from "@radix-ui/react-dialog";
import * as Popover from "@radix-ui/react-popover";
import {
  BookOpen,
  ChevronLeft,
  Edit2,
  Check,
  X,
  Share2,
  HelpCircle,
  Sparkles,
  Loader2,
  Command as CommandIcon,
  BarChart3,
  Copy,
  Download,
  LogOut,
  Keyboard,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "../../lib/api";
import { NotebookUsage } from "../../lib/types";
import { ThemeToggle } from "../ui/ThemeToggle";

interface HeaderProps {
  notebookId: string;
  notebookTitle?: string;
  onRenameNotebook?: (newTitle: string) => Promise<void>;
  groundedSourceCount?: number;
  totalSourceCount?: number;
  onOpenCommandPalette?: () => void;
  onExportConversationMarkdown?: () => void;
}

export function Header({
  notebookId,
  notebookTitle = "Untitled Notebook",
  onRenameNotebook,
  groundedSourceCount = 0,
  totalSourceCount = 0,
  onOpenCommandPalette,
  onExportConversationMarkdown,
}: HeaderProps) {
  const router = useRouter();
  const [isEditing, setIsEditing] = useState(false);
  const [title, setTitle] = useState(notebookTitle);
  const [saving, setSaving] = useState(false);

  const [shareOpen, setShareOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [copiedUrl, setCopiedUrl] = useState(false);

  const [usage, setUsage] = useState<NotebookUsage | null>(null);
  const [usageLoading, setUsageLoading] = useState(false);

  useEffect(() => {
    setTitle(notebookTitle);
  }, [notebookTitle]);

  const fetchUsage = async () => {
    try {
      setUsageLoading(true);
      const data = await api.getNotebookUsage(notebookId);
      setUsage(data);
    } catch {
      // Usage badge gracefully stays compact if unavailable
    } finally {
      setUsageLoading(false);
    }
  };

  useEffect(() => {
    if (notebookId) {
      fetchUsage();
    }
  }, [notebookId]);

  const handleSave = async () => {
    if (!title.trim() || title === notebookTitle) {
      setIsEditing(false);
      setTitle(notebookTitle);
      return;
    }
    if (onRenameNotebook) {
      try {
        setSaving(true);
        await onRenameNotebook(title.trim());
        toast.success("Notebook renamed");
      } catch (err: any) {
        toast.error(err.message || "Failed to rename notebook");
      } finally {
        setSaving(false);
        setIsEditing(false);
      }
    } else {
      setIsEditing(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      handleSave();
    } else if (e.key === "Escape") {
      setTitle(notebookTitle);
      setIsEditing(false);
    }
  };

  const handleCopyWorkspaceUrl = async () => {
    if (typeof window === "undefined") return;
    await navigator.clipboard.writeText(window.location.href);
    setCopiedUrl(true);
    toast.success("Workspace URL copied");
    setTimeout(() => setCopiedUrl(false), 1800);
  };

  const handleSignOut = () => {
    api.logout();
    router.push("/login");
  };

  return (
    <header className="h-14 border-b border-hairline bg-panel/90 backdrop-blur-md px-3 sm:px-4 flex items-center justify-between select-none z-30 flex-shrink-0 no-print">
      {/* Left: Back & Inline Title */}
      <div className="flex items-center space-x-2.5 min-w-0">
        <Link
          href="/notebooks"
          className="flex items-center text-ink-secondary hover:text-ink-primary transition-colors p-1.5 rounded-lg hover:bg-elevated"
          title="Back to all notebooks"
        >
          <ChevronLeft className="w-4 h-4" />
        </Link>

        <div className="flex items-center space-x-2.5 min-w-0">
          <div className="h-7 w-7 rounded-lg bg-accent-soft border border-accent/25 flex items-center justify-center text-accent flex-shrink-0">
            <BookOpen className="w-3.5 h-3.5" />
          </div>

          {isEditing ? (
            <div className="flex items-center space-x-1">
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                onKeyDown={handleKeyDown}
                autoFocus
                disabled={saving}
                className="bg-canvas border border-accent text-ink-primary text-xs font-medium rounded-lg px-2 py-1 outline-none w-44 sm:w-56"
              />
              <button
                onClick={handleSave}
                disabled={saving}
                className="p-1 hover:bg-elevated text-emerald-500 rounded-lg transition-colors"
              >
                {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
              </button>
              <button
                onClick={() => {
                  setTitle(notebookTitle);
                  setIsEditing(false);
                }}
                disabled={saving}
                className="p-1 hover:bg-elevated text-ink-muted hover:text-ink-primary rounded-lg transition-colors"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : (
            <div className="flex items-center space-x-1.5 group min-w-0">
              <h1
                onClick={() => onRenameNotebook && setIsEditing(true)}
                className="font-serif text-sm sm:text-base font-medium text-ink-primary hover:text-accent transition-colors truncate max-w-[180px] sm:max-w-xs cursor-pointer"
                title="Click to rename notebook"
              >
                {notebookTitle}
              </h1>
              {onRenameNotebook && (
                <button
                  onClick={() => setIsEditing(true)}
                  className="opacity-0 group-hover:opacity-100 transition-opacity p-1 text-ink-muted hover:text-ink-primary rounded-lg"
                  title="Rename notebook"
                >
                  <Edit2 className="w-3 h-3" />
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Center: Grounding Status + Live Telemetry Popover */}
      <div className="hidden lg:flex items-center gap-2">
        <div className="flex items-center space-x-1.5 text-xs text-ink-secondary bg-elevated/70 px-3 py-1 rounded-full border border-hairline">
          <Sparkles className="w-3 h-3 text-accent" />
          <span>
            Grounded in{" "}
            <strong className="text-ink-primary font-semibold">
              {groundedSourceCount}/{totalSourceCount}
            </strong>{" "}
            sources
          </span>
        </div>

        <Popover.Root onOpenChange={(open) => open && fetchUsage()}>
          <Popover.Trigger asChild>
            <button
              type="button"
              className="flex items-center gap-1.5 text-[11px] font-mono text-ink-secondary hover:text-ink-primary bg-elevated/50 hover:bg-elevated px-2.5 py-1 rounded-full border border-hairline transition-colors"
              title="Inspect notebook token usage & latency"
            >
              <BarChart3 className="w-3 h-3 text-emerald-500" />
              <span>
                {usage ? `${(usage.total_tokens / 1000).toFixed(1)}k tok` : "Usage"}
              </span>
            </button>
          </Popover.Trigger>
          <Popover.Portal>
            <Popover.Content
              sideOffset={8}
              className="z-50 w-64 rounded-xl border border-hairline bg-panel p-4 shadow-popover text-xs space-y-2.5"
            >
              <div className="flex items-center justify-between font-semibold text-ink-primary">
                <span>Notebook Usage</span>
                {usageLoading && <Loader2 className="w-3 h-3 animate-spin text-accent" />}
              </div>
              {usage ? (
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div className="p-2 rounded-lg bg-elevated/60 border border-hairline">
                    <div className="text-ink-muted">Total Tokens</div>
                    <div className="font-mono font-semibold text-ink-primary mt-0.5">
                      {usage.total_tokens.toLocaleString()}
                    </div>
                  </div>
                  <div className="p-2 rounded-lg bg-elevated/60 border border-hairline">
                    <div className="text-ink-muted">Est. Cost</div>
                    <div className="font-mono font-semibold text-ink-primary mt-0.5">
                      ${usage.cost_usd.toFixed(4)}
                    </div>
                  </div>
                  <div className="p-2 rounded-lg bg-elevated/60 border border-hairline">
                    <div className="text-ink-muted">Cache Hits</div>
                    <div className="font-mono font-semibold text-emerald-500 mt-0.5">
                      {usage.cache_hits}
                    </div>
                  </div>
                  <div className="p-2 rounded-lg bg-elevated/60 border border-hairline">
                    <div className="text-ink-muted">Avg TTFT</div>
                    <div className="font-mono font-semibold text-ink-primary mt-0.5">
                      {usage.avg_ttft_ms ? `${Math.round(usage.avg_ttft_ms)} ms` : "–"}
                    </div>
                  </div>
                </div>
              ) : (
                <p className="text-ink-muted text-[11px]">No synthesis turns recorded yet.</p>
              )}
            </Popover.Content>
          </Popover.Portal>
        </Popover.Root>
      </div>

      {/* Right: Command Palette, Theme, Share, Help, Sign Out */}
      <div className="flex items-center space-x-1.5">
        {onOpenCommandPalette && (
          <button
            type="button"
            onClick={onOpenCommandPalette}
            className="hidden sm:inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg border border-hairline bg-canvas hover:bg-elevated text-xs text-ink-secondary hover:text-ink-primary transition-colors"
            title="Command Palette (Ctrl/Cmd + K)"
          >
            <CommandIcon className="w-3 h-3" />
            <span className="text-[11px]">Quick Jump</span>
            <kbd className="text-[10px] font-mono px-1 rounded bg-elevated text-ink-muted">
              ⌘K
            </kbd>
          </button>
        )}

        <ThemeToggle />

        {/* Share & Export Modal */}
        <Dialog.Root open={shareOpen} onOpenChange={setShareOpen}>
          <Dialog.Trigger asChild>
            <button
              type="button"
              className="h-8 flex items-center space-x-1.5 px-2.5 text-xs text-ink-secondary hover:text-ink-primary hover:bg-elevated rounded-lg border border-hairline transition-colors"
              title="Share & export notebook"
            >
              <Share2 className="w-3.5 h-3.5" />
              <span className="hidden md:inline">Share</span>
            </button>
          </Dialog.Trigger>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-50 bg-black/55 backdrop-blur-sm" />
            <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[92vw] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-hairline bg-panel p-6 shadow-popover space-y-4">
              <div className="flex items-center justify-between">
                <Dialog.Title className="font-serif text-lg font-medium text-ink-primary">
                  Share &amp; Export Workspace
                </Dialog.Title>
                <Dialog.Close className="p-1 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated">
                  <X className="w-4 h-4" />
                </Dialog.Close>
              </div>
              <Dialog.Description className="text-xs text-ink-secondary leading-relaxed">
                Notebooks are strictly tenant-isolated to your authenticated account. You can copy this workspace bookmark or export your grounded Q&amp;A transcript as Markdown.
              </Dialog.Description>
              <div className="space-y-2.5">
                <button
                  type="button"
                  onClick={handleCopyWorkspaceUrl}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl border border-hairline bg-elevated/60 hover:bg-elevated text-xs font-medium text-ink-primary transition-colors"
                >
                  <span className="flex items-center gap-2">
                    {copiedUrl ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
                    <span>Copy Notebook Bookmark URL</span>
                  </span>
                  <span className="text-[11px] text-ink-muted">Private</span>
                </button>
                {onExportConversationMarkdown && (
                  <button
                    type="button"
                    onClick={() => {
                      onExportConversationMarkdown();
                      setShareOpen(false);
                    }}
                    className="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl border border-hairline bg-elevated/60 hover:bg-elevated text-xs font-medium text-ink-primary transition-colors"
                  >
                    <span className="flex items-center gap-2">
                      <Download className="w-3.5 h-3.5 text-accent" />
                      <span>Download Chat Transcript (.md)</span>
                    </span>
                    <span className="text-[11px] text-ink-muted">Markdown</span>
                  </button>
                )}
              </div>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>

        {/* Keyboard Shortcuts & RAG Help Dialog */}
        <Dialog.Root open={helpOpen} onOpenChange={setHelpOpen}>
          <Dialog.Trigger asChild>
            <button
              type="button"
              className="h-8 w-8 inline-flex items-center justify-center text-ink-secondary hover:text-ink-primary hover:bg-elevated rounded-lg border border-hairline transition-colors"
              title="Keyboard shortcuts & help"
              aria-label="Help and shortcuts"
            >
              <HelpCircle className="w-3.5 h-3.5" />
            </button>
          </Dialog.Trigger>
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-50 bg-black/55 backdrop-blur-sm" />
            <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[92vw] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-hairline bg-panel p-6 shadow-popover space-y-4">
              <div className="flex items-center justify-between">
                <Dialog.Title className="font-serif text-lg font-medium text-ink-primary flex items-center gap-2">
                  <Keyboard className="w-4 h-4 text-accent" />
                  <span>Workspace Shortcuts &amp; Tips</span>
                </Dialog.Title>
                <Dialog.Close className="p-1 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated">
                  <X className="w-4 h-4" />
                </Dialog.Close>
              </div>
              <div className="space-y-2 text-xs">
                {[
                  { key: "⌘K / Ctrl+K", desc: "Open Command Palette (jump to sources & Studio)" },
                  { key: "Enter", desc: "Send grounded prompt" },
                  { key: "Shift + Enter", desc: "Insert newline inside prompt" },
                  { key: "Hover [1]", desc: "Preview verified evidence quote & confidence" },
                  { key: "Click [1]", desc: "Jump directly to highlighted passage in Viewer" },
                ].map((item) => (
                  <div
                    key={item.key}
                    className="flex items-center justify-between py-1.5 border-b border-hairline last:border-b-0"
                  >
                    <span className="text-ink-secondary">{item.desc}</span>
                    <kbd className="font-mono text-[10px] px-2 py-0.5 rounded bg-elevated border border-hairline text-ink-primary">
                      {item.key}
                    </kbd>
                  </div>
                ))}
              </div>
              <p className="text-[11px] text-ink-muted leading-relaxed">
                Scanned or handwritten PDF not returning chunks? Hover a source in the left dock and click <strong>Re-ingest</strong> to re-extract with Vision OCR.
              </p>
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>

        <button
          type="button"
          onClick={handleSignOut}
          className="h-8 w-8 inline-flex items-center justify-center text-ink-secondary hover:text-rose-500 hover:bg-rose-500/10 rounded-lg border border-hairline transition-colors"
          title="Sign out"
          aria-label="Sign out"
        >
          <LogOut className="w-3.5 h-3.5" />
        </button>
      </div>
    </header>
  );
}
