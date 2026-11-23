import type { Node } from "unist";

/**
 * Remark plugin for NotebookLM citation markers.
 *
 * Traverses the Markdown AST recursively without in-place array mutation.
 * Extracts sentence-level citation tokens `[N]` in standard prose elements
 * (paragraphs, lists, blockquotes, bold/italic text) and transforms them into
 * `<citation marker="N">` AST nodes.
 *
 * Explicitly skips:
 * - Fenced code blocks (`code`)
 * - Inline backtick code (`inlineCode`)
 * - Math equations (`math`, `inlineMath`)
 * - Markdown links (`link`) and reference links (`linkReference`)
 */
export function remarkCitations() {
  function splitTextIntoNodes(text: string): any[] {
    const regex = /\[(\d+)\]/g;
    if (!regex.test(text)) {
      return [{ type: "text", value: text }];
    }
    regex.lastIndex = 0;

    const nodes: any[] = [];
    let lastIndex = 0;
    let match: RegExpExecArray | null;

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

  function transformNode(node: any): any {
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
      const newChildren: any[] = [];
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

  return (tree: Node) => {
    transformNode(tree);
  };
}
