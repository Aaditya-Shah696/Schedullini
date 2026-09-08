import { fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { describe, expect, it, vi } from "vitest";

import { useModalBehavior } from "./useModalBehavior";

function TestDialog({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useModalBehavior(ref, onClose);
  return (
    <div ref={ref} role="dialog" aria-modal="true" tabIndex={-1} data-testid="dialog">
      <button data-testid="first">First</button>
      <button data-testid="middle">Middle</button>
      <button data-testid="last">Last</button>
    </div>
  );
}

describe("useModalBehavior", () => {
  it("focuses the first focusable element inside the dialog on open", () => {
    render(<TestDialog onClose={vi.fn()} />);
    expect(screen.getByTestId("first")).toHaveFocus();
  });

  it("calls onClose on Escape", () => {
    const onClose = vi.fn();
    render(<TestDialog onClose={onClose} />);

    fireEvent.keyDown(document, { key: "Escape" });

    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("always calls the LATEST onClose, even if the caller passed a fresh function after mount", () => {
    const first = vi.fn();
    const second = vi.fn();
    const { rerender } = render(<TestDialog onClose={first} />);

    rerender(<TestDialog onClose={second} />);
    fireEvent.keyDown(document, { key: "Escape" });

    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("traps Tab: wraps from the last focusable element to the first", () => {
    render(<TestDialog onClose={vi.fn()} />);
    screen.getByTestId("last").focus();

    fireEvent.keyDown(document, { key: "Tab" });

    expect(screen.getByTestId("first")).toHaveFocus();
  });

  it("traps Shift+Tab: wraps from the first focusable element to the last", () => {
    render(<TestDialog onClose={vi.fn()} />);
    screen.getByTestId("first").focus();

    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });

    expect(screen.getByTestId("last")).toHaveFocus();
  });

  it("does not interfere with Tab between two elements in the middle of the dialog", () => {
    render(<TestDialog onClose={vi.fn()} />);
    screen.getByTestId("middle").focus();

    // trap only intervenes at the first/last boundary — real Tab movement isn't simulated by jsdom
    fireEvent.keyDown(document, { key: "Tab" });

    expect(screen.getByTestId("middle")).toHaveFocus();
  });

  it("restores focus to whatever was focused before the dialog opened, on close", () => {
    const trigger = document.createElement("button");
    trigger.textContent = "Open";
    document.body.appendChild(trigger);
    trigger.focus();
    expect(trigger).toHaveFocus();

    const { unmount } = render(<TestDialog onClose={vi.fn()} />);
    expect(screen.getByTestId("first")).toHaveFocus();

    unmount();

    expect(trigger).toHaveFocus();
    trigger.remove();
  });
});
