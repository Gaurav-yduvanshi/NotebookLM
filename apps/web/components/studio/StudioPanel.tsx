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
  Plus,
} from "lucide-react";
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

interface StudioPanelProps {
  notebookId: string;
  selectedSourceIds: string[];
  sources: Source[];
  refreshTrigger?: number;
  focusArtifactId?: string | null;
  onClearFocusArtifact?: () => void;
  selectedTtsProvider?: TTSProviderName;
  onTtsProviderChange?: (provider: TTSProviderName) => void;
}

export function StudioPanel({
  notebookId,
  selectedSourceIds,
  sources,
  refreshTrigger = 0,
  focusArtifactId = null,
  onClearFocusArtifact,
  selectedTtsProvider,
  onTtsProviderChange,
}: StudioPanelProps) {
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [loading, setLoading] = useState(true);
  const [generatingKind, setGeneratingKind] = useState<ArtifactKind | null>(null);
  const [activeArtifact, setActiveArtifact] = useState<Artifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Audio Overview model & customization state (Day 19-20)
  const [ttsModels, setTtsModels] = useState<TTSModelOption[]>([]);
  const [localTtsProvider, setLocalTtsProvider] = useState<TTSProviderName>("kokoro");
  const [audioConfigOpen, setAudioConfigOpen] = useState(false);
  const [audioDurationMin, setAudioDurationMin] = useState<number>(4.0);
  const [audioInstructions, setAudioInstructions] = useState<string>("");

  const activeTtsProvider = selectedTtsProvider || localTtsProvider;
  const setActiveTtsProvider = (provider: TTSProviderName) => {
    setLocalTtsProvider(provider);
    onTtsProviderChange?.(provider);
  };

  // Ready sources count
  const readySources = sources.filter((s) => s.status === "ready");
  const effectiveSourcesCount =
    selectedSourceIds.length > 0 ? selectedSourceIds.length : readySources.length;

  // Fetch artifacts for this notebook
  const fetchArtifacts = useCallback(async () => {
    if (!notebookId) return;
    try {
      const data = await api.getArtifacts(notebookId);
      setArtifacts(data);
      setError(null);
    } catch (err: any) {
      console.error("Failed to load artifacts:", err);
      setError(err.message || "Failed to load studio artifacts");
    } finally {
      setLoading(false);
    }
  }, [notebookId]);

  useEffect(() => {
    fetchArtifacts();
  }, [fetchArtifacts, refreshTrigger]);

  // Fetch selectable TTS models & runtime capabilities
  useEffect(() => {
    let cancelled = false;
    api
      .getTTSModels()
      .then((models) => {
        if (cancelled) return;
        setTtsModels(models);
        const def = models.find((m) => m.is_default && m.available) || models.find((m) => m.available);
        if (def && !selectedTtsProvider) {
          setLocalTtsProvider(def.provider);
          onTtsProviderChange?.(def.provider);
        }
      })
      .catch((err) => {
        console.debug("Failed to load TTS models:", err);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Auto-open focused artifact (e.g., clicked from Chat) once ready
  useEffect(() => {
    if (!focusArtifactId) return;
    const match = artifacts.find((a) => a.id === focusArtifactId);
    if (match && match.status === "ready") {
      setActiveArtifact(match);
      onClearFocusArtifact?.();
    }
  }, [focusArtifactId, artifacts, onClearFocusArtifact]);

  // Polling for active artifacts (queued or running)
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

  // Handle generation trigger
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

      // Optimistically add queued artifact
      const newArtifact: Artifact = {
        id: resp.artifact_id,
        notebook_id: notebookId,
        kind,
        source_ids: selectedSourceIds.length > 0 ? selectedSourceIds : readySources.map((s) => s.id),
        status: "queued",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      setArtifacts((prev) => [newArtifact, ...prev]);
      if (kind === "audio") {
        setAudioConfigOpen(false);
      }
    } catch (err: any) {
      console.error("Failed to trigger artifact generation:", err);
      alert(err.message || "Failed to generate artifact");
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
    } catch (err) {
      console.error("Failed to refresh artifact:", err);
    }
  }, [activeArtifact]);

  // Handle delete
  const handleDeleteArtifact = async (id: string) => {
    try {
      await api.deleteArtifact(id);
      setArtifacts((prev) => prev.filter((a) => a.id !== id));
      if (activeArtifact?.id === id) {
        setActiveArtifact(null);
      }
    } catch (err: any) {
      console.error("Failed to delete artifact:", err);
      alert(err.message || "Failed to delete artifact");
    }
  };

  // If viewing a single artifact, render ArtifactViewer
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
      />
    );
  }

  return (
    <div className="h-full flex flex-col bg-slate-950 text-slate-100 overflow-hidden">
      {/* ── Studio Header ─────────────────────────────────────────────────── */}
      <div className="px-5 py-4 border-b border-white/[0.06] bg-slate-900/40 backdrop-blur-md flex items-center justify-between flex-shrink-0">
        <div>
          <h2 className="text-sm font-bold tracking-tight text-white flex items-center space-x-2">
            <Sparkles className="w-4 h-4 text-blue-400" />
            <span>Studio</span>
          </h2>
          <p className="text-[11px] text-slate-400">
            Synthesize cross-document artifacts via Cached Map-Reduce
          </p>
        </div>

        <button
          onClick={() => fetchArtifacts()}
          disabled={loading}
          className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
          title="Refresh Studio Artifacts"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>

      {/* ── Scrollable Body ───────────────────────────────────────────────── */}
      <div className="flex-1 overflow-y-auto px-5 py-5 space-y-6">
        {/* Source Scope Pill */}
        <div className="flex items-center justify-between p-3 rounded-xl bg-white/[0.02] border border-white/[0.06]">
          <span className="text-xs text-slate-400">Target Grounding Scope:</span>
          <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-blue-500/10 text-blue-300 border border-blue-500/20">
            {effectiveSourcesCount} Source{effectiveSourcesCount === 1 ? "" : "s"} Selected
          </span>
        </div>

        {/* ── Studio Generators Grid ────────────────────────────────────────── */}
        <div className="space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-slate-400">
            Create Studio Output
          </div>

          <div className="grid grid-cols-1 gap-2.5">
            {/* 1. Study Guide */}
            <button
              onClick={() => handleGenerate("study_guide")}
              disabled={generatingKind !== null}
              className="w-full flex items-center space-x-3.5 p-3 rounded-xl bg-slate-900/40 hover:bg-slate-900/80 border border-emerald-500/20 hover:border-emerald-500/40 text-left transition-all group"
            >
              <div className="h-9 w-9 rounded-lg bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400 flex-shrink-0 group-hover:scale-105 transition-transform">
                {generatingKind === "study_guide" ? (
                  <Loader2 className="w-4 h-4 animate-spin text-emerald-400" />
                ) : (
                  <BookOpen className="w-4 h-4" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-xs font-semibold text-slate-100 group-hover:text-white flex items-center justify-between">
                  <span>Study Guide</span>
                  <ChevronRight className="w-3.5 h-3.5 text-slate-500 group-hover:text-emerald-400 transition-colors" />
                </div>
                <div className="text-[11px] text-slate-400 truncate">
                  Glossary, core concepts, practice quiz & essay prompts
                </div>
              </div>
            </button>

            {/* 2. FAQ */}
            <button
              onClick={() => handleGenerate("faq")}
              disabled={generatingKind !== null}
              className="w-full flex items-center space-x-3.5 p-3 rounded-xl bg-slate-900/40 hover:bg-slate-900/80 border border-amber-500/20 hover:border-amber-500/40 text-left transition-all group"
            >
              <div className="h-9 w-9 rounded-lg bg-amber-500/10 border border-amber-500/20 flex items-center justify-center text-amber-400 flex-shrink-0 group-hover:scale-105 transition-transform">
                {generatingKind === "faq" ? (
                  <Loader2 className="w-4 h-4 animate-spin text-amber-400" />
                ) : (
                  <FileQuestion className="w-4 h-4" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-xs font-semibold text-slate-100 group-hover:text-white flex items-center justify-between">
                  <span>FAQ</span>
                  <ChevronRight className="w-3.5 h-3.5 text-slate-500 group-hover:text-amber-400 transition-colors" />
                </div>
                <div className="text-[11px] text-slate-400 truncate">
                  Frequently asked questions & grounded answers
                </div>
              </div>
            </button>

            {/* 3. Timeline */}
            <button
              onClick={() => handleGenerate("timeline")}
              disabled={generatingKind !== null}
              className="w-full flex items-center space-x-3.5 p-3 rounded-xl bg-slate-900/40 hover:bg-slate-900/80 border border-rose-500/20 hover:border-rose-500/40 text-left transition-all group"
            >
              <div className="h-9 w-9 rounded-lg bg-rose-500/10 border border-rose-500/20 flex items-center justify-center text-rose-400 flex-shrink-0 group-hover:scale-105 transition-transform">
                {generatingKind === "timeline" ? (
                  <Loader2 className="w-4 h-4 animate-spin text-rose-400" />
                ) : (
                  <Clock className="w-4 h-4" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-xs font-semibold text-slate-100 group-hover:text-white flex items-center justify-between">
                  <span>Timeline</span>
                  <ChevronRight className="w-3.5 h-3.5 text-slate-500 group-hover:text-rose-400 transition-colors" />
                </div>
                <div className="text-[11px] text-slate-400 truncate">
                  Chronological event mapping & developmental phases
                </div>
              </div>
            </button>

            {/* 4. Briefing Doc (Executive Summary) */}
            <button
              onClick={() => handleGenerate("summary")}
              disabled={generatingKind !== null}
              className="w-full flex items-center space-x-3.5 p-3 rounded-xl bg-slate-900/40 hover:bg-slate-900/80 border border-cyan-500/20 hover:border-cyan-500/40 text-left transition-all group"
            >
              <div className="h-9 w-9 rounded-lg bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400 flex-shrink-0 group-hover:scale-105 transition-transform">
                {generatingKind === "summary" ? (
                  <Loader2 className="w-4 h-4 animate-spin text-cyan-400" />
                ) : (
                  <FileText className="w-4 h-4" />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-xs font-semibold text-slate-100 group-hover:text-white flex items-center justify-between">
                  <span>Briefing Doc</span>
                  <ChevronRight className="w-3.5 h-3.5 text-slate-500 group-hover:text-cyan-400 transition-colors" />
                </div>
                <div className="text-[11px] text-slate-400 truncate">
                  Executive summary, strategic takeaways & themes
                </div>
              </div>
            </button>

            {/* 5. Audio Overview (Two-Host Podcast + Model Selector) */}
            <div className="rounded-xl bg-slate-900/40 border border-violet-500/20 overflow-hidden transition-all">
              <button
                onClick={() => setAudioConfigOpen((open) => !open)}
                disabled={generatingKind !== null}
                className="w-full flex items-center space-x-3.5 p-3 hover:bg-slate-900/80 text-left transition-all group"
              >
                <div className="h-9 w-9 rounded-lg bg-violet-500/10 border border-violet-500/20 flex items-center justify-center text-violet-400 flex-shrink-0 group-hover:scale-105 transition-transform">
                  {generatingKind === "audio" ? (
                    <Loader2 className="w-4 h-4 animate-spin text-violet-400" />
                  ) : (
                    <Headphones className="w-4 h-4" />
                  )}
                </div>
                <div className="flex-1 min-w-0">
                  <div className="text-xs font-semibold text-slate-100 group-hover:text-white flex items-center justify-between">
                    <span>Audio Overview</span>
                    <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-violet-500/15 text-violet-300 border border-violet-500/30">
                      {activeTtsProvider}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 truncate">
                    Two-host AI podcast • Click to choose voice model &amp; rules
                  </div>
                </div>
              </button>

              {audioConfigOpen && (
                <div className="px-3 pb-3 pt-2 border-t border-white/[0.06] space-y-3 bg-slate-950/60">
                  {/* TTS Model Selector */}
                  <div className="space-y-1">
                    <label
                      htmlFor="studio-tts-model-select"
                      className="block text-[11px] font-medium text-slate-300"
                    >
                      Voice Synthesis Model
                    </label>
                    <select
                      id="studio-tts-model-select"
                      value={activeTtsProvider}
                      onChange={(e) =>
                        setActiveTtsProvider(e.target.value as TTSProviderName)
                      }
                      className="w-full bg-slate-900 border border-white/[0.1] rounded-lg px-2.5 py-1.5 text-xs text-slate-100 focus:outline-none focus:border-violet-500/60"
                    >
                      {ttsModels.length > 0 ? (
                        ttsModels.map((m) => (
                          <option
                            key={m.provider}
                            value={m.provider}
                            disabled={!m.available}
                          >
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
                      <p className="text-[10px] text-slate-400">
                        {selectedModelMeta.available
                          ? `${selectedModelMeta.runtime} • Voices: ${Object.values(selectedModelMeta.voices).join(", ")}`
                          : selectedModelMeta.unavailable_reason}
                      </p>
                    )}
                  </div>

                  {/* Target Duration Selector (140 WPM Calibrated) */}
                  <div className="space-y-1">
                    <div className="flex items-center justify-between text-[11px] font-medium text-slate-300">
                      <span>Target Length</span>
                      <span className="text-[10px] text-slate-500">~140 WPM</span>
                    </div>
                    <div className="grid grid-cols-3 gap-1.5">
                      {[
                        { label: "2m Quick", value: 2.0 },
                        { label: "3–5m Std", value: 4.0 },
                        { label: "7m Deep", value: 7.0 },
                      ].map((opt) => (
                        <button
                          key={opt.value}
                          type="button"
                          onClick={() => setAudioDurationMin(opt.value)}
                          className={`py-1 px-2 rounded-lg text-[11px] font-medium border transition-colors ${
                            audioDurationMin === opt.value
                              ? "bg-violet-500/20 text-violet-200 border-violet-400/50"
                              : "bg-slate-900/60 text-slate-400 border-white/[0.06] hover:text-white"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {/* Custom Focus & Style Rules */}
                  <div className="space-y-1">
                    <label
                      htmlFor="studio-audio-rules"
                      className="block text-[11px] font-medium text-slate-300"
                    >
                      Focus &amp; Rules (Optional)
                    </label>
                    <textarea
                      id="studio-audio-rules"
                      rows={2}
                      value={audioInstructions}
                      onChange={(e) => setAudioInstructions(e.target.value)}
                      placeholder="e.g. Debate style, focus on Chapter 3 risks, explain for beginners..."
                      className="w-full bg-slate-900 border border-white/[0.08] rounded-lg px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-violet-500/60 resize-none"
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
                    className="w-full py-2 px-3 rounded-lg bg-violet-600 hover:bg-violet-500 disabled:bg-slate-800 disabled:text-slate-500 text-white text-xs font-semibold flex items-center justify-center space-x-2 transition-colors"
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
        </div>

        {/* ── Generated Artifacts Section ───────────────────────────────────── */}
        <div className="space-y-3 pt-2">
          <div className="flex items-center justify-between">
            <div className="text-xs font-bold uppercase tracking-wider text-slate-400">
              Generated Artifacts ({artifacts.length})
            </div>
          </div>

          {loading ? (
            <div className="p-6 text-center text-slate-500 space-y-2">
              <Loader2 className="w-5 h-5 animate-spin mx-auto text-blue-400" />
              <p className="text-xs">Loading studio artifacts...</p>
            </div>
          ) : artifacts.length === 0 ? (
            <div className="p-8 text-center rounded-xl bg-white/[0.01] border border-dashed border-white/[0.08] space-y-2">
              <Sparkles className="w-6 h-6 mx-auto text-slate-600" />
              <p className="text-xs text-slate-400">No artifacts generated yet</p>
              <p className="text-[11px] text-slate-500 max-w-xs mx-auto">
                Click any generator above to synthesize a Study Guide, FAQ, Timeline, or Briefing Doc.
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              {artifacts.map((art) => {
                const isReady = art.status === "ready";
                const isRunning = art.status === "running" || art.status === "queued";
                const isFailed = art.status === "failed";

                const kindLabels: Record<string, string> = {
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
                    className={`p-3 rounded-xl border transition-all ${
                      isReady
                        ? "bg-slate-900/40 hover:bg-slate-900/80 border-white/[0.08] hover:border-white/[0.18] cursor-pointer"
                        : "bg-slate-900/20 border-white/[0.04]"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center space-x-2.5 min-w-0">
                        {isRunning ? (
                          <Loader2 className="w-4 h-4 animate-spin text-blue-400 flex-shrink-0" />
                        ) : isFailed ? (
                          <AlertCircle className="w-4 h-4 text-rose-400 flex-shrink-0" />
                        ) : (
                          <Sparkles className="w-4 h-4 text-emerald-400 flex-shrink-0" />
                        )}

                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-slate-200 truncate">
                            {art.content?.title || kindLabels[art.kind] || art.kind}
                          </div>
                          <div className="text-[10px] text-slate-500 flex items-center space-x-2">
                            <span>{kindLabels[art.kind] || art.kind}</span>
                            <span>•</span>
                            <span>{new Date(art.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center space-x-2">
                        {isRunning && (
                          <span className="text-[10px] px-2 py-0.5 rounded-full bg-blue-500/10 text-blue-400 border border-blue-500/20 animate-pulse">
                            {art.status}
                          </span>
                        )}
                        {isFailed && (
                          <span className="text-[10px] px-2 py-0.5 rounded-full bg-rose-500/10 text-rose-400 border border-rose-500/20">
                            Failed
                          </span>
                        )}
                        {isReady && (
                          <ChevronRight className="w-4 h-4 text-slate-500" />
                        )}

                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteArtifact(art.id);
                          }}
                          className="p-1 rounded text-slate-500 hover:text-rose-400 transition-colors"
                          title="Delete Artifact"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
