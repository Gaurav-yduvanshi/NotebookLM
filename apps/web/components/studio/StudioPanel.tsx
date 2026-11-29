"use client";

import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  Sparkles,
  BookOpen,
  FileQuestion,
  Clock,
  FileText,
  Headphones,
  Loader2,
  Trash2,
  AlertCircle,
  ChevronRight,
  RefreshCw,
} from "lucide-react";
import { toast } from "sonner";
import {
  Artifact,
  ArtifactKind,
  AudioGenerationOptions,
  Source,
  TTSModelOption,
  TTSProviderName,
} from "../../lib/types";
import { api } from "../../lib/api";
import { ArtifactViewer } from "./ArtifactViewer";
import { ConfirmDialog } from "../ui/ConfirmDialog";

interface StudioPanelProps {
  notebookId: string;
  selectedSourceIds: string[];
  sources: Source[];
  refreshTrigger?: number;
  focusArtifactId?: string | null;
  onClearFocusArtifact?: () => void;
  selectedTtsProvider?: TTSProviderName;
  onTtsProviderChange?: (provider: TTSProviderName) => void;
  externalArtifactToOpen?: Artifact | null;
  onClearExternalArtifact?: () => void;
  isExpanded?: boolean;
  onToggleExpand?: () => void;
}

const VIBE_PRESETS = [
  { label: "Deep Dive", instruction: "Deep analytical discussion highlighting technical mechanics" },
  { label: "Debate", instruction: "Debate style weighing competing viewpoints and trade-offs" },
  { label: "Exam Prep", instruction: "Teach core definitions and likely exam questions clearly" },
  { label: "Quick Brief", instruction: "Fast executive overview of core conclusions" },
];

