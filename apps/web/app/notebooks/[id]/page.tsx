"use client";

import React, { useEffect, useState, useCallback } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { Loader2, AlertCircle, ArrowLeft } from "lucide-react";
import { api } from "../../../lib/api";
import { Notebook, Source } from "../../../lib/types";
import { WorkspaceLayout } from "../../../components/layout/WorkspaceLayout";

export default function NotebookWorkspacePage() {
  const params = useParams();
  const router = useRouter();
  const id = params?.id as string;

  const [notebook, setNotebook] = useState<Notebook | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchData = useCallback(async () => {
    if (!id) return;
    try {
      // Ensure user has auth token (local dev fallback)
      if (!api.getToken()) {
        try {
          await api.login("user@gmail.com", "password123");
        } catch {
          await api.register("user@gmail.com", "password123");
        }
      }

      const [nb, srcs] = await Promise.all([
        api.getNotebook(id),
        api.getSources(id),
      ]);
      setNotebook(nb);
      setSources(srcs);
      setError(null);
    } catch (err: any) {
      console.error("Failed to load notebook workspace:", err);
      setError(err.message || "Failed to load workspace");
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleRefreshSources = useCallback(async () => {
    if (!id) return;
    try {
      const updatedSources = await api.getSources(id);
      setSources(updatedSources);
    } catch (err) {
      console.error("Failed to refresh sources:", err);
    }
  }, [id]);

  const handleRenameNotebook = async (newTitle: string) => {
    if (!id || !notebook) return;
    const updated = await api.updateNotebook(id, newTitle);
    setNotebook(updated);
  };

  if (loading) {
    return (
      <div className="h-screen w-screen bg-slate-950 flex flex-col items-center justify-center space-y-4 text-slate-400">
        <Loader2 className="w-10 h-10 text-blue-500 animate-spin" />
        <p className="text-sm font-medium">Loading workspace shell...</p>
      </div>
    );
  }

  if (error || !notebook) {
    return (
      <div className="h-screen w-screen bg-slate-950 flex flex-col items-center justify-center p-6 text-center">
        <div className="h-14 w-14 rounded-2xl bg-rose-950/40 border border-rose-800/60 flex items-center justify-center text-rose-400 mb-4">
          <AlertCircle className="w-7 h-7" />
        </div>
        <h2 className="text-xl font-bold text-white mb-2">Notebook Not Found</h2>
        <p className="text-sm text-slate-400 max-w-sm mb-6">
          {error || "The notebook could not be retrieved or you do not have permission to view it."}
        </p>
        <Link
          href="/notebooks"
          className="inline-flex items-center space-x-2 px-4 py-2 bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-200 rounded-xl text-xs font-semibold transition-colors"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Notebooks</span>
        </Link>
      </div>
    );
  }

  return (
    <WorkspaceLayout
      notebook={notebook}
      sources={sources}
      onRefreshSources={handleRefreshSources}
      onRenameNotebook={handleRenameNotebook}
    />
  );
}

