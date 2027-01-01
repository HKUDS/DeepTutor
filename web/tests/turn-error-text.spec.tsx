import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { rawErrorStatus, TurnErrorText } from "@/features/chat/messages/TurnErrorText";
import { initI18n } from "@/i18n/init";

initI18n("en");

// Synthetic: the shape an SDK gives a gateway error that wraps another one.
const NESTED =
  "Error code: 400 - {'error': {'message': '{\"error\":{\"message\":\"invalid request body or parameters\"}}', 'code': 'bad_request'}}";

it.each([
  [NESTED, "400"],
  ["[example] HTTP 400 invalid request body or parameters", "400"],
  ["Upstream failed, status code: 502 {\"error\": \"bad gateway\"}", "502"],
  ["{\"error\": {\"message\": \"nope\"}}", ""],
])("recognises upstream text: %s", (content, status) => {
  expect(rawErrorStatus(content)).toBe(status);
});

it.each([
  "",
  "The turn was interrupted.",
  // The backend's own copy names the status, and already says what to do.
  "m refused this request (p, HTTP 400): bad input. Resending it unchanged is unlikely to help.",
  "Unknown capability: x. Available: ['chat', 'quiz']",
  "No API key is set (details: {'field': 'api_key'})",
])("leaves a sentence alone: %s", (content) => {
  expect(rawErrorStatus(content)).toBeNull();
});

it("folds a nested upstream error away, once, and promises nothing", () => {
  const { container } = render(
    <TurnErrorText content={NESTED} fallback="Interrupted" facts={["p", "HTTP 400"]} />,
  );
  const details = container.querySelector("details")!;
  expect(details.open).toBe(false);
  expect(details).toHaveTextContent("p · HTTP 400");
  expect(container.textContent!.split(NESTED)).toHaveLength(2);
  expect(details.textContent).toContain(NESTED);

  const summary = container.textContent!.replace(details.textContent!, "");
  expect(summary).toContain("(HTTP 400)");
  expect(summary).toContain("may fail the same way, and may be billed again");
  expect(summary).not.toMatch(/[{}]|not received|was not billed|try again/i);
});

it("shows a readable error, or the fallback, without a Details fold", () => {
  const view = render(<TurnErrorText content="Pick a model first." fallback="Interrupted" />);
  expect(screen.getByText("Pick a model first.")).toBeInTheDocument();
  expect(screen.queryByText("Details")).toBeNull();
  view.rerender(<TurnErrorText content="" fallback="Interrupted" />);
  expect(screen.getByText("Interrupted")).toBeInTheDocument();
});
