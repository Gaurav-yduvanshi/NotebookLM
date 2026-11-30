import type { ChatImageMimeType } from "./types";

export const SOURCE_FILE_ACCEPT: string;
export const CHAT_IMAGE_ACCEPT: string;
export const MAX_CHAT_IMAGE_BYTES: number;
export const MAX_CHAT_IMAGES_PER_MESSAGE: number;

export function inferMimeType(file: File): string;
export function normalizeChatImageMime(file: File): ChatImageMimeType | null;
export function ensureNamedImageFile(file: File, index?: number): File;
export function extractClipboardImages(dataTransfer: DataTransfer | null): File[];
