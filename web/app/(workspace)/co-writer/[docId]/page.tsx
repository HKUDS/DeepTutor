"use client";

import dynamic from "next/dynamic";
import { useParams } from "next/navigation";

// Heavy client-only editor; load on demand to stay within the route budget.
const NoteWorkspace = dynamic(() => import("@/features/notes/components/NoteWorkspace"), {
  ssr: false,
  loading: () => <div className="dt-note-editor-loading" aria-hidden />,
});
const Companion = dynamic(() => import("@/features/notes/components/NoteCompanion"), { ssr: false });

export default function CoWriterDocumentPage() {
  const params = useParams<{ docId: string }>();
  return <NoteWorkspace docId={params.docId} companion={Companion} />;
}
