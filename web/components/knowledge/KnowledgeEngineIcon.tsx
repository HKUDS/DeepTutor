import Image from "next/image";
import { Database, Sparkles } from "lucide-react";

/**
 * Brand marks for knowledge engines and live knowledge sources.
 *
 * Assets are vendored under /public so the Knowledge Center keeps working in
 * offline/self-hosted deployments. LightRAG deliberately uses the HKUDS
 * organization avatar for both its embedded and server variants.
 */
const KNOWLEDGE_ICONS: Record<string, string> = {
  llamaindex: "/knowledge-engine-icons/llamaindex.png",
  pageindex: "/knowledge-engine-icons/pageindex.png",
  "pageindex-oss": "/knowledge-engine-icons/pageindex.png",
  graphrag: "/knowledge-engine-icons/graphrag.png",
  lightrag: "/knowledge-engine-icons/lightrag.jpg",
  "lightrag-server": "/knowledge-engine-icons/lightrag.jpg",
  ima: "/knowledge-engine-icons/tencent-ima.svg",
  obsidian: "/knowledge-engine-icons/obsidian.svg",
  marginnote4: "/knowledge-engine-icons/marginnote.png",
};

export function knowledgeSourceIconId(input: {
  provider?: string | null;
  type?: string | null;
}): string {
  if (input.type === "obsidian") return "obsidian";
  if (input.type === "marginnote4") return "marginnote4";
  return input.provider || "llamaindex";
}

export default function KnowledgeEngineIcon({
  engine,
  size = 20,
  className = "",
}: {
  engine?: string | null;
  size?: number;
  className?: string;
}) {
  if (engine === "sag2") {
    return (
      <Sparkles
        size={size}
        strokeWidth={1.7}
        className={`shrink-0 text-[var(--primary)] ${className}`.trim()}
      />
    );
  }
  const source = engine ? KNOWLEDGE_ICONS[engine] : undefined;
  if (!source) {
    return (
      <Database
        size={size}
        strokeWidth={1.7}
        className={`shrink-0 ${className}`.trim()}
      />
    );
  }

  return (
    <Image
      src={source}
      alt=""
      aria-hidden
      width={size}
      height={size}
      sizes={`${size}px`}
      quality={75}
      // The optimizer rejects SVG without `dangerouslyAllowSVG`; those two
      // marks are already small vectors, so serve them untouched.
      unoptimized={source.endsWith(".svg")}
      draggable={false}
      className={`shrink-0 select-none object-contain ${className}`.trim()}
    />
  );
}
