import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AssistantMarkdown from "./AssistantMarkdown";

describe("AssistantMarkdown", () => {
  it("renders markdown syntax as real elements, not literal text", () => {
    render(<AssistantMarkdown text={"**bold** and a\n\n- one\n- two"} onCourseClick={vi.fn()} />);

    const strong = screen.getByText("bold");
    expect(strong.tagName).toBe("STRONG");
    expect(screen.getByRole("list")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("turns a bare course code into a clickable button, not plain text", () => {
    const onCourseClick = vi.fn();
    render(<AssistantMarkdown text="You still need CS 225 for that requirement." onCourseClick={onCourseClick} />);

    const link = screen.getByRole("button", { name: "CS 225" });
    fireEvent.click(link);

    expect(onCourseClick).toHaveBeenCalledWith("CS 225");
  });

  it("does not linkify a course code inside inline code or a fenced code block", () => {
    render(<AssistantMarkdown text={"`CS 225` and\n\n```\nCS 225\n```"} onCourseClick={vi.fn()} />);

    expect(screen.queryByRole("button", { name: "CS 225" })).not.toBeInTheDocument();
    // Both the inline-code span and the fenced block still render the text.
    expect(screen.getAllByText("CS 225")).toHaveLength(2);
  });

  it("renders more than one course code in the same message independently", () => {
    const onCourseClick = vi.fn();
    render(<AssistantMarkdown text="Take CS 128 before CS 225." onCourseClick={onCourseClick} />);

    fireEvent.click(screen.getByRole("button", { name: "CS 128" }));
    fireEvent.click(screen.getByRole("button", { name: "CS 225" }));

    expect(onCourseClick).toHaveBeenNthCalledWith(1, "CS 128");
    expect(onCourseClick).toHaveBeenNthCalledWith(2, "CS 225");
  });

  it("renders a genuine markdown link as an external anchor, not a course button", () => {
    render(<AssistantMarkdown text="See [the catalog](https://courses.illinois.edu)." onCourseClick={vi.fn()} />);

    const anchor = screen.getByRole("link", { name: "the catalog" });
    expect(anchor).toHaveAttribute("href", "https://courses.illinois.edu");
    expect(anchor).toHaveAttribute("target", "_blank");
  });
});
