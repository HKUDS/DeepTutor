import { notFound } from 'next/navigation'
import QuestionEditor from '@/components/space/question-bank/QuestionEditor'

export default async function EditQuestionPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>
  searchParams: Promise<{ view?: string }>
}) {
  const { id } = await params
  if (!/^[1-9]\d*$/.test(id) || !Number.isSafeInteger(Number(id))) notFound()
  return (
    <QuestionEditor
      key={id}
      entryId={Number(id)}
      mistakesOnly={(await searchParams).view === 'mistakes'}
    />
  )
}
