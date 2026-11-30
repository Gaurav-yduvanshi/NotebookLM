/**
 * apps/web/lib/imageUtils.ts
 * ==========================
 * Re-exports pure clipboard/MIME helpers and provides DOM image measurement.
 */

export {
  SOURCE_FILE_ACCEPT,
  CHAT_IMAGE_ACCEPT,
  MAX_CHAT_IMAGE_BYTES,
  MAX_CHAT_IMAGES_PER_MESSAGE,
  inferMimeType,
  normalizeChatImageMime,
  ensureNamedImageFile,
  extractClipboardImages,
} from "./imageClipboard.mjs";

/** Measure natural pixel dimensions of a local image File for layout & metadata. */
export function readImageDimensions(
  file: File
): Promise<{ width: number; height: number } | null> {
  if (typeof window === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    const objectUrl = URL.createObjectURL(file);
    const img = new window.Image();
    img.onload = () => {
      const dims =
        img.naturalWidth > 0 && img.naturalHeight > 0
          ? { width: img.naturalWidth, height: img.naturalHeight }
          : null;
      URL.revokeObjectURL(objectUrl);
      resolve(dims);
    };
    img.onerror = () => {
      URL.revokeObjectURL(objectUrl);
      resolve(null);
    };
    img.src = objectUrl;
  });
}
