import ChatWorkspace from "@/features/chat/components/ChatWorkspace";

export default async function ChatSessionPage({
  params,
}: {
  params: Promise<{ sessionId: string }>;
}) {
  const { sessionId } = await params;
  // `/chat/[id]` keeps the same segment value in Next's router cache when only
  // the parameter changes. Keying the workspace makes attachments, quiz
  // config, references and the composer draft belong to one conversation.
  return <ChatWorkspace key={sessionId} />;
}
