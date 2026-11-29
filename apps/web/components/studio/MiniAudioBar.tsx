"use client";

import React from "react";
import {
  Play,
  Pause,
  RotateCcw,
  RotateCw,
  X,
  Headphones,
  Maximize2,
} from "lucide-react";
import { useAudioPlayer } from "../../contexts/AudioPlayerContext";
import { formatAudioTime } from "../../hooks/useAudioSync";
import { Artifact, PodcastContent } from "../../lib/types";

interface MiniAudioBarProps {
  onOpenArtifact: (artifact: Artifact) => void;
}

export function MiniAudioBar({ onOpenArtifact }: MiniAudioBarProps) {
  const {
    activeArtifact,
    turns,
    isPlaying,
    currentTime,
    duration,
    playbackRate,
    activeTurnIndex,
    togglePlay,
    seekTo,
    skipBy,
    cyclePlaybackRate,
    dismissPlayer,
  } = useAudioPlayer();

  if (!activeArtifact) return null;

  const content = (activeArtifact.content || {}) as PodcastContent;
  const activeTurn = activeTurnIndex >= 0 ? turns[activeTurnIndex] : null;
  const safeDuration = duration > 0 ? duration : content.total_duration_seconds || 1;
  const pct = Math.min(100, Math.max(0, (currentTime / safeDuration) * 100));

  return (
    <div className="border-t border-hairline bg-panel/95 backdrop-blur-md px-4 py-2 flex items-center justify-between gap-3 z-30 flex-shrink-0 no-print">
      {/* Left: Equalizer + Title + Active Speaker */}
      <button
        type="button"
        onClick={() => onOpenArtifact(activeArtifact)}
        className="flex items-center gap-3 min-w-0 text-left group"
        title="Open synced podcast transcript"
      >
        <div className="h-9 w-9 rounded-xl bg-violet-500/15 border border-violet-500/30 flex items-center justify-center text-violet-500 flex-shrink-0">
          {isPlaying ? (
            <div className="flex items-end gap-0.5 h-3.5" aria-hidden>
              <span className="w-0.5 h-full bg-violet-500 rounded-full animate-eq-bar" />
              <span
                className="w-0.5 h-full bg-violet-500 rounded-full animate-eq-bar"
                style={{ animationDelay: "0.2s" }}
              />
              <span
                className="w-0.5 h-full bg-violet-500 rounded-full animate-eq-bar"
                style={{ animationDelay: "0.4s" }}
              />
            </div>
          ) : (
            <Headphones className="w-4 h-4" />
          )}
        </div>
        <div className="min-w-0">
          <div className="text-xs font-semibold text-ink-primary group-hover:text-violet-500 transition-colors truncate max-w-[200px] sm:max-w-xs">
            {content.title || "Audio Overview"}
          </div>
          <div className="text-[11px] text-ink-muted truncate flex items-center gap-1.5">
            {activeTurn ? (
              <span className="font-medium text-violet-500 dark:text-violet-300">
                {activeTurn.speaker_name}
              </span>
            ) : (
              <span>Alex &amp; Maya</span>
            )}
            <span>&bull;</span>
            <span className="font-mono">
              {formatAudioTime(currentTime)} / {formatAudioTime(safeDuration)}
            </span>
          </div>
        </div>
      </button>

      {/* Center: Compact Scrubber + Transport */}
      <div className="flex items-center gap-2 sm:gap-3 flex-1 max-w-md justify-center">
        <button
          type="button"
          onClick={() => skipBy(-10)}
          className="hidden sm:inline-flex p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
          title="Rewind 10s"
        >
          <RotateCcw className="w-3.5 h-3.5" />
        </button>

        <button
          type="button"
          onClick={togglePlay}
          disabled={!activeArtifact.audio_url}
          className="h-8 w-8 rounded-full bg-violet-600 hover:bg-violet-500 disabled:opacity-40 text-white flex items-center justify-center shadow-subtle transition-transform active:scale-95 flex-shrink-0"
          title={isPlaying ? "Pause" : "Play"}
        >
          {isPlaying ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5 ml-0.5" />}
        </button>

        <button
          type="button"
          onClick={() => skipBy(15)}
          className="hidden sm:inline-flex p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
          title="Forward 15s"
        >
          <RotateCw className="w-3.5 h-3.5" />
        </button>

        <div className="hidden md:flex items-center gap-2 flex-1 min-w-[120px]">
          <div className="relative flex-1 flex items-center">
            <div className="w-full h-1.5 bg-subtle rounded-full overflow-hidden">
              <div
                className="h-full bg-gradient-to-r from-violet-500 to-fuchsia-400"
                style={{ width: `${pct}%` }}
              />
            </div>
            <input
              type="range"
              aria-label="Mini audio player scrubber"
              min={0}
              max={safeDuration}
              step={0.1}
              value={currentTime}
              onChange={(e) => seekTo(parseFloat(e.target.value), isPlaying)}
              className="absolute inset-0 w-full opacity-0 cursor-pointer"
            />
          </div>
        </div>
      </div>

      {/* Right: Speed, Open Transcript, Dismiss */}
      <div className="flex items-center gap-1.5 flex-shrink-0">
        <button
          type="button"
          onClick={cyclePlaybackRate}
          className="px-2 py-1 rounded-lg border border-hairline bg-elevated/60 hover:bg-elevated text-[11px] font-mono font-semibold text-ink-secondary hover:text-ink-primary"
          title="Cycle playback speed"
        >
          {playbackRate}x
        </button>
        <button
          type="button"
          onClick={() => onOpenArtifact(activeArtifact)}
          className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-violet-500/15 hover:bg-violet-500/25 text-violet-600 dark:text-violet-300 border border-violet-500/25 text-[11px] font-medium"
          title="Open transcript in Studio"
        >
          <Maximize2 className="w-3 h-3" />
          <span>Transcript</span>
        </button>
        <button
          type="button"
          onClick={dismissPlayer}
          className="p-1.5 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated transition-colors"
          title="Close mini-player"
          aria-label="Close mini-player"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
}
