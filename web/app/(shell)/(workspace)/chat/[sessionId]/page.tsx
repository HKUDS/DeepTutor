import ChatWorkspace from "@/features/chat/components/ChatWorkspace";

export default async function ChatSessionPage({ params }: { params: Promise<{ sessionId: string }> }) {
  const { sessionId } = await params;
  return <ChatWorkspace key={sessionId} />;
}
