import LearningProjectsPage from '@/features/learning-projects/components/LearningProjectsPage'

export default async function ProjectPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params
  return <LearningProjectsPage projectId={projectId} />
}
