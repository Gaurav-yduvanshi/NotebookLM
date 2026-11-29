"use client";

import React, { useMemo, useState } from "react";
import {
  ArrowLeft,
  Copy,
  Check,
  Trash2,
  BookOpen,
  FileQuestion,
  Clock,
  FileText,
  Headphones,
  Sparkles,
  ChevronDown,
  ChevronUp,
  Tag,
  HelpCircle,
  CheckCircle2,
  Search,
  Download,
  Printer,
  Maximize2,
  Minimize2,
  RotateCcw,
  Layers,
  ChevronLeft,
  ChevronRight,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import {
  Artifact,
  ExecutiveSummaryContent,
  FAQContent,
  PodcastContent,
  StudyGuideContent,
  TimelineContent,
} from "../../lib/types";
import { PodcastPlayer } from "./PodcastPlayer";
import { formatAudioTime } from "../../hooks/useAudioSync";
import { ConfirmDialog } from "../ui/ConfirmDialog";

interface ArtifactViewerProps {
  artifact: Artifact;
  onBack: () => void;
  onDelete: (id: string) => Promise<void>;
  onRefreshArtifact?: () => Promise<Artifact | void>;
  isExpanded?: boolean;
  onToggleExpand?: () => void;
}

interface FlashcardItem {
  id: string;
  tag: string;
  front: string;
  back: string;
  source?: string;
}

export function ArtifactViewer({
  artifact,
  onBack,
  onDelete,
  onRefreshArtifact,
  isExpanded = false,
  onToggleExpand,
}: ArtifactViewerProps) {
  const [copied, setCopied] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const [activeTab, setActiveTab] = useState<string>(
    artifact.kind === "study_guide" ? "concepts" : "all"
  );
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedFaqs, setExpandedFaqs] = useState<Record<number, boolean>>({});

  // Interactive Quiz State: question index -> selected option string
  const [quizSelections, setQuizSelections] = useState<Record<number, string>>({});

  // Interactive 3D Flashcard Deck State
  const [cardIdx, setCardIdx] = useState(0);
  const [isFlipped, setIsFlipped] = useState(false);
  const [masteredCards, setMasteredCards] = useState<Set<string>>(new Set());

  const content = artifact.content || {};

  const buildMarkdown = () => {
    let md = `# ${content.title || artifact.kind.toUpperCase()}\n\n`;

    if (artifact.kind === "summary") {
      const c = content as ExecutiveSummaryContent;
      md += `## Executive Overview\n${c.executive_overview || ""}\n\n`;
      if (c.key_takeaways?.length) {
        md += `## Key Takeaways\n${c.key_takeaways.map((t) => `- ${t}`).join("\n")}\n\n`;
      }
      c.themes?.forEach((th) => {
        md += `### ${th.theme}\n${th.summary}\n`;
        th.bullet_points?.forEach((pt) => (md += `- ${pt}\n`));
        md += "\n";
      });
    } else if (artifact.kind === "faq") {
      const c = content as FAQContent;
      md += `*${c.overview || ""}*\n\n`;
      c.faqs?.forEach((f, idx) => {
        md += `### Q${idx + 1}: ${f.question}\n**Answer**: ${f.answer}\n*Category: ${f.category}*\n\n`;
      });
    } else if (artifact.kind === "study_guide") {
      const c = content as StudyGuideContent;
      md += `*${c.overview || ""}*\n\n`;
      if (c.glossary?.length) {
        md += `## Key Terms & Glossary\n`;
        c.glossary.forEach((g) => (md += `- **${g.term}**: ${g.definition}\n`));
        md += "\n";
      }
      c.core_concepts?.forEach((cp) => {
        md += `### ${cp.concept}\n${cp.explanation}\n`;
        cp.key_takeaways?.forEach((t) => (md += `- ${t}\n`));
        md += "\n";
      });
      c.quiz_questions?.forEach((q, idx) => {
        md += `**Question ${idx + 1}**: ${q.question}\n`;
        q.options?.forEach((opt) => (md += `- ${opt}\n`));
        md += `*Correct Answer*: ${q.correct_answer}\n*Explanation*: ${q.explanation}\n\n`;
      });
      c.essay_prompts?.forEach((ep) => {
        md += `- **Prompt**: ${ep.prompt}\n  *Guidance*: ${ep.guidance}\n\n`;
      });
    } else if (artifact.kind === "timeline") {
      const c = content as TimelineContent;
      md += `*${c.overview || ""}*\n\n`;
      c.eras?.forEach((era) => (md += `- **${era.name}** (${era.time_range}): ${era.summary}\n`));
      md += "\n";
      c.events?.forEach((ev) => {
        md += `### [${ev.date}] ${ev.title}\n${ev.description}\n*Significance*: ${ev.significance}\n\n`;
      });
    } else if (artifact.kind === "audio") {
      const c = content as PodcastContent;
      md += `*${c.overview || ""}*\n\n`;
      c.script?.forEach((turn) => {
        md += `- **${turn.speaker_name} [${formatAudioTime(turn.start_sec)}]**: ${turn.text}\n`;
      });
    }

    return md;
  };

  const handleCopyMarkdown = async () => {
    await navigator.clipboard.writeText(buildMarkdown());
    setCopied(true);
    toast.success("Copied Markdown to clipboard");
    setTimeout(() => setCopied(false), 1800);
  };

  const handleDownloadMarkdown = () => {
    const md = buildMarkdown();
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const safeName = (content.title || artifact.kind).toLowerCase().replace(/[^a-z0-9-_]+/g, "-");
    a.download = `${safeName}.md`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success("Downloaded Markdown file");
  };

  // Build interactive flashcards deck from Study Guide glossary + core concepts
  const flashcards: FlashcardItem[] = useMemo(() => {
    if (artifact.kind !== "study_guide") return [];
    const c = content as StudyGuideContent;
    const deck: FlashcardItem[] = [];
    (c.glossary || []).forEach((g, idx) => {
      deck.push({
        id: `term-${idx}`,
        tag: "Key Term",
        front: g.term,
        back: g.definition,
        source: g.source_titles?.[0],
      });
    });
    (c.core_concepts || []).forEach((cp, idx) => {
      deck.push({
        id: `concept-${idx}`,
        tag: "Concept",
        front: cp.concept,
        back: `${cp.explanation}${
          cp.key_takeaways?.length ? `\n\n• ${cp.key_takeaways.join("\n• ")}` : ""
        }`,
        source: cp.source_titles?.[0],
      });
    });
    return deck;
  }, [artifact.kind, content]);

  const isOptionCorrect = (opt: string, correctAnswer: string) => {
    const o = opt.trim().toLowerCase();
    const c = (correctAnswer || "").trim().toLowerCase();
    if (!c) return false;
    if (o === c) return true;
    const optPrefix = o.slice(0, 2);
    const ansPrefix = c.slice(0, 2);
    if (/^[a-d][\.\)]/.test(optPrefix) && optPrefix === ansPrefix) return true;
    if (c.length === 1 && o.startsWith(`${c})`)) return true;
    if (c.length === 1 && o.startsWith(`${c}.`)) return true;
    return o.includes(c) && c.length > 3;
  };

  const quizScore = useMemo(() => {
    if (artifact.kind !== "study_guide") return { answered: 0, correct: 0, total: 0 };
    const questions = (content as StudyGuideContent).quiz_questions || [];
    let answered = 0;
    let correct = 0;
    questions.forEach((q, idx) => {
      const sel = quizSelections[idx];
      if (sel) {
        answered++;
        if (isOptionCorrect(sel, q.correct_answer)) correct++;
      }
    });
    return { answered, correct, total: questions.length };
  }, [artifact.kind, content, quizSelections]);

  const kindConfig = {
    summary: {
      label: "Briefing Doc",
      icon: FileText,
      color: "text-cyan-600 dark:text-cyan-400",
      bg: "bg-cyan-500/10",
      border: "border-cyan-500/25",
    },
    faq: {
      label: "FAQ Guide",
      icon: FileQuestion,
      color: "text-amber-600 dark:text-amber-400",
      bg: "bg-amber-500/10",
      border: "border-amber-500/25",
    },
    study_guide: {
      label: "Study Guide",
      icon: BookOpen,
      color: "text-emerald-600 dark:text-emerald-400",
      bg: "bg-emerald-500/10",
      border: "border-emerald-500/25",
    },
    timeline: {
      label: "Timeline",
      icon: Clock,
      color: "text-rose-600 dark:text-rose-400",
      bg: "bg-rose-500/10",
      border: "border-rose-500/25",
    },
    audio: {
      label: "Audio Overview",
      icon: Headphones,
      color: "text-violet-600 dark:text-violet-400",
      bg: "bg-violet-500/10",
      border: "border-violet-500/25",
    },
  }[artifact.kind] || {
    label: artifact.kind,
    icon: Sparkles,
    color: "text-accent",
    bg: "bg-accent-soft",
    border: "border-accent/25",
  };

  const KindIcon = kindConfig.icon;
  const activeCard = flashcards[cardIdx];

  return (
    <div className="h-full flex flex-col bg-panel text-ink-primary overflow-hidden">
      {/* Top Action Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-hairline bg-elevated/50 backdrop-blur-md flex-shrink-0 no-print">
        <div className="flex items-center space-x-2.5 min-w-0">
          <button
            type="button"
            onClick={onBack}
            className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-subtle transition-colors"
            title="Back to Studio"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <span
            className={`inline-flex items-center space-x-1 px-2 py-0.5 rounded-md text-[11px] font-semibold border ${kindConfig.bg} ${kindConfig.color} ${kindConfig.border}`}
          >
            <KindIcon className="w-3 h-3" />
            <span>{kindConfig.label}</span>
          </span>
        </div>

        <div className="flex items-center space-x-1">
          {onToggleExpand && (
            <button
              type="button"
              onClick={onToggleExpand}
              className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary hover:bg-subtle transition-colors"
              title={isExpanded ? "Restore panel size" : "Expand reading view"}
            >
              {isExpanded ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
            </button>
          )}
          <button
            type="button"
            onClick={handleCopyMarkdown}
            className="flex items-center space-x-1 px-2 py-1.5 rounded-lg text-xs font-medium text-ink-secondary hover:text-ink-primary bg-canvas hover:bg-subtle border border-hairline transition-colors"
            title="Copy Markdown"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
            <span className="hidden sm:inline">{copied ? "Copied" : "Copy"}</span>
          </button>
          <button
            type="button"
            onClick={handleDownloadMarkdown}
            className="p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary bg-canvas hover:bg-subtle border border-hairline transition-colors"
            title="Download .md"
          >
            <Download className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => typeof window !== "undefined" && window.print()}
            className="hidden sm:inline-flex p-1.5 rounded-lg text-ink-secondary hover:text-ink-primary bg-canvas hover:bg-subtle border border-hairline transition-colors"
            title="Print / Save PDF"
          >
            <Printer className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setDeleteDialogOpen(true)}
            className="p-1.5 rounded-lg text-ink-muted hover:text-rose-500 hover:bg-rose-500/10 transition-colors"
            title="Delete Artifact"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Scrollable Editorial Body */}
      <div className="flex-1 overflow-y-auto px-5 py-6">
        <div className="max-w-[68ch] mx-auto space-y-6">
          <div className="space-y-2 border-b border-hairline pb-5">
            <h1 className="font-serif text-2xl font-medium tracking-tight text-ink-primary">
              {content.title || kindConfig.label}
            </h1>
            <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted">
              <span>{artifact.source_ids?.length || 1} source(s)</span>
              <span>&bull;</span>
              <span>{new Date(artifact.created_at).toLocaleDateString()}</span>
              {content.token_count ? (
                <>
                  <span>&bull;</span>
                  <span className="font-mono">~{content.token_count} tokens</span>
                </>
              ) : null}
            </div>
          </div>

          {/* 1. BRIEFING DOC */}
          {artifact.kind === "summary" && (
            <div className="space-y-6 text-sm leading-[1.7] text-ink-primary">
              {content.executive_overview && (
                <div className="p-4 rounded-2xl bg-cyan-500/5 border border-cyan-500/20 space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-cyan-600 dark:text-cyan-400">
                    Executive Overview
                  </div>
                  <p className="text-ink-primary leading-relaxed">
                    {content.executive_overview}
                  </p>
                </div>
              )}

              {content.key_takeaways?.length > 0 && (
                <div className="space-y-2.5">
                  <h3 className="font-serif text-lg font-medium">Key Takeaways</h3>
                  <ul className="space-y-2">
                    {content.key_takeaways.map((tk: string, i: number) => (
                      <li
                        key={i}
                        className="p-3 rounded-xl bg-canvas border border-hairline flex items-start gap-2.5 text-sm"
                      >
                        <CheckCircle2 className="w-4 h-4 text-cyan-500 flex-shrink-0 mt-0.5" />
                        <span>{tk}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {content.themes?.length > 0 && (
                <div className="space-y-4">
                  <h3 className="font-serif text-lg font-medium">Thematic Analysis</h3>
                  {content.themes.map((th: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-4 rounded-2xl bg-canvas border border-hairline space-y-2"
                    >
                      <h4 className="font-semibold text-sm text-ink-primary">{th.theme}</h4>
                      <p className="text-sm text-ink-secondary leading-relaxed">{th.summary}</p>
                      {th.bullet_points?.length > 0 && (
                        <ul className="space-y-1 pt-1 text-xs text-ink-secondary list-disc pl-5">
                          {th.bullet_points.map((bp: string, bIdx: number) => (
                            <li key={bIdx}>{bp}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 2. FAQ */}
          {artifact.kind === "faq" && (
            <div className="space-y-5">
              {content.overview && (
                <p className="text-sm text-ink-secondary leading-relaxed italic border-l-2 border-amber-500/50 pl-3">
                  {content.overview}
                </p>
              )}

              <div className="space-y-3">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-ink-muted absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    placeholder="Filter FAQ questions..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="w-full h-9 bg-canvas border border-hairline rounded-xl pl-8 pr-3 text-xs text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-amber-500"
                  />
                </div>

                {(() => {
                  const categories = Array.from(
                    new Set((content.faqs || []).map((f: any) => f.category))
                  ) as string[];
                  return (
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        onClick={() => setActiveTab("all")}
                        className={`px-2.5 py-1 rounded-full text-xs font-medium transition-colors ${
                          activeTab === "all"
                            ? "bg-amber-500/20 text-amber-700 dark:text-amber-300 border border-amber-500/40"
                            : "bg-canvas text-ink-secondary border border-hairline hover:text-ink-primary"
                        }`}
                      >
                        All ({content.faqs?.length || 0})
                      </button>
                      {categories.map((cat, idx) => (
                        <button
                          key={idx}
                          onClick={() => setActiveTab(cat)}
                          className={`px-2.5 py-1 rounded-full text-xs font-medium transition-colors ${
                            activeTab === cat
                              ? "bg-amber-500/20 text-amber-700 dark:text-amber-300 border border-amber-500/40"
                              : "bg-canvas text-ink-secondary border border-hairline hover:text-ink-primary"
                          }`}
                        >
                          {cat}
                        </button>
                      ))}
                    </div>
                  );
                })()}
              </div>

              <div className="space-y-3">
                {(content.faqs || [])
                  .filter((f: any) => {
                    const matchesTab = activeTab === "all" || f.category === activeTab;
                    const matchesSearch =
                      !searchQuery ||
                      f.question.toLowerCase().includes(searchQuery.toLowerCase()) ||
                      f.answer.toLowerCase().includes(searchQuery.toLowerCase());
                    return matchesTab && matchesSearch;
                  })
                  .map((f: any, idx: number) => {
                    const isOpen = expandedFaqs[idx] !== false;
                    return (
                      <div
                        key={idx}
                        className="rounded-2xl border border-hairline bg-canvas overflow-hidden"
                      >
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedFaqs((prev) => ({ ...prev, [idx]: !isOpen }))
                          }
                          className="w-full flex items-center justify-between p-4 text-left hover:bg-elevated/40 transition-colors gap-3"
                        >
                          <div className="flex items-start space-x-2.5">
                            <HelpCircle className="w-4 h-4 text-amber-500 flex-shrink-0 mt-0.5" />
                            <span className="text-sm font-semibold text-ink-primary">
                              {f.question}
                            </span>
                          </div>
                          {isOpen ? (
                            <ChevronUp className="w-4 h-4 text-ink-muted flex-shrink-0" />
                          ) : (
                            <ChevronDown className="w-4 h-4 text-ink-muted flex-shrink-0" />
                          )}
                        </button>

                        {isOpen && (
                          <div className="px-4 pb-4 pt-2 border-t border-hairline space-y-3">
                            <p className="text-sm leading-relaxed text-ink-secondary">
                              {f.answer}
                            </p>
                            {f.source_titles?.length > 0 && (
                              <div className="flex items-center gap-1.5 text-[11px] text-ink-muted flex-wrap">
                                <Tag className="w-3 h-3" />
                                {f.source_titles.map((st: string, sIdx: number) => (
                                  <span
                                    key={sIdx}
                                    className="px-2 py-0.5 rounded bg-elevated border border-hairline text-ink-secondary"
                                  >
                                    {st}
                                  </span>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
              </div>
            </div>
          )}

          {/* 3. INTERACTIVE STUDY GUIDE (Concepts, Flashcards, Interactive Quiz, Glossary, Essays) */}
          {artifact.kind === "study_guide" && (
            <div className="space-y-6">
              {content.overview && (
                <div className="p-4 rounded-2xl bg-emerald-500/5 border border-emerald-500/20 space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-emerald-600 dark:text-emerald-400 flex items-center gap-1.5">
                    <BookOpen className="w-3.5 h-3.5" />
                    <span>Curriculum Overview</span>
                  </div>
                  <p className="text-sm leading-relaxed text-ink-secondary">
                    {content.overview}
                  </p>
                </div>
              )}

              {/* Sub-tabs */}
              <div className="flex border-b border-hairline gap-4 text-xs font-semibold overflow-x-auto">
                {[
                  { id: "concepts", label: `Concepts (${content.core_concepts?.length || 0})` },
                  { id: "flashcards", label: `Flashcards (${flashcards.length})` },
                  { id: "quiz", label: `Practice Quiz (${content.quiz_questions?.length || 0})` },
                  { id: "glossary", label: `Glossary (${content.glossary?.length || 0})` },
                  { id: "essay", label: `Essays (${content.essay_prompts?.length || 0})` },
                ].map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={`pb-2.5 whitespace-nowrap transition-colors border-b-2 ${
                      activeTab === tab.id || (activeTab === "all" && tab.id === "concepts")
                        ? "text-emerald-600 dark:text-emerald-400 border-emerald-500"
                        : "text-ink-muted border-transparent hover:text-ink-primary"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              {/* Tab: Core Concepts */}
              {(activeTab === "all" || activeTab === "concepts") &&
                content.core_concepts?.length > 0 && (
                  <div className="space-y-3">
                    {content.core_concepts.map((cp: any, idx: number) => (
                      <div
                        key={idx}
                        className="p-4 rounded-2xl bg-canvas border border-hairline space-y-2.5"
                      >
                        <h4 className="font-serif text-base font-medium text-ink-primary">
                          {cp.concept}
                        </h4>
                        <p className="text-sm leading-relaxed text-ink-secondary">
                          {cp.explanation}
                        </p>
                        {cp.key_takeaways?.length > 0 && (
                          <ul className="space-y-1 pt-1 text-xs text-ink-secondary">
                            {cp.key_takeaways.map((t: string, tIdx: number) => (
                              <li key={tIdx} className="flex items-start gap-2">
                                <span className="text-emerald-500 font-bold">&bull;</span>
                                <span>{t}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    ))}
                  </div>
                )}

              {/* Tab: 3D Flip Flashcards */}
              {activeTab === "flashcards" && flashcards.length > 0 && activeCard && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between text-xs text-ink-secondary">
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      <Layers className="w-3.5 h-3.5 text-emerald-500" />
                      <span>
                        Card {cardIdx + 1} of {flashcards.length}
                      </span>
                    </span>
                    <span className="font-mono text-emerald-600 dark:text-emerald-400 font-semibold">
                      Mastered: {masteredCards.size}/{flashcards.length}
                    </span>
                  </div>

                  {/* Interactive Flip Card */}
                  <div
                    onClick={() => setIsFlipped((f) => !f)}
                    className="perspective-1000 cursor-pointer select-none"
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === " " || e.key === "Enter") {
                        e.preventDefault();
                        setIsFlipped((f) => !f);
                      }
                    }}
                  >
                    <div
                      className={`relative min-h-[220px] w-full transition-transform duration-500 preserve-3d ${
                        isFlipped ? "rotate-y-180" : ""
                      }`}
                    >
                      {/* Front */}
                      <div className="absolute inset-0 backface-hidden rounded-2xl border border-hairline bg-canvas p-6 shadow-panel flex flex-col justify-between">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/25 font-semibold">
                            {activeCard.tag}
                          </span>
                          <span className="text-ink-muted">Click to reveal answer</span>
                        </div>
                        <div className="font-serif text-xl font-medium text-ink-primary text-center my-auto">
                          {activeCard.front}
                        </div>
                        <div className="text-[11px] text-ink-muted text-center">
                          {activeCard.source || "Study Deck"}
                        </div>
                      </div>

                      {/* Back */}
                      <div className="absolute inset-0 backface-hidden rotate-y-180 rounded-2xl border border-emerald-500/40 bg-emerald-500/5 p-6 shadow-panel flex flex-col justify-between overflow-y-auto">
                        <div className="flex items-center justify-between text-[11px] text-emerald-600 dark:text-emerald-400 font-semibold">
                          <span>Answer</span>
                          <span>Click to flip back</span>
                        </div>
                        <p className="text-sm leading-relaxed text-ink-primary whitespace-pre-line my-auto py-3">
                          {activeCard.back}
                        </p>
                        <div className="text-[11px] text-ink-muted">
                          {activeCard.source}
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Card Navigation & Mastery */}
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setIsFlipped(false);
                        setCardIdx((i) => (i - 1 + flashcards.length) % flashcards.length);
                      }}
                      className="px-3 py-2 rounded-xl border border-hairline bg-canvas hover:bg-elevated text-xs font-medium inline-flex items-center gap-1"
                    >
                      <ChevronLeft className="w-3.5 h-3.5" />
                      <span>Prev</span>
                    </button>

                    <button
                      type="button"
                      onClick={() => {
                        setMasteredCards((prev) => {
                          const next = new Set(prev);
                          if (next.has(activeCard.id)) next.delete(activeCard.id);
                          else next.add(activeCard.id);
                          return next;
                        });
                      }}
                      className={`px-4 py-2 rounded-xl text-xs font-semibold border transition-colors ${
                        masteredCards.has(activeCard.id)
                          ? "bg-emerald-500 text-white border-emerald-500"
                          : "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300 border-emerald-500/30 hover:bg-emerald-500/20"
                      }`}
                    >
                      {masteredCards.has(activeCard.id) ? "✓ Mastered" : "Mark Mastered"}
                    </button>

                    <button
                      type="button"
                      onClick={() => {
                        setIsFlipped(false);
                        setCardIdx((i) => (i + 1) % flashcards.length);
                      }}
                      className="px-3 py-2 rounded-xl border border-hairline bg-canvas hover:bg-elevated text-xs font-medium inline-flex items-center gap-1"
                    >
                      <span>Next</span>
                      <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )}

              {/* Tab: Interactive Graded Practice Quiz */}
              {activeTab === "quiz" && content.quiz_questions?.length > 0 && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between p-3 rounded-xl bg-canvas border border-hairline text-xs">
                    <div>
                      <span className="font-semibold text-ink-primary">Interactive Practice Quiz</span>
                      <span className="text-ink-muted ml-2">Select an answer to test recall</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                        Score: {quizScore.correct}/{quizScore.total}
                      </span>
                      {quizScore.answered > 0 && (
                        <button
                          type="button"
                          onClick={() => setQuizSelections({})}
                          className="p-1.5 rounded-lg hover:bg-elevated text-ink-muted hover:text-ink-primary"
                          title="Reset quiz"
                        >
                          <RotateCcw className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </div>

                  {content.quiz_questions.map((q: any, idx: number) => {
                    const chosen = quizSelections[idx];
                    const answered = Boolean(chosen);
                    return (
                      <div
                        key={idx}
                        className="p-4 rounded-2xl bg-canvas border border-hairline space-y-3"
                      >
                        <div className="text-sm font-semibold text-ink-primary">
                          Q{idx + 1}. {q.question}
                        </div>

                        {q.options?.length > 0 && (
                          <div className="grid gap-2">
                            {q.options.map((opt: string, oIdx: number) => {
                              const isChosen = chosen === opt;
                              const isRightOpt = isOptionCorrect(opt, q.correct_answer);
                              let optClass =
                                "bg-panel hover:bg-elevated border-hairline text-ink-primary";
                              if (answered) {
                                if (isRightOpt) {
                                  optClass =
                                    "bg-emerald-500/15 border-emerald-500/50 text-emerald-700 dark:text-emerald-300 font-medium";
                                } else if (isChosen) {
                                  optClass =
                                    "bg-rose-500/15 border-rose-500/50 text-rose-600 dark:text-rose-300";
                                } else {
                                  optClass = "bg-panel/40 border-hairline text-ink-muted opacity-70";
                                }
                              }
                              return (
                                <button
                                  key={oIdx}
                                  type="button"
                                  disabled={answered}
                                  onClick={() =>
                                    setQuizSelections((prev) => ({ ...prev, [idx]: opt }))
                                  }
                                  className={`w-full text-left text-xs p-3 rounded-xl border transition-all flex items-center justify-between gap-2 ${optClass}`}
                                >
                                  <span>{opt}</span>
                                  {answered && isRightOpt && (
                                    <CheckCircle2 className="w-4 h-4 text-emerald-500 flex-shrink-0" />
                                  )}
                                  {answered && isChosen && !isRightOpt && (
                                    <XCircle className="w-4 h-4 text-rose-500 flex-shrink-0" />
                                  )}
                                </button>
                              );
                            })}
                          </div>
                        )}

                        {answered && (
                          <div className="p-3 rounded-xl bg-emerald-500/5 border border-emerald-500/20 text-xs space-y-1">
                            <div className="font-semibold text-emerald-600 dark:text-emerald-400">
                              Answer: {q.correct_answer}
                            </div>
                            <p className="text-ink-secondary leading-relaxed">{q.explanation}</p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Tab: Glossary */}
              {activeTab === "glossary" && content.glossary?.length > 0 && (
                <div className="grid gap-3">
                  {content.glossary.map((g: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-4 rounded-2xl bg-canvas border border-hairline space-y-1.5"
                    >
                      <div className="font-semibold text-sm text-emerald-600 dark:text-emerald-400">
                        {g.term}
                      </div>
                      <p className="text-sm text-ink-secondary leading-relaxed">
                        {g.definition}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              {/* Tab: Essay Prompts */}
              {activeTab === "essay" && content.essay_prompts?.length > 0 && (
                <div className="space-y-3">
                  {content.essay_prompts.map((ep: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-4 rounded-2xl bg-canvas border border-hairline space-y-2"
                    >
                      <h4 className="text-sm font-semibold text-ink-primary">
                        Prompt {idx + 1}: {ep.prompt}
                      </h4>
                      <p className="text-xs text-ink-secondary leading-relaxed bg-elevated/60 p-3 rounded-xl">
                        <strong className="text-ink-primary">Guidance:</strong> {ep.guidance}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 4. TIMELINE */}
          {artifact.kind === "timeline" && (
            <div className="space-y-6">
              {content.overview && (
                <p className="text-sm text-ink-secondary leading-relaxed italic border-l-2 border-rose-500/50 pl-3">
                  {content.overview}
                </p>
              )}

              {content.eras?.length > 0 && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {content.eras.map((era: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-3.5 rounded-2xl bg-canvas border border-rose-500/20 space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-rose-600 dark:text-rose-300">
                          {era.name}
                        </span>
                        <span className="text-[10px] font-mono text-ink-muted px-2 py-0.5 rounded bg-elevated">
                          {era.time_range}
                        </span>
                      </div>
                      <p className="text-xs text-ink-secondary line-clamp-2">{era.summary}</p>
                    </div>
                  ))}
                </div>
              )}

              {content.events?.length > 0 && (
                <div className="relative border-l-2 border-hairline ml-3 pl-6 space-y-5 my-4">
                  {content.events.map((ev: any, idx: number) => (
                    <div key={idx} className="relative group">
                      <div className="absolute -left-[31px] top-2 w-3 h-3 rounded-full bg-panel border-2 border-rose-500 group-hover:scale-125 transition-transform" />
                      <div className="p-4 rounded-2xl bg-canvas border border-hairline hover:border-rose-500/35 transition-colors space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-rose-500/10 text-rose-600 dark:text-rose-300 border border-rose-500/25">
                            {ev.date}
                          </span>
                          <span className="text-[11px] text-ink-muted">{ev.era}</span>
                        </div>
                        <h4 className="font-serif text-base font-medium text-ink-primary">
                          {ev.title}
                        </h4>
                        <p className="text-sm text-ink-secondary leading-relaxed">
                          {ev.description}
                        </p>
                        {ev.significance && (
                          <div className="pt-2 border-t border-hairline text-xs text-ink-secondary">
                            <span className="font-semibold text-rose-500">Significance: </span>
                            {ev.significance}
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 5. TWO-HOST AUDIO OVERVIEW */}
          {artifact.kind === "audio" && (
            <PodcastPlayer
              artifact={artifact}
              onRefreshArtifact={onRefreshArtifact}
            />
          )}

          {/* Source Attributions */}
          {content.source_attributions?.length > 0 && (
            <div className="pt-5 border-t border-hairline space-y-2">
              <h4 className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                Source Attributions
              </h4>
              <div className="grid gap-2">
                {content.source_attributions.map((att: any, idx: number) => (
                  <div
                    key={idx}
                    className="p-3 rounded-xl bg-canvas border border-hairline flex items-center justify-between gap-2 text-xs"
                  >
                    <span className="font-medium text-ink-primary truncate">{att.title}</span>
                    <span className="text-[11px] text-ink-muted italic truncate">
                      {att.contribution}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={deleteDialogOpen}
        onOpenChange={setDeleteDialogOpen}
        title="Delete Studio Artifact?"
        description="This removes the generated output (and podcast audio if present). You can regenerate it from your selected sources anytime."
        confirmLabel="Delete Artifact"
        loading={deleting}
        onConfirm={async () => {
          setDeleting(true);
          try {
            await onDelete(artifact.id);
            setDeleteDialogOpen(false);
            onBack();
          } finally {
            setDeleting(false);
          }
        }}
      />
    </div>
  );
}
