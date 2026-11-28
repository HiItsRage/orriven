import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { parseFileLink, RichMarkup, sanitizeColor } from "./RichMarkup";

describe("RichMarkup parser & renderer", () => {
  it("parses workspace and file:// references with line ranges and rejects external URLs", () => {
    expect(parseFileLink("https://example.com/a.py")).toBeNull();
    expect(parseFileLink("javascript:alert(1)")).toBeNull();
    expect(parseFileLink("file:///e:/Projects/orriven/src/app.py#L10-L24")).toEqual({
      path: "file:///e:/Projects/orriven/src/app.py",
      startLine: 10,
      endLine: 24,
    });
    expect(parseFileLink("src/orriven/cli/tui.py:42")).toEqual({
      path: "src/orriven/cli/tui.py",
      startLine: 42,
      endLine: 42,
    });
  });

  it("sanitizes colors safely", () => {
    expect(sanitizeColor("#2ec4b6")).toBe("#2ec4b6");
    expect(sanitizeColor("teal")).toBe("var(--signal-teal)");
    expect(sanitizeColor("javascript:alert(1)")).toBeUndefined();
  });

  it("renders headings, emphasis, colors, font sizes, tables, lists, menus, callouts & file links", () => {
    const sample = [
      "# Main Overview",
      "",
      "Check **bold text**, *italic text*, ~~old~~, <span style=\"color: #2ec4b6; font-size: 18px\">Cyan Title</span>, [bold orange]Hot[/bold] and [package.json](package.json#L1-L5).",
      "",
      "> [!TIP]",
      "> Helpful guidance here.",
      "",
      "| File | Status |",
      "| :--- | ---: |",
      "| `src/app.py` | Ready |",
      "",
      "- [x] Completed step",
      "- [ ] Open item",
      "",
      "<details><summary>Inspect Menu</summary>Inside **menu** content.</details>",
    ].join("\n");

    const html = renderToStaticMarkup(
      createElement(RichMarkup, { content: sample, onOpenFile: () => undefined })
    );

    expect(html).toContain("Main Overview");
    expect(html).toContain("<strong");
    expect(html).toContain("<em");
    expect(html).toContain("<del");
    expect(html).toContain("color:#2ec4b6");
    expect(html).toContain("font-size:18px");
    expect(html).toContain('data-role="file-link"');
    expect(html).toContain(":1-5");
    expect(html).toContain("<table");
    expect(html).toContain("Tip");
    expect(html).toContain('data-role="markup-menu"');
    expect(html).toContain("Inspect Menu");
  });

  it("strips dangerous javascript: links cleanly", () => {
    const html = renderToStaticMarkup(
      createElement(RichMarkup, {
        content: "[Click](javascript:alert(1))",
      })
    );
    expect(html).not.toContain("javascript:");
  });
});
