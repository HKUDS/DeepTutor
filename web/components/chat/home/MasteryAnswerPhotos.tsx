"use client";

import { ImagePlus, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import { useTranslation } from "react-i18next";

import { loadAttachmentLimits } from "@/lib/attachment-limits";
import {
  MASTERY_ANSWER_MAX_PHOTO_BYTES,
  MASTERY_ANSWER_MAX_PHOTOS,
  type MasteryAnswerPhoto,
} from "@/lib/mastery-answer-turn";
import { readFileAsBase64 } from "@/lib/quiz-judge";
import { randomUuid } from "@/lib/random-uuid";

export type ChosenPhoto = MasteryAnswerPhoto & { size: number; previewUrl: string };

/**
 * Photo picker of a mastery answer card. Loaded on demand, so the chat route
 * does not carry it until a free-text card is on screen.
 */
export default function MasteryAnswerPhotos({
  photos,
  onChange,
  locked,
}: {
  photos: ChosenPhoto[];
  onChange: (update: (current: ChosenPhoto[]) => ChosenPhoto[]) => void;
  locked: boolean;
}) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const previewUrls = useRef<string[]>([]);
  // The photos already chosen, read when a pick resolves: two picks can
  // overlap, and each must count the other's photos.
  const photosRef = useRef(photos);
  useEffect(() => {
    photosRef.current = photos;
  }, [photos]);
  useEffect(() => () => {
    for (const url of previewUrls.current) URL.revokeObjectURL(url);
  }, []);

  const handlePhotos = useCallback(
    async (event: ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(event.target.files ?? []);
      // Reset so picking the same photo again still fires onChange.
      event.target.value = "";
      const attachmentLimits = await loadAttachmentLimits();
      const maxTotal = Math.min(attachmentLimits.maxTotalBytes, MASTERY_ANSWER_MAX_PHOTO_BYTES);
      const current = photosRef.current;
      let total = current.reduce((sum, photo) => sum + photo.size, 0);
      let message = "";
      const added: ChosenPhoto[] = [];
      for (const file of files) {
        if (!file.type.startsWith("image/")) continue;
        if (current.length + added.length >= MASTERY_ANSWER_MAX_PHOTOS) {
          message = t("You can attach up to {{count}} photos.", { count: MASTERY_ANSWER_MAX_PHOTOS });
          break;
        }
        if (file.size > attachmentLimits.maxFileBytes || total + file.size > maxTotal) {
          message = t("File too large: {{name}}", { name: file.name });
          continue;
        }
        try {
          const { base64, mime, name } = await readFileAsBase64(file);
          const previewUrl = URL.createObjectURL(file);
          previewUrls.current.push(previewUrl);
          added.push({ id: randomUuid().replaceAll("-", "").slice(0, 12), base64, mime, name, size: file.size, previewUrl });
          total += file.size;
        } catch {
          /* unreadable file: skip it, the learner can pick it again */
        }
      }
      setError(message);
      if (added.length) {
        onChange((latest) => [...latest, ...added].slice(0, MASTERY_ANSWER_MAX_PHOTOS));
      }
    },
    [onChange, t],
  );

  const removePhoto = useCallback((photoId: string) => {
    setError("");
    onChange((current) => {
      const removed = current.find((photo) => photo.id === photoId);
      if (removed) URL.revokeObjectURL(removed.previewUrl);
      return current.filter((photo) => photo.id !== photoId);
    });
  }, [onChange]);

  return (
    <div className="mt-1.5">
      {photos.length > 0 ? (
        <ul className="mb-1.5 flex flex-wrap gap-2">
          {photos.map((photo) => (
            <li key={photo.id} className="relative">
              <img src={photo.previewUrl} alt={photo.name} className="h-16 w-16 rounded-md border border-[var(--border)] object-cover" />
              <button
                type="button"
                onClick={() => removePhoto(photo.id)}
                disabled={locked}
                aria-label={t("Remove image")}
                className="absolute -right-2 -top-2 inline-flex h-6 w-6 items-center justify-center rounded-full bg-black/55 text-white disabled:opacity-40"
              >
                <X size={11} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {/* No ``capture``: on a phone the picker then offers the camera and
          the gallery, so a photo taken earlier can still be used. */}
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        multiple
        hidden
        aria-label={t("Attach an image as your answer")}
        onChange={(event) => void handlePhotos(event)}
      />
      {photos.length < MASTERY_ANSWER_MAX_PHOTOS ? (
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          disabled={locked}
          className="inline-flex items-center gap-1.5 rounded-md border border-dashed border-[var(--border)] px-2.5 py-1.5 text-[12px] text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)] disabled:cursor-default disabled:opacity-40"
        >
          <ImagePlus size={13} />
          {photos.length === 0 ? t("Attach an image as your answer") : t("Add another image")}
        </button>
      ) : null}
      {error ? (
        <p role="alert" className="mt-1 text-[11px] text-[var(--destructive)]">{error}</p>
      ) : null}
    </div>
  );
}
