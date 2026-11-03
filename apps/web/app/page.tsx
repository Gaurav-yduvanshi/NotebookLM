import Link from "next/link";
import { BookOpen, ArrowRight, ShieldCheck, Cpu, Sparkles, Layers, ChevronRight } from "lucide-react";

export default function HomePage() {
  return (
    <main className="min-h-screen bg-[#090a0f] text-slate-100 flex flex-col justify-between selection:bg-blue-600/30 selection:text-blue-200">
      {/* Sticky Top Navbar */}
      <header className="sticky top-0 z-50 w-full border-b border-white/[0.08] bg-[#090a0f]/80 backdrop-blur-md">
        <div className="h-16 px-6 max-w-7xl mx-auto flex items-center justify-between">
          <div className="flex items-center space-x-3">
            <div className="h-8 w-8 rounded-lg bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
              <BookOpen className="w-4 h-4" />
            </div>
            <span className="font-semibold text-sm tracking-tight text-white">
              NotebookLM <span className="text-xs text-slate-500 font-normal ml-1">Workspace</span>
            </span>
          </div>

          <div className="flex items-center space-x-3">
            <Link
              href="/notebooks"
              className="inline-flex items-center space-x-1.5 py-1.5 px-3.5 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-medium shadow-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500"
            >
              <span>Open Dashboard</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </Link>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <div className="max-w-4xl mx-auto px-6 py-24 text-center flex flex-col items-center">
        {/* Product Badge */}
        <div className="inline-flex items-center space-x-2 px-3 py-1 rounded-full bg-blue-500/10 border border-blue-500/20 text-blue-400 text-xs font-medium mb-8">
          <Sparkles className="w-3.5 h-3.5" />
          <span>Source-Grounded AI Research Workspace</span>
        </div>

        <h1 className="text-4xl sm:text-6xl font-semibold tracking-tight text-white max-w-3xl leading-[1.15]">
          Synthesize complex documents with{" "}
          <span className="text-transparent bg-clip-text bg-gradient-to-r from-blue-400 to-indigo-300">
            verifiable citations
          </span>
        </h1>

        <p className="text-base sm:text-lg text-slate-400 max-w-2xl mt-6 leading-relaxed font-normal">
          Direct MinIO/S3 high-throughput uploads, multi-modal source extraction, and conversational synthesis with strict tenant boundary isolation.
        </p>

        <div className="mt-10 flex flex-wrap items-center justify-center gap-4">
          <Link
            href="/notebooks"
            className="inline-flex items-center space-x-2 py-2.5 px-5 bg-white text-slate-950 hover:bg-slate-100 rounded-lg text-sm font-semibold shadow-sm transition-all"
          >
            <span>Launch Notebooks</span>
            <ChevronRight className="w-4 h-4" />
          </Link>
        </div>

        {/* Feature Cards Grid */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mt-20 text-left w-full">
          <div className="p-6 rounded-xl bg-white/[0.02] border border-white/[0.06] relative overflow-hidden group hover:border-white/[0.12] transition-colors">
            <div className="h-1 absolute top-0 inset-x-0 bg-blue-500/40" />
            <div className="flex items-center space-x-2 mb-3 text-slate-200">
              <Cpu className="w-4 h-4 text-blue-400" />
              <h3 className="text-sm font-semibold">Direct S3 Upload</h3>
            </div>
            <p className="text-xs text-slate-400 leading-relaxed">
              Upload research documents up to 200MB directly to MinIO/S3 via presigned URLs without bottlenecking API workers.
            </p>
          </div>

          <div className="p-6 rounded-xl bg-white/[0.02] border border-white/[0.06] relative overflow-hidden group hover:border-white/[0.12] transition-colors">
            <div className="h-1 absolute top-0 inset-x-0 bg-indigo-500/40" />
            <div className="flex items-center space-x-2 mb-3 text-slate-200">
              <Layers className="w-4 h-4 text-indigo-400" />
              <h3 className="text-sm font-semibold">3-Panel Shell</h3>
            </div>
            <p className="text-xs text-slate-400 leading-relaxed">
              Streamlined tripartite layout organizing document sources, grounded dialogue, and multi-format studio synthesis.
            </p>
          </div>

          <div className="p-6 rounded-xl bg-white/[0.02] border border-white/[0.06] relative overflow-hidden group hover:border-white/[0.12] transition-colors">
            <div className="h-1 absolute top-0 inset-x-0 bg-emerald-500/40" />
            <div className="flex items-center space-x-2 mb-3 text-slate-200">
              <ShieldCheck className="w-4 h-4 text-emerald-400" />
              <h3 className="text-sm font-semibold">Tenant Row Isolation</h3>
            </div>
            <p className="text-xs text-slate-400 leading-relaxed">
              Strict per-user authorization boundaries and PostgreSQL row-level security guaranteeing zero cross-tenant leakage.
            </p>
          </div>
        </div>
      </div>

      {/* Footer */}
      <footer className="border-t border-white/[0.06] py-6 px-8 flex flex-col sm:flex-row items-center justify-between text-xs text-slate-500 max-w-7xl w-full mx-auto gap-4">
        <div>NotebookLM Clone &bull; Enterprise Grounded RAG Architecture</div>
        <div className="flex items-center space-x-6 text-slate-400">
          <Link href="/notebooks" className="hover:text-slate-200 transition-colors">
            Notebooks
          </Link>
          <a
            href="https://github.com"
            target="_blank"
            rel="noreferrer"
            className="hover:text-slate-200 transition-colors"
          >
            Documentation
          </a>
        </div>
      </footer>
    </main>
  );
}
