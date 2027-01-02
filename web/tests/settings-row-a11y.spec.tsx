import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { SettingRow } from "@/components/settings/shared";
import { Toggle } from "@/components/settings/Toggle";
import Tooltip from "@/shared/ui/Tooltip";

it("names a switch after the row that contains it", () => {
  render(
    <SettingRow
      title="Extract formulas"
      control={<Toggle checked={false} onChange={() => {}} />}
    />,
  );

  const control = screen.getByRole("switch", { name: "Extract formulas" });
  expect(control).toHaveAttribute("aria-checked", "false");
  expect(control.getAttribute("aria-labelledby")).toBeTruthy();
});

it("keeps a tooltip description out of a tablist", () => {
  render(
    <div role="tablist" aria-label="Sections">
      <Tooltip label="Knowledge bases">
        <button type="button" role="tab" aria-selected="true">
          Bases
        </button>
      </Tooltip>
    </div>,
  );

  const tablist = screen.getByRole("tablist", { name: "Sections" });
  expect(tablist.querySelector('[role="tooltip"]')).toBeNull();

  const tab = screen.getByRole("tab", { name: "Bases" });
  const describedBy = tab.getAttribute("aria-describedby");
  expect(describedBy).toBeTruthy();
  expect(document.getElementById(describedBy!)).toHaveTextContent(
    "Knowledge bases",
  );
});
