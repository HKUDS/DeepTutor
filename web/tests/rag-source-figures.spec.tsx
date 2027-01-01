import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { RagSourceFigures } from "@/components/chat/RagSourceFigures";
import type { StreamEvent } from "@/features/chat/model/protocol";

vi.mock("@/components/chat/preview/previewers/useBinarySource", () => ({
  useBinarySource: () => ({ kind: "ready", objectUrl: "blob:figure" }),
}));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

it("opens a scoped source figure once for live and replayed citations", () => {
  const id = "a".repeat(64);
  const url = `/api/knowledge-bases/books/visual-assets/${id}?dt_workspace=lesson`;
  const row = { type: "rag", kb_name: "books", visual_asset_id: id, visual_asset_url: url, caption: "Figure 3" };
  const event: StreamEvent = { timestamp: 1, content: "", type: "sources", source: "chat", stage: "", metadata: { sources: [
    row, { ...row, visual_asset_url: "https://example.org/outside" }, { type: "rag" },
  ] } };
  const open = vi.fn();
  const { rerender } = render(<RagSourceFigures events={[event, event]} onOpen={open} />);
  expect(screen.getAllByRole("img")).toHaveLength(1);
  rerender(<RagSourceFigures events={JSON.parse(JSON.stringify([event]))} onOpen={open} />);
  fireEvent.click(screen.getByRole("button"));
  expect(open).toHaveBeenCalledWith(expect.objectContaining({ type: "image", url }));
});
