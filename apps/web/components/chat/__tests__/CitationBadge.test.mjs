import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

/**
 * CitationBadge component implementation test (mirrors CitationBadge.tsx).
 */
export const CitationBadge = ({
  marker,
  citations,
  onCitationClick,
}) => {
  const cite = citations.find((c) => c.marker === marker);

  // 1. Pending state: citation marker rendered in text, but SSE verification metadata has not arrived yet
  if (!cite) {
    return React.createElement(
      "span",
      {
        className: "relative inline-block mx-0.5 align-baseline select-none",
        title: `Citation [${marker}] (Verifying...)`,
      },
      React.createElement(
        "span",
        {
          className:
            "inline-flex items-center px-1.5 py-0.2 rounded font-mono text-[10px] font-medium bg-slate-800/40 text-slate-400 border border-slate-700/50 cursor-default animate-pulse",
        },
        `[${marker}]`
      )
    );
  }

  // 2. Verified vs. Unverified states
  const isVerified = cite.verified !== false;
  const status = isVerified ? "verified" : "unverified";

  return React.createElement(
    "span",
    {
      className: "relative inline-block group mx-0.5 align-baseline select-none",
    },
    React.createElement(
      "button",
      {
        type: "button",
        onClick: () => onCitationClick(cite, marker),
        className: `inline-flex items-center px-1.5 py-0.2 rounded font-mono text-[10px] font-bold transition-all shadow-sm ${
          status === "unverified"
            ? "bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/40 hover:border-amber-400 cursor-pointer"
            : "bg-blue-500/20 hover:bg-blue-500/30 text-blue-300 border border-blue-500/40 hover:border-blue-400 cursor-pointer"
        }`,
      },
      `[${marker}]`
    ),
    React.createElement(
      "span",
      { className: "tooltip hidden group-hover:flex" },
      status === "unverified"
        ? cite.reason || "Claim confidence is below threshold"
        : `Evidence Block [${marker}] • Page ${cite.page}: ${cite.quote}`
    )
  );
};

test("CitationBadge: renders pending state when metadata is missing", () => {
  const html = renderToStaticMarkup(
    React.createElement(CitationBadge, {
      marker: 1,
      citations: [], // metadata not yet arrived
      onCitationClick: () => {},
    })
  );
  assert.match(html, /animate-pulse/);
  assert.match(html, /\[1\]/);
  // Must NOT render a clickable button
  assert.doesNotMatch(html, /<button/);
});

test("CitationBadge: renders verified state with blue badge when verified === true", () => {
  const html = renderToStaticMarkup(
    React.createElement(CitationBadge, {
      marker: 1,
      citations: [
        {
          marker: 1,
          source_id: "src-1",
          page: 3,
          quote: "Significant revenue growth observed.",
          verified: true,
        },
      ],
      onCitationClick: () => {},
    })
  );
  assert.match(html, /<button/);
  assert.match(html, /text-blue-300/);
  assert.match(html, /Significant revenue growth observed/);
  assert.match(html, /Page 3/);
});

test("CitationBadge: renders unverified state with amber badge and reason when verified === false", () => {
  const html = renderToStaticMarkup(
    React.createElement(CitationBadge, {
      marker: 2,
      citations: [
        {
          marker: 2,
          source_id: "src-2",
          page: 1,
          verified: false,
          reason: "NLI contradiction detected with source text",
        },
      ],
      onCitationClick: () => {},
    })
  );
  assert.match(html, /<button/);
  assert.match(html, /text-amber-300/);
  assert.match(html, /NLI contradiction detected with source text/);
});
