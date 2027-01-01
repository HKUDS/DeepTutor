import type { MasteryMap } from '@/lib/learning-api'

type T = (key: string, options?: Record<string, unknown>) => string

/** A Markdown file named after what it holds, safe on every file system. */
export function markdownFile(title: string, content: string): File {
  const name = title.replace(/[\\/:*?"<>|\s]+/g, ' ').trim().slice(0, 80) || 'note'
  return new File([content], `${name}.md`, { type: 'text/markdown' })
}

/** A learning path as an outline: each module, its points and how far along they are. */
export function masteryOutline(name: string, map: MasteryMap, t: T): string {
  const status = {
    new: t('composer.add.notStarted'),
    learning: t('composer.add.learning'),
    mastered: t('mastered'),
  }
  const lines = [`# ${name}`, '', `${t('mastered')}: ${map.counts.mastered}/${map.counts.total}`]
  for (const block of map.modules) {
    lines.push('', `## ${block.name}`)
    if (block.objective) lines.push(block.objective)
    for (const point of block.knowledge_points)
      lines.push(`- ${point.name} (${status[point.status] ?? point.status})`)
  }
  return lines.join('\n')
}
