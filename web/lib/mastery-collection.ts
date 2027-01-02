import type { MasteryTopic, TopicReview } from './learning-api'

// Single-folder and multi-folder snapshots describe the same path. When present,
// the membership list is authoritative, including an explicit empty list.
export type CollectionTopic = MasteryTopic & {
  folders?: readonly { folder_id: string; name: string }[]
  review_settings?: { paused?: boolean }
}

export function memberships(topic: CollectionTopic) {
  if (topic.folders) return topic.folders
  const id = topic.metadata.folder_id
  return id ? [{ folder_id: id, name: topic.folder_name ?? '' }] : []
}

export function emptySummary() {
  return {
    topics: 0,
    completed: 0,
    mastered: 0,
    points: 0,
    due: 0,
    queue: [] as { topic: MasteryTopic; reviews: TopicReview[] }[],
  }
}

export type CollectionSummary = ReturnType<typeof emptySummary>

function addTopic(summary: CollectionSummary, topic: CollectionTopic, reviews: TopicReview[]) {
  summary.topics++
  if (topic.map.complete) summary.completed++
  summary.mastered += topic.map.counts.mastered
  summary.points += topic.map.counts.total
  summary.due += reviews.length
  if (reviews.length) summary.queue.push({ topic, reviews })
}

/** Keep the library's topic order and each path's own review order. */
export function collectionOverview(topics: CollectionTopic[], workspaceId: string) {
  const all = emptySummary()
  const folders = new Map<string, CollectionSummary>()
  const paths = new Set<string>()
  for (const topic of topics) {
    if (topic.metadata.status === 'archived') continue
    if ((topic.content_workspace_id ?? '') !== workspaceId || paths.has(topic.path_id)) continue
    paths.add(topic.path_id)
    // The scheduler owns eligibility and due dates. Knowledge point IDs
    // only identify an item within their path, never across different paths.
    const points = new Set<string>()
    const due = topic.review_settings?.paused ? [] : topic.reviews.filter(review => {
      if (!review.due || points.has(review.knowledge_point_id)) return false
      points.add(review.knowledge_point_id)
      return true
    })
    addTopic(all, topic, due)
    for (const id of new Set(memberships(topic).map(folder => folder.folder_id))) {
      if (!id) continue
      const summary = folders.get(id) ?? emptySummary()
      addTopic(summary, topic, due)
      folders.set(id, summary)
    }
  }
  return { all, folders }
}
