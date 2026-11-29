"use client";

import React, { useState, useEffect, useRef, useMemo } from "react";
import {
  Play,
  Pause,
  RotateCcw,
  Volume2,
  VolumeX,
  Clock,
  Youtube,
  Music,
  FileAudio,
  Loader2,
  AlertCircle,
  ExternalLink,
} from "lucide-react";
import { Source, MediaSeek } from "../../lib/types";
import { api } from "../../lib/api";

interface MediaViewerProps {
  source: Source;
  seek?: MediaSeek | null;
  className?: string;
}

function extractYouTubeId(urlOrId?: string): string | null {
  if (!urlOrId) return null;
  const str = urlOrId.trim();
  if (/^[a-zA-Z0-9_-]{11}$/.test(str)) return str;
  const patterns = [
    /(?:youtu\.be\/|v\/|u\/\w\/|embed\/|shorts\/|watch\?v=|&v=)([\w-]{11})/,
    /^([\w-]{11})$/,
  ];
  for (const pat of patterns) {
    const match = str.match(pat);
    if (match) return match[1];
  }
  return null;
}

function formatTime(seconds: number): string {
  if (isNaN(seconds) || seconds < 0) return "00:00";
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
}

export function MediaViewer({
  source,
  seek,
  className = "",
}: MediaViewerProps) {
  const isYouTube = source.type === "youtube";
  const [viewUrl, setViewUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [currentTime, setCurrentTime] = useState<number>(0);
  const [duration, setDuration] = useState<number>(0);
  const [playbackRate, setPlaybackRate] = useState<number>(1.0);
  const [isMuted, setIsMuted] = useState<boolean>(false);
  const pendingAudioSeekRef = useRef<{ timestamp: number; autoPlay: boolean } | null>(null);

  const [ytStartSeconds, setYtStartSeconds] = useState<number>(0);
  const [ytAutoPlay, setYtAutoPlay] = useState<boolean>(false);
  const [ytSeekVersion, setYtSeekVersion] = useState<number>(0);
  const ytVideoId = useMemo(() => {
    const metaUrl = (source.meta?.url as string) || (source.meta?.video_id as string);
    return extractYouTubeId(metaUrl) || extractYouTubeId(source.title);
  }, [source.meta, source.title]);

  useEffect(() => {
    let isCancelled = false;

    async function loadAudioUrl() {
      if (isYouTube) {
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);
      try {
        const res = await api.getSourceViewUrl(source.id);
        if (!isCancelled) {
          setViewUrl(res.get_url);
        }
      } catch (err: any) {
        if (!isCancelled) {
          setError(err.message || "Failed to load audio stream");
        }
      } finally {
        if (!isCancelled) {
          setLoading(false);
        }
      }
    }

    loadAudioUrl();

    return () => {
      isCancelled = true;
    };
  }, [source.id, isYouTube]);

  useEffect(() => {
    if (!seek || typeof seek.timestamp_start !== "number") {
      pendingAudioSeekRef.current = null;
      setYtAutoPlay(false);
      return;
    }

    const startSec = Math.max(0, seek.timestamp_start);

    if (isYouTube) {
      setYtStartSeconds(Math.floor(startSec));
      setYtAutoPlay(seek.autoPlay !== false);
      setYtSeekVersion((version) => version + 1);
      return;
    }

    if (loading || !viewUrl) return;
    const audio = audioRef.current;
    if (!audio) return;

    const autoPlay = seek.autoPlay !== false;
    if (audio.readyState < HTMLMediaElement.HAVE_METADATA) {
      pendingAudioSeekRef.current = { timestamp: startSec, autoPlay };
      return;
    }

    pendingAudioSeekRef.current = null;
    audio.currentTime = startSec;
    if (autoPlay) {
      audio.play().then(() => setIsPlaying(true)).catch(() => {});
    }
  }, [seek, isYouTube, loading, viewUrl]);

  const togglePlay = () => {
    if (!audioRef.current) return;
    if (isPlaying) {
      audioRef.current.pause();
      setIsPlaying(false);
    } else {
      audioRef.current
        .play()
        .then(() => setIsPlaying(true))
        .catch(() => {});
    }
  };

  if (loading) {
    return (
      <div className="h-full flex flex-col items-center justify-center space-y-2 text-ink-muted">
        <Loader2 className="w-6 h-6 animate-spin text-purple-500" />
        <span className="text-xs">Preparing media player...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="h-full flex flex-col items-center justify-center text-center p-6 text-ink-secondary">
        <AlertCircle className="w-8 h-8 text-rose-500 mb-2" />
        <p className="text-xs font-semibold text-rose-500">Unable to load media</p>
        <p className="text-[11px] text-ink-muted mt-1">{error}</p>
      </div>
    );
  }

  return (
    <div
      className={`h-full flex flex-col bg-panel rounded-xl overflow-hidden border border-hairline ${className}`}
    >
      <div className="h-11 px-3 bg-elevated/70 border-b border-hairline flex items-center justify-between text-xs text-ink-secondary select-none flex-shrink-0">
        <div className="flex items-center space-x-2 text-[11px]">
          {isYouTube ? (
            <>
              <Youtube className="w-4 h-4 text-red-500" />
              <span className="font-medium text-ink-primary">YouTube Player</span>
            </>
          ) : (
            <>
              <Music className="w-4 h-4 text-purple-500" />
              <span className="font-medium text-ink-primary">Audio Stream</span>
            </>
          )}
          {seek && (
            <>
              <span className="text-ink-muted">&bull;</span>
              <span className="text-purple-500 font-mono font-medium">
                {formatTime(seek.timestamp_start)}
              </span>
            </>
          )}
        </div>

        {source.meta?.url && (
          <a
            href={source.meta.url as string}
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center space-x-1 text-[11px] text-accent hover:underline"
          >
            <span>Open External</span>
            <ExternalLink className="w-3 h-3" />
          </a>
        )}
      </div>

      <div className="flex-1 overflow-auto p-6 flex flex-col items-center justify-center relative bg-canvas/55">
        {isYouTube ? (
          ytVideoId ? (
            <div className="w-full max-w-2xl aspect-video rounded-xl overflow-hidden shadow-panel border border-hairline bg-black">
              <iframe
                key={`${ytVideoId}-${ytStartSeconds}-${ytSeekVersion}`}
                src={`https://www.youtube-nocookie.com/embed/${ytVideoId}?start=${ytStartSeconds}&autoplay=${ytAutoPlay ? 1 : 0}&rel=0`}
                title={source.title}
                className="w-full h-full border-0"
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                allowFullScreen
              />
            </div>
          ) : (
            <div className="text-center p-6 text-ink-muted">
              <Youtube className="w-12 h-12 text-red-500 mx-auto mb-3 opacity-60" />
              <p className="text-xs font-semibold text-ink-primary">YouTube Link Unresolved</p>
              <p className="text-[11px] text-ink-muted mt-1 max-w-xs">
                Could not resolve video ID from URL or title: {source.title}
              </p>
            </div>
          )
        ) : (
          <div className="w-full max-w-lg space-y-6">
            <audio
              ref={audioRef}
              src={viewUrl || undefined}
              onTimeUpdate={() => audioRef.current && setCurrentTime(audioRef.current.currentTime)}
              onLoadedMetadata={() => {
                if (!audioRef.current) return;
                setDuration(audioRef.current.duration || 0);
                const pendingSeek = pendingAudioSeekRef.current;
                if (pendingSeek) {
                  audioRef.current.currentTime = pendingSeek.timestamp;
                  pendingAudioSeekRef.current = null;
                  if (pendingSeek.autoPlay) {
                    audioRef.current.play().then(() => setIsPlaying(true)).catch(() => {});
                  }
                }
              }}
              onEnded={() => setIsPlaying(false)}
            />

            <div className="w-24 h-24 mx-auto rounded-3xl bg-purple-500/15 border border-purple-500/30 flex items-center justify-center text-purple-500 shadow-panel relative">
              <FileAudio className="w-11 h-11" />
              {isPlaying && (
                <span className="absolute -top-1 -right-1 flex h-3 w-3">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-purple-400 opacity-75" />
                  <span className="relative inline-flex rounded-full h-3 w-3 bg-purple-500" />
                </span>
              )}
            </div>

            <div className="text-center space-y-1">
              <h3 className="text-sm font-semibold text-ink-primary truncate">{source.title}</h3>
              <p className="text-xs font-mono text-ink-muted">
                {formatTime(currentTime)} / {formatTime(duration)}
              </p>
            </div>

            <div className="space-y-1">
              <input
                type="range"
                min={0}
                max={duration || 100}
                step={0.1}
                value={currentTime}
                onChange={(e) => {
                  const val = parseFloat(e.target.value);
                  setCurrentTime(val);
                  if (audioRef.current) audioRef.current.currentTime = val;
                }}
                className="w-full h-1.5 bg-subtle rounded-lg appearance-none cursor-pointer accent-purple-500"
              />
            </div>

            <div className="flex items-center justify-center space-x-4">
              <button
                type="button"
                onClick={() => {
                  if (audioRef.current) {
                    audioRef.current.currentTime = Math.max(0, currentTime - 10);
                  }
                }}
                className="p-2 rounded-full hover:bg-elevated text-ink-secondary hover:text-ink-primary transition-colors"
                title="Rewind 10s"
              >
                <RotateCcw className="w-4 h-4" />
              </button>

              <button
                type="button"
                onClick={togglePlay}
                className="p-3.5 rounded-full bg-purple-600 hover:bg-purple-500 text-white shadow-panel transition-all active:scale-95"
                title={isPlaying ? "Pause" : "Play"}
              >
                {isPlaying ? <Pause className="w-5 h-5" /> : <Play className="w-5 h-5 ml-0.5" />}
              </button>

              <button
                type="button"
                onClick={() => {
                  const rates = [1.0, 1.25, 1.5, 2.0];
                  const nextRate = rates[(rates.indexOf(playbackRate) + 1) % rates.length];
                  setPlaybackRate(nextRate);
                  if (audioRef.current) audioRef.current.playbackRate = nextRate;
                }}
                className="px-2 py-1 rounded text-[11px] font-mono font-semibold text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
              >
                {playbackRate}x
              </button>

              <button
                type="button"
                onClick={() => {
                  if (audioRef.current) {
                    audioRef.current.muted = !isMuted;
                    setIsMuted(!isMuted);
                  }
                }}
                className="p-2 rounded-full hover:bg-elevated text-ink-secondary hover:text-ink-primary transition-colors"
              >
                {isMuted ? <VolumeX className="w-4 h-4" /> : <Volume2 className="w-4 h-4" />}
              </button>
            </div>
          </div>
        )}

        {seek && (
          <div className="w-full max-w-lg mt-6 p-3.5 bg-purple-500/10 border border-purple-500/25 rounded-xl space-y-1.5 text-left">
            <div className="flex items-center space-x-1.5 text-xs font-medium text-purple-600 dark:text-purple-300">
              <Clock className="w-3.5 h-3.5" />
              <span>
                Timestamp {seek.label || "Citation"} &bull; {formatTime(seek.timestamp_start)}
                {seek.timestamp_end ? ` - ${formatTime(seek.timestamp_end)}` : ""}
              </span>
            </div>
            {seek.quote && (
              <p className="text-xs text-ink-secondary italic leading-relaxed">
                &ldquo;{seek.quote}&rdquo;
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
