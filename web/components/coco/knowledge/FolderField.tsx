"use client";

import { useState } from "react";
import { ArrowUp, FileText, Folder, FolderOpen, Loader2 } from "lucide-react";
import { browseFolder, type FolderListing } from "./lessonApi";

interface FolderFieldProps {
  label: string;
  value: string;
  defaultValue?: string;
  /** Several folders separated by ";": picking one adds it. */
  multiple?: boolean;
  /** Also offer png/jpg/pdf files; clicking one adds it. */
  allowFiles?: boolean;
  onChange: (value: string) => void;
}

const parts = (value: string) =>
  value
    .split(";")
    .map((part) => part.trim())
    .filter(Boolean);

const leaf = (path: string) =>
  path
    .replace(/[\\/]+$/, "")
    .split(/[\\/]/)
    .pop() || path;

/** A folder path: typed, or picked by browsing the server's folders. */
export default function FolderField({
  label,
  value,
  defaultValue,
  multiple = false,
  allowFiles = false,
  onChange,
}: FolderFieldProps) {
  const [listing, setListing] = useState<FolderListing | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const go = async (path: string) => {
    setBusy(true);
    setError(null);
    try {
      setListing(await browseFolder(path, allowFiles));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      if (path) {
        // The typed path may not exist yet: start from the drives instead.
        setListing(await browseFolder("", allowFiles).catch(() => null));
      }
    } finally {
      setBusy(false);
    }
  };

  const toggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    const first = multiple ? (parts(value)[0] ?? "") : value;
    // A file in the list: start from the folder it is in.
    void go(
      /\.(png|jpe?g|webp|pdf)$/i.test(first)
        ? first.replace(/[\\/][^\\/]*$/, "")
        : first,
    );
  };

  return (
    <div className="space-y-1">
      <label className="flex items-center gap-2">
        <span className="w-28 shrink-0 text-[12px] text-[var(--muted-foreground)]">
          {label}
        </span>
        <input
          aria-label={label}
          value={value}
          onChange={(event) => onChange(event.target.value)}
          className="min-w-0 flex-1 rounded-md border border-[var(--border)] bg-[var(--card)] px-2 py-1 font-mono text-[11.5px]"
        />
        <button
          type="button"
          onClick={toggle}
          className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[12px] hover:bg-[var(--muted)]"
        >
          <FolderOpen size={12} /> 浏览
        </button>
        {defaultValue !== undefined && value !== defaultValue && (
          <button
            type="button"
            onClick={() => onChange(defaultValue)}
            className="shrink-0 text-[11px] text-[var(--muted-foreground)] underline"
          >
            恢复默认
          </button>
        )}
      </label>
      {open && (
        <div
          data-testid="coco-folder-picker"
          className="ml-[7.5rem] rounded-md border border-[var(--border)] bg-[var(--card)] p-2 text-[12px]"
        >
          <div className="mb-1 flex items-center gap-2">
            <button
              type="button"
              disabled={!listing || listing.parent === null}
              onClick={() => {
                if (listing && listing.parent !== null) void go(listing.parent);
              }}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-[var(--muted)] disabled:opacity-40"
            >
              <ArrowUp size={12} /> 上一级
            </button>
            <span className="min-w-0 flex-1 truncate font-mono text-[11px]">
              {listing?.path || "此电脑"}
            </span>
            {busy && <Loader2 size={12} className="animate-spin" />}
            <button
              type="button"
              disabled={!listing?.path}
              onClick={() => {
                if (listing?.path) {
                  const current = parts(value);
                  onChange(
                    multiple && !current.includes(listing.path)
                      ? [...current, listing.path].join(";")
                      : multiple
                        ? value
                        : listing.path,
                  );
                }
                setOpen(false);
              }}
              className="rounded bg-[var(--primary)] px-2 py-0.5 text-[var(--primary-foreground)] disabled:opacity-40"
            >
              {multiple ? "加上这个文件夹" : "选这个文件夹"}
            </button>
          </div>
          {error && <p className="mb-1 text-red-600">{error}</p>}
          <ul className="max-h-48 overflow-auto">
            {listing?.dirs.map((dir) => (
              <li key={dir}>
                <button
                  type="button"
                  onClick={() => void go(dir)}
                  className="flex w-full items-center gap-1.5 rounded px-1.5 py-0.5 text-left hover:bg-[var(--muted)]"
                >
                  <Folder size={12} className="shrink-0 text-amber-600" />
                  {listing.path ? leaf(dir) : dir}
                </button>
              </li>
            ))}
            {listing?.files?.map((file) => (
              <li key={file}>
                <button
                  type="button"
                  onClick={() => {
                    const current = parts(value);
                    if (!current.includes(file))
                      onChange([...current, file].join(";"));
                  }}
                  className="flex w-full items-center gap-1.5 rounded px-1.5 py-0.5 text-left hover:bg-[var(--muted)]"
                >
                  <FileText size={12} className="shrink-0 text-sky-600" />
                  {leaf(file)}
                  {parts(value).includes(file) && (
                    <span className="text-[11px] text-emerald-600">已加上</span>
                  )}
                </button>
              </li>
            ))}
            {listing && listing.dirs.length === 0 && !listing.files?.length && (
              <li className="px-1.5 text-[var(--muted-foreground)]">
                （没有子文件夹）
              </li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
}
