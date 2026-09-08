import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import ToggleSwitch from "./ToggleSwitch";

describe("ToggleSwitch (controlled, not mirrored-at-mount)", () => {
  it("reflects the `show` prop, not just its value at mount", () => {
    const setShow = vi.fn();
    const { rerender } = render(<ToggleSwitch show={false} message="Requirements" setShow={setShow} />);
    expect(screen.getByRole("checkbox")).not.toBeChecked();

    rerender(<ToggleSwitch show={true} message="Requirements" setShow={setShow} />);
    expect(screen.getByRole("checkbox")).toBeChecked();
  });

  it("calls setShow on click without holding its own internal state", () => {
    const setShow = vi.fn();
    render(<ToggleSwitch show={false} message="Requirements" setShow={setShow} />);

    fireEvent.click(screen.getByRole("checkbox"));

    expect(setShow).toHaveBeenCalledWith(true);
    // controlled: DOM doesn't flip until the parent passes a new `show`
    expect(setShow).toHaveBeenCalledTimes(1);
  });

  it("the label text names the toggle's target", () => {
    render(<ToggleSwitch show={false} message="Requirements" setShow={vi.fn()} />);
    expect(screen.getByText("Show Requirements")).toBeInTheDocument();
  });
});
