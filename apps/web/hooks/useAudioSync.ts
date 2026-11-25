"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { findActiveTurnIndex } from "../lib/audioSync.mjs";
import { DialogueTurn } from "../lib/types";

export { findActiveTurnIndex, formatAudioTime } from "../lib/audioSync.mjs";

const PLAYBACK_RATES = [1.0, 1.25, 1.5, 2.0] as const;

interface UseAudioSyncOptions {
  audioUrl: string | null | undefined;
  turns: DialogueTurn[];
  initialDuration?: number;
  onPlaybackError?: () => Promise<void> | void;
}

export function useAudioSync({
  audioUrl,
  turns,
  initialDuration = 0,
  onPlaybackError,
}: UseAudioSyncOptions) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const rafRef = useRef<number | null>(null);
  const pendingSeekRef = useRef<{ time: number; autoPlay: boolean } | null>(null);
  const retriedUrlRefreshRef = useRef(false);

  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(initialDuration);
  const [playbackRate, setPlaybackRate] = useState<number>(1.0);
  const [isMuted, setIsMuted] = useState(false);
  const [audioError, setAudioError] = useState<string | null>(null);

  useEffect(() => {
    retriedUrlRefreshRef.current = false;
    setAudioError(null);
  }, [audioUrl]);

  useEffect(() => {
    if (initialDuration > 0 && duration === 0) {
      setDuration(initialDuration);
    }
  }, [initialDuration, duration]);

  // 60fps requestAnimationFrame loop while playing for smooth speaker highlighting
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

  const togglePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || !audioUrl) return;
    if (audio.paused) {
      audio
        .play()
        .then(() => setIsPlaying(true))
        .catch(() => setIsPlaying(false));
    } else {
      audio.pause();
      setIsPlaying(false);
    }
  }, [audioUrl]);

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

  const onLoadedMetadata = useCallback(() => {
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
  }, [isMuted, playbackRate]);

  const onTimeUpdate = useCallback(() => {
    if (audioRef.current) {
      setCurrentTime(audioRef.current.currentTime);
    }
  }, []);

  const onEnded = useCallback(() => {
    setIsPlaying(false);
  }, []);

  const onError = useCallback(async () => {
    setIsPlaying(false);
    if (!retriedUrlRefreshRef.current && onPlaybackError) {
      retriedUrlRefreshRef.current = true;
      await onPlaybackError();
      return;
    }
    setAudioError("Unable to load podcast audio stream.");
  }, [onPlaybackError]);

  return {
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
    audioHandlers: {
      onLoadedMetadata,
      onTimeUpdate,
      onEnded,
      onError,
      onPlay: () => setIsPlaying(true),
      onPause: () => setIsPlaying(false),
    },
  };
}
