import Link from "next/link";
import {
  BookOpen,
  ArrowRight,
  Sparkles,
  Headphones,
  FileSearch,
  Highlighter,
  ChevronRight,
  BookMarked,
} from "lucide-react";
import { ThemeToggle } from "../components/ui/ThemeToggle";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-canvas text-ink-primary flex flex-col justify-between">
      {/* Top Navbar */}
      <header className="sticky top-0 z-40 w-full border-b border-hairline bg-canvas/85 backdrop-blur-md">
        <div className="h-16 px-6 max-w-6xl mx-auto flex items-center justify-between">
          <div className="flex items-center space-x-3">
            <div className="h-8 w-8 rounded-xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent">
              <BookOpen className="w-4 h-4" />
            </div>
            <span className="font-serif text-lg font-medium tracking-tight text-ink-primary">
              NotebookLM{" "}
              <span className="font-sans text-xs text-ink-muted font-normal ml-0.5">
                Studio
              </span>
            </span>
          </div>

          <div className="flex items-center space-x-2.5">
            <ThemeToggle />
            <Link
              href="/login"
              className="hidden sm:inline-flex items-center py-1.5 px-3 text-xs font-medium text-ink-secondary hover:text-ink-primary rounded-lg hover:bg-elevated transition-colors"
            >
              Sign In
            </Link>
            <Link
              href="/notebooks"
              className="inline-flex items-center space-x-1.5 py-2 px-4 bg-accent hover:opacity-95 text-white rounded-xl text-xs font-semibold shadow-subtle transition-all"
            >
              <span>Open Studio</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </Link>
          </div>
        </div>
      </header>

      {/* Hero + Interactive Product Preview */}
      <section className="max-w-6xl mx-auto px-6 py-16 sm:py-24 w-full">
        <div className="max-w-3xl mx-auto text-center flex flex-col items-center">
          <div className="inline-flex items-center space-x-2 px-3.5 py-1 rounded-full bg-accent-soft border border-accent/20 text-accent text-xs font-medium mb-6">
            <Sparkles className="w-3.5 h-3.5" />
            <span>Think Deeper with Grounded AI Synthesis</span>
          </div>

          <h1 className="font-serif text-4xl sm:text-6xl font-medium tracking-tight text-ink-primary leading-[1.08]">
            Turn dense research into{" "}
            <span className="italic text-accent">verifiable insight</span>
          </h1>

          <p className="text-base sm:text-lg text-ink-secondary max-w-2xl mt-5 leading-relaxed">
            Upload scanned PDFs, handwritten notes, slides, web links, and lectures. Every claim is checked against your sources with click-to-jump bounding boxes and two-host Audio Overviews.
          </p>

          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link
              href="/notebooks"
              className="inline-flex items-center space-x-2 py-3 px-6 bg-accent hover:opacity-95 text-white rounded-xl text-sm font-semibold shadow-panel transition-all"
            >
              <span>Launch Notebooks</span>
              <ChevronRight className="w-4 h-4" />
            </Link>
            <Link
              href="/login"
              className="inline-flex items-center space-x-2 py-3 px-5 rounded-xl border border-hairline bg-panel hover:bg-elevated text-ink-primary text-sm font-medium transition-colors"
            >
              <span>Sign In / Register</span>
            </Link>
          </div>
        </div>

        {/* Visual Workbench Mock Showcase */}
        <div className="mt-16 rounded-2xl border border-hairline bg-panel shadow-panel overflow-hidden">
          <div className="h-10 px-4 border-b border-hairline bg-elevated/60 flex items-center justify-between text-[11px] text-ink-muted">
            <div className="flex items-center gap-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-rose-400/70" />
              <span className="w-2.5 h-2.5 rounded-full bg-amber-400/70" />
              <span className="w-2.5 h-2.5 rounded-full bg-emerald-400/70" />
              <span className="ml-2 font-mono text-ink-secondary">
                11_Clustering.pdf — Grounded Session
              </span>
            </div>
            <span className="hidden sm:inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 font-medium">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
              3/3 claims verified
            </span>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-hairline">
            {/* Left Source Sample */}
            <div className="lg:col-span-3 p-5 bg-elevated/30 space-y-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                Sources (3 Ready)
              </div>
              {[
                { name: "11_Clustering.pdf", meta: "VLM OCR • 4 pages", active: true },
                { name: "Lecture_Notes_Week4.mp3", meta: "Whisper • 42m", active: false },
                { name: "Benchmark_Report.docx", meta: "GFM Tables • 18p", active: false },
              ].map((src) => (
                <div
                  key={src.name}
                  className={`p-3 rounded-xl border text-xs ${
                    src.active
                      ? "bg-accent-soft/70 border-accent/35 text-ink-primary"
                      : "bg-panel border-hairline text-ink-secondary"
                  }`}
                >
                  <div className="font-semibold truncate">{src.name}</div>
                  <div className="text-[11px] text-ink-muted mt-0.5">{src.meta}</div>
                </div>
              ))}
            </div>

            {/* Center Synthesis Sample */}
            <div className="lg:col-span-5 p-6 space-y-4">
              <div className="inline-flex px-3 py-1.5 rounded-xl bg-accent text-white text-xs font-medium ml-auto">
                How does K-Means update cluster centroids?
              </div>
              <div className="space-y-2.5 text-sm leading-relaxed text-ink-primary">
                <p>
                  After assigning each point to its nearest centroid using squared Euclidean distance, K-Means recomputes every centroid{" "}
                  <span className="inline-flex items-center px-1.5 py-0.5 rounded font-mono text-[11px] font-semibold bg-accent-soft text-accent border border-accent/30">
                    [1]
                  </span>{" "}
                  as the arithmetic mean of all points currently in that cluster until assignments stabilize{" "}
                  <span className="inline-flex items-center px-1.5 py-0.5 rounded font-mono text-[11px] font-semibold bg-emerald-500/15 text-emerald-600 dark:text-emerald-300 border border-emerald-500/30">
                    [2]
                  </span>
                  .
                </p>
              </div>
              <div className="p-3.5 rounded-xl border border-hairline bg-elevated/50 flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div className="h-8 w-8 rounded-lg bg-violet-500/15 border border-violet-500/25 flex items-center justify-center text-violet-500">
                    <Headphones className="w-4 h-4" />
                  </div>
                  <div>
                    <div className="text-xs font-semibold text-ink-primary">
                      Audio Overview Ready • 04:12
                    </div>
                    <div className="text-[11px] text-ink-muted">
                      Alex &amp; Maya discussing convergence &amp; elbow method
                    </div>
                  </div>
                </div>
                <span className="text-[11px] font-mono text-violet-500 dark:text-violet-300 font-semibold">
                  1.25x
                </span>
              </div>
            </div>

            {/* Right Evidence + Study Output Sample */}
            <div className="lg:col-span-4 p-5 bg-elevated/20 space-y-3">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                <span>Interactive Studio</span>
                <span className="text-accent">Page 2 Verified</span>
              </div>
              <div className="p-3.5 rounded-xl border border-accent/35 bg-panel space-y-2 shadow-subtle">
                <div className="flex items-center justify-between text-[11px] font-mono text-accent">
                  <span>Evidence [1] • Page 2</span>
                  <span className="text-emerald-500 font-semibold">96% match</span>
                </div>
                <p className="text-xs italic text-ink-secondary leading-relaxed">
                  &ldquo;Recompute centroid μ_k = (1/|C_k|) Σ x_i across all assigned samples in cluster k...&rdquo;
                </p>
              </div>
              <div className="grid grid-cols-2 gap-2 text-xs">
                <div className="p-3 rounded-xl border border-hairline bg-panel">
                  <div className="font-semibold text-ink-primary">Practice Quiz</div>
                  <div className="text-[11px] text-ink-muted mt-0.5">Graded A/B/C/D</div>
                </div>
                <div className="p-3 rounded-xl border border-hairline bg-panel">
                  <div className="font-semibold text-ink-primary">Flashcards</div>
                  <div className="text-[11px] text-ink-muted mt-0.5">Interactive deck</div>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Product Pillars */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-5 mt-14">
          <div className="p-6 rounded-2xl border border-hairline bg-panel space-y-2.5">
            <div className="h-9 w-9 rounded-xl bg-accent-soft text-accent flex items-center justify-center">
              <Highlighter className="w-4 h-4" />
            </div>
            <h3 className="font-serif text-lg font-medium text-ink-primary">
              Instant Evidence Jump
            </h3>
            <p className="text-sm text-ink-secondary leading-relaxed">
              Hover any citation pill to preview exact confidence &amp; verbatim quotes, or click to highlight its bounding box on the original PDF page.
            </p>
          </div>

          <div className="p-6 rounded-2xl border border-hairline bg-panel space-y-2.5">
            <div className="h-9 w-9 rounded-xl bg-emerald-500/10 text-emerald-500 flex items-center justify-center">
              <BookMarked className="w-4 h-4" />
            </div>
            <h3 className="font-serif text-lg font-medium text-ink-primary">
              Active Study Lab
            </h3>
            <p className="text-sm text-ink-secondary leading-relaxed">
              Synthesize Briefing Docs, FAQs, Timelines, interactive graded Quizzes, and 3D flip Flashcards from any combination of sources.
            </p>
          </div>

          <div className="p-6 rounded-2xl border border-hairline bg-panel space-y-2.5">
            <div className="h-9 w-9 rounded-xl bg-violet-500/10 text-violet-500 flex items-center justify-center">
              <FileSearch className="w-4 h-4" />
            </div>
            <h3 className="font-serif text-lg font-medium text-ink-primary">
              Multi-Modal Ingestion
            </h3>
            <p className="text-sm text-ink-secondary leading-relaxed">
              Reads handwritten notes, equations, tables, presentations, web articles, YouTube lectures, and audio recordings seamlessly.
            </p>
          </div>
        </div>
      </section>

      <footer className="border-t border-hairline py-6 px-6 flex flex-col sm:flex-row items-center justify-between text-xs text-ink-muted max-w-6xl w-full mx-auto gap-4">
        <div>NotebookLM Studio &bull; Editorial Grounded RAG Workspace</div>
        <div className="flex items-center space-x-6 text-ink-secondary">
          <Link href="/notebooks" className="hover:text-ink-primary transition-colors">
            Notebooks
          </Link>
          <Link href="/login" className="hover:text-ink-primary transition-colors">
            Account
          </Link>
        </div>
      </footer>
    </main>
  );
}
