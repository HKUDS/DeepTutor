import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode, useEffect, useState, type ReactElement } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import NotebookConsole from "@/components/notebook/NotebookConsole";

// PickerShell is the real one: the bug was in how the dialog and it fit
// together. jsdom has no focus ring, so that still needs a browser.

type Row = { id: string; name: string; record_count: number };

const mocks = vi.hoisted(() => ({
  notebooks: [] as Row[],
  create: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push, replace: vi.fn() }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/shared/ui/Tooltip", () => ({
  default: ({ children }: { children: ReactElement }) => children,
}));
vi.mock("@/components/notebook/NotebookRecordRow", () => ({
  default: () => null,
}));
vi.mock("@/components/notebook/useNotebookLibrary", () => ({
  useNotebookLibrary: (id?: string | null) => ({
    notebooks: mocks.notebooks,
    selectedId: id ?? null,
    selected: id ? { id, name: "First", records: [] } : null,
    loading: false,
    detailLoading: false,
    error: null,
    detailError: null,
    select: vi.fn(),
    reload: vi.fn(),
    create: mocks.create,
    rename: vi.fn(),
    remove: vi.fn(),
    editRecord: vi.fn(),
    removeRecord: vi.fn(),
    relocateRecord: vi.fn(),
  }),
}));

// Empty collections, so the list has no contents to fetch.
const ROWS: Row[] = [
  { id: "one", name: "First", record_count: 0 },
  { id: "two", name: "Second", record_count: 0 },
];

beforeEach(() => {
  mocks.notebooks = ROWS;
  mocks.create.mockReset();
  mocks.push.mockReset();
});

/** Rendered inside `act` so the list's first read settles there too. */
async function show(ui: ReactElement) {
  let view!: ReturnType<typeof render>;
  await act(async () => {
    view = render(ui);
  });
  return view;
}

const button = (name: string, index = 0) =>
  screen.getAllByRole("button", { name })[index];
const nameField = () => screen.getByRole("textbox", { name: "Notebook name" });
const dialog = () => screen.queryByRole("dialog");

const openers = [
  { from: "the header", name: "New notebook", index: 0, rows: ROWS, id: null },
  { from: "the last card", name: "New notebook", index: 1, rows: ROWS, id: null },
  { from: "the empty list", name: "New notebook", index: 1, rows: [], id: null },
  { from: "a card's edit button", name: "Edit notebook", index: 1, rows: ROWS, id: null },
  { from: "an open notebook", name: "Edit notebook", index: 0, rows: ROWS, id: "one" },
];

it.each(openers)(
  "returns focus to $from, which opens it again",
  async ({ name, index, rows, id }) => {
    const user = userEvent.setup();
    mocks.notebooks = rows;
    await show(<NotebookConsole initialNotebookId={id} />);
    const opener = button(name, index);

    act(() => opener.focus());
    await user.keyboard("{Enter}");
    expect(nameField()).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(dialog()).toBeNull();
    expect(opener).toHaveFocus();

    await user.keyboard("{Enter}");
    expect(nameField()).toHaveFocus();
    await user.click(button("Cancel"));
    expect(dialog()).toBeNull();
    expect(opener).toHaveFocus();
  },
);

it("returns focus after a click on the backdrop", async () => {
  const user = userEvent.setup();
  await show(<NotebookConsole />);
  await user.click(button("New notebook", 1));
  fireEvent.mouseDown(dialog()!.parentElement!);
  expect(dialog()).toBeNull();
  expect(button("New notebook", 1)).toHaveFocus();
});

const composing = [
  ["isComposing", { isComposing: true }],
  ["key code 229", { keyCode: 229 }],
] as const;
const fields = ["Notebook name", "Description (optional)"];

it.each(fields.flatMap((field) => composing.map(([how, flag]) => ({ field, how, flag }))))(
  "leaves Escape to the input method in $field ($how)",
  async ({ field, flag }) => {
    const user = userEvent.setup();
    await show(<NotebookConsole />);
    const opener = button("New notebook", 1);
    act(() => opener.focus());
    await user.keyboard("{Enter}");
    const input = screen.getByRole("textbox", { name: field });
    act(() => input.focus());
    fireEvent.change(input, { target: { value: "zhong" } });

    // `fireEvent` returns false once a handler has cancelled the key.
    expect(fireEvent.keyDown(input, { key: "Escape", ...flag })).toBe(true);
    expect(dialog()).toBeInTheDocument();
    expect(input).toHaveValue("zhong");
    expect(input).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(dialog()).toBeNull();
    expect(opener).toHaveFocus();
  },
);

// jsdom has no input method: this only guards against a handler of ours
// submitting on the Enter that picks a candidate.
it.each(composing)("does not create on Enter while composing (%s)", async (_how, flag) => {
  const user = userEvent.setup();
  await show(<NotebookConsole />);
  await user.click(button("New notebook", 1));
  fireEvent.change(nameField(), { target: { value: "zhong" } });
  expect(fireEvent.keyDown(nameField(), { key: "Enter", ...flag })).toBe(true);
  expect(mocks.create).not.toHaveBeenCalled();
  expect(dialog()).toBeInTheDocument();
});

it("behaves the same under StrictMode", async () => {
  const user = userEvent.setup();
  await show(
    <StrictMode>
      <NotebookConsole />
    </StrictMode>,
  );
  const opener = button("New notebook", 1);
  act(() => opener.focus());
  await user.keyboard("{Enter}");
  expect(nameField()).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(dialog()).toBeNull();
  expect(opener).toHaveFocus();
});

it("closes quietly when the page arrived with it open", async () => {
  const user = userEvent.setup();
  await show(<NotebookConsole startCreating />);
  expect(nameField()).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(dialog()).toBeNull();
  expect(document.body).toHaveFocus();
});

it("closes quietly when the card that opened it is gone", async () => {
  const user = userEvent.setup();
  const view = await show(<NotebookConsole />);
  const opener = button("Edit notebook", 0);
  await user.click(opener);
  expect(nameField()).toHaveFocus();
  mocks.notebooks = ROWS.filter((row) => row.id !== "one");
  await act(async () => view.rerender(<NotebookConsole />));
  expect(dialog()).toBeNull();
  expect(opener).not.toBeInTheDocument();
  expect(document.body).toHaveFocus();
});

it("leaves focus with the page a new notebook leads to", async () => {
  const user = userEvent.setup();
  mocks.create.mockResolvedValue("created");
  function App() {
    const [moved, setMoved] = useState(false);
    useEffect(() => {
      mocks.push.mockImplementation(() => setMoved(true));
    }, []);
    return moved ? <input autoFocus aria-label="Next page" /> : <NotebookConsole />;
  }
  await show(<App />);
  await user.click(button("New notebook", 1));
  await user.type(nameField(), "Physics{Enter}");
  expect(await screen.findByRole("textbox", { name: "Next page" })).toHaveFocus();
  expect(mocks.create).toHaveBeenCalledOnce();
  expect(mocks.push).toHaveBeenCalledOnce();
});

it("does not take focus from another dialog", async () => {
  const user = userEvent.setup();
  await show(
    <>
      <NotebookConsole />
      <div role="alertdialog" aria-modal="true" aria-label="On top">
        <button>Keep editing</button>
      </div>
    </>,
  );
  await user.click(button("New notebook", 1));
  act(() => button("Keep editing").focus());
  fireEvent.mouseDown(dialog()!.parentElement!);
  expect(dialog()).toBeNull();
  expect(button("Keep editing")).toHaveFocus();
});
