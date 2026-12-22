"use client";

import { RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import { CompanionTypingIndicator } from "@/components/companion/CompanionTypingIndicator";
import type { CompanionChatMessage } from "@/components/companion/types";

type CompanionMessageListProps = {
  messages: CompanionChatMessage[];
  typing: boolean;
  canLoadEarlier: boolean;
  isFetchingEarlier: boolean;
  onSendBusy: boolean;
  onLoadEarlier: () => void;
  onRetry: (message: CompanionChatMessage) => void;
};

/** One message row, oldest to newest. User rows are right-aligned, assistant
 * left. A failed user row keeps its error text and retry affordance. */
function CompanionMessageRow({ message, onRetry, retryDisabled }: { message: CompanionChatMessage; onRetry: (message: CompanionChatMessage) => void; retryDisabled: boolean }) {
  const { t } = useTranslation();

  const isUser = message.role === "user";
  const bubble = isUser
    ? "ml-auto bg-[var(--primary)] text-[var(--primary-foreground)]"
    : "mr-auto border border-[var(--border)] bg-[var(--card)] text-[var(--foreground)]";

  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[85%] rounded-2xl px-3.5 py-2.5 text-sm leading-6 ${bubble}`}>
        {message.role === "assistant" ? (
          <MarkdownRenderer content={message.content} variant="compact" className="text-sm leading-6" />
        ) : (
          <p className="whitespace-pre-wrap">{message.content}</p>
        )}

        {isUser && message.failed && (
          <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] font-medium text-[var(--destructive)]">
            <span>{message.error || t("Something went wrong.")}</span>
            <button
              type="button"
              onClick={() => onRetry(message)}
              disabled={retryDisabled}
              className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-0.5 text-[var(--foreground)] transition-colors hover:border-[var(--ring)] disabled:cursor-not-allowed disabled:opacity-50"
              aria-label={t("Retry message")}
            >
              <RefreshCw className="h-3 w-3" />
              {t("Retry")}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

export function CompanionMessageList({ messages, typing, canLoadEarlier, isFetchingEarlier, onSendBusy, onLoadEarlier, onRetry }: CompanionMessageListProps) {
  const { t } = useTranslation();
  const retryDisabled = onSendBusy;

  return (
    <div className="flex flex-col gap-3">
      {canLoadEarlier && (
        <button
          type="button"
          onClick={onLoadEarlier}
          disabled={isFetchingEarlier || retryDisabled}
          className="mx-auto rounded-full border border-[var(--border)] px-3.5 py-1.5 text-xs text-[var(--muted-foreground)] transition-colors hover:border-[var(--ring)] hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isFetchingEarlier ? t("Loading earlier messages…") : t("Load earlier messages")}
        </button>
      )}

      {messages.map((message) => (
        <CompanionMessageRow key={message.id} message={message} onRetry={onRetry} retryDisabled={retryDisabled} />
      ))}

      {typing && <CompanionTypingIndicator />}
    </div>
  );
}
