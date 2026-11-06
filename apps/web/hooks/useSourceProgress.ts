"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

export interface SourceProgressEvent {
  source_id: string;
  status: string;
  processed_units?: number;
  total_units?: number;
  percent?: number;
  total_chunks?: number;
  error?: string;
}

export function useSourceProgress(
  sourceId: string | null,
  activeStatus: string | null,
  onComplete?: () => void
) {
  const [progress, setProgress] = useState<SourceProgressEvent | null>(null);

  useEffect(() => {
    // Only subscribe if source is actively processing
    const isProcessing =
      activeStatus &&
      ["pending_upload", "queued", "parsing", "chunking", "embedding", "summarizing"].includes(
        activeStatus
      );

    if (!sourceId || !isProcessing) {
      return;
    }

    const url = api.getSourceEventsUrl(sourceId);
    let eventSource: EventSource | null = null;

    try {
      eventSource = new EventSource(url, { withCredentials: true });

      const handleProgress = (event: MessageEvent) => {
        try {
          const data: SourceProgressEvent = JSON.parse(event.data);
          setProgress(data);
        } catch (e) {
          console.error("Failed to parse SSE progress payload", e);
        }
      };

      const handleReady = (event: MessageEvent) => {
        try {
          const data: SourceProgressEvent = JSON.parse(event.data);
          setProgress(data);
          if (onComplete) onComplete();
          if (eventSource) eventSource.close();
        } catch (e) {
          console.error("Failed to parse SSE ready payload", e);
        }
      };

      const handleFailed = (event: MessageEvent) => {
        try {
          const data: SourceProgressEvent = JSON.parse(event.data);
          setProgress(data);
          if (onComplete) onComplete();
          if (eventSource) eventSource.close();
        } catch (e) {
          console.error("Failed to parse SSE failed payload", e);
        }
      };

      eventSource.addEventListener("source.progress", handleProgress);
      eventSource.addEventListener("source.parsing", handleProgress);
      eventSource.addEventListener("source.ready", handleReady);
      eventSource.addEventListener("source.failed", handleFailed);

      eventSource.onerror = (err) => {
        // EventSource will automatically attempt reconnection
        console.debug("SSE stream notice", err);
      };
    } catch (err) {
      console.error("Failed to establish SSE stream for source", sourceId, err);
    }

    return () => {
      if (eventSource) {
        eventSource.close();
      }
    };
  }, [sourceId, activeStatus, onComplete]);

  return progress;
}

