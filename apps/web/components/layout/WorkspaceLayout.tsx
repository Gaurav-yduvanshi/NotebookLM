"use client";

import React, { useState, useRef, useEffect, useCallback, useMemo } from "react";
import { useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import {
  Group,
  Panel,
  Separator,
  usePanelRef,
} from "react-resizable-panels";
import { toast } from "sonner";
import {
  Send,
  Plus,
  Sparkles,
  Loader2,
  ShieldCheck,
  AlertTriangle,
  Bot,
  User as UserIcon,
  Copy,
  Check,
  Square,
  ArrowDown,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Maximize2,
  Minimize2,
  Eye,
  FileText,
  MessageSquarePlus,
  MessageSquare,
  ImagePlus,
  X,
  AlertCircle,
} from "lucide-react";
import {
  Artifact,
  ArtifactKind,
  ChatAttachment,
  ChatImageMimeType,
  ChatMessage,
  Citation,
  MediaSeek,
  Notebook,
  Source,
  SourceStatus,
  TextHighlight,
  TTSProviderName,
} from "../../lib/types";
import type { BoundingBoxHighlight } from "../viewer/PdfCanvas";
import { api, UnauthorizedError } from "../../lib/api";
import {
  CHAT_IMAGE_ACCEPT,
  MAX_CHAT_IMAGE_BYTES,
  MAX_CHAT_IMAGES_PER_MESSAGE,
  ensureNamedImageFile,
  extractClipboardImages,
  normalizeChatImageMime,
  readImageDimensions,
} from "../../lib/imageUtils";
import { Header } from "./Header";
import { CommandPalette } from "./CommandPalette";
import { SourceList } from "../sources/SourceList";
import { UploadModal } from "../sources/UploadModal";
import { StudioPanel } from "../studio/StudioPanel";
import { DocumentViewer } from "../viewer/DocumentViewer";
import { StreamdownRenderer } from "../chat/StreamdownRenderer";
import { MiniAudioBar } from "../studio/MiniAudioBar";

interface WorkspaceLayoutProps {
  notebook: Notebook;
  sources: Source[];
  onRefreshSources: () => Promise<void> | void;
  onRenameNotebook?: (newTitle: string) => Promise<void>;
}

type RightTab = "studio" | "viewer";
type MobileTab = "sources" | "chat" | "studio" | "viewer";

interface PendingChatAttachment {
  id: string;
  file: File;
  mimeType: ChatImageMimeType;
  previewUrl: string;
  status: "uploading" | "ready" | "error";
  uploaded?: ChatAttachment;
  error?: string;
}

const PROCESSING_STATUSES = new Set<SourceStatus>([
  "pending_upload",
  "queued",
  "parsing",
  "ocr",
  "chunking",
  "embedding",
  "summarizing",
]);

const STARTER_PROMPTS = [
  "Summarize the core ideas across my selected sources.",
  "Compare key arguments and highlight any methodological trade-offs.",
  "Break down technical terms, formulas, or core steps with citations.",
  "List the most important takeaways and open questions to investigate.",
];

/** Convert raw citation bounding boxes (array or object shape) into normalized viewer highlights. */
function normalizePdfHighlights(
  rawBboxes: unknown,
  page: number,
  quote: string | undefined,
  markerNum: number
): BoundingBoxHighlight[] {
  if (!rawBboxes) return [];
  const label = `[${markerNum}]`;

  const toHighlight = (item: unknown, idx: number): BoundingBoxHighlight | null => {
    if (Array.isArray(item) && item.length >= 4) {
      return {
        id: `cit-${markerNum}-${idx}`,
        page,
        rect: [
          Number(item[0]),
          Number(item[1]),
          Number(item[2]),
          Number(item[3]),
        ],
        quote,
        label,
        active: true,
      };
    }
    if (
      item &&
      typeof item === "object" &&
      "x0" in item &&
      "y0" in item &&
      "x1" in item &&
      "y1" in item
    ) {
      const box = item as Record<string, unknown>;
      return {
        id: `cit-${markerNum}-${idx}`,
        page,
        rect: [
          Number(box.x0),
          Number(box.y0),
          Number(box.x1),
          Number(box.y1),
        ],
        quote,
        label,
        active: true,
      };
    }
    return null;
  };

  if (
    Array.isArray(rawBboxes) &&
    rawBboxes.length === 4 &&
    typeof rawBboxes[0] === "number"
  ) {
    const single = toHighlight(rawBboxes, 0);
    return single ? [single] : [];
  }

  if (Array.isArray(rawBboxes)) {
    return rawBboxes
      .map((item, idx) => toHighlight(item, idx))
      .filter((hl): hl is BoundingBoxHighlight => hl !== null);
  }

  return [];
}

/** Generate contextual follow-up prompt pills after a completed assistant reply. */
function buildFollowUpSuggestions(
  lastReply: string,
  readySources: Source[]
): string[] {
  const suggestions = [
    "Walk through this step by step with concrete examples from the sources.",
    "Which specific passages or citations provide the strongest evidence?",
  ];
  if (lastReply.length > 400) {
    suggestions.push("Condense this into crisp bullet points for quick review.");
  } else if (readySources.length > 1) {
    suggestions.push("How do the other selected sources compare on this point?");
  } else {
    suggestions.push("What edge cases or limitations should I watch out for?");
  }
  return suggestions;
}

/** Format conversation messages into downloadable Markdown with citation footnotes. */
function buildConversationMarkdown(
  notebookTitle: string,
  messages: ChatMessage[],
  sourceById: Map<string, Source>
): string {
  const lines: string[] = [
    `# ${notebookTitle}`,
    "",
    `_Exported from NotebookLM Research Studio on ${new Date().toLocaleString()}_`,
    "",
    "---",
    "",
  ];

  for (const msg of messages) {
    const hasAttachments = Boolean(msg.attachments && msg.attachments.length > 0);
    if (!msg.content.trim() && !hasAttachments) continue;
    lines.push(msg.role === "user" ? "## Question" : "## Grounded Answer");
    lines.push("");
    if (msg.content.trim()) {
      lines.push(msg.content.trim());
    }
    if (msg.attachments && msg.attachments.length > 0) {
      if (msg.content.trim()) lines.push("");
      for (const att of msg.attachments) {
        lines.push(`- [Attached image: ${att.filename}]`);
      }
    }
    if (msg.citations && msg.citations.length > 0) {
      lines.push("");
      lines.push("**Citations:**");
      for (const cit of msg.citations) {
        const srcTitle = cit.source_id
          ? sourceById.get(cit.source_id)?.title || "Source"
          : "Source";
        const loc = cit.page
          ? `Page ${cit.page}`
          : cit.timestamp_start !== undefined
          ? `@ ${Math.floor(cit.timestamp_start)}s`
          : "";
        const snippet = cit.quote ? ` — "${cit.quote}"` : "";
        lines.push(`- [${cit.marker}] ${srcTitle}${loc ? ` (${loc})` : ""}${snippet}`);
      }
    }
    lines.push("");
    lines.push("---");
    lines.push("");
  }

  return lines.join("\n");
}

export function WorkspaceLayout({
  notebook,
  sources,
  onRefreshSources,
  onRenameNotebook,
}: WorkspaceLayoutProps) {
  const router = useRouter();
  const { resolvedTheme, setTheme } = useTheme();

  // Resizable panel refs
  const leftPanelRef = usePanelRef();
  const rightPanelRef = usePanelRef();
  const [isLeftCollapsed, setIsLeftCollapsed] = useState(false);
  const [isRightCollapsed, setIsRightCollapsed] = useState(false);
  const [isRightExpanded, setIsRightExpanded] = useState(false);

  // Responsive viewport mode
  const [isDesktop, setIsDesktop] = useState(true);
  const [mobileTab, setMobileTab] = useState<MobileTab>("chat");

  // Sources & Upload state
  const [liveSources, setLiveSources] = useState<Source[]>(sources);
  const [selectedSourceIds, setSelectedSourceIds] = useState<Set<string>>(
    () => new Set(sources.filter((s) => s.status === "ready").map((s) => s.id))
  );
  const [isUploadModalOpen, setIsUploadModalOpen] = useState(false);
  const [droppedFiles, setDroppedFiles] = useState<File[]>([]);
  const knownSourceIdsRef = useRef<Set<string>>(new Set(sources.map((s) => s.id)));
  const eventSourcesRef = useRef<Map<string, EventSource>>(new Map());

  // Right inspector & source viewer state
  const [rightTab, setRightTab] = useState<RightTab>("studio");
  const [activeViewerSource, setActiveViewerSource] = useState<Source | null>(
    () => sources.find((s) => s.status === "ready") || null
  );
  const [activeHighlights, setActiveHighlights] = useState<BoundingBoxHighlight[]>([]);
  const [activeTextHighlights, setActiveTextHighlights] = useState<TextHighlight[]>([]);
  const [activeMediaSeek, setActiveMediaSeek] = useState<MediaSeek | null>(null);
  const [initialViewerPage, setInitialViewerPage] = useState<number>(1);

  // Studio coordination state
  const [studioRefreshTrigger, setStudioRefreshTrigger] = useState(0);
  const [focusArtifactId, setFocusArtifactId] = useState<string | null>(null);
  const [externalArtifactToOpen, setExternalArtifactToOpen] = useState<Artifact | null>(null);
  const [selectedTtsProvider, setSelectedTtsProvider] =
    useState<TTSProviderName>("kokoro");

  // Command Palette & UI helpers
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);

  // Chat state
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | undefined>(undefined);
  const [inputValue, setInputValue] = useState("");
  const [pendingAttachments, setPendingAttachments] = useState<PendingChatAttachment[]>([]);
  const [isComposerDragging, setIsComposerDragging] = useState(false);
  const [lightboxImage, setLightboxImage] = useState<{ src: string; name: string } | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [loadingMessages, setLoadingMessages] = useState(true);
  const [autoScroll, setAutoScroll] = useState(true);
  const [showScrollDown, setShowScrollDown] = useState(false);

  const abortControllerRef = useRef<AbortController | null>(null);
  const chatContainerRef = useRef<HTMLDivElement>(null);
  const chatEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const chatImageInputRef = useRef<HTMLInputElement>(null);
  const pendingObjectUrlsRef = useRef<Set<string>>(new Set());

  // Track responsive breakpoint without mounting duplicate heavy panels
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 768px)");
    const sync = () => setIsDesktop(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  // Allow Escape to close fullscreen image lightbox cleanly
  useEffect(() => {
    if (!lightboxImage) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setLightboxImage(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightboxImage]);

  // Load persisted TTS preference
  useEffect(() => {
    try {
      const saved = localStorage.getItem("notebooklm_tts_provider");
      if (saved && ["kokoro", "openai", "edge", "nvidia", "mock"].includes(saved)) {
        setSelectedTtsProvider(saved as TTSProviderName);
      }
    } catch {
      // Ignore storage access failures
    }
  }, []);

  const handleTtsProviderChange = useCallback((provider: TTSProviderName) => {
    setSelectedTtsProvider(provider);
    try {
      localStorage.setItem("notebooklm_tts_provider", provider);
    } catch {
      // Ignore storage access failures
    }
  }, []);

  // Keep liveSources and auto-selection synced with incoming prop refreshes
  useEffect(() => {
    setLiveSources(sources);

    const newReadyIds: string[] = [];
    for (const s of sources) {
      if (!knownSourceIdsRef.current.has(s.id)) {
        knownSourceIdsRef.current.add(s.id);
        if (s.status === "ready") {
          newReadyIds.push(s.id);
        }
      }
    }
    if (newReadyIds.length > 0) {
      setSelectedSourceIds((prev) => {
        const next = new Set(prev);
        for (const id of newReadyIds) next.add(id);
        return next;
      });
    }

    setActiveViewerSource((current) => {
      if (current) {
        const updated = sources.find((s) => s.id === current.id);
        if (updated) return updated;
      }
      return sources.find((s) => s.status === "ready") || null;
    });
  }, [sources]);

  // Subscribe to per-source SSE streams only for active processing sources
  useEffect(() => {
    const activeIds = new Set(
      liveSources.filter((s) => PROCESSING_STATUSES.has(s.status)).map((s) => s.id)
    );

    // Close EventSources that are no longer processing
    for (const [id, es] of eventSourcesRef.current.entries()) {
      if (!activeIds.has(id)) {
        es.close();
        eventSourcesRef.current.delete(id);
      }
    }

    // Open EventSources for newly processing sources
    for (const src of liveSources) {
      if (!activeIds.has(src.id) || eventSourcesRef.current.has(src.id)) {
        continue;
      }

      const es = new EventSource(api.getSourceEventsUrl(src.id));
      eventSourcesRef.current.set(src.id, es);

      const handleUpdate = (rawData: string, terminalStatus?: SourceStatus) => {
        try {
          const payload = JSON.parse(rawData);
          const nextStatus = (terminalStatus || payload.status || src.status) as SourceStatus;

          setLiveSources((prev) =>
            prev.map((item) =>
              item.id === src.id
                ? {
                    ...item,
                    status: nextStatus,
                    processed_units:
                      payload.processed_units ?? item.processed_units,
                    total_units: payload.total_units ?? item.total_units,
                    error: payload.error ?? item.error,
                  }
                : item
            )
          );

          if (nextStatus === "ready" || nextStatus === "failed") {
            es.close();
            eventSourcesRef.current.delete(src.id);
            if (nextStatus === "ready") {
              setSelectedSourceIds((prev) => {
                const next = new Set(prev);
                next.add(src.id);
                return next;
              });
            }
            Promise.resolve(onRefreshSources()).catch(() => {});
          }
        } catch {
          // Ignore malformed SSE packets
        }
      };

      es.addEventListener("source.progress", (e) => {
        handleUpdate((e as MessageEvent).data);
      });
      es.addEventListener("source.ready", (e) => {
        handleUpdate((e as MessageEvent).data, "ready");
      });
      es.addEventListener("source.failed", (e) => {
        handleUpdate((e as MessageEvent).data, "failed");
      });
      es.onmessage = (e) => {
        handleUpdate(e.data);
      };
      es.onerror = () => {
        // Browser will automatically reconnect or terminal cleanup will close it
      };
    }
  }, [liveSources, onRefreshSources]);

  // Cleanup all EventSources, active chat stream, and preview object URLs on unmount
  useEffect(() => {
    const map = eventSourcesRef.current;
    const objUrls = pendingObjectUrlsRef.current;
    return () => {
      for (const es of map.values()) {
        es.close();
      }
      map.clear();
      abortControllerRef.current?.abort();
      for (const url of objUrls) {
        URL.revokeObjectURL(url);
      }
      objUrls.clear();
    };
  }, []);

  // Load initial chat history for this notebook
  useEffect(() => {
    let cancelled = false;
    async function loadMessages() {
      try {
        setLoadingMessages(true);
        const history = await api.getMessages(notebook.id);
        if (cancelled) return;
        const normalized: ChatMessage[] = history.map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          created_at: m.created_at,
          citations: m.citations || [],
          attachments: m.attachments || [],
          status: m.status || "completed",
          artifact_id: m.artifact_id,
          artifact_kind: m.artifact_kind,
        }));
        setMessages(normalized);
        const lastWithConv = [...history]
          .reverse()
          .find((m) => typeof m.conversation_id === "string" && m.conversation_id);
        if (lastWithConv?.conversation_id) {
          setConversationId(lastWithConv.conversation_id);
        }
      } catch (err: any) {
        if (err instanceof UnauthorizedError) {
          router.replace("/login");
          return;
        }
        toast.error(err.message || "Failed to load conversation history");
      } finally {
        if (!cancelled) setLoadingMessages(false);
      }
    }
    loadMessages();
    return () => {
      cancelled = true;
    };
  }, [notebook.id, router]);

  // Smart auto-scroll behavior
  const scrollToBottom = useCallback((behavior: ScrollBehavior = "smooth") => {
    chatEndRef.current?.scrollIntoView({ behavior, block: "end" });
    setAutoScroll(true);
    setShowScrollDown(false);
  }, []);

  useEffect(() => {
    if (autoScroll) {
      chatEndRef.current?.scrollIntoView({
        behavior: isStreaming ? "auto" : "smooth",
        block: "end",
      });
    }
  }, [messages, autoScroll, isStreaming]);

  const handleChatScroll = () => {
    const el = chatContainerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom < 80;
    setAutoScroll(nearBottom);
    setShowScrollDown(!nearBottom && messages.length > 0);
  };

  // Auto-grow prompt textarea
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [inputValue]);

  const sourceById = useMemo(
    () => new Map(liveSources.map((s) => [s.id, s])),
    [liveSources]
  );

  const readySources = useMemo(
    () => liveSources.filter((s) => s.status === "ready"),
    [liveSources]
  );

  const selectedReadyCount = useMemo(
    () => readySources.filter((s) => selectedSourceIds.has(s.id)).length,
    [readySources, selectedSourceIds]
  );

  // Panel controls
  const ensureRightPanelOpen = useCallback((tab?: RightTab) => {
    if (tab) setRightTab(tab);
    if (rightPanelRef.current?.isCollapsed()) {
      rightPanelRef.current.expand();
    }
  }, [rightPanelRef]);

  const handleToggleLeftPanel = useCallback(() => {
    const panel = leftPanelRef.current;
    if (!panel) return;
    if (panel.isCollapsed()) {
      panel.expand();
    } else {
      panel.collapse();
    }
  }, [leftPanelRef]);

  const handleToggleRightPanel = useCallback(() => {
    const panel = rightPanelRef.current;
    if (!panel) return;
    if (panel.isCollapsed()) {
      panel.expand();
    } else {
      panel.collapse();
    }
  }, [rightPanelRef]);

  const handleToggleRightExpand = useCallback(() => {
    const next = !isRightExpanded;
    setIsRightExpanded(next);
    if (rightPanelRef.current) {
      if (rightPanelRef.current.isCollapsed()) {
        rightPanelRef.current.expand();
      }
      rightPanelRef.current.resize(next ? "58%" : "34%");
    }
  }, [isRightExpanded, rightPanelRef]);

  // Source actions
  const clearAllViewerHighlights = useCallback(() => {
    setActiveHighlights([]);
    setActiveTextHighlights([]);
    setActiveMediaSeek(null);
  }, []);

  const handleInspectSource = useCallback(
    (source: Source) => {
      setActiveViewerSource(source);
      clearAllViewerHighlights();
      setInitialViewerPage(1);
      if (isDesktop) {
        ensureRightPanelOpen("viewer");
      } else {
        setMobileTab("viewer");
      }
    },
    [clearAllViewerHighlights, ensureRightPanelOpen, isDesktop]
  );

  const handleDeleteSource = async (sourceId: string) => {
    await api.deleteSource(sourceId);
    setSelectedSourceIds((prev) => {
      const next = new Set(prev);
      next.delete(sourceId);
      return next;
    });
    if (activeViewerSource?.id === sourceId) {
      setActiveViewerSource(null);
      clearAllViewerHighlights();
    }
    await onRefreshSources();
    toast.success("Source deleted");
  };

  const handleReingestSource = async (sourceId: string) => {
    try {
      await api.reingestSource(sourceId);
      toast.success("Source re-ingestion queued");
      await onRefreshSources();
    } catch (err: any) {
      if (err instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      toast.error(err.message || "Failed to re-ingest source");
    }
  };

  // Multi-format citation jump handler
  const handleCitationClick = useCallback(
    (citation: Citation, markerNum: number) => {
      const targetSource = citation.source_id
        ? sourceById.get(citation.source_id)
        : readySources[0];

      if (!targetSource) {
        toast.info(`Citation [${markerNum}] references an unavailable source`);
        return;
      }

      setActiveViewerSource(targetSource);
      clearAllViewerHighlights();

      const locatorType = citation.locator?.type || targetSource.type;

      if (locatorType === "pdf" || locatorType === "image") {
        const targetPage = citation.locator?.page || citation.page || 1;
        setInitialViewerPage(targetPage);
        const bboxes = citation.locator?.bboxes || citation.bboxes;
        const normalized = normalizePdfHighlights(
          bboxes,
          targetPage,
          citation.quote,
          markerNum
        );
        setActiveHighlights(normalized);
        if (normalized.length === 0 && locatorType === "pdf") {
          toast.info(`Jumped to ${targetSource.title} • Page ${targetPage}`);
        }
      } else if (locatorType === "youtube" || locatorType === "audio") {
        const startSec =
          citation.locator?.timestamp_start ?? citation.timestamp_start ?? 0;
        const endSec =
          citation.locator?.timestamp_end ?? citation.timestamp_end;
        setActiveMediaSeek({
          id: `cit-${markerNum}`,
          timestamp_start: Number(startSec),
          timestamp_end: endSec !== undefined ? Number(endSec) : undefined,
          label: `[${markerNum}]`,
          quote: citation.quote,
          autoPlay: true,
        });
      } else {
        const charStart = citation.locator?.char_start ?? citation.char_start;
        const charEnd = citation.locator?.char_end ?? citation.char_end;
        if (charStart !== undefined && charEnd !== undefined) {
          setActiveTextHighlights([
            {
              id: `cit-${markerNum}`,
              char_start: Number(charStart),
              char_end: Number(charEnd),
              quote: citation.quote,
              label: `[${markerNum}]`,
              active: true,
            },
          ]);
        } else if (citation.quote) {
          setActiveTextHighlights([
            {
              id: `cit-${markerNum}`,
              char_start: -1,
              char_end: -1,
              quote: citation.quote,
              label: `[${markerNum}]`,
              active: true,
            },
          ]);
        }
      }

      if (isDesktop) {
        ensureRightPanelOpen("viewer");
      } else {
        setMobileTab("viewer");
      }
    },
    [
      sourceById,
      readySources,
      clearAllViewerHighlights,
      isDesktop,
      ensureRightPanelOpen,
    ]
  );

  // Studio helper actions
  const handleQuickGenerateArtifact = async (kind: ArtifactKind) => {
    try {
      const selectedReadyIds = Array.from(selectedSourceIds).filter(
        (id) => sourceById.get(id)?.status === "ready"
      );
      const res = await api.createArtifact(
        notebook.id,
        kind,
        selectedReadyIds.length > 0 ? selectedReadyIds : undefined,
        kind === "audio" ? { tts_provider: selectedTtsProvider } : undefined
      );
      setFocusArtifactId(res.artifact_id);
      setStudioRefreshTrigger((n) => n + 1);
      if (isDesktop) {
        ensureRightPanelOpen("studio");
      } else {
        setMobileTab("studio");
      }
      toast.success("Studio synthesis started");
    } catch (err: any) {
      if (err instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      toast.error(err.message || "Failed to generate artifact");
    }
  };

  const handleOpenArtifactFromBar = useCallback(
    (artifact: Artifact) => {
      setExternalArtifactToOpen(artifact);
      if (isDesktop) {
        ensureRightPanelOpen("studio");
      } else {
        setMobileTab("studio");
      }
    },
    [isDesktop, ensureRightPanelOpen]
  );

  const handleOpenArtifactById = useCallback(
    async (artifactId: string) => {
      try {
        const artifact = await api.getArtifact(artifactId);
        handleOpenArtifactFromBar(artifact);
      } catch (err: any) {
        toast.error(err.message || "Failed to open studio artifact");
      }
    },
    [handleOpenArtifactFromBar]
  );

  // Chat streaming & actions
  const clearPendingAttachments = useCallback(() => {
    setPendingAttachments((prev) => {
      for (const item of prev) {
        URL.revokeObjectURL(item.previewUrl);
        pendingObjectUrlsRef.current.delete(item.previewUrl);
      }
      return [];
    });
  }, []);

  const handleNewThread = useCallback(() => {
    if (isStreaming) return;
    setConversationId(undefined);
    setMessages([]);
    setInputValue("");
    clearPendingAttachments();
    toast.success("Started a fresh conversation thread");
  }, [isStreaming, clearPendingAttachments]);

  const enqueueChatImages = useCallback(
    async (rawFiles: File[]) => {
      if (!rawFiles.length) return;

      const availableSlots = Math.max(
        0,
        MAX_CHAT_IMAGES_PER_MESSAGE - pendingAttachments.length
      );
      if (availableSlots <= 0) {
        toast.error(`You can attach up to ${MAX_CHAT_IMAGES_PER_MESSAGE} images per message.`);
        return;
      }

      const candidates = rawFiles.slice(0, availableSlots);
      if (rawFiles.length > availableSlots) {
        toast.info(`Attached first ${availableSlots} image(s) (max ${MAX_CHAT_IMAGES_PER_MESSAGE}).`);
      }

      const queued: PendingChatAttachment[] = [];
      for (let i = 0; i < candidates.length; i++) {
        const namedFile = ensureNamedImageFile(candidates[i], i);
        const mimeType = normalizeChatImageMime(namedFile);
        if (!mimeType) {
          toast.error(`${namedFile.name}: only PNG, JPEG, WebP, or GIF images are supported.`);
          continue;
        }
        if (namedFile.size > MAX_CHAT_IMAGE_BYTES) {
          toast.error(`${namedFile.name}: exceeds 15 MB image limit.`);
          continue;
        }

        const previewUrl = URL.createObjectURL(namedFile);
        pendingObjectUrlsRef.current.add(previewUrl);
        queued.push({
          id: `att-${Date.now()}-${i}-${Math.random().toString(36).slice(2, 7)}`,
          file: namedFile,
          mimeType,
          previewUrl,
          status: "uploading",
        });
      }

      if (!queued.length) return;
      setPendingAttachments((prev) => [...prev, ...queued]);

      await Promise.all(
        queued.map(async (item) => {
          try {
            const [dims, uploadMeta] = await Promise.all([
              readImageDimensions(item.file),
              api.getChatAttachmentUploadUrl(notebook.id, {
                filename: item.file.name,
                size: item.file.size,
                mime_type: item.mimeType,
              }),
            ]);

            await api.uploadFileToS3(
              uploadMeta.put_url,
              item.file,
              uploadMeta.headers
            );

            const uploaded: ChatAttachment = {
              id: uploadMeta.attachment_id,
              storage_key: uploadMeta.storage_key,
              mime_type: item.mimeType,
              filename: item.file.name,
              size: item.file.size,
              width: dims?.width,
              height: dims?.height,
              view_url: uploadMeta.view_url,
            };

            setPendingAttachments((prev) =>
              prev.map((att) =>
                att.id === item.id ? { ...att, status: "ready", uploaded } : att
              )
            );
          } catch (err: any) {
            if (err instanceof UnauthorizedError) {
              router.replace("/login");
              return;
            }
            setPendingAttachments((prev) =>
              prev.map((att) =>
                att.id === item.id
                  ? { ...att, status: "error", error: err?.message || "Upload failed" }
                  : att
              )
            );
            toast.error(`Failed to upload ${item.file.name}`);
          }
        })
      );
    },
    [notebook.id, pendingAttachments.length, router]
  );

  const handleRemovePendingAttachment = useCallback((attId: string) => {
    setPendingAttachments((prev) => {
      const target = prev.find((a) => a.id === attId);
      if (target) {
        URL.revokeObjectURL(target.previewUrl);
        pendingObjectUrlsRef.current.delete(target.previewUrl);
      }
      return prev.filter((a) => a.id !== attId);
    });
  }, []);

  const handleTextareaPaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const pastedImages = extractClipboardImages(e.clipboardData);
    if (pastedImages.length === 0) return;

    // Preserve text paste if clipboard contains both text and image
    const hasPlainText = Boolean(e.clipboardData?.getData("text/plain"));
    if (!hasPlainText) {
      e.preventDefault();
    }
    enqueueChatImages(pastedImages);
  };

  const handleComposerDrop = (e: React.DragEvent<HTMLFormElement>) => {
    e.preventDefault();
    setIsComposerDragging(false);
    const droppedImages = extractClipboardImages(e.dataTransfer);
    if (droppedImages.length > 0) {
      enqueueChatImages(droppedImages);
    } else if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      toast.info("Drop PNG, JPEG, WebP, or GIF images here — or drop documents into Sources.");
    }
  };

  const handleExportMarkdown = useCallback(() => {
    const md = buildConversationMarkdown(notebook.title, messages, sourceById);
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const slug = notebook.title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/(^-|-$)/g, "");
    a.href = url;
    a.download = `${slug || "notebook"}-conversation.md`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success("Conversation exported to Markdown");
  }, [notebook.title, messages, sourceById]);

  const handleCopyAnswer = async (msgId: string, content: string) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedMessageId(msgId);
      toast.success("Answer copied to clipboard");
      setTimeout(() => setCopiedMessageId(null), 1600);
    } catch {
      toast.error("Failed to copy answer");
    }
  };

  const sendQuestion = async (rawQuestion: string, usePendingAttachments = false) => {
    const question = rawQuestion.trim();
    const stillUploading =
      usePendingAttachments && pendingAttachments.some((a) => a.status === "uploading");
    if (stillUploading) {
      toast.info("Please wait a moment while the pasted image finishes uploading.");
      return;
    }

    const readyItems = usePendingAttachments
      ? pendingAttachments.filter(
          (a): a is PendingChatAttachment & { uploaded: ChatAttachment } =>
            a.status === "ready" && Boolean(a.uploaded)
        )
      : [];

    if ((!question && readyItems.length === 0) || isStreaming) return;

    const userMsgId = `user-${Date.now()}`;
    const assistantMsgId = `assistant-${Date.now() + 1}`;
    const sentLocalPreviewUrls = readyItems.map((i) => i.previewUrl);
    const optimisticAttachments: ChatAttachment[] = readyItems.map((i) => ({
      ...i.uploaded,
      view_url: i.previewUrl,
    }));
    const requestAttachments: ChatAttachment[] = readyItems.map(
      ({ uploaded: u }) => ({
        id: u.id,
        storage_key: u.storage_key,
        mime_type: u.mime_type,
        filename: u.filename,
        size: u.size,
        width: u.width,
        height: u.height,
      })
    );

    setInputValue("");
    if (usePendingAttachments) {
      setPendingAttachments([]);
    }
    setAutoScroll(true);
    setMessages((prev) => [
      ...prev,
      {
        id: userMsgId,
        role: "user",
        content: question,
        attachments: optimisticAttachments,
        status: "completed",
      },
      {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        citations: [],
        status: "streaming",
      },
    ]);

    const controller = new AbortController();
    abortControllerRef.current = controller;
    setIsStreaming(true);

    const activeReadyIds = Array.from(selectedSourceIds).filter(
      (id) => sourceById.get(id)?.status === "ready"
    );

    try {
      await api.streamChat(
        notebook.id,
        {
          question,
          conversation_id: conversationId,
          source_ids: activeReadyIds.length > 0 ? activeReadyIds : undefined,
          tts_provider: selectedTtsProvider,
          attachments: requestAttachments.length > 0 ? requestAttachments : undefined,
        },
        {
          onStreamStart: (data) => {
            if (data.conversation_id) {
              setConversationId(data.conversation_id);
            }
            if (data.attachments && data.attachments.length > 0) {
              setMessages((prev) =>
                prev.map((msg) =>
                  msg.id === userMsgId
                    ? { ...msg, attachments: data.attachments }
                    : msg
                )
              );
              for (const url of sentLocalPreviewUrls) {
                URL.revokeObjectURL(url);
                pendingObjectUrlsRef.current.delete(url);
              }
            }
          },
          onToken: (text) => {
            setMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantMsgId
                  ? { ...msg, content: msg.content + text }
                  : msg
              )
            );
          },
          onCitationVerify: (cit) => {
            setMessages((prev) =>
              prev.map((msg) => {
                if (msg.id !== assistantMsgId) return msg;
                const existing = msg.citations || [];
                const idx = existing.findIndex((c) => c.marker === cit.marker);
                const updated =
                  idx >= 0
                    ? existing.map((c, i) => (i === idx ? cit : c))
                    : [...existing, cit];
                return { ...msg, citations: updated };
              })
            );
          },
          onArtifactCreated: (data) => {
            setMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantMsgId
                  ? {
                      ...msg,
                      artifact_id: data.artifact_id,
                      artifact_kind: data.kind,
                    }
                  : msg
              )
            );
            setFocusArtifactId(data.artifact_id);
            setStudioRefreshTrigger((n) => n + 1);
            if (isDesktop) {
              ensureRightPanelOpen("studio");
            }
          },
          onDone: (data) => {
            setMessages((prev) =>
              prev.map((msg) =>
                msg.id === assistantMsgId
                  ? {
                      ...msg,
                      id: data.message_id || msg.id,
                      status: "completed",
                    }
                  : msg
              )
            );
          },
        },
        controller.signal
      );
    } catch (err: any) {
      if (err instanceof UnauthorizedError) {
        router.replace("/login");
        return;
      }
      if (err?.name === "AbortError") {
        setMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantMsgId
              ? {
                  ...msg,
                  content: msg.content || "_Generation stopped._",
                  status: "completed",
                }
              : msg
          )
        );
        toast.info("Response generation stopped");
      } else {
        setMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantMsgId
              ? {
                  ...msg,
                  content:
                    msg.content ||
                    err?.message ||
                    "Unable to generate a grounded response right now.",
                  status: "error",
                }
              : msg
          )
        );
        toast.error(err?.message || "Chat request failed");
      }
    } finally {
      abortControllerRef.current = null;
      setIsStreaming(false);
    }
  };

  const handleFormSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    sendQuestion(inputValue, true);
  };

  const handleTextareaKeyDown = (
    e: React.KeyboardEvent<HTMLTextAreaElement>
  ) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      sendQuestion(inputValue, true);
    }
  };

  const hasUploadingAttachments = pendingAttachments.some(
    (a) => a.status === "uploading"
  );
  const hasReadyAttachments = pendingAttachments.some(
    (a) => a.status === "ready"
  );

  const lastMessage =
    messages.length > 0 ? messages[messages.length - 1] : null;
  const followUpSuggestions = useMemo(() => {
    if (
      !lastMessage ||
      lastMessage.role !== "assistant" ||
      lastMessage.status !== "completed" ||
      isStreaming
    ) {
      return [];
    }
    return buildFollowUpSuggestions(lastMessage.content, readySources);
  }, [lastMessage, isStreaming, readySources]);

  // Shared Panes rendered in either Desktop Group or Mobile Switcher (never duplicated concurrently)
  const sourcesPane = (
    <div className="h-full flex flex-col bg-panel">
      <div className="h-11 px-3.5 border-b border-hairline flex items-center justify-between flex-shrink-0">
        <div className="flex items-center space-x-2">
          <span className="text-xs font-semibold tracking-wide text-ink-primary">
            Sources
          </span>
          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded-full bg-elevated border border-hairline text-ink-muted">
            {liveSources.length}
          </span>
        </div>

        <button
          type="button"
          onClick={() => {
            setDroppedFiles([]);
            setIsUploadModalOpen(true);
          }}
          className="inline-flex items-center space-x-1 px-2.5 py-1 bg-accent hover:opacity-90 text-white rounded-lg text-[11px] font-medium transition-opacity shadow-sm"
        >
          <Plus className="w-3.5 h-3.5" />
          <span>Add</span>
        </button>
      </div>

      <div className="flex-1 min-h-0">
        <SourceList
          sources={liveSources}
          selectedSourceIds={selectedSourceIds}
          onToggleSelect={(id) =>
            setSelectedSourceIds((prev) => {
              const next = new Set(prev);
              if (next.has(id)) next.delete(id);
              else next.add(id);
              return next;
            })
          }
          onSelectAll={() =>
            setSelectedSourceIds(new Set(readySources.map((s) => s.id)))
          }
          onDeselectAll={() => setSelectedSourceIds(new Set())}
          onDeleteSource={handleDeleteSource}
          onReingestSource={handleReingestSource}
          onViewSource={handleInspectSource}
          onDropFiles={(files) => {
            setDroppedFiles(files);
            setIsUploadModalOpen(true);
          }}
          activeSourceId={activeViewerSource?.id || null}
        />
      </div>
    </div>
  );

  const chatPane = (
    <div className="h-full flex flex-col bg-canvas relative">
      {/* Chat Toolbar */}
      <div className="h-11 px-4 border-b border-hairline bg-panel/60 backdrop-blur-sm flex items-center justify-between gap-2 flex-shrink-0">
        <div className="flex items-center space-x-2 min-w-0">
          {isDesktop && (
            <button
              type="button"
              onClick={handleToggleLeftPanel}
              className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
              title={isLeftCollapsed ? "Show Sources" : "Hide Sources"}
            >
              {isLeftCollapsed ? (
                <PanelLeftOpen className="w-4 h-4" />
              ) : (
                <PanelLeftClose className="w-4 h-4" />
              )}
            </button>
          )}
          <div className="inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-full bg-elevated border border-hairline text-[11px] text-ink-secondary truncate">
            <ShieldCheck className="w-3.5 h-3.5 text-emerald-500 flex-shrink-0" />
            <span className="truncate">
              {readySources.length > 0
                ? `${selectedReadyCount} of ${readySources.length} ready sources active`
                : "Upload a source to start grounded research"}
            </span>
          </div>
        </div>

        <div className="flex items-center space-x-1.5 flex-shrink-0">
          {messages.length > 0 && (
            <button
              type="button"
              onClick={handleNewThread}
              disabled={isStreaming}
              className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-elevated hover:bg-subtle border border-hairline text-[11px] font-medium text-ink-secondary hover:text-ink-primary disabled:opacity-40 transition-colors"
              title="Start Fresh Thread"
            >
              <MessageSquarePlus className="w-3.5 h-3.5" />
              <span>New Thread</span>
            </button>
          )}
          {isDesktop && (
            <button
              type="button"
              onClick={handleToggleRightPanel}
              className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
              title={isRightCollapsed ? "Show Studio / Viewer" : "Hide Studio / Viewer"}
            >
              {isRightCollapsed ? (
                <PanelRightOpen className="w-4 h-4" />
              ) : (
                <PanelRightClose className="w-4 h-4" />
              )}
            </button>
          )}
        </div>
      </div>

      {/* Chat Messages Viewport */}
      <div
        ref={chatContainerRef}
        onScroll={handleChatScroll}
        className="flex-1 overflow-y-auto px-4 md:px-7 py-6 space-y-6"
      >
        {loadingMessages ? (
          <div className="h-full flex flex-col items-center justify-center text-ink-muted space-y-2.5">
            <Loader2 className="w-6 h-6 animate-spin text-accent" />
            <span className="text-xs">Loading research conversation...</span>
          </div>
        ) : messages.length === 0 ? (
          <div className="max-w-2xl mx-auto py-8 flex flex-col items-center text-center">
            <div className="h-12 w-12 rounded-2xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent mb-4">
              <Sparkles className="w-6 h-6" />
            </div>
            <h2 className="font-serif text-2xl sm:text-3xl font-medium text-ink-primary tracking-tight">
              Ask across your research library
            </h2>
            <p className="text-sm text-ink-secondary mt-2 max-w-md leading-relaxed">
              Every answer is synthesized directly from your selected sources
              with clickable page, quote, and timestamp citations.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 w-full mt-7 text-left">
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  disabled={readySources.length === 0 || isStreaming}
                  onClick={() => sendQuestion(prompt)}
                  className="p-3.5 rounded-2xl bg-panel border border-hairline hover:border-accent/40 hover:bg-elevated text-xs text-ink-primary transition-all disabled:opacity-45 disabled:cursor-not-allowed group"
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="leading-relaxed font-medium">{prompt}</span>
                    <Sparkles className="w-3.5 h-3.5 text-accent flex-shrink-0 mt-0.5 opacity-60 group-hover:opacity-100" />
                  </div>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="max-w-3xl mx-auto space-y-6">
            {messages.map((msg) => {
              if (msg.role === "user") {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-br-md bg-elevated border border-hairline px-4 py-3 text-sm text-ink-primary shadow-soft space-y-2.5">
                      <div className="flex items-center space-x-1.5 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
                        <UserIcon className="w-3 h-3" />
                        <span>Research Prompt</span>
                      </div>
                      {msg.attachments && msg.attachments.length > 0 && (
                        <div className="flex flex-wrap gap-2">
                          {msg.attachments.map((att) =>
                            att.view_url ? (
                              <button
                                key={att.id}
                                type="button"
                                onClick={() =>
                                  setLightboxImage({
                                    src: att.view_url!,
                                    name: att.filename,
                                  })
                                }
                                className="group relative rounded-xl overflow-hidden border border-hairline bg-canvas hover:border-accent/60 transition-colors focus:outline-none"
                                title={`Preview ${att.filename}`}
                              >
                                <img
                                  src={att.view_url}
                                  alt={att.filename}
                                  className="h-24 w-auto max-w-[180px] object-cover block"
                                />
                              </button>
                            ) : (
                              <span
                                key={att.id}
                                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-canvas border border-hairline text-xs text-ink-secondary"
                              >
                                <ImagePlus className="w-3.5 h-3.5 text-amber-500" />
                                <span className="truncate max-w-[140px]">
                                  {att.filename}
                                </span>
                              </span>
                            )
                          )}
                        </div>
                      )}
                      {msg.content && (
                        <p className="whitespace-pre-wrap leading-relaxed">{msg.content}</p>
                      )}
                    </div>
                  </div>
                );
              }

              const verifiedCount = (msg.citations || []).filter((c) => c.verified).length;
              const unverifiedCount = (msg.citations || []).length - verifiedCount;

              return (
                <article
                  key={msg.id}
                  className="rounded-2xl bg-panel border border-hairline p-4 sm:p-5 shadow-soft"
                >
                  <div className="flex items-center justify-between gap-2 mb-3 pb-2.5 border-b border-hairline/70">
                    <div className="flex items-center space-x-2">
                      <div className="h-6 w-6 rounded-lg bg-accent-soft border border-accent/25 flex items-center justify-center text-accent">
                        <Bot className="w-3.5 h-3.5" />
                      </div>
                      <span className="text-xs font-semibold text-ink-primary">
                        Grounded Synthesis
                      </span>
                      {msg.status === "streaming" && (
                        <Loader2 className="w-3.5 h-3.5 animate-spin text-accent" />
                      )}
                    </div>

                    <div className="flex items-center space-x-2">
                      {verifiedCount > 0 && (
                        <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/25 text-emerald-600 dark:text-emerald-400 text-[10px] font-semibold">
                          <ShieldCheck className="w-3 h-3" />
                          <span>{verifiedCount} verified</span>
                        </span>
                      )}
                      {unverifiedCount > 0 && (
                        <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full bg-amber-500/10 border border-amber-500/25 text-amber-600 dark:text-amber-400 text-[10px] font-semibold">
                          <AlertTriangle className="w-3 h-3" />
                          <span>{unverifiedCount} weak</span>
                        </span>
                      )}
                    </div>
                  </div>

                  {msg.status === "streaming" && !msg.content ? (
                    <div className="py-3 flex items-center space-x-2 text-xs text-ink-muted">
                      <Loader2 className="w-4 h-4 animate-spin text-accent" />
                      <span>Searching cited chunks and verifying evidence...</span>
                    </div>
                  ) : (
                    <StreamdownRenderer
                      content={msg.content}
                      isStreaming={msg.status === "streaming"}
                      citations={msg.citations || []}
                      onCitationClick={handleCitationClick}
                    />
                  )}

                  {msg.status !== "streaming" && msg.content && (
                    <div className="mt-4 pt-2.5 border-t border-hairline/70 flex flex-wrap items-center justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => handleCopyAnswer(msg.id, msg.content)}
                        className="inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-lg bg-elevated hover:bg-subtle border border-hairline text-[11px] font-medium text-ink-secondary hover:text-ink-primary transition-colors"
                      >
                        {copiedMessageId === msg.id ? (
                          <>
                            <Check className="w-3 h-3 text-emerald-500" />
                            <span>Copied</span>
                          </>
                        ) : (
                          <>
                            <Copy className="w-3 h-3" />
                            <span>Copy Answer</span>
                          </>
                        )}
                      </button>

                      {msg.artifact_id && (
                        <button
                          type="button"
                          onClick={() => handleOpenArtifactById(msg.artifact_id!)}
                          className="inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-lg bg-accent-soft border border-accent/25 text-accent text-[11px] font-semibold hover:opacity-90 transition-opacity"
                        >
                          <Sparkles className="w-3 h-3" />
                          <span>Open Created Studio Artifact</span>
                        </button>
                      )}
                    </div>
                  )}
                </article>
              );
            })}

            {followUpSuggestions.length > 0 && (
              <div className="pt-1">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-ink-muted mb-2">
                  Explore Further
                </div>
                <div className="flex flex-wrap gap-2">
                  {followUpSuggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      onClick={() => sendQuestion(suggestion)}
                      className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-full bg-panel hover:bg-elevated border border-hairline hover:border-accent/40 text-xs text-ink-secondary hover:text-ink-primary transition-colors text-left"
                    >
                      <Sparkles className="w-3 h-3 text-accent flex-shrink-0" />
                      <span>{suggestion}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
        <div ref={chatEndRef} />
      </div>

      {/* Floating Jump-to-Bottom Pill */}
      {showScrollDown && (
        <button
          type="button"
          onClick={() => scrollToBottom("smooth")}
          className="absolute bottom-28 left-1/2 -translate-x-1/2 z-20 inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-full bg-panel/95 backdrop-blur-md border border-hairline shadow-popover text-xs font-medium text-ink-primary hover:bg-elevated transition-colors"
        >
          <ArrowDown className="w-3.5 h-3.5 text-accent" />
          <span>Jump to bottom</span>
        </button>
      )}

      {/* Editorial Chat Composer */}
      <div className="px-4 md:px-7 pb-4 pt-2 border-t border-hairline bg-canvas/95 backdrop-blur-sm flex-shrink-0">
        <form
          onSubmit={handleFormSubmit}
          onDragOver={(e) => {
            e.preventDefault();
            setIsComposerDragging(true);
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            setIsComposerDragging(false);
          }}
          onDrop={handleComposerDrop}
          className={`max-w-3xl mx-auto rounded-2xl bg-panel border p-2.5 shadow-soft transition-all ${
            isComposerDragging
              ? "border-accent ring-2 ring-accent/25 bg-accent-soft/20"
              : "border-hairline focus-within:border-accent/60 focus-within:ring-2 focus-within:ring-accent/15"
          }`}
        >
          <input
            ref={chatImageInputRef}
            type="file"
            accept={CHAT_IMAGE_ACCEPT}
            multiple
            onChange={(e) => {
              if (e.target.files && e.target.files.length > 0) {
                enqueueChatImages(Array.from(e.target.files));
                e.target.value = "";
              }
            }}
            className="hidden"
          />

          {pendingAttachments.length > 0 && (
            <div className="flex flex-wrap gap-2 px-2 pb-2 mb-1.5 border-b border-hairline/60">
              {pendingAttachments.map((att) => (
                <div
                  key={att.id}
                  className="relative group w-16 h-16 rounded-xl border border-hairline bg-canvas overflow-hidden flex-shrink-0"
                >
                  <button
                    type="button"
                    onClick={() =>
                      setLightboxImage({ src: att.previewUrl, name: att.file.name })
                    }
                    className="w-full h-full block focus:outline-none"
                    title={att.file.name}
                  >
                    <img
                      src={att.previewUrl}
                      alt={att.file.name}
                      className={`w-full h-full object-cover transition-opacity ${
                        att.status === "uploading" ? "opacity-55" : "opacity-100"
                      }`}
                    />
                  </button>

                  {att.status === "uploading" && (
                    <div className="absolute inset-0 flex items-center justify-center bg-black/30 pointer-events-none">
                      <Loader2 className="w-4 h-4 animate-spin text-white" />
                    </div>
                  )}

                  {att.status === "error" && (
                    <div
                      className="absolute inset-0 flex items-center justify-center bg-rose-950/65 pointer-events-none"
                      title={att.error || "Upload failed"}
                    >
                      <AlertCircle className="w-4 h-4 text-rose-300" />
                    </div>
                  )}

                  <button
                    type="button"
                    onClick={() => handleRemovePendingAttachment(att.id)}
                    className="absolute top-1 right-1 p-0.5 rounded-full bg-black/70 text-white hover:bg-black transition-colors"
                    aria-label={`Remove ${att.file.name}`}
                    title="Remove attached image"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          <textarea
            ref={textareaRef}
            rows={1}
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleTextareaKeyDown}
            onPaste={handleTextareaPaste}
            placeholder={
              readySources.length > 0
                ? "Ask grounded questions or paste an image (Ctrl+V)..."
                : "Paste a screenshot (Ctrl+V) or ask a question..."
            }
            className="w-full resize-none bg-transparent px-2 py-1.5 text-sm text-ink-primary placeholder:text-ink-muted outline-none leading-relaxed max-h-40"
          />

          <div className="mt-2 pt-2 border-t border-hairline/60 flex items-center justify-between gap-2 px-1">
            <div className="flex items-center space-x-2 text-[11px] text-ink-muted">
              <button
                type="button"
                onClick={() => chatImageInputRef.current?.click()}
                disabled={
                  isStreaming || pendingAttachments.length >= MAX_CHAT_IMAGES_PER_MESSAGE
                }
                className="inline-flex items-center space-x-1 px-2 py-1 rounded-lg bg-elevated hover:bg-subtle border border-hairline text-ink-secondary hover:text-ink-primary disabled:opacity-40 transition-colors"
                title="Attach or paste images (Ctrl+V)"
              >
                <ImagePlus className="w-3.5 h-3.5 text-amber-500" />
                <span className="hidden sm:inline">Image</span>
              </button>
              <span className="px-2 py-0.5 rounded-full bg-elevated border border-hairline font-medium text-ink-secondary">
                {selectedReadyCount} source{selectedReadyCount === 1 ? "" : "s"} scoped
              </span>
              <span className="hidden sm:inline">
                Ctrl+V pastes image &middot; Enter sends
              </span>
            </div>

            {isStreaming ? (
              <button
                type="button"
                onClick={() => abortControllerRef.current?.abort()}
                className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-xl bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/30 text-rose-500 text-xs font-semibold transition-colors"
              >
                <Square className="w-3.5 h-3.5 fill-current" />
                <span>Stop</span>
              </button>
            ) : (
              <button
                type="submit"
                disabled={
                  hasUploadingAttachments ||
                  (!inputValue.trim() && !hasReadyAttachments)
                }
                className="inline-flex items-center space-x-1.5 px-3.5 py-1.5 rounded-xl bg-accent hover:opacity-90 disabled:opacity-40 text-white text-xs font-semibold transition-opacity shadow-sm"
              >
                {hasUploadingAttachments ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>Uploading</span>
                  </>
                ) : (
                  <>
                    <Send className="w-3.5 h-3.5" />
                    <span>Ask</span>
                  </>
                )}
              </button>
            )}
          </div>
        </form>
      </div>
    </div>
  );

  const inspectorPane = (
    <div className="h-full flex flex-col bg-panel">
      <div className="h-11 px-3 border-b border-hairline flex items-center justify-between gap-2 flex-shrink-0">
        <div className="flex items-center p-0.5 rounded-lg bg-elevated border border-hairline">
          <button
            type="button"
            onClick={() => setRightTab("studio")}
            className={`inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
              rightTab === "studio"
                ? "bg-panel text-ink-primary shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Sparkles className="w-3.5 h-3.5 text-accent" />
            <span>Studio</span>
          </button>

          <button
            type="button"
            onClick={() => setRightTab("viewer")}
            className={`inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors ${
              rightTab === "viewer"
                ? "bg-panel text-ink-primary shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Eye className="w-3.5 h-3.5 text-emerald-500" />
            <span>Viewer</span>
            {activeViewerSource && (
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
            )}
          </button>
        </div>

        {isDesktop && (
          <button
            type="button"
            onClick={handleToggleRightExpand}
            className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-elevated transition-colors"
            title={isRightExpanded ? "Restore Split Width" : "Expand Focus Panel"}
          >
            {isRightExpanded ? (
              <Minimize2 className="w-3.5 h-3.5" />
            ) : (
              <Maximize2 className="w-3.5 h-3.5" />
            )}
          </button>
        )}
      </div>

      <div className="flex-1 min-h-0 overflow-hidden">
        {rightTab === "studio" ? (
          <StudioPanel
            notebookId={notebook.id}
            selectedSourceIds={Array.from(selectedSourceIds)}
            sources={liveSources}
            refreshTrigger={studioRefreshTrigger}
            focusArtifactId={focusArtifactId}
            onClearFocusArtifact={() => setFocusArtifactId(null)}
            selectedTtsProvider={selectedTtsProvider}
            onTtsProviderChange={handleTtsProviderChange}
            externalArtifactToOpen={externalArtifactToOpen}
            onClearExternalArtifact={() => setExternalArtifactToOpen(null)}
            isExpanded={isRightExpanded}
            onToggleExpand={isDesktop ? handleToggleRightExpand : undefined}
          />
        ) : (
          <DocumentViewer
            source={activeViewerSource}
            highlights={activeHighlights}
            textHighlights={activeTextHighlights}
            mediaSeek={activeMediaSeek}
            initialPage={initialViewerPage}
            onClearHighlights={clearAllViewerHighlights}
          />
        )}
      </div>
    </div>
  );

  return (
    <div className="flex flex-col h-screen w-screen bg-canvas text-ink-primary overflow-hidden">
      <Header
        notebookId={notebook.id}
        notebookTitle={notebook.title}
        onRenameNotebook={onRenameNotebook}
        groundedSourceCount={selectedReadyCount}
        totalSourceCount={liveSources.length}
        onOpenCommandPalette={() => setCommandPaletteOpen(true)}
        onExportConversationMarkdown={handleExportMarkdown}
      />

      <CommandPalette
        open={commandPaletteOpen}
        onOpenChange={setCommandPaletteOpen}
        sources={liveSources}
        onSelectSource={handleInspectSource}
        onOpenUpload={() => {
          setDroppedFiles([]);
          setIsUploadModalOpen(true);
        }}
        onGenerateArtifact={handleQuickGenerateArtifact}
        onNewThread={handleNewThread}
        onToggleLeft={handleToggleLeftPanel}
        onToggleRight={handleToggleRightPanel}
        onToggleTheme={() =>
          setTheme(resolvedTheme === "dark" ? "light" : "dark")
        }
      />

      {isDesktop ? (
        <Group orientation="horizontal" className="flex-1 min-h-0 w-full">
          <Panel
            panelRef={leftPanelRef}
            id="sources"
            defaultSize="22%"
            minSize="16%"
            maxSize="36%"
            collapsible
            collapsedSize="0%"
            onResize={(size) => setIsLeftCollapsed(size.asPercentage <= 0.5)}
            className="flex flex-col border-r border-hairline min-w-0 overflow-hidden"
          >
            {sourcesPane}
          </Panel>

          <Separator className="w-1.5 bg-transparent hover:bg-accent/25 active:bg-accent/40 transition-colors flex items-center justify-center group cursor-col-resize relative focus:outline-none">
            <div className="w-px h-8 rounded-full bg-hairline group-hover:bg-accent transition-colors" />
          </Separator>

          <Panel
            id="chat"
            defaultSize="44%"
            minSize="30%"
            className="flex flex-col min-w-0 overflow-hidden relative"
          >
            {chatPane}
          </Panel>

          <Separator className="w-1.5 bg-transparent hover:bg-accent/25 active:bg-accent/40 transition-colors flex items-center justify-center group cursor-col-resize relative focus:outline-none">
            <div className="w-px h-8 rounded-full bg-hairline group-hover:bg-accent transition-colors" />
          </Separator>

          <Panel
            panelRef={rightPanelRef}
            id="inspector"
            defaultSize="34%"
            minSize="24%"
            maxSize="65%"
            collapsible
            collapsedSize="0%"
            onResize={(size) => setIsRightCollapsed(size.asPercentage <= 0.5)}
            className="flex flex-col border-l border-hairline min-w-0 overflow-hidden"
          >
            {inspectorPane}
          </Panel>
        </Group>
      ) : (
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
          {/* Mobile Tab Bar */}
          <nav className="grid grid-cols-4 gap-1 p-1.5 bg-panel border-b border-hairline flex-shrink-0">
            {[
              { id: "sources" as MobileTab, label: "Sources", icon: FileText },
              { id: "chat" as MobileTab, label: "Chat", icon: MessageSquare },
              { id: "studio" as MobileTab, label: "Studio", icon: Sparkles },
              { id: "viewer" as MobileTab, label: "Viewer", icon: Eye },
            ].map((item) => {
              const Icon = item.icon;
              const active = mobileTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setMobileTab(item.id);
                    if (item.id === "studio") setRightTab("studio");
                    if (item.id === "viewer") setRightTab("viewer");
                  }}
                  className={`flex items-center justify-center space-x-1.5 py-2 rounded-lg text-xs font-medium transition-colors ${
                    active
                      ? "bg-accent text-white shadow-sm"
                      : "text-ink-secondary hover:bg-elevated"
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </nav>

          <div className="flex-1 min-h-0 overflow-hidden">
            {mobileTab === "sources" && sourcesPane}
            {mobileTab === "chat" && chatPane}
            {mobileTab === "studio" && (
              <StudioPanel
                notebookId={notebook.id}
                selectedSourceIds={Array.from(selectedSourceIds)}
                sources={liveSources}
                refreshTrigger={studioRefreshTrigger}
                focusArtifactId={focusArtifactId}
                onClearFocusArtifact={() => setFocusArtifactId(null)}
                selectedTtsProvider={selectedTtsProvider}
                onTtsProviderChange={handleTtsProviderChange}
                externalArtifactToOpen={externalArtifactToOpen}
                onClearExternalArtifact={() => setExternalArtifactToOpen(null)}
              />
            )}
            {mobileTab === "viewer" && (
              <DocumentViewer
                source={activeViewerSource}
                highlights={activeHighlights}
                textHighlights={activeTextHighlights}
                mediaSeek={activeMediaSeek}
                initialPage={initialViewerPage}
                onClearHighlights={clearAllViewerHighlights}
              />
            )}
          </div>
        </div>
      )}

      <MiniAudioBar onOpenArtifact={handleOpenArtifactFromBar} />

      <UploadModal
        isOpen={isUploadModalOpen}
        onClose={() => {
          setIsUploadModalOpen(false);
          setDroppedFiles([]);
        }}
        notebookId={notebook.id}
        onUploadSuccess={() => {
          Promise.resolve(onRefreshSources()).catch(() => {});
        }}
        initialFiles={droppedFiles}
      />

      {lightboxImage && (
        <div
          onClick={() => setLightboxImage(null)}
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex flex-col items-center justify-center p-4 sm:p-8"
        >
          <div className="w-full max-w-4xl flex items-center justify-between text-white mb-3">
            <span className="text-xs font-medium truncate pr-4">
              {lightboxImage.name}
            </span>
            <button
              type="button"
              onClick={() => setLightboxImage(null)}
              className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 transition-colors"
              aria-label="Close image preview"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <img
            src={lightboxImage.src}
            alt={lightboxImage.name}
            onClick={(e) => e.stopPropagation()}
            className="max-w-full max-h-[82vh] object-contain rounded-xl border border-white/15 shadow-2xl"
          />
        </div>
      )}
    </div>
  );
}
