import test from "node:test";
import assert from "node:assert/strict";
import {
  inferMimeType,
  normalizeChatImageMime,
  ensureNamedImageFile,
  extractClipboardImages,
} from "../imageClipboard.mjs";

test("inferMimeType resolves extension fallbacks cleanly", () => {
  assert.equal(inferMimeType({ name: "chart.webp", type: "" }), "image/webp");
  assert.equal(inferMimeType({ name: "photo.JPEG", type: "" }), "image/jpeg");
  assert.equal(inferMimeType({ name: "notes.md", type: "" }), "text/markdown");
  assert.equal(
    inferMimeType({ name: "diagram.bin", type: "image/png" }),
    "image/png"
  );
});

test("normalizeChatImageMime rejects SVG and accepts raster formats", () => {
  assert.equal(
    normalizeChatImageMime({ name: "shot.png", type: "image/png" }),
    "image/png"
  );
  assert.equal(
    normalizeChatImageMime({ name: "shot.webp", type: "" }),
    "image/webp"
  );
  assert.equal(
    normalizeChatImageMime({ name: "icon.svg", type: "image/svg+xml" }),
    null
  );
  assert.equal(
    normalizeChatImageMime({ name: "paper.pdf", type: "application/pdf" }),
    null
  );
});

test("ensureNamedImageFile preserves custom filenames and names unnamed blobs", () => {
  const custom = ensureNamedImageFile({
    name: "architecture.png",
    type: "image/png",
    size: 100,
  });
  assert.equal(custom.name, "architecture.png");

  const unnamed = ensureNamedImageFile({
    name: "image.png",
    type: "image/png",
    size: 256,
  });
  assert.match(unnamed.name, /^pasted-image-\d{6}\.png$/);
  assert.equal(unnamed.type, "image/png");
});

test("extractClipboardImages deduplicates items and ignores non-image items", () => {
  const pngBlob = new Blob(["fake-png"], { type: "image/png" });
  const pngFile = new File([pngBlob], "image.png", { type: "image/png" });
  const svgFile = new File(["<svg/>"], "bad.svg", { type: "image/svg+xml" });

  const mockClipboard = {
    items: [
      { kind: "string", type: "text/plain", getAsFile: () => null },
      { kind: "file", type: "image/png", getAsFile: () => pngFile },
      { kind: "file", type: "image/png", getAsFile: () => pngFile },
      { kind: "file", type: "image/svg+xml", getAsFile: () => svgFile },
    ],
    files: [pngFile, svgFile],
  };

  const results = extractClipboardImages(mockClipboard);
  assert.equal(results.length, 1);
  assert.match(results[0].name, /^pasted-image-/);
  assert.equal(results[0].type, "image/png");
});
