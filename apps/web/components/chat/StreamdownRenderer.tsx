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
  const mathPlugin = useMemo(
    () => createMathPlugin({ singleDollarTextMath: true }),
    []
  );

  const plugins = useMemo(
    () => ({ code, math: mathPlugin, cjk }),
    [mathPlugin]
  );

  const remarkPlugins = useMemo(
    () => [...Object.values(defaultRemarkPlugins), remarkCitations],
    []
  );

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
            className="text-accent hover:underline underline-offset-2 transition-colors font-medium"
          >
            {children}
          </a>
        );
      },
      img: ({ src, alt, ...props }: any) => {
        if (!src || !/^https:\/\//i.test(src)) {
          return null;
        }
        return (
          <img
            {...props}
            src={src}
            alt={alt || "Image"}
            loading="lazy"
            className="rounded-xl max-w-full h-auto border border-hairline"
          />
        );
      },
    }),
    [citations, onCitationClick]
  );

  return (
    <div className="streamdown-chat-wrapper max-w-none">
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
