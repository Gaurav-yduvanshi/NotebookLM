"use client";

import React, { useState } from "react";
import {
  Plus,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Sparkles,
  Send,
  Headphones,
  BookOpen,
  FileQuestion,
  Clock,
  Layers,
  FileText,
  ChevronRight,
  User,
} from "lucide-react";
import { Header } from "./Header";
import { SourceList } from "../sources/SourceList";
import { UploadModal } from "../sources/UploadModal";
import { DocumentViewer } from "../viewer/DocumentViewer";
import { Notebook, Source, Citation, TextHighlight, MediaSeek } from "../../lib/types";
import { type BoundingBoxHighlight } from "../viewer/HighlightLayer";
import { api } from "../../lib/api";

interface WorkspaceLayoutProps {
  notebook: Notebook;
  sources: Source[];
  onRefreshSources: () => Promise<void>;
  onRenameNotebook: (newTitle: string) => Promise<void>;
}

export function WorkspaceLayout({
  notebook,
  sources,
  onRefreshSources,
  onRenameNotebook,
}: WorkspaceLayoutProps) {
  // Panel collapse states
  const [leftOpen, setLeftOpen] = useState(true);
  const [rightOpen, setRightOpen] = useState(true);

  // Right panel active tab: "studio" | "viewer"
  const [rightTab, setRightTab] = useState<"studio" | "viewer">("studio");

  // Upload modal state
  const [uploadModalOpen, setUploadModalOpen] = useState(false);

  // Source selection for grounding (all selected by default)
  const [selectedSourceIds, setSelectedSourceIds] = useState<Set<string>>(
    () => new Set(sources.map((s) => s.id))
  );

  // Active source for document viewer
  const [activeSource, setActiveSource] = useState<Source | null>(
    sources.length > 0 ? sources[0] : null
  );

  // Active highlights and page navigation for DocumentViewer
  const [activeHighlights, setActiveHighlights] = useState<BoundingBoxHighlight[]>([]);
  const [activeTextHighlights, setActiveTextHighlights] = useState<TextHighlight[]>([]);
  const [activeMediaSeek, setActiveMediaSeek] = useState<MediaSeek | null>(null);
  const [initialViewerPage, setInitialViewerPage] = useState<number>(1);

  // Chat state
  const [question, setQuestion] = useState("");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [messages, setMessages] = useState<
    Array<{ id: string; role: "user" | "assistant"; content: string; citations?: Citation[] }>
  >([]);

  // Load prior messages if any exist
  React.useEffect(() => {
    api.getMessages(notebook.id)
      .then((msgs: any) => {
        if (msgs && msgs.length > 0) {
          setMessages(
            msgs.map((m: any) => ({
              id: m.id,
              role: m.role,
              content: m.content,
              citations: m.citations || [],
            }))
          );
          if (msgs[0].conversation_id) {
            setConversationId(msgs[0].conversation_id);
          }
        }
      })
      .catch((e) => console.debug("No prior messages loaded:", e));
  }, [notebook.id]);

  // Live sources state with active SSE stream bindings
  const [liveSources, setLiveSources] = useState<Source[]>(sources);
  const activeStreams = React.useRef<Map<string, EventSource>>(new Map());

  React.useEffect(() => {
    setLiveSources(sources);
  }, [sources]);

  // Update selected sources when new sources arrive
  React.useEffect(() => {
    setSelectedSourceIds((prev) => {
      const next = new Set(prev);
      sources.forEach((s) => {
        if (!prev.has(s.id)) next.add(s.id);
      });
      return next;
    });
    if (!activeSource && sources.length > 0) {
      setActiveSource(sources[0]);
    }
  }, [sources]);

  // Listen for live SSE progress events on active processing sources
  React.useEffect(() => {
    const processingSources = liveSources.filter((s) =>
      ["pending_upload", "queued", "parsing", "chunking", "embedding", "summarizing"].includes(s.status)
    );

    processingSources.forEach((s) => {
      if (activeStreams.current.has(s.id)) return;

      try {
        const es = new EventSource(api.getSourceEventsUrl(s.id), { withCredentials: true });
        activeStreams.current.set(s.id, es);

        const handleProgress = (event: MessageEvent) => {
          try {
            const data = JSON.parse(event.data);
            setLiveSources((prev) =>
              prev.map((item) =>
                item.id === s.id
                  ? {
                      ...item,
                      status: data.status || item.status,
                      processed_units:
                        data.processed_units !== undefined ? data.processed_units : item.processed_units,
                      total_units:
                        data.total_units !== undefined ? data.total_units : item.total_units,
                      error: data.error !== undefined ? data.error : item.error,
                    }
                  : item
              )
            );
          } catch (e) {
            console.debug("SSE parse error", e);
          }
        };

        const handleTerminal = (event: MessageEvent) => {
          handleProgress(event);
          es.close();
          activeStreams.current.delete(s.id);
          onRefreshSources();
        };

        es.addEventListener("source.parsing", handleProgress);
        es.addEventListener("source.progress", handleProgress);
        es.addEventListener("source.ready", handleTerminal);
        es.addEventListener("source.failed", handleTerminal);

        es.onerror = (e) => {
          console.debug("SSE stream notice for source", s.id, e);
        };
      } catch (e) {
        console.debug("SSE subscription error:", e);
      }
    });

    // Cleanup streams for sources that are no longer processing
    const processingIds = new Set(processingSources.map((s) => s.id));
    activeStreams.current.forEach((es, id) => {
      if (!processingIds.has(id)) {
        es.close();
        activeStreams.current.delete(id);
      }
    });
  }, [liveSources, onRefreshSources]);

  // Cleanup all streams on unmount
  React.useEffect(() => {
    return () => {
      activeStreams.current.forEach((es) => es.close());
      activeStreams.current.clear();
    };
  }, []);

  const handleToggleSourceSelect = (sourceId: string) => {
    setSelectedSourceIds((prev) => {
      const next = new Set(prev);
      if (next.has(sourceId)) {
        next.delete(sourceId);
      } else {
        next.add(sourceId);
      }
      return next;
    });
  };

  const handleSelectAllSources = () => {
    setSelectedSourceIds(new Set(sources.map((s) => s.id)));
  };

  const handleDeselectAllSources = () => {
    setSelectedSourceIds(new Set());
  };

  const handleDeleteSource = async (sourceId: string) => {
    try {
      await api.deleteSource(sourceId);
      if (activeSource?.id === sourceId) {
        setActiveSource(null);
      }
      await onRefreshSources();
    } catch (err) {
      console.error("Failed to delete source:", err);
    }
  };

  const handleViewSource = (source: Source) => {
    setActiveSource(source);
    setActiveHighlights([]);
    setActiveTextHighlights([]);
    setActiveMediaSeek(null);
    setRightTab("viewer");
    if (!rightOpen) setRightOpen(true);
  };

  const handleSendMessage = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!question.trim() || isStreaming) return;

    const userText = question.trim();
    const tempUserId = `user-${Date.now()}`;
    const tempAssistantId = `assistant-${Date.now()}`;

    setMessages((prev) => [
      ...prev,
      { id: tempUserId, role: "user", content: userText },
      { id: tempAssistantId, role: "assistant", content: "" },
    ]);
    setQuestion("");
    setIsStreaming(true);

    try {
      await api.streamChat(
        notebook.id,
        {
          question: userText,
          conversation_id: conversationId || undefined,
          source_ids: Array.from(selectedSourceIds),
        },
        {
          onStreamStart: (data) => {
            if (data.conversation_id) {
              setConversationId(data.conversation_id);
            }
            if (data.message_id) {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === tempAssistantId ? { ...m, id: data.message_id } : m
                )
              );
            }
          },
          onToken: (token) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId || (m.role === "assistant" && m === prev[prev.length - 1])
                  ? { ...m, content: m.content + token }
                  : m
              )
            );
          },
          onCitationVerify: (citation) => {
            setMessages((prev) =>
              prev.map((m) => {
                if (m.id === tempAssistantId || (m.role === "assistant" && m === prev[prev.length - 1])) {
                  const existing = m.citations || [];
                  const updated = [...existing.filter((c) => c.marker !== citation.marker), citation];
                  return { ...m, citations: updated };
                }
                return m;
              })
            );
          },
          onDone: () => {
            setIsStreaming(false);
          },
          onError: (err) => {
            console.error("Chat streaming error:", err);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAssistantId && !m.content
                  ? { ...m, content: "An error occurred while streaming the answer." }
                  : m
              )
            );
            setIsStreaming(false);
          },
        }
      );
    } catch (err) {
      console.error("Failed to start chat stream:", err);
      setIsStreaming(false);
    }
  };

  const handleCitationClick = (citation: Citation, markerNum: number) => {
    // 1. If citation points to a specific source, switch activeSource
    let targetSource = citation.source_id
      ? sources.find((s) => s.id === citation.source_id)
      : null;
    if (!targetSource && activeSource) {
      targetSource = activeSource;
    }
    if (targetSource) {
      setActiveSource(targetSource);
    }

    // 2. Open viewer tab & expand right panel
    setRightTab("viewer");
    if (!rightOpen) setRightOpen(true);

    const sourceType = targetSource?.type || citation.locator?.type || "pdf";

    // 3. Clear previous selections
    setActiveHighlights([]);
    setActiveTextHighlights([]);
    setActiveMediaSeek(null);

    // 4. Multi-format routing:
    if (sourceType === "pdf") {
      const targetPage = citation.page || citation.locator?.page || 1;
      setInitialViewerPage(targetPage);

      const rawBboxes = citation.bboxes || citation.locator?.bboxes;
      if (rawBboxes && Array.isArray(rawBboxes) && rawBboxes.length > 0) {
        const highlights: BoundingBoxHighlight[] = rawBboxes.map((b: any, i: number) => {
          let rect: [number, number, number, number];
          if (Array.isArray(b) && b.length >= 4) {
            rect = [b[0], b[1], b[2], b[3]];
          } else if (b && typeof b === "object" && "x0" in b) {
            rect = [b.x0, b.y0, b.x1, b.y1];
          } else {
            rect = [0.1, 0.1, 0.9, 0.2];
          }
          return {
            id: `cite-${markerNum}-${i}`,
            page: targetPage,
            rect,
            label: `[${markerNum}]`,
            quote: citation.quote,
            active: true,
          };
        });
        setActiveHighlights(highlights);
      } else {
        setActiveHighlights([
          {
            id: `cite-${markerNum}-general`,
            page: targetPage,
            rect: [0.05, 0.05, 0.95, 0.12],
            label: `[${markerNum}]`,
            quote: citation.quote,
            active: true,
          },
        ]);
      }
    } else if (
      sourceType === "docx" ||
      sourceType === "url" ||
      sourceType === "text" ||
      sourceType === "pptx"
    ) {
      const charStart = citation.char_start ?? citation.locator?.char_start;
      const charEnd = citation.char_end ?? citation.locator?.char_end;
      if (typeof charStart === "number" && typeof charEnd === "number" && charEnd > charStart) {
        setActiveTextHighlights([
          {
            id: `cite-${markerNum}-text`,
            char_start: charStart,
            char_end: charEnd,
            quote: citation.quote,
            label: `[${markerNum}]`,
            active: true,
          },
        ]);
      } else if (citation.quote) {
        setActiveTextHighlights([
          {
            id: `cite-${markerNum}-quote`,
            char_start: -1,
            char_end: -1,
            quote: citation.quote,
            label: `[${markerNum}]`,
            active: true,
          },
        ]);
      }
    } else if (sourceType === "youtube" || sourceType === "audio") {
      const timeStart = citation.timestamp_start ?? citation.locator?.timestamp_start ?? 0;
      const timeEnd = citation.timestamp_end ?? citation.locator?.timestamp_end;
      setActiveMediaSeek({
        id: `cite-${markerNum}-media`,
        timestamp_start: timeStart,
        timestamp_end: timeEnd,
        label: `[${markerNum}]`,
        quote: citation.quote,
        autoPlay: true,
      });
    }
  };

  const renderMessageContent = (m: {
    role: string;
    content: string;
    citations?: Citation[];
  }) => {
    if (!m.content) {
      return isStreaming && m.role === "assistant" ? (
        <span className="inline-block w-1.5 h-3 bg-blue-400 animate-pulse align-middle" />
      ) : null;
    }

    if (m.role === "user") {
      return <span>{m.content}</span>;
    }

    const citations = m.citations || [];
    const parts = m.content.split(/(\[\d+\])/g);

    return (
      <span className="leading-relaxed">
        {parts.map((part, idx) => {
          const match = part.match(/^\[(\d+)\]$/);
          if (!match) {
            return <span key={idx}>{part}</span>;
          }

          const marker = parseInt(match[1], 10);
          const cite = citations.find((c) => c.marker === marker);
          const isVerified = cite ? cite.verified : true;
          const isUnverified = cite && !cite.verified;

          return (
            <span key={idx} className="relative inline-block group mx-0.5 align-baseline">
              <button
                type="button"
                onClick={() =>
                  handleCitationClick(cite || { marker, verified: false }, marker)
                }
                className={`inline-flex items-center px-1.5 py-0.2 rounded font-mono text-[10px] font-bold transition-all shadow-sm ${
                  isUnverified
                    ? "bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 hover:border-amber-400"
                    : "bg-blue-500/20 hover:bg-blue-500/30 text-blue-300 border border-blue-500/40 hover:border-blue-400"
                }`}
                title={
                  isUnverified
                    ? cite?.reason || "Low empirical support"
                    : `View source evidence [${marker}]`
                }
              >
                [{marker}]
              </button>

              {/* Tooltip on badge hover */}
              <span className="pointer-events-none absolute bottom-full left-1/2 -translate-x-1/2 mb-1.5 hidden group-hover:flex flex-col z-30 w-64 p-2.5 rounded-lg bg-slate-900 border border-white/10 shadow-2xl text-[11px] font-sans text-slate-200">
                <span className="font-mono text-[10px] font-semibold text-blue-400 mb-1">
                  {isUnverified ? "⚠️ Low Support Warning" : `Evidence Block [${marker}]`}
                  {cite?.page ? ` • Page ${cite.page}` : ""}
                </span>
                {cite?.quote ? (
                  <span className="line-clamp-3 text-slate-300 italic text-[10px] leading-tight">
                    &ldquo;{cite.quote}&rdquo;
                  </span>
                ) : isUnverified ? (
                  <span className="text-amber-300 text-[10px]">
                    {cite?.reason || "Claim confidence is below threshold"}
                  </span>
                ) : (
                  <span className="text-slate-400 text-[10px]">
                    Click to view highlighted passage in PDF viewer
                  </span>
                )}
              </span>
            </span>
          );
        })}
        {isStreaming && m.role === "assistant" && (
          <span className="inline-block w-1.5 h-3 bg-blue-400 animate-pulse align-middle ml-1" />
        )}
      </span>
    );
  };

  const starterPrompts = [
    "Summarize key arguments across all sources",
    "What are the primary findings and methodologies?",
    "Generate a critical FAQ based on the uploaded data",
  ];

  return (
    <div className="flex flex-col h-screen bg-[#090a0f] text-slate-100 overflow-hidden font-sans">
      {/* ── Top Header ──────────────────────────────────────────────────────── */}
      <Header
        notebookTitle={notebook.title}
        onRenameNotebook={onRenameNotebook}
        groundedSourceCount={selectedSourceIds.size}
        totalSourceCount={sources.length}
      />

      {/* ── 3-Panel Main Workspace ─────────────────────────────────────────── */}
      <div className="flex flex-1 overflow-hidden relative">
        {/* ── Panel 1: Left Sources Sidebar (~300px) ────────────────────────── */}
        <aside
          className={`${
            leftOpen ? "w-80" : "w-12"
          } transition-all duration-200 ease-in-out border-r border-white/[0.08] bg-[#0c0d12] flex flex-col flex-shrink-0 relative select-none overflow-hidden`}
        >
          {leftOpen ? (
            <div className="flex flex-col h-full p-3.5">
              {/* Panel Header */}
              <div className="flex items-center justify-between mb-3 px-1">
                <div className="flex items-center space-x-2">
                  <Layers className="w-3.5 h-3.5 text-blue-400" />
                  <h2 className="text-xs font-semibold text-slate-200 uppercase tracking-wider">
                    Sources
                  </h2>
                  <span className="text-[10px] bg-white/[0.06] text-slate-400 px-1.5 py-0.2 rounded-full font-medium">
                    {sources.length}
                  </span>
                </div>
                <button
                  onClick={() => setLeftOpen(false)}
                  className="p-1 rounded-md text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
                  title="Collapse sources panel"
                >
                  <PanelLeftClose className="w-4 h-4" />
                </button>
              </div>

              {/* Add Source Button */}
              <button
                onClick={() => setUploadModalOpen(true)}
                className="w-full flex items-center justify-center space-x-1.5 py-2 px-3 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-medium shadow-sm transition-colors mb-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
              >
                <Plus className="w-3.5 h-3.5" />
                <span>Add Source</span>
              </button>

              {/* Source List */}
              <div className="flex-1 overflow-hidden">
                <SourceList
                  sources={liveSources}
                  selectedSourceIds={selectedSourceIds}
                  onToggleSelect={handleToggleSourceSelect}
                  onSelectAll={handleSelectAllSources}
                  onDeselectAll={handleDeselectAllSources}
                  onDeleteSource={handleDeleteSource}
                  onViewSource={handleViewSource}
                  activeSourceId={activeSource?.id}
                />
              </div>
            </div>
          ) : (
            /* Collapsed mini bar */
            <div className="flex flex-col items-center py-3 space-y-3">
              <button
                onClick={() => setLeftOpen(true)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
                title="Expand sources panel"
              >
                <PanelLeftOpen className="w-4 h-4" />
              </button>
              <button
                onClick={() => setUploadModalOpen(true)}
                className="p-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg shadow-sm transition-colors"
                title="Add source"
              >
                <Plus className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </aside>

        {/* ── Panel 2: Center Chat Workspace (flex-1) ────────────────────────── */}
        <main className="flex-1 flex flex-col bg-[#090a0f] overflow-hidden relative">
          {/* Chat Messages scroll area */}
          <div className="flex-1 overflow-y-auto p-6 flex flex-col items-center">
            <div className="w-full max-w-2xl flex-1 flex flex-col justify-between">
              {messages.length === 0 ? (
                /* Empty state / Welcome prompt */
                <div className="my-auto py-12 flex flex-col items-center text-center">
                  <div className="h-12 w-12 rounded-xl bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 mb-4 shadow-sm">
                    <Sparkles className="w-6 h-6" />
                  </div>
                  <h3 className="text-lg font-semibold text-white tracking-tight">
                    What would you like to know?
                  </h3>
                  <p className="text-xs text-slate-400 max-w-md mt-1.5 leading-relaxed">
                    Answers are strictly synthesized from your uploaded sources
                    with sentence-level citations and bounding-box verification.
                  </p>

                  {/* Starter cards */}
                  <div className="mt-8 grid grid-cols-1 sm:grid-cols-3 gap-2.5 w-full">
                    {starterPrompts.map((prompt, i) => (
                      <button
                        key={i}
                        onClick={() => {
                          setQuestion(prompt);
                        }}
                        className="group p-3 text-left rounded-lg bg-white/[0.02] hover:bg-white/[0.04] border border-white/[0.06] hover:border-white/[0.12] text-xs text-slate-300 hover:text-white transition-all flex flex-col justify-between min-h-[72px]"
                      >
                        <span className="leading-snug">{prompt}</span>
                        <div className="flex justify-end mt-2 opacity-0 group-hover:opacity-100 transition-opacity">
                          <ChevronRight className="w-3.5 h-3.5 text-blue-400" />
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                /* Message list */
                <div className="space-y-4 py-4 w-full">
                  {messages.map((m) => (
                    <div
                      key={m.id}
                      className={`flex ${
                        m.role === "user" ? "justify-end" : "justify-start"
                      }`}
                    >
                      {m.role === "assistant" && (
                        <div className="h-6 w-6 rounded-md bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400 flex-shrink-0 mr-2.5 mt-1">
                          <Sparkles className="w-3.5 h-3.5" />
                        </div>
                      )}
                      <div
                        className={`max-w-xl rounded-xl px-4 py-2.5 text-xs leading-relaxed ${
                          m.role === "user"
                            ? "bg-blue-600 text-white"
                            : "bg-white/[0.03] border border-white/[0.08] text-slate-200"
                        }`}
                      >
                        {renderMessageContent(m)}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Bottom Chat Input Form */}
          <div className="p-4 border-t border-white/[0.08] bg-[#090a0f]/80 backdrop-blur-md flex justify-center">
            <form
              onSubmit={handleSendMessage}
              className="w-full max-w-2xl relative flex items-center bg-[#0c0d12] border border-white/[0.1] focus-within:border-blue-500/80 rounded-xl p-1 shadow-sm transition-all"
            >
              <input
                type="text"
                disabled={isStreaming}
                placeholder={
                  isStreaming
                    ? "Synthesizing grounded answer..."
                    : selectedSourceIds.size > 0
                    ? `Ask anything grounded in ${selectedSourceIds.size} sources...`
                    : "Select at least one source to ground your answer..."
                }
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                className="flex-1 bg-transparent px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 outline-none disabled:opacity-60"
              />
              <button
                type="submit"
                disabled={!question.trim() || isStreaming}
                className="p-2 bg-blue-600 hover:bg-blue-500 disabled:bg-white/[0.04] text-white disabled:text-slate-600 rounded-lg transition-colors flex-shrink-0"
              >
                <Send className="w-3.5 h-3.5" />
              </button>
            </form>
          </div>
        </main>

        {/* ── Panel 3: Right Studio & Document Viewer (~360px) ──────────────── */}
        <aside
          className={`${
            rightOpen ? "w-88" : "w-12"
          } transition-all duration-200 ease-in-out border-l border-white/[0.08] bg-[#0c0d12] flex flex-col flex-shrink-0 relative select-none overflow-hidden`}
        >
          {rightOpen ? (
            <div className="flex flex-col h-full">
              {/* Right Panel Tabs */}
              <div className="flex items-center justify-between px-4 h-12 border-b border-white/[0.08] bg-black/20">
                <div className="flex space-x-4 text-xs font-medium">
                  <button
                    onClick={() => setRightTab("studio")}
                    className={`pb-3.5 pt-3 border-b-2 flex items-center space-x-1.5 transition-colors ${
                      rightTab === "studio"
                        ? "border-blue-500 text-blue-400"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>Studio</span>
                  </button>
                  <button
                    onClick={() => setRightTab("viewer")}
                    className={`pb-3.5 pt-3 border-b-2 flex items-center space-x-1.5 transition-colors ${
                      rightTab === "viewer"
                        ? "border-blue-500 text-blue-400"
                        : "border-transparent text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    <FileText className="w-3.5 h-3.5" />
                    <span>Source Viewer</span>
                  </button>
                </div>
                <button
                  onClick={() => setRightOpen(false)}
                  className="p-1 rounded-md text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
                  title="Collapse studio panel"
                >
                  <PanelRightClose className="w-4 h-4" />
                </button>
              </div>

              {/* Panel Content */}
              <div className="flex-1 overflow-y-auto p-4">
                {rightTab === "studio" ? (
                  /* Studio Tools */
                  <div className="space-y-4">
                    {/* Audio Overview Card */}
                    <div className="p-4 rounded-xl bg-white/[0.02] border border-white/[0.08] border-t-2 border-t-indigo-500/70 shadow-sm space-y-3">
                      <div className="flex items-center space-x-2 text-indigo-400">
                        <Headphones className="w-4 h-4" />
                        <h4 className="text-xs font-semibold uppercase tracking-wider">
                          Audio Overview
                        </h4>
                      </div>
                      <p className="text-xs text-slate-400 leading-relaxed">
                        Generate a 2-host deep dive podcast discussing and synthesizing your sources.
                      </p>
                      <button className="w-full py-2 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-medium transition-colors flex items-center justify-center space-x-1.5 shadow-sm">
                        <Sparkles className="w-3.5 h-3.5" />
                        <span>Generate Audio</span>
                      </button>
                    </div>

                    {/* Studio Quick Reducers List */}
                    <div className="space-y-1.5">
                      <p className="text-[11px] font-semibold text-slate-400 px-1 uppercase tracking-wider">
                        Synthesis Reducers
                      </p>

                      <button className="w-full flex items-center space-x-3 p-2.5 rounded-lg bg-white/[0.02] hover:bg-white/[0.04] border border-white/[0.06] hover:border-white/[0.12] text-left transition-colors group">
                        <div className="h-7 w-7 rounded-md bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400 flex-shrink-0">
                          <BookOpen className="w-3.5 h-3.5" />
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="text-xs font-medium text-slate-200 group-hover:text-white">Study Guide</div>
                          <div className="text-[11px] text-slate-400 truncate">Glossary terms and sample quizzes</div>
                        </div>
                      </button>

                      <button className="w-full flex items-center space-x-3 p-2.5 rounded-lg bg-white/[0.02] hover:bg-white/[0.04] border border-white/[0.06] hover:border-white/[0.12] text-left transition-colors group">
                        <div className="h-7 w-7 rounded-md bg-amber-500/10 border border-amber-500/20 flex items-center justify-center text-amber-400 flex-shrink-0">
                          <FileQuestion className="w-3.5 h-3.5" />
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="text-xs font-medium text-slate-200 group-hover:text-white">FAQ</div>
                          <div className="text-[11px] text-slate-400 truncate">Frequently asked questions & answers</div>
                        </div>
                      </button>

                      <button className="w-full flex items-center space-x-3 p-2.5 rounded-lg bg-white/[0.02] hover:bg-white/[0.04] border border-white/[0.06] hover:border-white/[0.12] text-left transition-colors group">
                        <div className="h-7 w-7 rounded-md bg-rose-500/10 border border-rose-500/20 flex items-center justify-center text-rose-400 flex-shrink-0">
                          <Clock className="w-3.5 h-3.5" />
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="text-xs font-medium text-slate-200 group-hover:text-white">Timeline</div>
                          <div className="text-[11px] text-slate-400 truncate">Chronological event mapping</div>
                        </div>
                      </button>

                      <button className="w-full flex items-center space-x-3 p-2.5 rounded-lg bg-white/[0.02] hover:bg-white/[0.04] border border-white/[0.06] hover:border-white/[0.12] text-left transition-colors group">
                        <div className="h-7 w-7 rounded-md bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400 flex-shrink-0">
                          <FileText className="w-3.5 h-3.5" />
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="text-xs font-medium text-slate-200 group-hover:text-white">Briefing Doc</div>
                          <div className="text-[11px] text-slate-400 truncate">Executive summary & takeaways</div>
                        </div>
                      </button>
                    </div>
                  </div>
                ) : (
                  /* Document Viewer with PdfCanvas */
                  <div className="h-full flex flex-col">
                    <DocumentViewer
                      source={activeSource}
                      highlights={activeHighlights}
                      textHighlights={activeTextHighlights}
                      mediaSeek={activeMediaSeek}
                      initialPage={initialViewerPage}
                    />
                  </div>
                )}
              </div>
            </div>
          ) : (
            /* Collapsed mini bar */
            <div className="flex flex-col items-center py-3 space-y-3">
              <button
                onClick={() => setRightOpen(true)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
                title="Expand studio panel"
              >
                <PanelRightOpen className="w-4 h-4" />
              </button>
            </div>
          )}
        </aside>
      </div>

      {/* ── Direct S3 Upload Modal ───────────────────────────────────────────── */}
      <UploadModal
        isOpen={uploadModalOpen}
        onClose={() => setUploadModalOpen(false)}
        notebookId={notebook.id}
        onUploadSuccess={onRefreshSources}
      />
    </div>
  );
}
