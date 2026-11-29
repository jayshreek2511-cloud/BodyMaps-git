import { describe, expect, it } from "vitest";
import { createP1DemoOverlayRequestGate } from "./p1DemoOverlayRequest";

describe("P1 demo overlay request ordering", () => {
  it("allows only the most recent mode request to apply", () => {
    const requests = createP1DemoOverlayRequestGate();
    const candidate = requests.begin();
    const reset = requests.begin();
    expect(requests.isCurrent(candidate)).toBe(false);
    expect(requests.isCurrent(reset)).toBe(true);
  });

  it("invalidates pending requests when the overlay is cleared", () => {
    const requests = createP1DemoOverlayRequestGate();
    const pending = requests.begin();
    requests.invalidate();
    expect(requests.isCurrent(pending)).toBe(false);
  });
});
