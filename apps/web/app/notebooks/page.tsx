"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  BookOpen,
  Plus,
  Trash2,
  Edit3,
  Calendar,
  Sparkles,
  ArrowRight,
  Loader2,
  X,
  Check,
  AlertCircle,
  Search,
  LayoutGrid,
  List,
  LogOut,
  ArrowUpDown,
} from "lucide-react";
import { toast } from "sonner";
import { api, UnauthorizedError } from "../../lib/api";
import { Notebook } from "../../lib/types";
import { ThemeToggle } from "../../components/ui/ThemeToggle";
import { ConfirmDialog } from "../../components/ui/ConfirmDialog";

const COVER_ACCENTS = [
  "from-blue-500/15 to-indigo-500/10 border-blue-500/25 text-blue-500 dark:text-blue-300",
  "from-emerald-500/15 to-teal-500/10 border-emerald-500/25 text-emerald-600 dark:text-emerald-300",
  "from-violet-500/15 to-fuchsia-500/10 border-violet-500/25 text-violet-600 dark:text-violet-300",
  "from-amber-500/15 to-orange-500/10 border-amber-500/25 text-amber-600 dark:text-amber-300",
  "from-rose-500/15 to-pink-500/10 border-rose-500/25 text-rose-600 dark:text-rose-300",
];

function accentForTitle(title: string): string {
  let hash = 0;
  for (let i = 0; i < title.length; i++) {
    hash = (hash * 31 + title.charCodeAt(i)) | 0;
  }
  return COVER_ACCENTS[Math.abs(hash) % COVER_ACCENTS.length];
}

const STARTER_TEMPLATES = [
  { label: "Research Paper Synthesis", title: "Literature Review & Findings" },
  { label: "Course Exam Prep", title: "Midterm Study Guide" },
  { label: "Technical Spec Analysis", title: "Architecture & Design Review" },
];

