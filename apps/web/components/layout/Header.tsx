"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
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
} from "lucide-react";

interface HeaderProps {
  notebookTitle?: string;
  onRenameNotebook?: (newTitle: string) => Promise<void>;
  groundedSourceCount?: number;
  totalSourceCount?: number;
}

export function Header({
  notebookTitle = "Untitled Notebook",
  onRenameNotebook,
  groundedSourceCount = 0,
  totalSourceCount = 0,
}: HeaderProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [title, setTitle] = useState(notebookTitle);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setTitle(notebookTitle);
  }, [notebookTitle]);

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

  return (
    <header className="h-14 border-b border-white/[0.08] bg-[#090a0f] px-4 flex items-center justify-between select-none z-30">
      {/* Left side: Back to dashboard & Title */}
      <div className="flex items-center space-x-3">
        <Link
          href="/notebooks"
          className="flex items-center text-slate-400 hover:text-white transition-colors p-1.5 rounded-lg hover:bg-white/[0.05]"
          title="Back to all notebooks"
        >
          <ChevronLeft className="w-4 h-4" />
        </Link>

        <div className="flex items-center space-x-2.5">
          <div className="h-7 w-7 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
            <BookOpen className="w-3.5 h-3.5" />
          </div>

          {isEditing ? (
            <div className="flex items-center space-x-1.5">
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                onKeyDown={handleKeyDown}
                autoFocus
                disabled={saving}
                className="bg-black/50 border border-blue-500 text-slate-100 text-xs font-medium rounded-lg px-2 py-1 outline-none focus:ring-1 focus:ring-blue-500 w-56 transition-colors"
              />
              <button
                onClick={handleSave}
                disabled={saving}
                className="p-1 hover:bg-white/[0.08] text-emerald-400 rounded-lg transition-colors"
              >
                {saving ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Check className="w-3.5 h-3.5" />
                )}
              </button>
              <button
                onClick={() => {
                  setTitle(notebookTitle);
                  setIsEditing(false);
                }}
                disabled={saving}
                className="p-1 hover:bg-white/[0.08] text-slate-400 hover:text-white rounded-lg transition-colors"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : (
            <div className="flex items-center space-x-2 group">
              <h1 className="text-xs font-medium text-slate-200 hover:text-white transition-colors">
                {notebookTitle}
              </h1>
              {onRenameNotebook && (
                <button
                  onClick={() => setIsEditing(true)}
                  className="opacity-0 group-hover:opacity-100 transition-opacity p-1 text-slate-500 hover:text-slate-300 rounded-lg"
                  title="Rename notebook"
                >
                  <Edit2 className="w-3 h-3" />
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Center: Grounding badge */}
      <div className="hidden md:flex items-center space-x-2 text-xs text-slate-400 bg-white/[0.03] px-3 py-1 rounded-full border border-white/[0.06]">
        <Sparkles className="w-3 h-3 text-blue-400" />
        <span>
          Grounded in{" "}
          <strong className="text-slate-200 font-medium">
            {groundedSourceCount} of {totalSourceCount}
          </strong>{" "}
          sources
        </span>
      </div>

      {/* Right side: Actions */}
      <div className="flex items-center space-x-1">
        <button
          className="flex items-center space-x-1.5 px-2.5 py-1 text-xs text-slate-300 hover:text-white hover:bg-white/[0.05] rounded-lg transition-colors"
          title="Share notebook"
        >
          <Share2 className="w-3.5 h-3.5" />
          <span className="hidden sm:inline">Share</span>
        </button>
        <button
          className="p-1.5 text-slate-400 hover:text-white hover:bg-white/[0.05] rounded-lg transition-colors"
          title="Help & documentation"
        >
          <HelpCircle className="w-3.5 h-3.5" />
        </button>
      </div>
    </header>
  );
}
