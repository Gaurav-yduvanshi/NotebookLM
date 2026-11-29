"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { findActiveTurnIndex } from "../lib/audioSync.mjs";
import { Artifact, DialogueTurn, PodcastContent } from "../lib/types";

const PLAYBACK_RATES = [1.0, 1.25, 1.5, 2.0] as const;

interface AudioPlayerContextValue {
  activeArtifact: Artifact | null;
  turns: DialogueTurn[];
  isPlaying: boolean;
  currentTime: number;
  duration: number;
  playbackRate: number;
  isMuted: boolean;
  audioError: string | null;
  activeTurnIndex: number;
  loadArtifact: (
    artifact: Artifact,
    options?: { autoPlay?: boolean; onRefresh?: () => Promise<Artifact | void> }
  ) => void;
  togglePlay: () => void;
  seekTo: (targetSeconds: number, autoPlay?: boolean) => void;
  skipBy: (deltaSeconds: number) => void;
  cyclePlaybackRate: () => void;
  toggleMute: () => void;
  dismissPlayer: () => void;
}

const AudioPlayerContext = createContext<AudioPlayerContextValue | null>(null);

export function AudioPlayerProvider({ children }: { children: React.ReactNode }) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const rafRef = useRef<number | null>(null);
  const pendingSeekRef = useRef<{ time: number; autoPlay: boolean } | null>(null);
  const refreshFnRef = useRef<(() => Promise<Artifact | void>) | null>(null);
  const retriedRefreshRef = useRef(false);

  const [activeArtifact, setActiveArtifact] = useState<Artifact | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [playbackRate, setPlaybackRate] = useState<number>(1.0);
  const [isMuted, setIsMuted] = useState(false);
  const [audioError, setAudioError] = useState<string | null>(null);

  const content = (activeArtifact?.content || {}) as PodcastContent;
  const turns: DialogueTurn[] = useMemo(
    () => (Array.isArray(content.script) ? content.script : []),
    [content.script]
  );

  // 60fps synchronization loop while audio plays
  useEffect(() => {
    if (!isPlaying) {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      return;
    }

    let cancelled = false;
    const tick = () => {
      if (cancelled) return;
      if (audioRef.current) {
        setCurrentTime(audioRef.current.currentTime);
      }
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);

    return () => {
      cancelled = true;
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [isPlaying]);

  const activeTurnIndex = useMemo(
    () => findActiveTurnIndex(turns, currentTime),
    [turns, currentTime]
  );

  const loadArtifact = useCallback(
    (
      artifact: Artifact,
      options?: { autoPlay?: boolean; onRefresh?: () => Promise<Artifact | void> }
    ) => {
      if (options?.onRefresh) {
        refreshFnRef.current = options.onRefresh;
      }

      const isSameArtifact = activeArtifact?.id === artifact.id;
      const nextUrl = artifact.audio_url || null;
      const prevUrl = activeArtifact?.audio_url || null;

      setActiveArtifact(artifact);
      setAudioError(null);
      retriedRefreshRef.current = false;

      const pc = (artifact.content || {}) as PodcastContent;
      if (!isSameArtifact) {
        setCurrentTime(0);
        setDuration(pc.total_duration_seconds || 0);
        setIsPlaying(false);
        pendingSeekRef.current = options?.autoPlay ? { time: 0, autoPlay: true } : null;
      } else if (nextUrl && nextUrl !== prevUrl && options?.autoPlay) {
        pendingSeekRef.current = { time: currentTime, autoPlay: true };
      } else if (options?.autoPlay && audioRef.current && audioRef.current.paused) {
        audioRef.current
          .play()
          .then(() => setIsPlaying(true))
          .catch(() => {});
      }
    },
    [activeArtifact?.id, activeArtifact?.audio_url, currentTime]
  );

  const togglePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || !activeArtifact?.audio_url) return;
    if (audio.paused) {
      audio
        .play()
        .then(() => setIsPlaying(true))
        .catch(() => setIsPlaying(false));
    } else {
      audio.pause();
      setIsPlaying(false);
    }
  }, [activeArtifact?.audio_url]);

  const seekTo = useCallback(
    (targetSeconds: number, autoPlay = true) => {
      const clamped = Math.max(0, duration > 0 ? Math.min(duration, targetSeconds) : targetSeconds);
      setCurrentTime(clamped);

      const audio = audioRef.current;
      if (!audio) return;

      if (audio.readyState < HTMLMediaElement.HAVE_METADATA) {
        pendingSeekRef.current = { time: clamped, autoPlay };
        return;
      }

      pendingSeekRef.current = null;
      audio.currentTime = clamped;
      if (autoPlay) {
        audio
          .play()
          .then(() => setIsPlaying(true))
          .catch(() => {});
      }
    },
    [duration]
  );

  const skipBy = useCallback(
    (deltaSeconds: number) => {
      const base = audioRef.current ? audioRef.current.currentTime : currentTime;
      seekTo(base + deltaSeconds, isPlaying);
    },
    [currentTime, isPlaying, seekTo]
  );

  const cyclePlaybackRate = useCallback(() => {
    const idx = PLAYBACK_RATES.indexOf(playbackRate as (typeof PLAYBACK_RATES)[number]);
    const nextRate = PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length];
    setPlaybackRate(nextRate);
    if (audioRef.current) {
      audioRef.current.playbackRate = nextRate;
    }
  }, [playbackRate]);

  const toggleMute = useCallback(() => {
    const nextMuted = !isMuted;
    setIsMuted(nextMuted);
    if (audioRef.current) {
      audioRef.current.muted = nextMuted;
    }
  }, [isMuted]);

  const dismissPlayer = useCallback(() => {
    if (audioRef.current) {
      audioRef.current.pause();
    }
    setIsPlaying(false);
    setActiveArtifact(null);
    setCurrentTime(0);
    setDuration(0);
  }, []);

  const value = useMemo<AudioPlayerContextValue>(
    () => ({
      activeArtifact,
      turns,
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
      dismissPlayer,
    }),
    [
      activeArtifact,
      turns,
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
      dismissPlayer,
    ]
  );

  return (
    <AudioPlayerContext.Provider value={value}>
      <audio
        ref={audioRef}
        src={activeArtifact?.audio_url || undefined}
        preload="metadata"
        onLoadedMetadata={() => {
          const audio = audioRef.current;
          if (!audio) return;
          if (Number.isFinite(audio.duration) && audio.duration > 0) {
            setDuration(audio.duration);
          }
          audio.playbackRate = playbackRate;
          audio.muted = isMuted;
          const pending = pendingSeekRef.current;
          if (pending) {
            pendingSeekRef.current = null;
            audio.currentTime = pending.time;
            setCurrentTime(pending.time);
            if (pending.autoPlay) {
              audio
                .play()
                .then(() => setIsPlaying(true))
                .catch(() => {});
            }
          }
        }}
        onTimeUpdate={() => {
          if (audioRef.current) {
            setCurrentTime(audioRef.current.currentTime);
          }
        }}
        onEnded={() => setIsPlaying(false)}
        onPlay={() => setIsPlaying(true)}
        onPause={() => setIsPlaying(false)}
        onError={async () => {
          setIsPlaying(false);
          if (!retriedRefreshRef.current && refreshFnRef.current) {
            retriedRefreshRef.current = true;
            try {
              const updated = await refreshFnRef.current();
              if (updated && updated.audio_url) {
                setActiveArtifact(updated);
                return;
              }
            } catch {
              // Fall through to visible error notice
            }
          }
          if (activeArtifact?.audio_url) {
            setAudioError("Unable to load podcast audio stream.");
          }
        }}
      />
      {children}
    </AudioPlayerContext.Provider>
  );
}

export function useAudioPlayer(): AudioPlayerContextValue {
  const ctx = useContext(AudioPlayerContext);
  if (!ctx) {
    throw new Error("useAudioPlayer must be used inside AudioPlayerProvider");
  }
  return ctx;
}