export default function NotebooksPage() {
  const router = useRouter();
  const [notebooks, setNotebooks] = useState<Notebook[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [userEmail, setUserEmail] = useState<string | null>(null);

  // Search, sort & layout
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState<"recent" | "title">("recent");
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");

  // Create modal
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  // Inline rename
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");

  // Radix delete confirmation
  const [deleteTarget, setDeleteTarget] = useState<Notebook | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const loadNotebooks = useCallback(async () => {
    const token = api.getToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    setUserEmail(api.getStoredEmail());
    try {
      setLoading(true);
      setError(null);
      const data = await api.getNotebooks();
      setNotebooks(data);
    } catch (err: any) {
      if (err instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      setError(err.message || "Failed to load notebooks");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    loadNotebooks();
  }, [loadNotebooks]);

  const filteredNotebooks = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = q
      ? notebooks.filter((nb) => nb.title.toLowerCase().includes(q))
      : [...notebooks];

    if (sortBy === "title") {
      list.sort((a, b) => a.title.localeCompare(b.title));
    } else {
      list.sort(
        (a, b) =>
          new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime()
      );
    }
    return list;
  }, [notebooks, searchQuery, sortBy]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;

    try {
      setCreating(true);
      setCreateError(null);
      const created = await api.createNotebook(newTitle.trim());
      setNotebooks((prev) => [created, ...prev]);
      setNewTitle("");
      setCreateModalOpen(false);
      toast.success(`Created "${created.title}"`);
      router.push(`/notebooks/${created.id}`);
    } catch (err: any) {
      setCreateError(err.message || "Failed to create notebook.");
    } finally {
      setCreating(false);
    }
  };

  const handleQuickTemplate = async (templateTitle: string) => {
    try {
      const created = await api.createNotebook(templateTitle);
      toast.success(`Opening "${created.title}"`);
      router.push(`/notebooks/${created.id}`);
    } catch (err: any) {
      toast.error(err.message || "Could not create workspace");
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    try {
      setDeleteLoading(true);
      await api.deleteNotebook(deleteTarget.id);
      setNotebooks((prev) => prev.filter((nb) => nb.id !== deleteTarget.id));
      toast.success(`Deleted "${deleteTarget.title}"`);
      setDeleteTarget(null);
    } catch (err: any) {
      toast.error(err.message || "Failed to delete notebook");
    } finally {
      setDeleteLoading(false);
    }
  };

  const handleSaveRename = async (id: string, e: React.FormEvent | React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!editTitle.trim()) {
      setEditingId(null);
      return;
    }
    try {
      const updated = await api.updateNotebook(id, editTitle.trim());
      setNotebooks((prev) =>
        prev.map((nb) => (nb.id === id ? { ...nb, title: updated.title } : nb))
      );
      toast.success("Notebook renamed");
      setEditingId(null);
    } catch (err: any) {
      toast.error(err.message || "Failed to rename notebook");
    }
  };

  const handleSignOut = () => {
    api.logout();
    toast.success("Signed out");
    router.push("/login");
  };

  return (
    <div className="min-h-screen bg-canvas text-ink-primary flex flex-col">
      {/* Sticky Header */}
      <header className="h-16 border-b border-hairline bg-canvas/85 backdrop-blur-md px-6 flex items-center justify-between sticky top-0 z-40">
        <Link href="/" className="flex items-center space-x-3">
          <div className="h-8 w-8 rounded-xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent">
            <BookOpen className="w-4 h-4" />
          </div>
          <div>
            <h1 className="font-serif text-base font-medium text-ink-primary leading-tight">
              NotebookLM Studio
            </h1>
            <p className="text-[11px] text-ink-muted">
              Grounded Multi-Modal Research
            </p>
          </div>
        </Link>

        <div className="flex items-center gap-2.5">
          {userEmail && (
            <span className="hidden md:inline-flex items-center px-2.5 py-1 rounded-full border border-hairline bg-panel text-[11px] text-ink-secondary font-medium">
              {userEmail}
            </span>
          )}
          <ThemeToggle />
          <button
            onClick={handleSignOut}
            className="h-8 px-2.5 inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-panel hover:bg-elevated text-xs text-ink-secondary hover:text-ink-primary transition-colors"
            title="Sign out"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">Sign Out</span>
          </button>
          <button
            onClick={() => {
              setCreateError(null);
              setNewTitle("");
              setCreateModalOpen(true);
            }}
            className="h-8 inline-flex items-center space-x-1.5 px-3.5 bg-accent hover:opacity-95 text-white rounded-lg text-xs font-semibold shadow-subtle transition-all"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>New Notebook</span>
          </button>
        </div>
      </header>

      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-10 space-y-8">
        {/* Title + Search/Sort Toolbar */}
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
          <div>
            <h2 className="font-serif text-3xl font-medium tracking-tight text-ink-primary">
              Your Notebooks
            </h2>
            <p className="text-sm text-ink-secondary mt-1">
              Open a workspace to explore documents, verify answers, or synthesize Audio Overviews.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 sm:w-64">
              <Search className="w-3.5 h-3.5 text-ink-muted absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                placeholder="Search notebooks..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full h-9 rounded-xl border border-hairline bg-panel pl-8 pr-3 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent"
              />
            </div>

            <button
              type="button"
              onClick={() => setSortBy((s) => (s === "recent" ? "title" : "recent"))}
              className="h-9 px-3 rounded-xl border border-hairline bg-panel hover:bg-elevated text-xs font-medium text-ink-secondary hover:text-ink-primary inline-flex items-center gap-1.5 transition-colors"
              title="Toggle sort order"
            >
              <ArrowUpDown className="w-3.5 h-3.5" />
              <span>{sortBy === "recent" ? "Recent" : "A–Z"}</span>
            </button>

            <div className="inline-flex rounded-xl border border-hairline bg-panel p-0.5">
              <button
                type="button"
                onClick={() => setViewMode("grid")}
                className={`p-1.5 rounded-lg transition-colors ${
                  viewMode === "grid"
                    ? "bg-elevated text-ink-primary"
                    : "text-ink-muted hover:text-ink-primary"
                }`}
                aria-label="Grid view"
              >
                <LayoutGrid className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setViewMode("list")}
                className={`p-1.5 rounded-lg transition-colors ${
                  viewMode === "list"
                    ? "bg-elevated text-ink-primary"
                    : "text-ink-muted hover:text-ink-primary"
                }`}
                aria-label="List view"
              >
                <List className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>

        {/* Notebook Content States */}
        {loading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {[1, 2, 3, 4].map((n) => (
              <div
                key={n}
                className="h-44 rounded-2xl bg-panel border border-hairline p-5 flex flex-col justify-between animate-pulse"
              >
                <div className="space-y-3">
                  <div className="h-9 w-9 rounded-xl bg-elevated" />
                  <div className="h-4 w-3/4 rounded bg-elevated" />
                  <div className="h-3 w-1/2 rounded bg-elevated/60" />
                </div>
                <div className="pt-3 border-t border-hairline flex justify-between">
                  <div className="h-3 w-20 rounded bg-elevated" />
                  <div className="h-3 w-12 rounded bg-elevated" />
                </div>
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="p-4 rounded-2xl bg-rose-500/10 border border-rose-500/25 text-rose-500 dark:text-rose-300 text-xs flex items-center space-x-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        ) : notebooks.length === 0 ? (
          <div className="py-16 rounded-2xl border border-dashed border-hairline bg-panel/50 flex flex-col items-center justify-center text-center px-6">
            <div className="h-12 w-12 rounded-2xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent mb-4">
              <Sparkles className="w-6 h-6" />
            </div>
            <h3 className="font-serif text-xl font-medium text-ink-primary">
              Start your first research notebook
            </h3>
            <p className="text-sm text-ink-secondary max-w-md mt-1.5 mb-6">
              Upload scanned PDFs, handwritten notes, lectures, or articles and query everything with verifiable citations.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-2.5">
              <button
                onClick={() => setCreateModalOpen(true)}
                className="inline-flex items-center space-x-1.5 py-2.5 px-5 bg-accent hover:opacity-95 text-white rounded-xl text-xs font-semibold shadow-subtle"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Create Notebook</span>
              </button>
              {STARTER_TEMPLATES.map((tpl) => (
                <button
                  key={tpl.title}
                  onClick={() => handleQuickTemplate(tpl.title)}
                  className="py-2.5 px-3.5 rounded-xl border border-hairline bg-panel hover:bg-elevated text-xs font-medium text-ink-secondary hover:text-ink-primary transition-colors"
                >
                  + {tpl.label}
                </button>
              ))}
            </div>
          </div>
        ) : viewMode === "list" ? (
          <div className="rounded-2xl border border-hairline bg-panel divide-y divide-hairline overflow-hidden">
            {filteredNotebooks.map((nb) => (
              <div
                key={nb.id}
                className="group flex items-center justify-between px-5 py-3.5 hover:bg-elevated/45 transition-colors"
              >
                <Link href={`/notebooks/${nb.id}`} className="flex items-center gap-3.5 min-w-0 flex-1">
                  <div
                    className={`h-9 w-9 rounded-xl bg-gradient-to-br border flex items-center justify-center flex-shrink-0 ${accentForTitle(
                      nb.title
                    )}`}
                  >
                    <BookOpen className="w-4 h-4" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-ink-primary group-hover:text-accent transition-colors truncate">
                      {nb.title}
                    </div>
                    <div className="text-[11px] text-ink-muted">
                      Updated{" "}
                      {new Date(nb.updated_at).toLocaleDateString(undefined, {
                        month: "short",
                        day: "numeric",
                        year: "numeric",
                      })}
                    </div>
                  </div>
                </Link>

                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => {
                      setEditingId(nb.id);
                      setEditTitle(nb.title);
                    }}
                    className="p-1.5 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated transition-colors"
                    title="Rename notebook"
                  >
                    <Edit3 className="w-3.5 h-3.5" />
                  </button>
                  <button
                    onClick={() => setDeleteTarget(nb)}
                    className="p-1.5 rounded-lg text-ink-muted hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
                    title="Delete notebook"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                  <Link
                    href={`/notebooks/${nb.id}`}
                    className="ml-2 px-3 py-1.5 rounded-lg bg-elevated hover:bg-subtle text-xs font-medium text-ink-primary inline-flex items-center gap-1"
                  >
                    <span>Open</span>
                    <ArrowRight className="w-3 h-3" />
                  </Link>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            <button
              onClick={() => {
                setCreateError(null);
                setNewTitle("");
                setCreateModalOpen(true);
              }}
              className="group border border-dashed border-hairline hover:border-accent/60 rounded-2xl p-5 flex flex-col items-center justify-center text-center bg-panel/40 hover:bg-panel transition-all h-44"
            >
              <div className="h-10 w-10 rounded-xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent mb-2.5 group-hover:scale-105 transition-transform">
                <Plus className="w-4 h-4" />
              </div>
              <span className="text-sm font-medium text-ink-primary">
                Create new notebook
              </span>
              <span className="text-[11px] text-ink-muted mt-0.5">
                Start a fresh grounded collection
              </span>
            </button>

            {filteredNotebooks.map((nb) => {
              const accentClass = accentForTitle(nb.title);
              return (
                <div
                  key={nb.id}
                  className="group relative flex flex-col justify-between p-5 rounded-2xl bg-panel hover:bg-elevated/40 border border-hairline hover:border-accent/35 shadow-subtle transition-all h-44"
                >
                  <div>
                    <div className="flex items-start justify-between">
                      <div
                        className={`h-9 w-9 rounded-xl bg-gradient-to-br border flex items-center justify-center ${accentClass}`}
                      >
                        <BookOpen className="w-4 h-4" />
                      </div>

                      <div className="flex items-center space-x-1 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity">
                        <button
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setEditingId(nb.id);
                            setEditTitle(nb.title);
                          }}
                          className="p-1.5 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated transition-colors"
                          title="Rename notebook"
                        >
                          <Edit3 className="w-3.5 h-3.5" />
                        </button>
                        <button
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setDeleteTarget(nb);
                          }}
                          className="p-1.5 rounded-lg text-ink-muted hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
                          title="Delete notebook"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {editingId === nb.id ? (
                      <form
                        onSubmit={(e) => handleSaveRename(nb.id, e)}
                        className="mt-3 flex items-center space-x-1.5"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <input
                          type="text"
                          value={editTitle}
                          onChange={(e) => setEditTitle(e.target.value)}
                          autoFocus
                          className="flex-1 bg-canvas border border-accent rounded-lg px-2.5 py-1 text-xs text-ink-primary outline-none"
                        />
                        <button
                          type="submit"
                          className="p-1.5 bg-accent rounded-lg text-white hover:opacity-90"
                        >
                          <Check className="w-3 h-3" />
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setEditingId(null);
                          }}
                          className="p-1.5 bg-elevated rounded-lg text-ink-secondary hover:text-ink-primary"
                        >
                          <X className="w-3 h-3" />
                        </button>
                      </form>
                    ) : (
                      <Link href={`/notebooks/${nb.id}`} className="block mt-3.5">
                        <h3 className="font-serif text-lg font-medium text-ink-primary group-hover:text-accent transition-colors line-clamp-1">
                          {nb.title}
                        </h3>
                        <p className="text-xs text-ink-muted mt-0.5">
                          Grounded workspace &bull; Rev {nb.notebook_version}
                        </p>
                      </Link>
                    )}
                  </div>

                  <div className="pt-3 border-t border-hairline flex items-center justify-between text-[11px] text-ink-muted">
                    <span className="flex items-center space-x-1.5">
                      <Calendar className="w-3 h-3" />
                      <span>
                        {new Date(nb.updated_at).toLocaleDateString(undefined, {
                          month: "short",
                          day: "numeric",
                        })}
                      </span>
                    </span>
                    <Link
                      href={`/notebooks/${nb.id}`}
                      className="flex items-center space-x-1 text-ink-secondary group-hover:text-accent font-medium transition-colors"
                    >
                      <span>Open</span>
                      <ArrowRight className="w-3 h-3 group-hover:translate-x-0.5 transition-transform" />
                    </Link>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Quick Template Pills */}
        {!loading && notebooks.length > 0 && (
          <div className="pt-2 flex flex-wrap items-center gap-2 text-xs">
            <span className="text-ink-muted mr-1">Quick start:</span>
            {STARTER_TEMPLATES.map((tpl) => (
              <button
                key={tpl.title}
                onClick={() => handleQuickTemplate(tpl.title)}
                className="px-3 py-1.5 rounded-full border border-hairline bg-panel hover:bg-elevated text-ink-secondary hover:text-ink-primary transition-colors"
              >
                + {tpl.label}
              </button>
            ))}
          </div>
        )}
      </main>

      {/* Create Notebook Modal */}
      {createModalOpen && (
        <div
          onClick={() => setCreateModalOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/55 backdrop-blur-sm"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md rounded-2xl bg-panel border border-hairline shadow-popover p-6"
          >
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-serif text-lg font-medium text-ink-primary">
                Create New Notebook
              </h3>
              <button
                onClick={() => setCreateModalOpen(false)}
                className="p-1 text-ink-muted hover:text-ink-primary rounded-lg transition-colors"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {createError && (
              <div className="mb-4 p-2.5 rounded-xl bg-rose-500/10 border border-rose-500/25 text-rose-500 text-xs flex items-center space-x-2">
                <AlertCircle className="w-4 h-4 flex-shrink-0" />
                <span>{createError}</span>
              </div>
            )}

            <form onSubmit={handleCreate} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-ink-secondary mb-1.5">
                  Notebook Title
                </label>
                <input
                  type="text"
                  placeholder="e.g. Unsupervised Clustering & GMMs"
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  autoFocus
                  required
                  className="w-full bg-canvas border border-hairline rounded-xl px-3.5 py-2.5 text-sm text-ink-primary placeholder:text-ink-muted outline-none focus:border-accent"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-2">
                <button
                  type="button"
                  onClick={() => setCreateModalOpen(false)}
                  disabled={creating}
                  className="px-3.5 py-1.5 text-xs text-ink-secondary hover:text-ink-primary transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating || !newTitle.trim()}
                  className="px-4 py-2 bg-accent hover:opacity-95 disabled:opacity-50 text-white rounded-xl text-xs font-semibold transition-all flex items-center space-x-1.5"
                >
                  {creating && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  <span>Create &amp; Open</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Radix Delete Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={`Delete "${deleteTarget?.title || "Notebook"}"?`}
        description="This permanently removes all uploaded sources, embeddings, chat threads, and generated Studio artifacts inside this notebook."
        confirmLabel="Delete Notebook"
        loading={deleteLoading}
        onConfirm={handleConfirmDelete}
      />
    </div>
  );
}
