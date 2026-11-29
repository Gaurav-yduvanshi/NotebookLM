"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  BookOpen,
  ArrowRight,
  Loader2,
  Eye,
  EyeOff,
  Sparkles,
  AlertCircle,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "../../lib/api";
import { ThemeToggle } from "../../components/ui/ThemeToggle";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (api.getToken()) {
      router.replace("/notebooks");
    }
  }, [router]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim() || !password) return;

    setSubmitting(true);
    setError(null);
    try {
      if (mode === "login") {
        await api.login(email.trim(), password);
        toast.success("Welcome back to NotebookLM Studio");
      } else {
        await api.register(email.trim(), password);
        toast.success("Workspace account created");
      }
      router.push("/notebooks");
    } catch (err: any) {
      setError(err.message || "Authentication failed. Please check your credentials.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDemoAccess = async () => {
    setDemoLoading(true);
    setError(null);
    try {
      try {
        await api.login("user@gmail.com", "password123");
      } catch {
        await api.register("user@gmail.com", "password123");
      }
      toast.success("Signed into local demo workspace");
      router.push("/notebooks");
    } catch (err: any) {
      setError(err.message || "Unable to connect to workspace API.");
    } finally {
      setDemoLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas text-ink-primary flex flex-col">
      <header className="h-16 px-6 max-w-6xl w-full mx-auto flex items-center justify-between">
        <Link href="/" className="flex items-center space-x-2.5 group">
          <div className="h-8 w-8 rounded-xl bg-accent-soft border border-accent/25 flex items-center justify-center text-accent">
            <BookOpen className="w-4 h-4" />
          </div>
          <span className="font-serif text-lg font-medium tracking-tight text-ink-primary">
            NotebookLM <span className="font-sans text-xs text-ink-muted font-normal">Studio</span>
          </span>
        </Link>
        <ThemeToggle />
      </header>

      <main className="flex-1 flex items-center justify-center px-6 py-12">
        <div className="w-full max-w-md rounded-2xl border border-hairline bg-panel p-8 shadow-panel">
          <div className="mb-6 text-center">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-accent-soft border border-accent/20 text-accent text-[11px] font-semibold mb-3">
              <Sparkles className="w-3 h-3" />
              <span>Grounded Research Workspace</span>
            </div>
            <h1 className="font-serif text-2xl font-medium tracking-tight text-ink-primary">
              {mode === "login" ? "Sign in to your notebooks" : "Create your studio account"}
            </h1>
            <p className="text-xs text-ink-secondary mt-1.5">
              {mode === "login"
                ? "Pick up your sources, verified citations, and audio overviews."
                : "Organize research documents with strict workspace isolation."}
            </p>
          </div>

          {/* Mode Tabs */}
          <div className="grid grid-cols-2 p-1 rounded-xl bg-elevated border border-hairline mb-6 text-xs font-medium">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
              className={`py-2 rounded-lg transition-all ${
                mode === "login"
                  ? "bg-panel text-ink-primary shadow-subtle"
                  : "text-ink-muted hover:text-ink-primary"
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("register");
                setError(null);
              }}
              className={`py-2 rounded-lg transition-all ${
                mode === "register"
                  ? "bg-panel text-ink-primary shadow-subtle"
                  : "text-ink-muted hover:text-ink-primary"
              }`}
            >
              Create Account
            </button>
          </div>

          {error && (
            <div className="mb-4 p-3 rounded-xl bg-rose-500/10 border border-rose-500/25 text-rose-500 dark:text-rose-300 text-xs flex items-start gap-2">
              <AlertCircle className="w-4 h-4 flex-shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-ink-secondary mb-1.5">
                Email Address
              </label>
              <input
                type="email"
                required
                autoFocus
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="researcher@university.edu"
                className="w-full rounded-xl border border-hairline bg-canvas px-3.5 py-2.5 text-sm text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent focus:ring-2 focus:ring-accent/20 transition-all"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-ink-secondary mb-1.5">
                Password
              </label>
              <div className="relative">
                <input
                  type={showPassword ? "text" : "password"}
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={mode === "register" ? "At least 8 characters" : "••••••••"}
                  className="w-full rounded-xl border border-hairline bg-canvas px-3.5 py-2.5 pr-10 text-sm text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent focus:ring-2 focus:ring-accent/20 transition-all"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 text-ink-muted hover:text-ink-primary transition-colors"
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting || demoLoading}
              className="w-full py-2.5 px-4 rounded-xl bg-accent hover:opacity-95 disabled:opacity-50 text-white text-sm font-semibold flex items-center justify-center gap-2 shadow-sm transition-all"
            >
              {submitting ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <>
                  <span>{mode === "login" ? "Sign In" : "Create Account"}</span>
                  <ArrowRight className="w-4 h-4" />
                </>
              )}
            </button>
          </form>

          <div className="my-5 flex items-center gap-3 text-[11px] text-ink-muted">
            <span className="h-px flex-1 bg-hairline" />
            <span>or quick local preview</span>
            <span className="h-px flex-1 bg-hairline" />
          </div>

          <button
            type="button"
            onClick={handleDemoAccess}
            disabled={submitting || demoLoading}
            className="w-full py-2.5 px-4 rounded-xl border border-hairline bg-elevated/70 hover:bg-elevated text-ink-primary text-xs font-medium flex items-center justify-center gap-2 transition-colors disabled:opacity-50"
          >
            {demoLoading && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            <span>Continue with Demo Workspace (user@gmail.com)</span>
          </button>
        </div>
      </main>
    </div>
  );
}
