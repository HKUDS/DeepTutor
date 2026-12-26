import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { InlineCalculator } from "@/components/learning/InlineCalculator";
import { calculateBeforeCaret, calculateSelection } from "@/lib/inline-calc";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, vars: Record<string, unknown> = {}) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(vars[name])),
    i18n: { language: "de" },
  }),
}));

const typed = (text: string, language = "de") => calculateBeforeCaret(text, language)?.text ?? null;
const marked = (text: string, language = "de") => calculateSelection(text, language)?.text ?? null;

describe("calculation before the caret", () => {
  it.each([
    ["10004*0,8=", "8.003,2"],
    ["2:22.000*1+27.000*3= ", "103.000"],
    ["3:(22.000*2+27.000*3-6.000+10.000)*2=", "258.000"],
    ["Gesamt:(22.000*1+27.000*3-15.000+10.000)*2,5+(22.000*2+27.000*3-6.000+10.000)*2 =", "503.000"],
    ["Gewinn:5.600.000-4.287.500=", "1.312.500"],
    ["Produkt 1: 20.000-1.000+3.000=", "22.000"],
    ["Arbeit 5: (22.000*1+27.000*1,5)*17=", "1.062.500"],
    ["a) 5*3=", "15"],
    ["- 5*3=", "15"],
    ["1. 5*3=", "15"],
    ["-5+3=", "-2"],
    ["erste Zeile\n4*5=", "20"],
    ["2*3 = 6 + 4 =", "10"],
    ["100:4=", "25"],
    ["8:4=", "2"],
    ["100:4*3=", "75"],
    ["1.000 € × 20 % =", "200"],
    ["3x4=", "12"],
    ["2^3^2=", "512"],
    ["-2^2=", "-4"],
    ["0,1+0,2=", "0,3"],
    ["0.125*8=", "1"],
    ["22.000*0.8=", "17.600"],
    ["22,000*2.5=", "55,000"],
    ["2.5*1000=", "2.500"],
    ["10/3=", "3,3333"],
  ])("%s", (source, expected) => {
    expect(typed(source)).toBe(expected);
  });

  it.each([
    "5=", "10004*0,8", "x+5*3=", "2x*3=", "f(2+3)=", "5 kg*3=", "5/0=", "(2+3=", "2+*3=",
    "12.500*0.8=", "1,234*2.5=", "1.23.4*2=", "alert(1)=", "3 4*2=",
  ])("offers nothing for %s", (source) => {
    expect(typed(source)).toBeNull();
  });

  it("reads and writes English notation in an English interface", () => {
    expect(typed("22,000*2.5=", "en")).toBe("55,000");
    expect(typed("1.234*2=", "en")).toBe("2.468");
    expect(typed("1.234*2=", "de")).toBe("2.468");
    expect(calculateBeforeCaret("1.234*2=", "de")?.value).toBe(2468);
  });

  it("marks a shortened result", () => {
    expect(calculateBeforeCaret("10/3=", "de")?.rounded).toBe(true);
    expect(calculateBeforeCaret("0,1+0,2=", "de")?.rounded).toBe(false);
  });
});

describe("selected calculation", () => {
  it.each([
    ["10004*0,8", "8.003,2"],
    ["$22{.}000 \\cdot 2{,}5$", "55.000"],
    ["$$\\frac{100}{4} \\times 3$$", "75"],
    ["Kosten: 110.000*2,5", "275.000"],
    ["5*3 = 15", "15"],
  ])("%s", (source, expected) => {
    expect(marked(source)).toBe(expected);
  });

  it.each(["Budget", "2026", "S. 17-18", "5*3\n6*2", "\\sqrt{2}+1"])(
    "offers nothing for %s",
    (source) => expect(marked(source)).toBeNull(),
  );
});

function Field({ initial = "" }: { initial?: string }) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <textarea value={value} onChange={(event) => setValue(event.target.value)} />
      <output>{value}</output>
      <InlineCalculator />
    </>
  );
}

function place(from: number, to = from) {
  const field = screen.getByRole("textbox") as HTMLTextAreaElement;
  act(() => field.focus());
  field.setSelectionRange(from, to);
  fireEvent.keyUp(field);
  return field;
}

describe("inline calculator", () => {
  it("writes the result into the field's own state on click", async () => {
    render(<Field initial="10004*0,8=" />);
    place(10);
    fireEvent.click(await screen.findByRole("button"));
    expect(screen.getByRole("status").textContent).toBe("10004*0,8= 8.003,2");
    await waitFor(() => expect(screen.queryByRole("button")).toBeNull());
  });

  it("accepts with Tab, and leaves Tab alone otherwise", async () => {
    render(<Field initial="4*5=" />);
    const field = place(4);
    await screen.findByRole("button");
    expect(fireEvent.keyDown(field, { key: "Tab" })).toBe(false);
    expect(screen.getByRole("status").textContent).toBe("4*5= 20");
    await waitFor(() => expect(screen.queryByRole("button")).toBeNull());
    expect(fireEvent.keyDown(field, { key: "Tab" })).toBe(true);
  });

  it("adds the result behind a selection and replaces an old one", async () => {
    render(<Field initial={"4*5 = 21\nEnde"} />);
    place(0, 3);
    fireEvent.click(await screen.findByRole("button"));
    expect(screen.getByRole("status").textContent).toBe("4*5 = 20\nEnde");
  });

  it("stays silent for part of a longer calculation", async () => {
    render(<Field initial="4*5+3" />);
    place(0, 3);
    await act(() => new Promise((resolve) => setTimeout(resolve, 40)));
    expect(screen.queryByRole("button")).toBeNull();
  });
});
