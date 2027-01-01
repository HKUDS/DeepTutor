import { ListeningWorkspace } from '../ListeningWorkspace'

export default async function ListeningSessionPage({ params }: { params: Promise<{ sessionId: string }> }) {
  const { sessionId } = await params
  return <ListeningWorkspace key={sessionId} sessionId={sessionId} />
}
