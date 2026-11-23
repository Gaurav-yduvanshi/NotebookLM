import type { Metadata } from "next";
import "streamdown/styles.css";
import "katex/dist/katex.min.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "NotebookLM Clone - Grounded AI Research & Synthesis",
  description: "Enterprise NotebookLM Clone with RAG, Audio Studio, and Multi-modal Ingestion",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-[#090a0f] text-slate-100 font-sans antialiased selection:bg-blue-600/30 selection:text-blue-200">
        {children}
      </body>
    </html>
  );
}
