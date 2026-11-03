"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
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
} from "lucide-react";
import { api } from "../../lib/api";
import { Notebook } from "../../lib/types";

export default function NotebooksPage() {
  const [notebooks, setNotebooks] = useState<Notebook[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // New notebook modal state
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  // Inline rename state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");

  // In-card delete confirmation state
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const loadNotebooks = async () => {
    try {
      setLoading(true);
      setError(null);
      // Auto-register demo user if unauthenticated for local developer convenience
      if (!api.getToken()) {
        try {
          await api.login("user@notebooklm.local", "password123");
        } catch {
          await api.register("user@notebooklm.local", "password123");
        }
      }
      const data = await api.getNotebooks();
      setNotebooks(data);
    } catch (err: any) {
      console.error("Failed to load notebooks:", err);
      setError(err.message || "Failed to load notebooks");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadNotebooks();
  }, []);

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
    } catch (err: any) {
      setCreateError(err.message || "Failed to create notebook. Please try again.");
    } finally {
      setCreating(false);
    }
  };

  const handleConfirmDelete = async (id: string, e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    try {
      setDeleteLoading(true);
      await api.deleteNotebook(id);
      setNotebooks((prev) => prev.filter((nb) => nb.id !== id));
      setDeletingId(null);
    } catch (err: any) {
      setError(err.message || "Failed to delete notebook");
    } finally {
      setDeleteLoading(false);
    }
  };

  const handleSaveRename = async (id: string, e: React.MouseEvent) => {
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
      setEditingId(null);
    } catch (err: any) {
      setError(err.message || "Failed to rename notebook");
    }
  };

  return (
    <div className="min-h-screen bg-[#090a0f] text-slate-100 flex flex-col font-sans">
      {/* ── Top Bar ──────────────────────────────────────────────────────────── */}
      <header className="h-16 border-b border-white/[0.08] bg-[#090a0f]/80 backdrop-blur-md px-6 flex items-center justify-between sticky top-0 z-40">
        <div className="flex items-center space-x-3">
          <div className="h-8 w-8 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
            <BookOpen className="w-4 h-4" />
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white tracking-tight">
              NotebookLM
            </h1>
            <p className="text-[11px] text-slate-400 font-normal">
              Enterprise Grounded Research Assistant
            </p>
          </div>
        </div>

        <button
          onClick={() => {
            setCreateError(null);
            setNewTitle("");
            setCreateModalOpen(true);
          }}
          className="inline-flex items-center space-x-2 py-1.5 px-3.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-medium shadow-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
        >
          <Plus className="w-3.5 h-3.5" />
          <span>New Notebook</span>
        </button>
      </header>

      {/* ── Main Content Container ─────────────────────────────────────────── */}
      <main className="flex-1 max-w-6xl w-full mx-auto px-6 py-10">
        <div className="flex items-center justify-between mb-8">
          <div>
            <h2 className="text-xl font-semibold text-white tracking-tight">Your Notebooks</h2>
            <p className="text-xs text-slate-400 mt-1">
              Select an existing workspace or create a new one to ingest research documents.
            </p>
          </div>
        </div>

        {loading ? (
          /* Sleek Skeleton Loading State */
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {[1, 2, 3].map((n) => (
              <div
                key={n}
                className="h-44 rounded-xl bg-white/[0.02] border border-white/[0.06] p-5 flex flex-col justify-between animate-pulse"
              >
                <div>
                  <div className="h-8 w-8 rounded-lg bg-white/[0.05] mb-4" />
                  <div className="h-4 w-3/4 rounded bg-white/[0.05] mb-2" />
                  <div className="h-3 w-1/2 rounded bg-white/[0.03]" />
                </div>
                <div className="pt-3 border-t border-white/[0.04] flex justify-between items-center">
                  <div className="h-3 w-20 rounded bg-white/[0.04]" />
                  <div className="h-3 w-12 rounded bg-white/[0.04]" />
                </div>
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs flex items-center space-x-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        ) : notebooks.length === 0 ? (
          /* Clean Empty State */
          <div className="py-24 flex flex-col items-center justify-center text-center">
            <div className="h-12 w-12 rounded-xl bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 mb-4">
              <Sparkles className="w-6 h-6" />
            </div>
            <h3 className="text-base font-semibold text-white">
              No notebooks yet
            </h3>
            <p className="text-xs text-slate-400 max-w-sm mt-1.5 mb-6 leading-relaxed">
              Create your first notebook to upload PDFs, extract tables, and start grounded RAG research.
            </p>
            <button
              onClick={() => {
                setCreateError(null);
                setNewTitle("");
                setCreateModalOpen(true);
              }}
              className="inline-flex items-center space-x-1.5 py-2 px-4 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-medium transition-colors shadow-sm"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>Create Notebook</span>
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {/* Quick Create Card */}
            <button
              onClick={() => {
                setCreateError(null);
                setNewTitle("");
                setCreateModalOpen(true);
              }}
              className="group border border-dashed border-white/[0.1] hover:border-blue-500/50 rounded-xl p-5 flex flex-col items-center justify-center text-center bg-white/[0.01] hover:bg-white/[0.02] transition-colors h-44"
            >
              <div className="h-8 w-8 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 mb-2.5 transition-transform group-hover:scale-105">
                <Plus className="w-4 h-4" />
              </div>
              <span className="text-xs font-medium text-slate-300 group-hover:text-white transition-colors">
                Create new notebook
              </span>
            </button>

            {/* Notebook Cards */}
            {notebooks.map((nb) => (
              <div
                key={nb.id}
                className="group relative flex flex-col justify-between p-5 rounded-xl bg-white/[0.02] hover:bg-white/[0.035] border border-white/[0.06] hover:border-white/[0.12] transition-all h-44"
              >
                <div>
                  <div className="flex items-start justify-between">
                    <div className="h-8 w-8 rounded-lg bg-white/[0.04] border border-white/[0.06] flex items-center justify-center text-slate-300 group-hover:text-blue-400 transition-colors">
                      <BookOpen className="w-4 h-4" />
                    </div>

                    {/* Action buttons (hover visible) */}
                    {deletingId !== nb.id && (
                      <div className="flex items-center space-x-1 opacity-0 group-hover:opacity-100 transition-opacity">
                        <button
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setEditingId(nb.id);
                            setEditTitle(nb.title);
                          }}
                          className="p-1 rounded-md text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
                          title="Rename notebook"
                        >
                          <Edit3 className="w-3.5 h-3.5" />
                        </button>
                        <button
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setDeletingId(nb.id);
                          }}
                          className="p-1 rounded-md text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 transition-colors"
                          title="Delete notebook"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    )}
                  </div>

                  {/* Inline Delete Confirmation inside Card */}
                  {deletingId === nb.id ? (
                    <div
                      className="mt-3 p-2 rounded-lg bg-rose-500/10 border border-rose-500/20 text-xs"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <p className="text-rose-200 text-[11px] font-medium mb-2">Delete this notebook?</p>
                      <div className="flex items-center space-x-2">
                        <button
                          onClick={(e) => handleConfirmDelete(nb.id, e)}
                          disabled={deleteLoading}
                          className="px-2 py-1 bg-rose-600 hover:bg-rose-500 text-white rounded text-[10px] font-semibold flex items-center space-x-1"
                        >
                          {deleteLoading && <Loader2 className="w-2.5 h-2.5 animate-spin" />}
                          <span>Confirm</span>
                        </button>
                        <button
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            setDeletingId(null);
                          }}
                          disabled={deleteLoading}
                          className="px-2 py-1 bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 rounded text-[10px]"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : editingId === nb.id ? (
                    <div
                      className="mt-3 flex items-center space-x-1.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <input
                        type="text"
                        value={editTitle}
                        onChange={(e) => setEditTitle(e.target.value)}
                        autoFocus
                        className="flex-1 bg-black/40 border border-blue-500 rounded-md px-2 py-1 text-xs text-white outline-none"
                      />
                      <button
                        onClick={(e) => handleSaveRename(nb.id, e)}
                        className="p-1 bg-blue-600 rounded-md text-white hover:bg-blue-500"
                      >
                        <Check className="w-3 h-3" />
                      </button>
                      <button
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setEditingId(null);
                        }}
                        className="p-1 bg-white/[0.06] rounded-md text-slate-400 hover:text-white"
                      >
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  ) : (
                    <Link href={`/notebooks/${nb.id}`} className="block">
                      <h3 className="mt-3 text-sm font-medium text-slate-200 group-hover:text-blue-400 transition-colors line-clamp-1">
                        {nb.title}
                      </h3>
                      <p className="text-[11px] text-slate-500 mt-1">
                        Click to view sources & synthesize
                      </p>
                    </Link>
                  )}
                </div>

                <div className="pt-3 border-t border-white/[0.06] flex items-center justify-between text-[11px] text-slate-500">
                  <span className="flex items-center space-x-1">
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
                    className="flex items-center space-x-1 text-slate-400 group-hover:text-blue-400 font-medium transition-colors"
                  >
                    <span>Open</span>
                    <ArrowRight className="w-3 h-3 group-hover:translate-x-0.5 transition-transform" />
                  </Link>
                </div>
              </div>
            ))}
          </div>
        )}
      </main>

      {/* ── Create Notebook Modal ────────────────────────────────────────────── */}
      {createModalOpen && (
        <div
          onClick={() => setCreateModalOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm animate-in fade-in duration-150"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md rounded-xl bg-[#0f1117] border border-white/[0.08] shadow-2xl p-6"
          >
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-semibold text-white">Create New Notebook</h3>
              <button
                onClick={() => setCreateModalOpen(false)}
                className="p-1 text-slate-400 hover:text-white rounded-md transition-colors"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {createError && (
              <div className="mb-4 p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs flex items-center space-x-2">
                <AlertCircle className="w-4 h-4 flex-shrink-0 text-rose-400" />
                <span>{createError}</span>
              </div>
            )}

            <form onSubmit={handleCreate} className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Notebook Title
                </label>
                <input
                  type="text"
                  placeholder="e.g. LLM Reasoning Papers"
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  autoFocus
                  required
                  className="w-full bg-black/40 border border-white/[0.1] rounded-lg px-3 py-2 text-xs text-slate-100 placeholder-slate-500 outline-none focus:border-blue-500 transition-colors"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-2">
                <button
                  type="button"
                  onClick={() => setCreateModalOpen(false)}
                  disabled={creating}
                  className="px-3 py-1.5 text-xs text-slate-400 hover:text-slate-200 transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creating || !newTitle.trim()}
                  className="px-3.5 py-1.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white rounded-lg text-xs font-medium transition-colors flex items-center space-x-1.5"
                >
                  {creating && <Loader2 className="w-3 h-3 animate-spin" />}
                  <span>Create Notebook</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
