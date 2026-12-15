export function groupSessions<
  T extends { pinned?: boolean; updatedAt?: number; createdAt?: number },
>(sessions: readonly T[], now = new Date()) {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const recent = new Date(today);
  recent.setDate(today.getDate() - 6);
  const sections = ['已置顶', '今天', '昨天', '最近七天', '更早'].map(
    title => ({
      title,
      data: [] as T[],
    }),
  );
  for (const session of sessions) {
    const time = (session.updatedAt || session.createdAt || 0) * 1000;
    const section = session.pinned
      ? 0
      : time >= today.getTime()
      ? 1
      : time >= yesterday.getTime()
      ? 2
      : time >= recent.getTime()
      ? 3
      : 4;
    sections[section].data.push(session);
  }
  return sections.filter(section => section.data.length > 0);
}
