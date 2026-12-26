import { VIDEO_EXTS } from "@/components/chat/preview/previewerFor";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import { apiUrl } from "@/lib/api";
import { isChatFileLink } from "@/lib/chat-file-link";
import { extOf } from "@/lib/doc-attachments";

const audioMimeByExtension = new Map([
  [".mp3", "audio/mpeg"],
  [".wav", "audio/wav"],
  [".m4a", "audio/mp4"],
  [".aac", "audio/aac"],
  [".ogg", "audio/ogg"],
  [".oga", "audio/ogg"],
  [".opus", "audio/ogg"],
  [".flac", "audio/flac"],
]);

function normalizedMime(attachment: MessageAttachment): string {
  return attachment.mime_type?.split(";", 1)[0].trim().toLowerCase() || "";
}

function isGenericMime(mime: string): boolean {
  return !mime || mime === "application/octet-stream" || mime === "application/ogg";
}

function attachmentExtension({ filename, url }: MessageAttachment): string {
  const extension = extOf(filename?.trim() || "");
  if (/^\.[a-z0-9]+$/.test(extension)) return extension;
  if (!url) return "";
  try {
    const parsed = new URL(url, "http://deeptutor.local");
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    const basename = parsed.pathname.split("/").pop() || "";
    return extOf(decodeURIComponent(basename));
  } catch {
    return "";
  }
}

export function audioMimeForAttachment(attachment: MessageAttachment): string | undefined {
  const mime = normalizedMime(attachment);
  if (mime.startsWith("audio/")) return mime;
  if (isGenericMime(mime)) return audioMimeByExtension.get(attachmentExtension(attachment));
}

export function isVideoAttachment(attachment: MessageAttachment): boolean {
  const mime = normalizedMime(attachment);
  return mime.startsWith("video/") ||
    (isGenericMime(mime) && VIDEO_EXTS.has(attachmentExtension(attachment)));
}

export function audioSrcForAttachment(
  attachment: MessageAttachment,
  mime: string,
): string | null {
  const url = attachment.url?.trim();
  if (url) {
    if (isChatFileLink(url)) return apiUrl(url);
    if (/^data:audio\//i.test(url)) return url;
    if (!/^(?:https?:\/\/|blob:)/i.test(url)) return null;
    try {
      new URL(url);
      return url;
    } catch {
      return null;
    }
  }

  const base64 = attachment.base64?.trim();
  if (!base64) return null;
  if (/^data:/i.test(base64)) return /^data:audio\//i.test(base64) ? base64 : null;
  return `data:${mime};base64,${base64}`;
}

export function imageSrcForAttachment(attachment: MessageAttachment): string | null {
  if (attachment.url) {
    if (
      attachment.url.startsWith("http") ||
      attachment.url.startsWith("blob:") ||
      attachment.url.startsWith("data:")
    ) {
      return attachment.url;
    }
    return apiUrl(attachment.url);
  }

  const base64 = attachment.base64?.trim();
  if (!base64) return null;
  if (base64.startsWith("data:")) return base64;
  return `data:${attachment.mime_type || "image/png"};base64,${base64}`;
}
