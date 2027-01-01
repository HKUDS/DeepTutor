import { LanguageReadingWorkspace } from '@/components/language/reading/LanguageReadingWorkspace'

export default async function ArticlePage({
  params,
}: {
  params: Promise<{ documentId: string; articleId: string }>
}) {
  const { documentId, articleId } = await params
  return <LanguageReadingWorkspace key={articleId} documentId={documentId} articleId={articleId} />
}
