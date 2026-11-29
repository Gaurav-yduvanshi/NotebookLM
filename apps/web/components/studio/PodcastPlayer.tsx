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
import { formatAudioTime } from "../../hooks/useAudioSync";
import { useAudioPlayer } from "../../contexts/AudioPlayerContext";

interface PodcastPlayerProps {
  artifact: Artifact;
  onRefreshArtifact?: () => Promise<Artifact | void>;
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

  const {
    activeArtifact,
    isPlaying,
    currentTime,
    duration,
    playbackRate,
    isMuted,
    audioError,
    activeTurnIndex,
    loadArtifact,
    togglePlay,
    seekTo,
    skipBy,
    cyclePlaybackRate,
    toggleMute,
  } = useAudioPlayer();

  // Bind this artifact to the persistent global AudioPlayerContext without stopping playback across tabs
  useEffect(() => {
    if (activeArtifact?.id !== artifact.id || activeArtifact?.audio_url !== artifact.audio_url) {
      loadArtifact(artifact, { onRefresh: onRefreshArtifact });
    }
  }, [artifact, activeArtifact?.id, activeArtifact?.audio_url, loadArtifact, onRefreshArtifact]);

  const isThisArtifactLoaded = activeArtifact?.id === artifact.id;
  const effectiveTime = isThisArtifactLoaded ? currentTime : 0;
  const effectiveDuration = isThisArtifactLoaded && duration > 0
    ? duration
    : content.total_duration_seconds || 1;
  const effectiveTurnIdx = isThisArtifactLoaded ? activeTurnIndex : -1;
  const effectivePlaying = isThisArtifactLoaded && isPlaying;

  useEffect(() => {
    if (!autoScroll || userScrolledAway || effectiveTurnIdx < 0) return;
    const el = turnRefs.current.get(effectiveTurnIdx);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }, [effectiveTurnIdx, autoScroll, userScrolledAway]);

  const filteredTurns = useMemo(() => {
    const q = transcriptSearch.trim().toLowerCase();
    if (!q) return turns;
    return turns.filter(
      (t) =>
        t.text.toLowerCase().includes(q) ||
        t.speaker_name.toLowerCase().includes(q)
    );
  }, [turns, transcriptSearch]);

  const activeTurn = effectiveTurnIdx >= 0 ? turns[effectiveTurnIdx] : null;
  const progressPct = Math.min(100, Math.max(0, (effectiveTime / effectiveDuration) * 100));

  const jumpToLive = () => {
    setUserScrolledAway(false);
    setAutoScroll(true);
    if (effectiveTurnIdx >= 0) {
      turnRefs.current.get(effectiveTurnIdx)?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  };

  return (
    <div className="space-y-5">
      {/* Audio Deck Card */}
      <div className="p-5 rounded-2xl bg-gradient-to-br from-panel via-panel to-violet-500/10 border border-violet-500/25 shadow-panel space-y-4">
        <div className="flex items-start justify-between gap-2">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-violet-500/15 text-violet-600 dark:text-violet-300 border border-violet-500/30">
                <Headphones className="w-3 h-3" />
                <span>{content.tts_provider || "tts"}</span>
                {content.runtime_device ? (
                  <span className="opacity-75">&bull; {content.runtime_device}</span>
                ) : null}
              </span>
              {content.loudness_lufs ? (
                <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-elevated text-ink-muted border border-hairline">
                  {content.loudness_lufs} LUFS
                </span>
              ) : null}
              {content.measured_wpm ? (
                <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-elevated text-ink-muted border border-hairline">
                  {Math.round(content.measured_wpm)} WPM
                </span>
              ) : null}
            </div>
            {content.overview && (
              <p className="text-xs text-ink-secondary leading-relaxed line-clamp-2">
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
              className="p-2 rounded-xl text-ink-secondary hover:text-ink-primary bg-elevated/70 hover:bg-elevated border border-hairline transition-colors flex-shrink-0"
              title="Download MP3"
            >
              <Download className="w-4 h-4" />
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
            const isSpeaking = effectivePlaying && activeTurn?.speaker === host.id;
            const isHost1 = host.id === "host_1";
            return (
              <div
                key={host.id}
                className={`flex items-center space-x-1.5 px-3 py-1 rounded-full text-[11px] border transition-all ${
                  isSpeaking
                    ? isHost1
                      ? "bg-violet-500/20 border-violet-400 text-violet-600 dark:text-violet-200 shadow-subtle"
                      : "bg-amber-500/20 border-amber-400 text-amber-700 dark:text-amber-200 shadow-subtle"
                    : "bg-canvas border-hairline text-ink-secondary"
                }`}
              >
                <span
                  className={`w-2 h-2 rounded-full ${
                    isSpeaking
                      ? isHost1
                        ? "bg-violet-500 animate-ping"
                        : "bg-amber-500 animate-ping"
                      : isHost1
                      ? "bg-violet-400/60"
                      : "bg-amber-400/60"
                  }`}
                />
                <span className="font-semibold">{host.name}</span>
                <span className="text-[10px] opacity-75">({host.role})</span>
              </div>
            );
          })}
        </div>

        {content.applied_rules && content.applied_rules.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[10px] uppercase tracking-wider text-ink-muted flex items-center space-x-1">
              <Sparkles className="w-3 h-3 text-violet-500" />
              <span>Rules:</span>
            </span>
            {content.applied_rules.map((rule, idx) => (
              <span
                key={idx}
                className="px-2 py-0.5 rounded-md text-[10px] bg-violet-500/10 text-violet-600 dark:text-violet-200 border border-violet-500/20"
              >
                {rule}
              </span>
            ))}
          </div>
        )}

