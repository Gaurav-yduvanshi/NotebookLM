"use client";

import React, { useEffect, useState, useCallback } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { Loader2, AlertCircle, ArrowLeft } from "lucide-react";
import { api, UnauthorizedError } from "../../../lib/api";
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
    if (!api.getToken()) {
      router.replace("/login");
      return;
    }

    try {
      const [nb, srcs] = await Promise.all([
        api.getNotebook(id),
        api.getSources(id),
      ]);
      setNotebook(nb);
      setSources(srcs);
      setError(null);
    } catch (err: any) {
      if (err instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      setError(err.message || "Failed to load workspace");
    } finally {
      setLoading(false);
    }
  }, [id, router]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleRefreshSources = useCallback(async () => {
    if (!id) return;
    try {
      const updatedSources = await api.getSources(id);
      setSources(updatedSources);
    } catch (err) {
      if (err instanceof UnauthorizedError) {
        router.replace("/login");
      }
    }
  }, [id, router]);

  const handleRenameNotebook = async (newTitle: string) => {
    if (!id || !notebook) return;
    const updated = await api.updateNotebook(id, newTitle);
    setNotebook(updated);
  };

  if (loading) {
    return (
      <div className="h-screen w-screen bg-canvas flex flex-col items-center justify-center space-y-3 text-ink-secondary">
        <Loader2 className="w-8 h-8 text-accent animate-spin" />
        <p className="text-sm font-medium">Loading NotebookLM Studio...</p>
      </div>
    );
  }

  if (error || !notebook) {
    return (
      <div className="h-screen w-screen bg-canvas flex flex-col items-center justify-center p-6 text-center">
        <div className="h-14 w-14 rounded-2xl bg-rose-500/10 border border-rose-500/25 flex items-center justify-center text-rose-500 mb-4">
          <AlertCircle className="w-7 h-7" />
        </div>
        <h2 className="font-serif text-2xl font-medium text-ink-primary mb-2">
          Notebook Unavailable
        </h2>
        <p className="text-sm text-ink-secondary max-w-sm mb-6">
          {error || "The notebook could not be retrieved or you do not have permission to view it."}
        </p>
        <Link
          href="/notebooks"
          className="inline-flex items-center space-x-2 px-4 py-2 bg-panel hover:bg-elevated border border-hairline text-ink-primary rounded-xl text-xs font-semibold transition-colors"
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
