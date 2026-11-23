"use client";

import React, { useMemo } from "react";
import { Streamdown, defaultRemarkPlugins } from "streamdown";
import { code } from "@streamdown/code";
import { createMathPlugin } from "@streamdown/math";
import { cjk } from "@streamdown/cjk";
import { Citation } from "../../lib/types";
import { remarkCitations } from "./remarkCitations";
import { CitationBadge } from "./CitationBadge";

interface StreamdownRendererProps {
  content: string;
  isStreaming?: boolean;
  citations?: Citation[];
  onCitationClick: (citation: Citation, markerNum: number) => void;
}

export const StreamdownRenderer: React.FC<StreamdownRendererProps> = ({
  content,
  isStreaming = false,
  citations = [],
  onCitationClick,
}) => {
  // 1. Math plugin with single-dollar inline support ($E=mc^2$) as well as display ($$...$$)
  const mathPlugin = useMemo(
    () => createMathPlugin({ singleDollarTextMath: true }),
    []
  );

  // 2. Plugins bundle: code (Shiki syntax highlighting), math (KaTeX), cjk (typography)
  // Extensible: future addition of mermaid: import { mermaid } from "@streamdown/mermaid"
  const plugins = useMemo(
    () => ({ code, math: mathPlugin, cjk }),
    [mathPlugin]
  );

  // 3. Preserve default Remark plugins (GFM tables, strikethrough, autolinks, footnotes)
  const remarkPlugins = useMemo(
    () => [...Object.values(defaultRemarkPlugins), remarkCitations],
    []
  );

  // 4. Custom security-hardened components
  const components = useMemo(
    () => ({
      citation: (props: any) => {
        const marker = Number(props.marker || props["data-marker"]);
        return (
          <CitationBadge
            marker={marker}
            citations={citations}
            onCitationClick={onCitationClick}
          />
        );
      },
      a: ({ href, children, ...props }: any) => {
        const isSafe = !href || /^(https?:|\/|#|mailto:|tel:)/i.test(href);
        const safeHref = isSafe ? href : "#";
        return (
          <a
            {...props}
            href={safeHref}
            target="_blank"
            rel="noopener noreferrer"
            className="text-blue-400 hover:text-blue-300 underline underline-offset-2 transition-colors font-medium"
          >
            {children}
          </a>
        );
      },
      img: ({ src, alt, ...props }: any) => {
        if (!src || !/^https:\/\//i.test(src)) {
          return null; // Block insecure / tracker images
        }
        return (
          <img
            {...props}
            src={src}
            alt={alt || "Image"}
            loading="lazy"
            className="rounded-lg max-w-full h-auto border border-white/10"
          />
        );
      },
    }),
    [citations, onCitationClick]
  );

  return (
    <div className="streamdown-chat-wrapper prose prose-invert prose-xs max-w-none text-slate-200">
      <Streamdown
        mode="streaming"
        animated
        isAnimating={isStreaming}
        plugins={plugins}
        allowedTags={{ citation: ["marker", "data-marker"] }}
        remarkPlugins={remarkPlugins}
        components={components}
        className="leading-relaxed"
      >
        {content}
      </Streamdown>
    </div>
  );
};
