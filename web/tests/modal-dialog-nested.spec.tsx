import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useModalDialog } from "@/hooks/useModalDialog";

function Dialog({ onClose, nested = false }: { onClose: () => void; nested?: boolean }) {
  const ref = useModalDialog(onClose);
  return (
    <div ref={ref} role="dialog" aria-modal="true" aria-label="Outer">
      <button type="button">Outer action</button>
      {nested ? (
        <dialog open aria-label="Inner">
          <button type="button">Inner close</button>
        </dialog>
      ) : null}
    </div>
  );
}

it("lets a nested modal own Escape without closing the outer dialog", () => {
  const onClose = vi.fn();
  render(<Dialog onClose={onClose} nested />);
  fireEvent.keyDown(screen.getByRole("button", { name: "Inner close" }), { key: "Escape" });
  expect(onClose).not.toHaveBeenCalled();
});

it("still closes the outer dialog on Escape when no nested modal is open", () => {
  const onClose = vi.fn();
  render(<Dialog onClose={onClose} />);
  fireEvent.keyDown(screen.getByRole("button", { name: "Outer action" }), { key: "Escape" });
  expect(onClose).toHaveBeenCalledTimes(1);
});
