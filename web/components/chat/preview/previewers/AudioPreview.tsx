"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";

/** Native preview for generated and knowledge-base audio files. */
export default function AudioPreview({
  url,
  filename,
}: {
  url: string;
  filename: string;
}) {
  const { t } = useTranslation();
  // Remember which source failed, so switching files retries playback even
  // when the host reuses this component instance.
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  return (
    <div className="flex h-full w-full items-center justify-center p-6">
      {failedUrl === url ? (
        <p role="status" className="text-[12px] text-[var(--muted-foreground)]">
          {t("This audio couldn't be played.")}
        </p>
      ) : (
        <audio
          key={url}
          src={url}
          aria-label={filename}
          controls
          preload="metadata"
          className="w-full max-w-[520px]"
          onError={() => setFailedUrl(url)}
        />
      )}
    </div>
  );
}
