import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import BookReferencePicker from "@/components/chat/BookReferencePicker";
import { selectedBooksToPayload } from "@/lib/book-references";

vi.mock("@/components/common/PickerShell", () => ({
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
vi.mock("@/lib/book-api", () => ({ bookApi: { list: async () => ({ books: [] }) } }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: { count: number }) =>
      key.replace("{{count}}", String(values?.count)),
  }),
}));

it("shows the same page count as the applied book payload", async () => {
  const page = { bookId: "b1", bookTitle: "Book", pageId: "p1", pageTitle: "Page" };
  const onApply = vi.fn();
  render(
    <BookReferencePicker
      open
      initialReferences={[{ bookId: "b1", bookTitle: "Book", pages: [page, { ...page }] }]}
      onApply={onApply}
      onClose={vi.fn()}
    />,
  );
  expect(await screen.findByText("1 chapters selected")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Apply" }));
  expect(selectedBooksToPayload(onApply.mock.calls[0][0])).toEqual([
    { book_id: "b1", page_ids: ["p1"] },
  ]);
});
