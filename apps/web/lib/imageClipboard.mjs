/**
 * apps/web/lib/imageClipboard.mjs
 * ===============================
 * Pure JS helpers (testable directly in Node --test without DOM bundling) for
 * MIME type inference, clipboard image extraction, and attachment naming.
 */

export const SOURCE_FILE_ACCEPT =
  ".pdf,.docx,.doc,.pptx,.txt,.md,.csv,.mp3,.wav,.m4a,.ogg,.png,.jpg,.jpeg,.webp,.gif,.bmp,.tiff";

export const CHAT_IMAGE_ACCEPT =
  "image/png,image/jpeg,image/webp,image/gif,.png,.jpg,.jpeg,.webp,.gif";

export const MAX_CHAT_IMAGE_BYTES = 15 * 1024 * 1024;
export const MAX_CHAT_IMAGES_PER_MESSAGE = 4;

const EXT_TO_MIME = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".doc": "application/msword",
  ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  ".ppt": "application/vnd.ms-powerpoint",
  ".txt": "text/plain",
  ".md": "text/markdown",
  ".csv": "text/csv",
  ".mp3": "audio/mpeg",
  ".wav": "audio/wav",
  ".m4a": "audio/mp4",
  ".ogg": "audio/ogg",
  ".flac": "audio/flac",
  ".aac": "audio/aac",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
  ".tiff": "image/tiff",
};

const CHAT_IMAGE_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
]);

const MIME_TO_EXT = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/webp": "webp",
  "image/gif": "gif",
};

/** Resolve reliable MIME type even when drag-drop omits File.type. */
export function inferMimeType(file) {
  if (file?.type && file.type.trim()) {
    return file.type.toLowerCase();
  }
  const match = (file?.name || "").toLowerCase().match(/\.[a-z0-9]+$/);
  if (match && EXT_TO_MIME[match[0]]) {
    return EXT_TO_MIME[match[0]];
  }
  return "application/octet-stream";
}

/** Narrow a file to supported chat attachment raster MIME types. */
export function normalizeChatImageMime(file) {
  const mime = inferMimeType(file);
  return CHAT_IMAGE_MIMES.has(mime) ? mime : null;
}

/** Give unnamed clipboard screenshot blobs a clean timestamped filename. */
export function ensureNamedImageFile(file, index = 0) {
  const mime = inferMimeType(file);
  const ext = MIME_TO_EXT[mime] || "png";
  const hasRealName = Boolean(
    file?.name && file.name !== "image.png" && file.name !== "blob"
  );
  if (hasRealName) {
    return file;
  }
  const now = new Date();
  const stamp = [
    String(now.getHours()).padStart(2, "0"),
    String(now.getMinutes()).padStart(2, "0"),
    String(now.getSeconds()).padStart(2, "0"),
  ].join("");
  const suffix = index > 0 ? `-${index + 1}` : "";
  const FileCtor = globalThis.File;
  if (typeof FileCtor === "function") {
    return new FileCtor([file], `pasted-image-${stamp}${suffix}.${ext}`, {
      type: mime.startsWith("image/") ? mime : "image/png",
      lastModified: file?.lastModified || Date.now(),
    });
  }
  return {
    name: `pasted-image-${stamp}${suffix}.${ext}`,
    size: file?.size || 0,
    type: mime.startsWith("image/") ? mime : "image/png",
  };
}

/** Extract unique raster image Files from a clipboard or drag-drop DataTransfer. */
export function extractClipboardImages(dataTransfer) {
  if (!dataTransfer) return [];
  const extracted = [];
  const seen = new Set();

  const pushIfImage = (candidate, idx) => {
    if (!candidate) return;
    const mime = normalizeChatImageMime(candidate);
    if (!mime) return;
    const rawKey = `${candidate.name || ""}:${candidate.size}:${mime}`;
    if (seen.has(rawKey)) return;
    seen.add(rawKey);
    extracted.push(ensureNamedImageFile(candidate, idx));
  };

  if (dataTransfer.items && dataTransfer.items.length > 0) {
    Array.from(dataTransfer.items).forEach((item, idx) => {
      if (item.kind === "file" && String(item.type || "").startsWith("image/")) {
        pushIfImage(item.getAsFile(), idx);
      }
    });
  }

  if (extracted.length === 0 && dataTransfer.files && dataTransfer.files.length > 0) {
    Array.from(dataTransfer.files).forEach((file, idx) => {
      pushIfImage(file, idx);
    });
  }

  return extracted;
}
