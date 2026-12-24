import type { ReactNode } from "react";
import { InlineAnswerDraftsProvider } from "@/features/chat/inline-answers/DraftProvider";

// The keyed session page remounts on navigation. Keep answer drafts scoped
// to chat and let the surrounding workspace boundary reset them on change.
export default function ChatLayout({ children }: { children: ReactNode }) {
  return <InlineAnswerDraftsProvider>{children}</InlineAnswerDraftsProvider>;
}
