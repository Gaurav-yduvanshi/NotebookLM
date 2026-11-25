"use client";

import React, { useState, useMemo } from "react";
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
  ExternalLink,
} from "lucide-react";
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

interface ArtifactViewerProps {
  artifact: Artifact;
  onBack: () => void;
  onDelete: (id: string) => Promise<void>;
  onRefreshArtifact?: () => Promise<void>;
}

export function ArtifactViewer({
  artifact,
  onBack,
  onDelete,
  onRefreshArtifact,
}: ArtifactViewerProps) {
  const [copied, setCopied] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [activeTab, setActiveTab] = useState<string>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedFaqs, setExpandedFaqs] = useState<Record<number, boolean>>({});
  const [revealedAnswers, setRevealedAnswers] = useState<Record<number, boolean>>({});

  const content = artifact.content || {};

  // Copy structured artifact as clean Markdown to clipboard
  const handleCopyMarkdown = () => {
    let md = `# ${content.title || artifact.kind.toUpperCase()}\n\n`;

    if (artifact.kind === "summary") {
      const c = content as ExecutiveSummaryContent;
      md += `## Executive Overview\n${c.executive_overview || ""}\n\n`;
      if (c.key_takeaways?.length) {
        md += `## Key Takeaways\n${c.key_takeaways.map((t) => `- ${t}`).join("\n")}\n\n`;
      }
      if (c.themes?.length) {
        md += `## Thematic Analysis\n`;
        c.themes.forEach((th) => {
          md += `### ${th.theme}\n${th.summary}\n`;
          th.bullet_points?.forEach((pt) => (md += `- ${pt}\n`));
          md += "\n";
        });
      }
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
      if (c.core_concepts?.length) {
        md += `## Core Concepts\n`;
        c.core_concepts.forEach((cp) => {
          md += `### ${cp.concept}\n${cp.explanation}\n`;
          cp.key_takeaways?.forEach((t) => (md += `- ${t}\n`));
          md += "\n";
        });
      }
      if (c.quiz_questions?.length) {
        md += `## Practice Quiz\n`;
        c.quiz_questions.forEach((q, idx) => {
          md += `**Question ${idx + 1}**: ${q.question}\n`;
          q.options?.forEach((opt) => (md += `- ${opt}\n`));
          md += `*Correct Answer*: ${q.correct_answer}\n*Explanation*: ${q.explanation}\n\n`;
        });
      }
      if (c.essay_prompts?.length) {
        md += `## Essay & Discussion Prompts\n`;
        c.essay_prompts.forEach((ep) => {
          md += `- **Prompt**: ${ep.prompt}\n  *Guidance*: ${ep.guidance}\n\n`;
        });
      }
    } else if (artifact.kind === "timeline") {
      const c = content as TimelineContent;
      md += `*${c.overview || ""}*\n\n`;
      if (c.eras?.length) {
        md += `## Thematic Eras\n`;
        c.eras.forEach((era) => (md += `- **${era.name}** (${era.time_range}): ${era.summary}\n`));
        md += "\n";
      }
      if (c.events?.length) {
        md += `## Chronological Events\n`;
        c.events.forEach((ev) => {
          md += `### [${ev.date}] ${ev.title}\n${ev.description}\n*Significance*: ${ev.significance}\n\n`;
        });
      }
    } else if (artifact.kind === "audio") {
      const c = content as PodcastContent;
      md += `*${c.overview || ""}*\n\n`;
      if (c.script?.length) {
        md += `## Podcast Transcript\n`;
        c.script.forEach((turn) => {
          md += `- **${turn.speaker_name} [${formatAudioTime(turn.start_sec)}]**: ${turn.text}\n`;
        });
        md += "\n";
      }
    }

    navigator.clipboard.writeText(md);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleDelete = async () => {
    if (!confirm("Are you sure you want to delete this artifact?")) return;
    setDeleting(true);
    try {
      await onDelete(artifact.id);
      onBack();
    } catch (err) {
      console.error("Failed to delete artifact:", err);
      setDeleting(false);
    }
  };

  // Kind badge styling & icon
  const kindConfig = {
    summary: {
      label: "Briefing Doc",
      icon: FileText,
      color: "text-cyan-400",
      bg: "bg-cyan-500/10",
      border: "border-cyan-500/20",
    },
    faq: {
      label: "FAQ Guide",
      icon: FileQuestion,
      color: "text-amber-400",
      bg: "bg-amber-500/10",
      border: "border-amber-500/20",
    },
    study_guide: {
      label: "Study Guide",
      icon: BookOpen,
      color: "text-emerald-400",
      bg: "bg-emerald-500/10",
      border: "border-emerald-500/20",
    },
    timeline: {
      label: "Chronological Timeline",
      icon: Clock,
      color: "text-rose-400",
      bg: "bg-rose-500/10",
      border: "border-rose-500/20",
    },
    audio: {
      label: "Audio Overview",
      icon: Headphones,
      color: "text-violet-400",
      bg: "bg-violet-500/10",
      border: "border-violet-500/20",
    },
  }[artifact.kind] || {
    label: artifact.kind,
    icon: Sparkles,
    color: "text-blue-400",
    bg: "bg-blue-500/10",
    border: "border-blue-500/20",
  };

  const KindIcon = kindConfig.icon;

  return (
    <div className="h-full flex flex-col bg-slate-950 text-slate-100 overflow-hidden">
      {/* ── Top Header Navigation ─────────────────────────────────────────── */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-white/[0.06] bg-slate-900/50 backdrop-blur-md flex-shrink-0">
        <div className="flex items-center space-x-3 min-w-0">
          <button
            onClick={onBack}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-white/[0.06] transition-colors"
            title="Back to Studio"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div className="flex items-center space-x-2 min-w-0">
            <span
              className={`inline-flex items-center space-x-1 px-2 py-0.5 rounded-md text-[11px] font-semibold border ${kindConfig.bg} ${kindConfig.color} ${kindConfig.border}`}
            >
              <KindIcon className="w-3 h-3" />
              <span>{kindConfig.label}</span>
            </span>
            <span className="text-xs text-slate-400 truncate max-w-[200px]">
              {content.title || "Untitled Artifact"}
            </span>
          </div>
        </div>

        <div className="flex items-center space-x-2">
          <button
            onClick={handleCopyMarkdown}
            className="flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-300 hover:text-white bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] transition-colors"
            title="Copy as Markdown"
          >
            {copied ? (
              <>
                <Check className="w-3.5 h-3.5 text-emerald-400" />
                <span className="text-emerald-400">Copied</span>
              </>
            ) : (
              <>
                <Copy className="w-3.5 h-3.5" />
                <span>Copy</span>
              </>
            )}
          </button>

          <button
            onClick={handleDelete}
            disabled={deleting}
            className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 transition-colors"
            title="Delete Artifact"
          >
            <Trash2 className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* ── Main Content Body ─────────────────────────────────────────────── */}
      <div className="flex-1 overflow-y-auto px-5 py-6 space-y-6">
        {/* Title & Metadata Banner */}
        <div className="space-y-2 border-b border-white/[0.06] pb-5">
          <h1 className="text-xl font-bold tracking-tight text-white">
            {content.title || kindConfig.label}
          </h1>
          <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
            <span>Generated from {artifact.source_ids?.length || 1} source(s)</span>
            <span>•</span>
            <span>{new Date(artifact.created_at).toLocaleDateString()}</span>
            {content.token_count ? (
              <>
                <span>•</span>
                <span>~{content.token_count} tokens</span>
              </>
            ) : null}
          </div>
        </div>

        {/* ── KIND 1: EXECUTIVE SUMMARY (BRIEFING DOC) ────────────────────── */}
        {artifact.kind === "summary" && (
          <div className="space-y-6">
            {/* Overview */}
            {content.executive_overview && (
              <div className="p-4 rounded-xl bg-slate-900/60 border border-cyan-500/20 space-y-2">
                <div className="text-xs font-semibold uppercase tracking-wider text-cyan-400 flex items-center space-x-1.5">
                  <Sparkles className="w-3.5 h-3.5" />
                  <span>Executive Overview</span>
                </div>
                <p className="text-sm leading-relaxed text-slate-300">
                  {content.executive_overview}
                </p>
              </div>
            )}

            {/* Key Takeaways */}
            {content.key_takeaways?.length > 0 && (
              <div className="space-y-3">
                <h3 className="text-sm font-semibold text-white tracking-wide">
                  Strategic Takeaways
                </h3>
                <div className="grid gap-2">
                  {content.key_takeaways.map((takeaway: string, idx: number) => (
                    <div
                      key={idx}
                      className="flex items-start space-x-3 p-3 rounded-lg bg-white/[0.02] border border-white/[0.06]"
                    >
                      <CheckCircle2 className="w-4 h-4 text-cyan-400 flex-shrink-0 mt-0.5" />
                      <span className="text-xs text-slate-300 leading-relaxed">
                        {takeaway}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Thematic Breakdowns */}
            {content.themes?.length > 0 && (
              <div className="space-y-4">
                <h3 className="text-sm font-semibold text-white tracking-wide">
                  Thematic Deep Dives
                </h3>
                <div className="space-y-3">
                  {content.themes.map((th: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-4 rounded-xl bg-slate-900/40 border border-white/[0.06] space-y-3"
                    >
                      <div className="flex items-center justify-between">
                        <h4 className="text-sm font-semibold text-slate-100">
                          {th.theme}
                        </h4>
                        {th.source_titles?.length > 0 && (
                          <div className="flex flex-wrap gap-1">
                            {th.source_titles.map((st: string, sIdx: number) => (
                              <span
                                key={sIdx}
                                className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700"
                              >
                                {st}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                      <p className="text-xs leading-relaxed text-slate-300">
                        {th.summary}
                      </p>
                      {th.bullet_points?.length > 0 && (
                        <ul className="space-y-1.5 pt-1">
                          {th.bullet_points.map((pt: string, pIdx: number) => (
                            <li
                              key={pIdx}
                              className="text-xs text-slate-400 flex items-start space-x-2"
                            >
                              <span className="text-cyan-400 mt-1">•</span>
                              <span>{pt}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Key Entities */}
            {content.entities?.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                  Key Systems & Entities
                </h3>
                <div className="flex flex-wrap gap-1.5">
                  {content.entities.map((ent: string, idx: number) => (
                    <span
                      key={idx}
                      className="px-2 py-1 rounded-md text-xs bg-white/[0.04] text-slate-300 border border-white/[0.08]"
                    >
                      {ent}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* ── KIND 2: FAQ ─────────────────────────────────────────────────── */}
        {artifact.kind === "faq" && (
          <div className="space-y-6">
            {content.overview && (
              <p className="text-xs text-slate-300 leading-relaxed italic border-l-2 border-amber-500/40 pl-3">
                {content.overview}
              </p>
            )}

            {/* Category Filter Chips & Search */}
            <div className="space-y-3">
              <div className="relative">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Filter FAQ questions..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="w-full bg-slate-900 border border-white/[0.08] rounded-lg pl-8 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-amber-500/50"
                />
              </div>

              {/* Categories */}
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
                          ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                          : "bg-white/[0.03] text-slate-400 border border-white/[0.06] hover:text-white"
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
                            ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                            : "bg-white/[0.03] text-slate-400 border border-white/[0.06] hover:text-white"
                        }`}
                      >
                        {cat}
                      </button>
                    ))}
                  </div>
                );
              })()}
            </div>

            {/* Q&A Accordion List */}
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
                  const isExpanded = expandedFaqs[idx] !== false; // Default open
                  return (
                    <div
                      key={idx}
                      className="rounded-xl border border-white/[0.08] bg-slate-900/40 overflow-hidden transition-all"
                    >
                      <button
                        onClick={() =>
                          setExpandedFaqs((prev) => ({
                            ...prev,
                            [idx]: !isExpanded,
                          }))
                        }
                        className="w-full flex items-center justify-between p-4 text-left hover:bg-white/[0.02] transition-colors"
                      >
                        <div className="flex items-start space-x-3 pr-2">
                          <HelpCircle className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
                          <span className="text-xs font-semibold text-slate-100">
                            {f.question}
                          </span>
                        </div>
                        <div className="flex items-center space-x-2 flex-shrink-0">
                          <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-amber-500/10 text-amber-400 border border-amber-500/20">
                            {f.category}
                          </span>
                          {isExpanded ? (
                            <ChevronUp className="w-4 h-4 text-slate-400" />
                          ) : (
                            <ChevronDown className="w-4 h-4 text-slate-400" />
                          )}
                        </div>
                      </button>

                      {isExpanded && (
                        <div className="px-4 pb-4 pt-1 border-t border-white/[0.04] space-y-3">
                          <p className="text-xs leading-relaxed text-slate-300">
                            {f.answer}
                          </p>
                          {f.source_titles?.length > 0 && (
                            <div className="flex items-center space-x-1.5 text-[11px] text-slate-400">
                              <Tag className="w-3 h-3 text-slate-500" />
                              <span>Sources:</span>
                              <div className="flex flex-wrap gap-1">
                                {f.source_titles.map((st: string, sIdx: number) => (
                                  <span
                                    key={sIdx}
                                    className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700"
                                  >
                                    {st}
                                  </span>
                                ))}
                              </div>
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

        {/* ── KIND 3: STUDY GUIDE ─────────────────────────────────────────── */}
        {artifact.kind === "study_guide" && (
          <div className="space-y-6">
            {content.overview && (
              <div className="p-4 rounded-xl bg-slate-900/60 border border-emerald-500/20 space-y-1.5">
                <div className="text-xs font-semibold uppercase tracking-wider text-emerald-400 flex items-center space-x-1.5">
                  <BookOpen className="w-3.5 h-3.5" />
                  <span>Curriculum Overview</span>
                </div>
                <p className="text-xs leading-relaxed text-slate-300">
                  {content.overview}
                </p>
              </div>
            )}

            {/* Study Guide Sub-Tabs */}
            <div className="flex border-b border-white/[0.08] space-x-4 text-xs font-semibold">
              {[
                { id: "glossary", label: `Glossary (${content.glossary?.length || 0})` },
                { id: "concepts", label: `Core Concepts (${content.core_concepts?.length || 0})` },
                { id: "quiz", label: `Practice Quiz (${content.quiz_questions?.length || 0})` },
                { id: "essay", label: `Essay Prompts (${content.essay_prompts?.length || 0})` },
              ].map((tab) => (
                <button
                  key={tab.id}
                  onClick={() => setActiveTab(tab.id)}
                  className={`pb-2.5 transition-colors relative ${
                    (activeTab === "all" && tab.id === "glossary") || activeTab === tab.id
                      ? "text-emerald-400 border-b-2 border-emerald-400"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            {/* Tab 1: Glossary */}
            {((activeTab === "all" || activeTab === "glossary") && content.glossary?.length > 0) && (
              <div className="space-y-3">
                <h3 className="text-sm font-semibold text-white">Key Terminology & Glossary</h3>
                <div className="grid gap-3">
                  {content.glossary.map((g: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-3.5 rounded-xl bg-slate-900/40 border border-white/[0.06] space-y-1.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-bold text-emerald-300">
                          {g.term}
                        </span>
                        {g.source_titles?.length > 0 && (
                          <div className="flex gap-1">
                            {g.source_titles.map((st: string, sIdx: number) => (
                              <span
                                key={sIdx}
                                className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700"
                              >
                                {st}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                      <p className="text-xs text-slate-300 leading-relaxed">
                        {g.definition}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Tab 2: Core Concepts */}
            {((activeTab === "concepts") && content.core_concepts?.length > 0) && (
              <div className="space-y-4">
                <h3 className="text-sm font-semibold text-white">In-Depth Core Concepts</h3>
                <div className="space-y-3">
                  {content.core_concepts.map((cp: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-4 rounded-xl bg-slate-900/40 border border-white/[0.06] space-y-2.5"
                    >
                      <div className="flex items-center justify-between">
                        <h4 className="text-sm font-semibold text-slate-100">
                          {cp.concept}
                        </h4>
                        {cp.source_titles?.length > 0 && (
                          <div className="flex gap-1">
                            {cp.source_titles.map((st: string, sIdx: number) => (
                              <span
                                key={sIdx}
                                className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700"
                              >
                                {st}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                      <p className="text-xs leading-relaxed text-slate-300">
                        {cp.explanation}
                      </p>
                      {cp.key_takeaways?.length > 0 && (
                        <div className="space-y-1 pt-1">
                          <div className="text-[11px] font-semibold text-slate-400">
                            Key Takeaways:
                          </div>
                          {cp.key_takeaways.map((t: string, tIdx: number) => (
                            <div
                              key={tIdx}
                              className="text-xs text-slate-400 flex items-start space-x-2"
                            >
                              <span className="text-emerald-400 mt-1">•</span>
                              <span>{t}</span>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Tab 3: Practice Quiz */}
            {((activeTab === "quiz") && content.quiz_questions?.length > 0) && (
              <div className="space-y-4">
                <h3 className="text-sm font-semibold text-white">Self-Assessment Quiz</h3>
                <div className="space-y-4">
                  {content.quiz_questions.map((q: any, idx: number) => {
                    const isRevealed = revealedAnswers[idx];
                    return (
                      <div
                        key={idx}
                        className="p-4 rounded-xl bg-slate-900/40 border border-white/[0.06] space-y-3"
                      >
                        <div className="flex items-start justify-between">
                          <div className="text-xs font-semibold text-slate-200">
                            Question {idx + 1}: {q.question}
                          </div>
                          {q.source_titles?.length > 0 && (
                            <span className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700 ml-2 flex-shrink-0">
                              {q.source_titles[0]}
                            </span>
                          )}
                        </div>

                        {q.options?.length > 0 && (
                          <div className="grid gap-1.5 pl-2">
                            {q.options.map((opt: string, oIdx: number) => (
                              <div
                                key={oIdx}
                                className={`text-xs p-2 rounded-lg border transition-colors ${
                                  isRevealed && opt.startsWith(q.correct_answer?.slice(0, 2) || "A)")
                                    ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300 font-medium"
                                    : "bg-white/[0.02] border-white/[0.04] text-slate-300"
                                }`}
                              >
                                {opt}
                              </div>
                            ))}
                          </div>
                        )}

                        <div className="pt-2 border-t border-white/[0.04] flex items-center justify-between">
                          <button
                            onClick={() =>
                              setRevealedAnswers((prev) => ({
                                ...prev,
                                [idx]: !isRevealed,
                              }))
                            }
                            className="text-[11px] font-semibold text-emerald-400 hover:text-emerald-300 transition-colors"
                          >
                            {isRevealed ? "Hide Answer" : "Reveal Answer & Explanation"}
                          </button>
                        </div>

                        {isRevealed && (
                          <div className="p-3 rounded-lg bg-emerald-500/5 border border-emerald-500/20 space-y-1">
                            <div className="text-xs font-bold text-emerald-400">
                              Correct Answer: {q.correct_answer}
                            </div>
                            <p className="text-xs text-slate-300 leading-relaxed">
                              {q.explanation}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Tab 4: Essay Prompts */}
            {((activeTab === "essay") && content.essay_prompts?.length > 0) && (
              <div className="space-y-4">
                <h3 className="text-sm font-semibold text-white">Essay & Discussion Prompts</h3>
                <div className="space-y-3">
                  {content.essay_prompts.map((ep: any, idx: number) => (
                    <div
                      key={idx}
                      className="p-4 rounded-xl bg-slate-900/40 border border-white/[0.06] space-y-2"
                    >
                      <h4 className="text-xs font-semibold text-slate-100 leading-relaxed">
                        Prompt {idx + 1}: {ep.prompt}
                      </h4>
                      <div className="p-2.5 rounded-lg bg-white/[0.02] border border-white/[0.04] space-y-1">
                        <div className="text-[11px] font-semibold text-slate-400">
                          Evaluation Guidance:
                        </div>
                        <p className="text-xs text-slate-300 leading-relaxed">
                          {ep.guidance}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* ── KIND 4: TIMELINE ────────────────────────────────────────────── */}
        {artifact.kind === "timeline" && (
          <div className="space-y-6">
            {content.overview && (
              <p className="text-xs text-slate-300 leading-relaxed italic border-l-2 border-rose-500/40 pl-3">
                {content.overview}
              </p>
            )}

            {/* Thematic Eras */}
            {content.eras?.length > 0 && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {content.eras.map((era: any, idx: number) => (
                  <div
                    key={idx}
                    className="p-3 rounded-xl bg-slate-900/40 border border-rose-500/20 space-y-1"
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-rose-300">
                        {era.name}
                      </span>
                      <span className="text-[10px] text-slate-400 px-1.5 py-0.5 rounded bg-white/[0.04]">
                        {era.time_range}
                      </span>
                    </div>
                    <p className="text-xs text-slate-300 line-clamp-2">
                      {era.summary}
                    </p>
                  </div>
                ))}
              </div>
            )}

            {/* Chronological Milestone Events */}
            {content.events?.length > 0 && (
              <div className="relative border-l-2 border-white/[0.1] ml-3 pl-6 space-y-6 my-4">
                {content.events.map((ev: any, idx: number) => (
                  <div key={idx} className="relative group">
                    {/* Glowing Timeline Marker Dot */}
                    <div className="absolute -left-[31px] top-1.5 w-3 h-3 rounded-full bg-slate-950 border-2 border-rose-400 group-hover:scale-125 transition-transform" />

                    <div className="p-4 rounded-xl bg-slate-900/50 border border-white/[0.08] hover:border-white/[0.16] transition-colors space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500/10 text-rose-300 border border-rose-500/20">
                          {ev.date}
                        </span>
                        <div className="flex items-center space-x-1.5">
                          <span className="text-[10px] text-slate-400">{ev.era}</span>
                          {ev.source_titles?.length > 0 && (
                            <span className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700">
                              {ev.source_titles[0]}
                            </span>
                          )}
                        </div>
                      </div>

                      <h4 className="text-xs font-bold text-slate-100">
                        {ev.title}
                      </h4>

                      <p className="text-xs text-slate-300 leading-relaxed">
                        {ev.description}
                      </p>

                      {ev.significance && (
                        <div className="pt-2 border-t border-white/[0.04] text-[11px] text-slate-400">
                          <span className="font-semibold text-rose-400/80">Significance: </span>
                          <span>{ev.significance}</span>
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* ── KIND 5: TWO-HOST AUDIO OVERVIEW ─────────────────────────────── */}
        {artifact.kind === "audio" && (
          <PodcastPlayer
            artifact={artifact}
            onRefreshArtifact={onRefreshArtifact}
          />
        )}

        {/* ── Source Attributions Footer ──────────────────────────────────── */}
        {content.source_attributions?.length > 0 && (
          <div className="pt-6 border-t border-white/[0.06] space-y-2">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Source Attributions
            </h4>
            <div className="grid gap-2">
              {content.source_attributions.map((att: any, idx: number) => (
                <div
                  key={idx}
                  className="p-2.5 rounded-lg bg-white/[0.02] border border-white/[0.04] flex items-center justify-between text-xs"
                >
                  <span className="font-medium text-slate-300 truncate max-w-[200px]">
                    {att.title}
                  </span>
                  <span className="text-[11px] text-slate-400 italic truncate max-w-[280px]">
                    {att.contribution}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
