/**
 * Static placeholder while the transcript chunk loads on a session route.
 *
 * The real message list is code-split out of the empty `/chat` home route.
 * On a session it starts loading with the session fetch and is normally ready
 * before the messages arrive; this fallback only covers a slow chunk and
 * reserves a transcript-shaped block without an animation.
 */
export default function ChatMessageListSkeleton() {
  return (
    <div aria-hidden="true" className="space-y-9 py-2">
      <div className="space-y-3">
        <div className="h-4 w-28 rounded bg-[var(--muted)]/60" />
        <div className="h-4 w-full max-w-[680px] rounded bg-[var(--muted)]/45" />
        <div className="h-4 w-full max-w-[620px] rounded bg-[var(--muted)]/45" />
        <div className="h-4 w-3/5 max-w-[420px] rounded bg-[var(--muted)]/45" />
      </div>
      <div className="space-y-3">
        <div className="h-4 w-24 rounded bg-[var(--muted)]/60" />
        <div className="h-4 w-full max-w-[700px] rounded bg-[var(--muted)]/45" />
        <div className="h-4 w-4/5 max-w-[560px] rounded bg-[var(--muted)]/45" />
      </div>
    </div>
  );
}
