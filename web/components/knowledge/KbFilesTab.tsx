"use client";

import { knowledgeBaseRef } from "@/lib/knowledge-helpers";
import { useEffect, useMemo, useState } from "react";
import {
  knowledgeBaseFilePath,
  knowledgeBaseFilePreviewTextPath,
  type KnowledgeBaseFile,
} from "@/features/knowledge/api/files";
import type { KnowledgeBase } from "@/lib/knowledge-helpers";
import type { TaskState } from "@/hooks/useKnowledgeProgress";
import type { FilePreviewSource } from "@/components/chat/preview/previewerFor";
import { useCollapsiblePanel } from "@/hooks/useCollapsiblePanel";
import KbDocumentList from "./KbDocumentList";
import KbFilePreview from "./KbFilePreview";
import KbVisualCoverage from "./KbVisualCoverage";

interface KbFilesTabProps {
  kb: KnowledgeBase;
  task?: TaskState;
}

/**
 * Master-detail view for the "Files" tab: list of raw documents on the
 * left, inline preview pane on the right. Both the parent KB list (in
 * `/knowledge-bases`) and this file list can be collapsed to icon-only strips
 * to reclaim horizontal space for the actual preview content.
 */
export default function KbFilesTab({ kb, task }: KbFilesTabProps) {
  const kbRef = knowledgeBaseRef(kb);
  const [selectedFile, setSelectedFile] = useState<KnowledgeBaseFile | null>(
    null,
  );
  const fileListPanel = useCollapsiblePanel("knowledge-file-list");

  // Bump refreshKey when the active create/upload task settles so newly
  // indexed files appear automatically.
  const taskExecuting = task?.executing === true;
  const [refreshKey, setRefreshKey] = useState(0);
  useEffect(() => {
    if (!taskExecuting) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setRefreshKey((n) => n + 1);
    }
  }, [taskExecuting]);

  const previewSource = useMemo<FilePreviewSource | null>(() => {
    if (!selectedFile) return null;
    return {
      filename: selectedFile.name,
      mimeType: selectedFile.mime_type ?? undefined,
      url: knowledgeBaseFilePath(kbRef, selectedFile.name),
      extractedTextUrl: knowledgeBaseFilePreviewTextPath(
        kbRef,
        selectedFile.name,
      ),
      size: selectedFile.size,
      id: `${kbRef}/${selectedFile.name}`,
    };
  }, [kbRef, selectedFile]);

  return (
    <div
      className={`flex h-full min-h-0 md:flex-row ${
        fileListPanel.collapsed ? "flex-row" : "flex-col"
      }`}
    >
      <KbDocumentList
        kbName={kbRef}
        refreshKey={refreshKey}
        selectedFile={selectedFile?.name ?? null}
        onSelect={setSelectedFile}
        collapsed={fileListPanel.collapsed}
        onToggleCollapsed={fileListPanel.toggle}
      />
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {selectedFile && <KbVisualCoverage key={`${kbRef}/${selectedFile.name}`} kbName={kbRef} sourcePath={selectedFile.name} revision={refreshKey} />}
        <KbFilePreview
          source={previewSource}
          fileListCollapsed={fileListPanel.collapsed}
          onToggleFileList={fileListPanel.toggle}
        />
      </div>
    </div>
  );
}