        {(!artifact.audio_url || audioError) && (
          <div className="flex items-center justify-between p-2.5 rounded-xl bg-rose-500/10 border border-rose-500/25 text-xs text-rose-500 dark:text-rose-300">
            <div className="flex items-center space-x-2">
              <AlertCircle className="w-4 h-4 flex-shrink-0" />
              <span>{audioError || "Audio stream URL unavailable."}</span>
            </div>
            {onRefreshArtifact && (
              <button
                onClick={() => onRefreshArtifact()}
                className="flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-[11px] font-medium"
              >
                <RefreshCw className="w-3 h-3" />
                <span>Refresh</span>
              </button>
            )}
          </div>
        )}

        {/* Scrubber with Turn Boundary Tick Markers */}
        <div className="space-y-1.5">
          <div className="relative flex items-center py-1">
            <div className="w-full h-2 bg-subtle rounded-full overflow-hidden pointer-events-none">
              <div
                className="h-full bg-gradient-to-r from-violet-500 to-fuchsia-400 transition-[width] duration-75"
                style={{ width: `${progressPct}%` }}
              />
            </div>
            <div className="absolute inset-0 pointer-events-none">
              {turns.slice(1).map((t) => (
                <span
                  key={t.index}
                  className="absolute top-1 bottom-1 w-[1px] bg-ink-muted/30"
                  style={{
                    left: `${Math.min(100, Math.max(0, (t.start_sec / effectiveDuration) * 100))}%`,
                  }}
                />
              ))}
            </div>
            <input
              type="range"
              aria-label="Podcast playback scrubber"
              min={0}
              max={effectiveDuration}
              step={0.05}
              value={effectiveTime}
              onChange={(e) => {
                if (!isThisArtifactLoaded) {
                  loadArtifact(artifact, { onRefresh: onRefreshArtifact });
                }
                seekTo(parseFloat(e.target.value), effectivePlaying);
              }}
              className="absolute inset-0 w-full opacity-0 cursor-pointer"
            />
          </div>
          <div className="flex items-center justify-between text-[11px] font-mono text-ink-muted">
            <span>{formatAudioTime(effectiveTime)}</span>
            <span>
              {activeTurn
                ? `Turn ${activeTurn.index + 1}/${turns.length} • ${activeTurn.speaker_name}`
                : `${turns.length} turns`}
            </span>
            <span>{formatAudioTime(effectiveDuration)}</span>
          </div>
        </div>

        {/* Transport Controls */}
        <div className="flex items-center justify-between pt-1">
          <button
            type="button"
            onClick={cyclePlaybackRate}
            className="px-2.5 py-1 rounded-lg text-[11px] font-mono font-semibold text-ink-secondary hover:text-ink-primary bg-canvas hover:bg-elevated border border-hairline transition-colors"
          >
            {playbackRate}x
          </button>

          <div className="flex items-center space-x-3">
            <button
              type="button"
              onClick={() => skipBy(-10)}
              className="p-2 rounded-full text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
              title="Rewind 10s"
            >
              <RotateCcw className="w-4 h-4" />
            </button>

            <button
              type="button"
              onClick={() => {
                if (!isThisArtifactLoaded) {
                  loadArtifact(artifact, { autoPlay: true, onRefresh: onRefreshArtifact });
                } else {
                  togglePlay();
                }
              }}
              disabled={!artifact.audio_url}
              className="p-3.5 rounded-full bg-violet-600 hover:bg-violet-500 disabled:opacity-40 text-white shadow-panel transition-all active:scale-95"
              title={effectivePlaying ? "Pause" : "Play"}
            >
              {effectivePlaying ? <Pause className="w-5 h-5" /> : <Play className="w-5 h-5 ml-0.5" />}
            </button>

            <button
              type="button"
              onClick={() => skipBy(15)}
              className="p-2 rounded-full text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
              title="Forward 15s"
            >
              <RotateCw className="w-4 h-4" />
            </button>
          </div>

