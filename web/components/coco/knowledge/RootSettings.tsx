"use client";

import { useState } from "react";
import FolderField from "./FolderField";
import { saveRootSettings } from "./lessonApi";

interface RootSettingsProps {
  douyinRoot: string;
  extraPath: string;
  onSaved: () => void;
}

/** The material root (has 剧情主题/, 配音/, remotion/) and the ffmpeg folder. */
export default function RootSettings({
  douyinRoot,
  extraPath,
  onSaved,
}: RootSettingsProps) {
  const [root, setRoot] = useState(douyinRoot);
  const [ffmpeg, setFfmpeg] = useState(extraPath);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(
    null,
  );
  const dirty = root !== douyinRoot || ffmpeg !== extraPath;

  const save = async () => {
    try {
      await saveRootSettings(root, ffmpeg);
      setMessage({ ok: true, text: "已保存" });
      onSaved();
    } catch (err) {
      setMessage({
        ok: false,
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  return (
    <section className="space-y-2 rounded-lg border border-[var(--border)] px-3 py-2.5">
      <FolderField label="资料根目录" value={root} onChange={setRoot} />
      <FolderField
        label="ffmpeg 目录（可空）"
        value={ffmpeg}
        onChange={setFfmpeg}
      />
      <div className="flex items-center gap-2 pl-[7.5rem] text-[11.5px]">
        <button
          type="button"
          disabled={!dirty}
          onClick={() => void save()}
          className="rounded-md bg-[var(--primary)] px-2.5 py-1 text-[var(--primary-foreground)] disabled:opacity-40"
        >
          保存
        </button>
        <span className="text-[var(--muted-foreground)]">
          资料根目录下要有「剧情主题」文件夹，各讲从这里列出。
        </span>
        {message && (
          <span className={message.ok ? "text-emerald-600" : "text-red-600"}>
            {message.text}
          </span>
        )}
      </div>
    </section>
  );
}
