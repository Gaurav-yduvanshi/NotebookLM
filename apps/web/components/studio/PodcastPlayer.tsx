"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Play,
  Pause,
  RotateCcw,
  RotateCw,
  Volume2,
  VolumeX,
  Download,
  Search,
  Headphones,
  RefreshCw,
  AlertCircle,
  ArrowDownCircle,
  Sparkles,
} from "lucide-react";
import { Artifact, DialogueTurn, PodcastContent } from "../../lib/types";
import { formatAudioTime, useAudioSync } from "../../hooks/useAudioSync";

interface PodcastPlayerProps {
  artifact: Artifact;
  onRefreshArtifact?: () => Promise<void>;
}

export function PodcastPlayer({
  artifact,
  onRefreshArtifact,
}: PodcastPlayerProps) {
  const content = (artifact.content || {}) as PodcastContent;
  const turns: DialogueTurn[] = useMemo(
    () => (Array.isArray(content.script) ? content.script : []),
    [content.script]
  );

  const [transcriptSearch, setTranscriptSearch] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const [userScrolledAway, setUserScrolledAway] = useState(false);

  const turnRefs = useRef<Map<number, HTMLButtonElement>>(new Map());
  const transcriptContainerRef = useRef<HTMLDivElement | null>(null);

  const {
    audioRef,
    isPlaying,
    currentTime,
    duration,
    playbackRate,
    isMuted,
    audioError,
    activeTurnIndex,
    togglePlay,
    seekTo,
    skipBy,
    cyclePlaybackRate,
    toggleMute,
    audioHandlers,
  } = useAudioSync({
    audioUrl: artifact.audio_url,
    turns,
    initialDuration: content.total_duration_seconds || 0,
    onPlaybackError: onRefreshArtifact,
  });

  // Smooth auto-scroll when active turn changes
  useEffect(() => {
    if (!autoScroll || userScrolledAway || activeTurnIndex < 0) return;
    const el = turnRefs.current.get(activeTurnIndex);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [activeTurnIndex, autoScroll, userScrolledAway]);

  const filteredTurns = useMemo(() => {
    const q = transcriptSearch.trim().toLowerCase();
    if (!q) return turns;
    return turns.filter(
      (t) =>
        t.text.toLowerCase().includes(q) ||
        t.speaker_name.toLowerCase().includes(q)
    );
  }, [turns, transcriptSearch]);

  const activeTurn = activeTurnIndex >= 0 ? turns[activeTurnIndex] : null;
  const safeDuration = duration > 0 ? duration : content.total_duration_seconds || 1;
  const progressPct = Math.min(100, Math.max(0, (currentTime / safeDuration) * 100));

  const jumpToLive = () => {
    setUserScrolledAway(false);
    setAutoScroll(true);
    if (activeTurnIndex >= 0) {
      const el = turnRefs.current.get(activeTurnIndex);
      el?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  };

  return (
    <div className="space-y-4">
      <audio
        ref={audioRef}
        src={artifact.audio_url || undefined}
        preload="metadata"
        {...audioHandlers}
      />

      {/* ── Audio Deck Card ─────────────────────────────────────────────────── */}
      <div className="p-4 rounded-2xl bg-gradient-to-br from-slate-900/90 via-slate-900/80 to-violet-950/30 border border-violet-500/25 shadow-lg space-y-4">
        {/* Top Metadata & Active Speaker */}
        <div className="flex items-start justify-between gap-2">
          <div className="space-y-1 min-w-0">
            <div className="flex items-center space-x-2">
              <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/30">
                <Headphones className="w-3 h-3" />
                <span>{content.tts_provider || "tts"}</span>
                {content.runtime_device ? (
                  <span className="text-violet-400/80">• {content.runtime_device}</span>
                ) : null}
              </span>
              {content.loudness_lufs ? (
                <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-white/[0.04] text-slate-400 border border-white/[0.08]">
                  {content.loudness_lufs} LUFS
                </span>
              ) : null}
              {content.measured_wpm ? (
                <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-white/[0.04] text-slate-400 border border-white/[0.08]">
                  {Math.round(content.measured_wpm)} WPM
                </span>
              ) : null}
            </div>
            {content.overview && (
              <p className="text-xs text-slate-300 leading-relaxed line-clamp-2">
                {content.overview}
              </p>
            )}
          </div>

          {artifact.audio_url && (
            <a
              href={artifact.audio_url}
              download={`${(content.title || "podcast").replace(/[^a-z0-9-_]/gi, "_")}.mp3`}
              target="_blank"
              rel="noopener noreferrer"
              className="p-2 rounded-lg text-slate-400 hover:text-white bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] transition-colors flex-shrink-0"
              title="Download MP3"
            >
              <Download className="w-3.5 h-3.5" />
            </a>
          )}
        </div>

        {/* Hosts & Active Speaker Indicator */}
        <div className="flex flex-wrap items-center gap-2">
          {(content.hosts && content.hosts.length > 0
            ? content.hosts
            : [
                { id: "host_1", name: "Alex", role: "Analyst", voice_id: "" },
                { id: "host_2", name: "Maya", role: "Storyteller", voice_id: "" },
              ]
          ).map((host) => {
            const isSpeaking = isPlaying && activeTurn?.speaker === host.id;
            const isHost1 = host.id === "host_1";
            return (
              <div
                key={host.id}
                className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-full text-[11px] border transition-all ${
                  isSpeaking
                    ? isHost1
                      ? "bg-violet-500/20 border-violet-400 text-violet-200 shadow-sm shadow-violet-500/20"
                      : "bg-amber-500/20 border-amber-400 text-amber-200 shadow-sm shadow-amber-500/20"
                    : "bg-white/[0.03] border-white/[0.08] text-slate-400"
                }`}
              >
                <span
                  className={`w-2 h-2 rounded-full ${
                    isSpeaking
                      ? isHost1
                        ? "bg-violet-400 animate-ping"
                        : "bg-amber-400 animate-ping"
                      : isHost1
                      ? "bg-violet-500/50"
                      : "bg-amber-500/50"
                  }`}
                />
                <span className="font-semibold">{host.name}</span>
                <span className="text-[10px] opacity-75">({host.role})</span>
              </div>
            );
          })}
        </div>

        {/* Applied User Rules Chips */}
        {content.applied_rules && content.applied_rules.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <span className="text-[10px] uppercase tracking-wider text-slate-500 flex items-center space-x-1">
              <Sparkles className="w-3 h-3 text-violet-400" />
              <span>Rules:</span>
            </span>
            {content.applied_rules.map((rule, idx) => (
              <span
                key={idx}
                className="px-2 py-0.5 rounded-md text-[10px] bg-violet-500/10 text-violet-200 border border-violet-500/20"
              >
                {rule}
              </span>
            ))}
          </div>
        )}

        {/* Audio Error / Missing URL Notice */}
        {(!artifact.audio_url || audioError) && (
          <div className="flex items-center justify-between p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/25 text-xs text-rose-300">
            <div className="flex items-center space-x-2">
              <AlertCircle className="w-4 h-4 flex-shrink-0" />
              <span>{audioError || "Audio stream URL unavailable."}</span>
            </div>
            {onRefreshArtifact && (
              <button
                onClick={onRefreshArtifact}
                className="flex items-center space-x-1 px-2 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-[11px] font-medium transition-colors"
              >
                <RefreshCw className="w-3 h-3" />
                <span>Refresh</span>
              </button>
            )}
          </div>
        )}

        {/* Scrubber with Turn Boundary Tick Markers */}
        <div className="space-y-1.5">
          <div className="relative flex items-center">
            <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden pointer-events-none">
              <div
                className="h-full bg-gradient-to-r from-violet-500 to-fuchsia-400 transition-[width] duration-75"
                style={{ width: `${progressPct}%` }}
              />
            </div>
            {/* Turn boundary markers */}
            <div className="absolute inset-0 pointer-events-none">
              {turns.slice(1).map((t) => (
                <span
                  key={t.index}
                  className="absolute top-0 bottom-0 w-[1px] bg-white/25"
                  style={{
                    left: `${Math.min(100, Math.max(0, (t.start_sec / safeDuration) * 100))}%`,
                  }}
                />
              ))}
            </div>
            <input
              type="range"
              aria-label="Podcast playback scrubber"
              min={0}
              max={safeDuration}
              step={0.05}
              value={currentTime}
              onChange={(e) => seekTo(parseFloat(e.target.value), isPlaying)}
              className="absolute inset-0 w-full opacity-0 cursor-pointer"
            />
          </div>
          <div className="flex items-center justify-between text-[11px] font-mono text-slate-400">
            <span>{formatAudioTime(currentTime)}</span>
            <span>
              {activeTurn
                ? `Turn ${activeTurn.index + 1}/${turns.length} • ${activeTurn.speaker_name}`
                : `${turns.length} turns`}
            </span>
            <span>{formatAudioTime(safeDuration)}</span>
          </div>
        </div>

        {/* Transport Controls */}
        <div className="flex items-center justify-between pt-1">
          <button
            onClick={cyclePlaybackRate}
            className="px-2.5 py-1 rounded-lg text-[11px] font-mono font-semibold text-slate-300 hover:text-white bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] transition-colors"
            title="Playback Speed"
          >
            {playbackRate}x
          </button>

          <div className="flex items-center space-x-3">
            <button
              onClick={() => skipBy(-10)}
              className="p-2 rounded-full text-slate-300 hover:text-white hover:bg-white/[0.06] transition-colors"
              title="Rewind 10s"
            >
              <RotateCcw className="w-4 h-4" />
            </button>

            <button
              onClick={togglePlay}
              disabled={!artifact.audio_url}
              className="p-3 rounded-full bg-violet-600 hover:bg-violet-500 disabled:bg-slate-800 disabled:text-slate-600 text-white shadow-lg shadow-violet-600/30 transition-all active:scale-95"
              title={isPlaying ? "Pause" : "Play"}
            >
              {isPlaying ? (
                <Pause className="w-5 h-5" />
              ) : (
                <Play className="w-5 h-5 ml-0.5" />
              )}
            </button>

            <button
              onClick={() => skipBy(15)}
              className="p-2 rounded-full text-slate-300 hover:text-white hover:bg-white/[0.06] transition-colors"
              title="Forward 15s"
            >
              <RotateCw className="w-4 h-4" />
            </button>
          </div>

          <button
            onClick={toggleMute}
            className="p-2 rounded-lg text-slate-300 hover:text-white bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] transition-colors"
            title={isMuted ? "Unmute" : "Mute"}
          >
            {isMuted ? (
              <VolumeX className="w-4 h-4 text-rose-400" />
            ) : (
              <Volume2 className="w-4 h-4" />
            )}
          </button>
        </div>
      </div>

      {/* ── Synchronized Transcript Navigation ───────────────────────────────── */}
      <div className="space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="relative flex-1">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={transcriptSearch}
              onChange={(e) => setTranscriptSearch(e.target.value)}
              placeholder="Search transcript..."
              className="w-full bg-slate-900 border border-white/[0.08] rounded-lg pl-8 pr-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-violet-500/50"
            />
          </div>

          <button
            onClick={() => {
              const next = !autoScroll;
              setAutoScroll(next);
              if (next) setUserScrolledAway(false);
            }}
            className={`px-2.5 py-1.5 rounded-lg text-[11px] font-medium border transition-colors ${
              autoScroll && !userScrolledAway
                ? "bg-violet-500/15 text-violet-300 border-violet-500/30"
                : "bg-white/[0.03] text-slate-400 border-white/[0.08] hover:text-white"
            }`}
            title="Toggle automatic transcript scrolling"
          >
            Auto-scroll
          </button>
        </div>

        {userScrolledAway && isPlaying && activeTurnIndex >= 0 && (
          <button
            onClick={jumpToLive}
            className="w-full flex items-center justify-center space-x-1.5 py-1.5 rounded-lg text-[11px] font-semibold bg-violet-500/15 hover:bg-violet-500/25 text-violet-300 border border-violet-500/30 transition-colors"
          >
            <ArrowDownCircle className="w-3.5 h-3.5" />
            <span>Jump to active speaker turn</span>
          </button>
        )}

        <div
          ref={transcriptContainerRef}
          onWheel={() => {
            if (isPlaying) setUserScrolledAway(true);
          }}
          className="space-y-2 max-h-[420px] overflow-y-auto pr-1"
        >
          {filteredTurns.map((turn) => {
            const isActive = turn.index === activeTurnIndex;
            const isHost1 = turn.speaker === "host_1";

            return (
              <button
                key={turn.index}
                type="button"
                ref={(el) => {
                  if (el) {
                    turnRefs.current.set(turn.index, el);
                  } else {
                    turnRefs.current.delete(turn.index);
                  }
                }}
                onClick={() => {
                  setUserScrolledAway(false);
                  seekTo(turn.start_sec, true);
                }}
                className={`w-full text-left p-3 rounded-xl border transition-all ${
                  isActive
                    ? isHost1
                      ? "bg-violet-500/15 border-violet-400/60 shadow-sm shadow-violet-500/15"
                      : "bg-amber-500/15 border-amber-400/60 shadow-sm shadow-amber-500/15"
                    : "bg-slate-900/40 hover:bg-slate-900/80 border-white/[0.06] hover:border-white/[0.15]"
                }`}
              >
                <div className="flex items-center justify-between mb-1.5">
                  <div className="flex items-center space-x-2">
                    <span
                      className={`h-5 w-5 rounded-full flex items-center justify-center text-[10px] font-bold ${
                        isHost1
                          ? "bg-violet-500/25 text-violet-200 border border-violet-400/40"
                          : "bg-amber-500/25 text-amber-200 border border-amber-400/40"
                      }`}
                    >
                      {turn.speaker_name.slice(0, 1).toUpperCase()}
                    </span>
                    <span
                      className={`text-xs font-semibold ${
                        isActive
                          ? "text-white"
                          : isHost1
                          ? "text-violet-300"
                          : "text-amber-300"
                      }`}
                    >
                      {turn.speaker_name}
                    </span>
                    {isActive && isPlaying && (
                      <span className="px-1.5 py-0.2 rounded-full text-[9px] font-bold uppercase tracking-wider bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 animate-pulse">
                        Speaking
                      </span>
                    )}
                  </div>

                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-white/[0.05] text-slate-400 border border-white/[0.06]">
                    {formatAudioTime(turn.start_sec)}
                  </span>
                </div>

                <p
                  className={`text-xs leading-relaxed ${
                    isActive ? "text-slate-100" : "text-slate-300"
                  }`}
                >
                  {turn.text}
                </p>
              </button>
            );
          })}

          {filteredTurns.length === 0 && (
            <div className="p-6 text-center text-xs text-slate-500 border border-dashed border-white/[0.08] rounded-xl">
              No transcript turns match &ldquo;{transcriptSearch}&rdquo;.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