          <button
            type="button"
            onClick={toggleMute}
            className="p-2 rounded-lg text-ink-secondary hover:text-ink-primary bg-canvas hover:bg-elevated border border-hairline transition-colors"
          >
            {isMuted ? <VolumeX className="w-4 h-4 text-rose-500" /> : <Volume2 className="w-4 h-4" />}
          </button>
        </div>
      </div>

      {/* Synchronized Transcript */}
      <div className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="relative flex-1">
            <Search className="w-3.5 h-3.5 text-ink-muted absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={transcriptSearch}
              onChange={(e) => setTranscriptSearch(e.target.value)}
              placeholder="Search dialogue transcript..."
              className="w-full h-9 bg-panel border border-hairline rounded-xl pl-8 pr-3 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-violet-500"
            />
          </div>

          <button
            type="button"
            onClick={() => {
              const next = !autoScroll;
              setAutoScroll(next);
              if (next) setUserScrolledAway(false);
            }}
            className={`px-3 h-9 rounded-xl text-xs font-medium border transition-colors ${
              autoScroll && !userScrolledAway
                ? "bg-violet-500/15 text-violet-600 dark:text-violet-300 border-violet-500/35"
                : "bg-panel text-ink-secondary border-hairline hover:text-ink-primary"
            }`}
          >
            Auto-scroll
          </button>
        </div>

        {userScrolledAway && effectivePlaying && effectiveTurnIdx >= 0 && (
          <button
            type="button"
            onClick={jumpToLive}
            className="w-full flex items-center justify-center space-x-1.5 py-2 rounded-xl text-xs font-semibold bg-violet-500/15 hover:bg-violet-500/25 text-violet-600 dark:text-violet-300 border border-violet-500/30 transition-colors"
          >
            <ArrowDownCircle className="w-4 h-4" />
            <span>Jump to active speaker turn</span>
          </button>
        )}

        <div
          onWheel={() => {
            if (effectivePlaying) setUserScrolledAway(true);
          }}
          className="space-y-2.5 max-h-[460px] overflow-y-auto pr-1"
        >
          {filteredTurns.map((turn) => {
            const isActive = turn.index === effectiveTurnIdx;
            const isHost1 = turn.speaker === "host_1";

            return (
              <button
                key={turn.index}
                type="button"
                ref={(el) => {
                  if (el) turnRefs.current.set(turn.index, el);
                  else turnRefs.current.delete(turn.index);
                }}
                onClick={() => {
                  setUserScrolledAway(false);
                  if (!isThisArtifactLoaded) {
                    loadArtifact(artifact, { onRefresh: onRefreshArtifact });
                  }
                  seekTo(turn.start_sec, true);
                }}
                className={`w-full text-left p-3.5 rounded-xl border transition-all ${
                  isActive
                    ? isHost1
                      ? "bg-violet-500/15 border-violet-500/50 shadow-subtle"
                      : "bg-amber-500/15 border-amber-500/50 shadow-subtle"
                    : "bg-panel hover:bg-elevated/55 border-hairline"
                }`}
              >
                <div className="flex items-center justify-between mb-1.5">
                  <div className="flex items-center space-x-2">
                    <span
                      className={`h-5 w-5 rounded-full flex items-center justify-center text-[10px] font-bold ${
                        isHost1
                          ? "bg-violet-500/20 text-violet-600 dark:text-violet-200"
                          : "bg-amber-500/20 text-amber-700 dark:text-amber-200"
                      }`}
                    >
                      {turn.speaker_name.slice(0, 1).toUpperCase()}
                    </span>
                    <span
                      className={`text-xs font-semibold ${
                        isActive
                          ? "text-ink-primary"
                          : isHost1
                          ? "text-violet-600 dark:text-violet-300"
                          : "text-amber-600 dark:text-amber-300"
                      }`}
                    >
                      {turn.speaker_name}
                    </span>
                    {isActive && effectivePlaying && (
                      <span className="px-1.5 py-0.5 rounded-full text-[9px] font-bold uppercase tracking-wider bg-emerald-500/15 text-emerald-600 dark:text-emerald-300 border border-emerald-500/30">
                        Speaking
                      </span>
                    )}
                  </div>
                  <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-elevated text-ink-muted border border-hairline">
                    {formatAudioTime(turn.start_sec)}
                  </span>
                </div>
                <p className="text-sm leading-relaxed text-ink-primary">
                  {turn.text}
                </p>
              </button>
            );
          })}

          {filteredTurns.length === 0 && (
            <div className="p-6 text-center text-xs text-ink-muted border border-dashed border-hairline rounded-xl">
              No transcript turns match &ldquo;{transcriptSearch}&rdquo;.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
