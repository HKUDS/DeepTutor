// Only live requests count as uploading. A saved placeholder reopened after a
// tab closes offers retry instead of displaying an endless spinner.
export const activeNoteUploads = new Set<string>()
