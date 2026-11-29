import type { Metadata } from "next";
import { Newsreader, Plus_Jakarta_Sans, JetBrains_Mono } from "next/font/google";
import "streamdown/styles.css";
import "katex/dist/katex.min.css";
import "./globals.css";
import { AppProviders } from "../components/providers/AppProviders";

const fontSans = Plus_Jakarta_Sans({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const fontSerif = Newsreader({
  subsets: ["latin"],
  variable: "--font-serif",
  display: "swap",
});

const fontMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "NotebookLM Studio — Grounded AI Research & Synthesis",
  description:
    "Grounded multi-modal research notebook with verifiable citations, Studio synthesis, and two-host Audio Overviews.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`${fontSans.variable} ${fontSerif.variable} ${fontMono.variable}`}
    >
      <body className="min-h-screen bg-canvas text-ink-primary font-sans antialiased selection:bg-accent/25 selection:text-ink-primary">
        <AppProviders>{children}</AppProviders>
      </body>
    </html>
  );
}
