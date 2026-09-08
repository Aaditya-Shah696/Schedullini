import { describe, expect, it } from "vitest";

import { formatCost } from "./formatCost";

describe("formatCost", () => {
  it("converts millicents (1/1000 of a cent) to dollars", () => {
    expect(formatCost(100000)).toBe("$1.0000"); // 100,000 millicents = $1
    expect(formatCost(50000)).toBe("$0.5000"); // half a dollar
  });

  it("keeps 4 decimal places for a sub-cent turn cost", () => {
    expect(formatCost(42)).toBe("$0.0004"); // 42 millicents = 0.00042 dollars
  });

  it("formats zero cleanly", () => {
    expect(formatCost(0)).toBe("$0.0000");
  });
});
