import test from "node:test";
import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Streamdown, defaultRemarkPlugins } from "streamdown";

/**
 * Remark plugin for NotebookLM citation markers (mirrors remarkCitations.ts).
 */
export function remarkCitations() {
  function splitTextIntoNodes(text) {
    const regex = /\[(\d+)\]/g;
    if (!regex.test(text)) {
      return [{ type: "text", value: text }];
    }
    regex.lastIndex = 0;

    const nodes = [];
    let lastIndex = 0;
    let match;

    while ((match = regex.exec(text)) !== null) {
      if (match.index > lastIndex) {
        nodes.push({
          type: "text",
          value: text.slice(lastIndex, match.index),
        });
      }
      const marker = match[1];
      nodes.push({
        type: "citation",
        data: {
          hName: "citation",
          hProperties: {
            marker,
            "data-marker": marker,
          },
        },
        children: [{ type: "text", value: `[${marker}]` }],
      });
      lastIndex = regex.lastIndex;
    }

    if (lastIndex < text.length) {
      nodes.push({
        type: "text",
        value: text.slice(lastIndex),
      });
    }

    return nodes;
  }

  function transformNode(node) {
    if (!node) return node;

    // Strict exclusion: never convert [N] inside code, math, or links
    const excludedTypes = [
      "code",
      "inlineCode",
      "math",
      "inlineMath",
      "link",
      "linkReference",
    ];
    if (excludedTypes.includes(node.type)) {
      return node;
    }

    if (Array.isArray(node.children)) {
      const newChildren = [];
      for (const child of node.children) {
        if (child.type === "text" && typeof child.value === "string") {
          newChildren.push(...splitTextIntoNodes(child.value));
        } else {
          newChildren.push(transformNode(child));
        }
      }
      node.children = newChildren;
    }

    return node;
  }

  return (tree) => {
    transformNode(tree);
  };
}

const CitationMock = (props) => {
  const marker = props.marker || props["data-marker"];
  return React.createElement(
    "button",
    {
      className: "citation-badge",
      "data-marker": marker,
    },
    `[${marker}]`
  );
};

function renderMarkdown(markdown) {
  return renderToStaticMarkup(
    React.createElement(Streamdown, {
      remarkPlugins: [...Object.values(defaultRemarkPlugins), remarkCitations],
      allowedTags: { citation: ["marker", "data-marker"] },
      components: {
        citation: CitationMock,
      },
      children: markdown,
    })
  );
}

test("remarkCitations: converts standard prose citation markers", () => {
  const html = renderMarkdown("According to the findings [1], the method works.");
  assert.match(html, /<button class="citation-badge" data-marker="1">\[1\]<\/button>/);
});

test("remarkCitations: converts multiple and adjacent citations", () => {
  const html = renderMarkdown("Evidence [1] and [2] or adjacent [3][4].");
  assert.match(html, /data-marker="1"/);
  assert.match(html, /data-marker="2"/);
  assert.match(html, /data-marker="3"/);
  assert.match(html, /data-marker="4"/);
});

test("remarkCitations: does NOT convert inside inline code", () => {
  const html = renderMarkdown("Check variable `[1]` in code.");
  assert.doesNotMatch(html, /<button class="citation-badge" data-marker="1"/);
  assert.match(html, /<code[^>]*>\[1\]<\/code>/);
});

test("remarkCitations: does NOT convert inside fenced code blocks", () => {
  const markdown = "```python\nx = [1, 2, 3]\n```";
  const html = renderMarkdown(markdown);
  assert.doesNotMatch(html, /<button class="citation-badge"/);
  assert.match(html, /x = \[1, 2, 3\]/);
});

test("remarkCitations: does NOT convert inside Markdown links", () => {
  const html = renderMarkdown("Read the [guide [1]](https://example.com).");
  assert.doesNotMatch(html, /<button class="citation-badge" data-marker="1"/);
  assert.match(html, /guide \[1\]/);
});

test("remarkCitations: converts citations inside lists, blockquotes, and bold formatting", () => {
  const markdown = `
- List item [1]
> Quoted claim [2]
**Bold claim [3]**
*Italic claim [4]*
`;
  const html = renderMarkdown(markdown);
  assert.match(html, /data-marker="1"/);
  assert.match(html, /data-marker="2"/);
  assert.match(html, /data-marker="3"/);
  assert.match(html, /data-marker="4"/);
});

test("Streamdown: GFM table parsing is preserved by keeping defaultRemarkPlugins", () => {
  const tableMd = `
| Header 1 | Header 2 |
| --- | --- |
| Row 1 | [1] |
`;
  const html = renderMarkdown(tableMd);
  assert.match(html, /<table/);
  assert.match(html, /<th[^>]*>Header 1<\/th>/);
  assert.match(html, /data-marker="1"/);
});