export function StudioPanel({
  notebookId,
  selectedSourceIds,
  sources,
  refreshTrigger = 0,
  focusArtifactId = null,
  onClearFocusArtifact,
  selectedTtsProvider,
  onTtsProviderChange,
  externalArtifactToOpen = null,
  onClearExternalArtifact,
  isExpanded = false,
  onToggleExpand,
}: StudioPanelProps) {
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [loading, setLoading] = useState(true);
  const [generatingKind, setGeneratingKind] = useState<ArtifactKind | null>(null);
  const [activeArtifact, setActiveArtifact] = useState<Artifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [ttsModels, setTtsModels] = useState<TTSModelOption[]>([]);
  const [localTtsProvider, setLocalTtsProvider] = useState<TTSProviderName>("kokoro");
  const [audioConfigOpen, setAudioConfigOpen] = useState(false);
  const [audioDurationMin, setAudioDurationMin] = useState<number>(4.0);
  const [audioInstructions, setAudioInstructions] = useState<string>("");

  const [deleteTarget, setDeleteTarget] = useState<Artifact | null>(null);
  const [deleting, setDeleting] = useState(false);

  const activeTtsProvider = selectedTtsProvider || localTtsProvider;
  const setActiveTtsProvider = (provider: TTSProviderName) => {
    setLocalTtsProvider(provider);
    onTtsProviderChange?.(provider);
  };

  const readySources = sources.filter((s) => s.status === "ready");
  const effectiveSourcesCount =
    selectedSourceIds.length > 0 ? selectedSourceIds.length : readySources.length;

  const fetchArtifacts = useCallback(async () => {
    if (!notebookId) return;
    try {
      const data = await api.getArtifacts(notebookId);
      setArtifacts(data);
      setError(null);
    } catch (err: any) {
      setError(err.message || "Failed to load studio artifacts");
    } finally {
      setLoading(false);
    }
  }, [notebookId]);

  useEffect(() => {
    fetchArtifacts();
  }, [fetchArtifacts, refreshTrigger]);

  useEffect(() => {
    let cancelled = false;
    api
      .getTTSModels()
      .then((models) => {
        if (cancelled) return;
        setTtsModels(models);
        const def =
          models.find((m) => m.is_default && m.available) ||
          models.find((m) => m.available);
        if (def && !selectedTtsProvider) {
          setLocalTtsProvider(def.provider);
          onTtsProviderChange?.(def.provider);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!focusArtifactId) return;
    const match = artifacts.find((a) => a.id === focusArtifactId);
    if (match && match.status === "ready") {
      setActiveArtifact(match);
      onClearFocusArtifact?.();
    }
  }, [focusArtifactId, artifacts, onClearFocusArtifact]);

  useEffect(() => {
    if (externalArtifactToOpen) {
      setActiveArtifact(externalArtifactToOpen);
      onClearExternalArtifact?.();
    }
  }, [externalArtifactToOpen, onClearExternalArtifact]);

  const pollTimerRef = useRef<NodeJS.Timeout | null>(null);
  useEffect(() => {
    const hasActive = artifacts.some(
      (a) => a.status === "queued" || a.status === "running"
    );
    if (hasActive) {
      pollTimerRef.current = setTimeout(() => {
        fetchArtifacts();
      }, 2500);
    }
    return () => {
      if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
    };
  }, [artifacts, fetchArtifacts]);

  const handleGenerate = async (
    kind: ArtifactKind,
    audioOptions?: AudioGenerationOptions
  ) => {
    setGeneratingKind(kind);
    try {
      const resp = await api.createArtifact(
        notebookId,
        kind,
        selectedSourceIds.length > 0 ? selectedSourceIds : undefined,
        audioOptions
      );

      const newArtifact: Artifact = {
        id: resp.artifact_id,
        notebook_id: notebookId,
        kind,
        source_ids:
          selectedSourceIds.length > 0
            ? selectedSourceIds
            : readySources.map((s) => s.id),
        status: "queued",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      setArtifacts((prev) => [newArtifact, ...prev]);
      toast.success("Queued synthesis in Studio");
      if (kind === "audio") {
        setAudioConfigOpen(false);
      }
    } catch (err: any) {
      toast.error(err.message || "Failed to generate artifact");
    } finally {
      setGeneratingKind(null);
    }
  };

  const selectedModelMeta = ttsModels.find((m) => m.provider === activeTtsProvider);

  const handleRefreshActiveArtifact = useCallback(async () => {
    if (!activeArtifact) return;
    try {
      const fresh = await api.getArtifact(activeArtifact.id);
      setActiveArtifact(fresh);
      setArtifacts((prev) => prev.map((a) => (a.id === fresh.id ? fresh : a)));
      return fresh;
    } catch (err) {
      console.error("Failed to refresh artifact:", err);
    }
  }, [activeArtifact]);

  const handleDeleteArtifact = async (id: string) => {
    await api.deleteArtifact(id);
    setArtifacts((prev) => prev.filter((a) => a.id !== id));
    if (activeArtifact?.id === id) {
      setActiveArtifact(null);
    }
    toast.success("Artifact deleted");
  };

  if (activeArtifact) {
    return (
      <ArtifactViewer
        artifact={activeArtifact}
        onBack={() => {
          setActiveArtifact(null);
          fetchArtifacts();
        }}
        onDelete={handleDeleteArtifact}
        onRefreshArtifact={handleRefreshActiveArtifact}
        isExpanded={isExpanded}
        onToggleExpand={onToggleExpand}
      />
    );
  }

  return (
    <div className="h-full flex flex-col bg-panel text-ink-primary overflow-hidden">
      {/* Studio Header */}
      <div className="px-4 py-3.5 border-b border-hairline bg-elevated/50 flex items-center justify-between flex-shrink-0">
        <div>
          <h2 className="font-serif text-base font-medium text-ink-primary flex items-center space-x-2">
            <Sparkles className="w-4 h-4 text-accent" />
            <span>Studio Lab</span>
          </h2>
          <p className="text-[11px] text-ink-muted">
            {effectiveSourcesCount} source{effectiveSourcesCount === 1 ? "" : "s"} in scope
          </p>
        </div>

        <button
          type="button"
          onClick={() => fetchArtifacts()}
          disabled={loading}
          className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-subtle transition-colors"
          title="Refresh Studio Artifacts"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 overflow-y-auto px-4 py-4 space-y-5">
        {error && (
          <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/25 text-rose-500 text-xs flex items-center gap-2">
            <AlertCircle className="w-4 h-4 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {/* 2x2 Generator Cards */}
        <div className="space-y-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
            Create Study Output
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            {[
              {
                kind: "study_guide" as ArtifactKind,
                title: "Study Guide",
                sub: "Quiz, Flashcards",
                icon: BookOpen,
                cls: "text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 border-emerald-500/25",
              },
              {
                kind: "summary" as ArtifactKind,
                title: "Briefing Doc",
                sub: "Key Themes",
                icon: FileText,
                cls: "text-cyan-600 dark:text-cyan-400 bg-cyan-500/10 border-cyan-500/25",
              },
              {
                kind: "faq" as ArtifactKind,
                title: "FAQ Guide",
                sub: "Q&A Breakdown",
                icon: FileQuestion,
                cls: "text-amber-600 dark:text-amber-400 bg-amber-500/10 border-amber-500/25",
              },
              {
                kind: "timeline" as ArtifactKind,
                title: "Timeline",
                sub: "Chronology",
                icon: Clock,
                cls: "text-rose-600 dark:text-rose-400 bg-rose-500/10 border-rose-500/25",
              },
            ].map((item) => {
              const Icon = item.icon;
              const isBusy = generatingKind === item.kind;
              return (
                <button
                  key={item.kind}
                  type="button"
                  onClick={() => handleGenerate(item.kind)}
                  disabled={generatingKind !== null}
                  className="p-3 rounded-xl border border-hairline bg-canvas hover:bg-elevated/60 hover:border-accent/40 text-left transition-all group disabled:opacity-50"
                >
                  <div className={`h-8 w-8 rounded-lg border flex items-center justify-center mb-2 ${item.cls}`}>
                    {isBusy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Icon className="w-4 h-4" />}
                  </div>
                  <div className="text-xs font-semibold text-ink-primary group-hover:text-accent transition-colors">
                    {item.title}
                  </div>
                  <div className="text-[11px] text-ink-muted truncate">{item.sub}</div>
                </button>
              );
            })}
          </div>

          {/* Featured Audio Overview Card */}
          <div className="rounded-2xl bg-gradient-to-br from-canvas to-violet-500/5 border border-violet-500/30 overflow-hidden">
            <button
              type="button"
              onClick={() => setAudioConfigOpen((open) => !open)}
              disabled={generatingKind !== null}
              className="w-full flex items-center space-x-3 p-3.5 hover:bg-violet-500/5 text-left transition-colors"
            >
              <div className="h-9 w-9 rounded-xl bg-violet-500/15 border border-violet-500/30 flex items-center justify-center text-violet-600 dark:text-violet-300 flex-shrink-0">
                {generatingKind === "audio" ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Headphones className="w-4 h-4" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-xs font-semibold text-ink-primary flex items-center justify-between">
                  <span>Audio Overview (Alex &amp; Maya)</span>
                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-violet-500/15 text-violet-600 dark:text-violet-300 border border-violet-500/30">
                    {activeTtsProvider}
                  </span>
                </div>
                <div className="text-[11px] text-ink-muted truncate">
                  Two-host synced podcast • Customize length &amp; style
                </div>
              </div>
            </button>

            {audioConfigOpen && (
              <div className="px-3.5 pb-3.5 pt-2.5 border-t border-hairline space-y-3 bg-canvas/70">
                <div className="space-y-1">
                  <label htmlFor="studio-tts-model-select" className="block text-[11px] font-medium text-ink-secondary">
                    Voice Synthesis Engine
                  </label>
                  <select
                    id="studio-tts-model-select"
                    value={activeTtsProvider}
                    onChange={(e) => setActiveTtsProvider(e.target.value as TTSProviderName)}
                    className="w-full bg-panel border border-hairline rounded-xl px-2.5 py-1.5 text-xs text-ink-primary focus:outline-none focus:border-violet-500"
                  >
                    {ttsModels.length > 0 ? (
                      ttsModels.map((m) => (
                        <option key={m.provider} value={m.provider} disabled={!m.available}>
                          {m.label}
                          {!m.available ? " (Not Configured)" : ""}
                        </option>
                      ))
                    ) : (
                      <>
                        <option value="kokoro">Kokoro-82M (Local Neural)</option>
                        <option value="edge">Edge Neural TTS (Cloud)</option>
                        <option value="openai">OpenAI TTS</option>
                        <option value="nvidia">NVIDIA Magpie NIM</option>
                      </>
                    )}
                  </select>
                  {selectedModelMeta && (
                    <p className="text-[10px] text-ink-muted">
                      {selectedModelMeta.available
                        ? `${selectedModelMeta.runtime} • Voices: ${Object.values(selectedModelMeta.voices).join(", ")}`
                        : selectedModelMeta.unavailable_reason}
                    </p>
                  )}
                </div>

                <div className="space-y-1">
                  <div className="flex items-center justify-between text-[11px] font-medium text-ink-secondary">
                    <span>Length</span>
                    <span className="font-mono text-ink-muted">~140 WPM</span>
                  </div>
                  <div className="grid grid-cols-3 gap-1.5">
                    {[
                      { label: "2m Quick", value: 2.0 },
                      { label: "4m Std", value: 4.0 },
                      { label: "7m Deep", value: 7.0 },
                    ].map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setAudioDurationMin(opt.value)}
                        className={`py-1.5 px-2 rounded-lg text-[11px] font-medium border transition-colors ${
                          audioDurationMin === opt.value
                            ? "bg-violet-500/20 text-violet-600 dark:text-violet-200 border-violet-500/45"
                            : "bg-panel text-ink-secondary border-hairline hover:text-ink-primary"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <span className="block text-[11px] font-medium text-ink-secondary">
                    Style Presets &amp; Focus
                  </span>
                  <div className="flex flex-wrap gap-1">
                    {VIBE_PRESETS.map((v) => (
                      <button
                        key={v.label}
                        type="button"
                        onClick={() => setAudioInstructions(v.instruction)}
                        className="px-2 py-0.5 rounded-full text-[10px] border border-hairline bg-panel hover:bg-elevated text-ink-secondary hover:text-ink-primary"
                      >
                        + {v.label}
                      </button>
                    ))}
                  </div>
                  <textarea
                    rows={2}
                    value={audioInstructions}
                    onChange={(e) => setAudioInstructions(e.target.value)}
                    placeholder="Optional topic focus, audience level, or rules..."
                    className="w-full bg-panel border border-hairline rounded-xl px-2.5 py-1.5 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-violet-500 resize-none"
                  />
                </div>

                <button
                  type="button"
                  disabled={
                    generatingKind !== null ||
                    (selectedModelMeta ? !selectedModelMeta.available : false)
                  }
                  onClick={() =>
                    handleGenerate("audio", {
                      tts_provider: activeTtsProvider,
                      tts_model: selectedModelMeta?.model,
                      target_duration_minutes: audioDurationMin,
                      custom_instructions: audioInstructions.trim() || undefined,
                    })
                  }
                  className="w-full py-2 px-3 rounded-xl bg-violet-600 hover:bg-violet-500 disabled:opacity-45 text-white text-xs font-semibold flex items-center justify-center space-x-2 transition-colors"
                >
                  {generatingKind === "audio" ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Headphones className="w-3.5 h-3.5" />
                  )}
                  <span>Generate Audio Overview</span>
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Generated Artifacts List */}
        <div className="space-y-2.5 pt-1">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
            Generated Artifacts ({artifacts.length})
          </div>

          {loading ? (
            <div className="p-6 text-center text-ink-muted space-y-2">
              <Loader2 className="w-5 h-5 animate-spin mx-auto text-accent" />
              <p className="text-xs">Loading artifacts...</p>
            </div>
          ) : artifacts.length === 0 ? (
            <div className="p-6 text-center rounded-2xl border border-dashed border-hairline text-ink-muted space-y-1.5">
              <Sparkles className="w-5 h-5 mx-auto opacity-50" />
              <p className="text-xs font-medium text-ink-secondary">No artifacts yet</p>
              <p className="text-[11px]">
                Pick a card above to generate study aids or podcasts.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              {artifacts.map((art) => {
                const isReady = art.status === "ready";
                const isRunning = art.status === "running" || art.status === "queued";
                const isFailed = art.status === "failed";
                const labels: Record<string, string> = {
                  summary: "Briefing Doc",
                  faq: "FAQ Guide",
                  study_guide: "Study Guide",
                  timeline: "Timeline",
                  audio: "Audio Overview",
                };

                return (
                  <div
                    key={art.id}
                    onClick={() => isReady && setActiveArtifact(art)}
                    className={`p-3 rounded-xl border transition-all flex items-center justify-between gap-2 ${
                      isReady
                        ? "bg-canvas hover:bg-elevated/60 border-hairline hover:border-accent/40 cursor-pointer"
                        : "bg-canvas/40 border-hairline opacity-80"
                    }`}
                  >
                    <div className="flex items-center space-x-2.5 min-w-0">
                      {isRunning ? (
                        <Loader2 className="w-4 h-4 animate-spin text-accent flex-shrink-0" />
                      ) : isFailed ? (
                        <AlertCircle className="w-4 h-4 text-rose-500 flex-shrink-0" />
                      ) : (
                        <Sparkles className="w-4 h-4 text-emerald-500 flex-shrink-0" />
                      )}

                      <div className="min-w-0">
                        <div className="text-xs font-semibold text-ink-primary truncate">
                          {art.content?.title || labels[art.kind] || art.kind}
                        </div>
                        <div className="text-[10px] text-ink-muted flex items-center space-x-1.5">
                          <span>{labels[art.kind] || art.kind}</span>
                          <span>&bull;</span>
                          <span>
                            {new Date(art.created_at).toLocaleTimeString([], {
                              hour: "2-digit",
                              minute: "2-digit",
                            })}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center space-x-1.5 flex-shrink-0">
                      {isRunning && (
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-accent-soft text-accent animate-pulse">
                          {art.status}
                        </span>
                      )}
                      {isFailed && (
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-rose-500/10 text-rose-500">
                          Failed
                        </span>
                      )}
                      {isReady && <ChevronRight className="w-4 h-4 text-ink-muted" />}
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setDeleteTarget(art);
                        }}
                        className="p-1 rounded-lg text-ink-muted hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
                        title="Delete Artifact"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title="Delete Studio Artifact?"
        description="This permanently removes this generated artifact from your notebook."
        confirmLabel="Delete"
        loading={deleting}
        onConfirm={async () => {
          if (!deleteTarget) return;
          setDeleting(true);
          try {
            await handleDeleteArtifact(deleteTarget.id);
            setDeleteTarget(null);
          } catch (err: any) {
            toast.error(err.message || "Failed to delete artifact");
          } finally {
            setDeleting(false);
          }
        }}
      />
    </div>
  );
}
