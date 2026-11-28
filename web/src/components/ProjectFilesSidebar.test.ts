import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ProjectFilesSidebar } from "./ProjectFilesSidebar";

describe("ProjectFilesSidebar", () => {
  it("renders collapsed dock rail when closed", () => {
    const html = renderToStaticMarkup(
      createElement(ProjectFilesSidebar, {
        sessionId: "ses_1",
        projectRoot: "E:/Projects/orriven",
        open: false,
        width: 340,
        onToggleOpen: () => undefined,
        onResizeWidth: () => undefined,
      })
    );

    expect(html).toContain("Expand file browser");
    expect(html).toContain("Files");
  });

  it("renders expanded project file browser controls when open", () => {
    const html = renderToStaticMarkup(
      createElement(ProjectFilesSidebar, {
        sessionId: "ses_1",
        projectRoot: "E:/Projects/orriven",
        open: true,
        width: 360,
        onToggleOpen: () => undefined,
        onResizeWidth: () => undefined,
      })
    );

    expect(html).toContain("Workspace Files");
    expect(html).toContain("orriven");
    expect(html).toContain("Search project files");
    expect(html).toContain("New workspace file");
    expect(html).toContain("New workspace folder");
    expect(html).toContain("Collapse file browser");
  });

  it("accepts themeMode and line-jump requestedFile metadata", () => {
    const html = renderToStaticMarkup(
      createElement(ProjectFilesSidebar, {
        sessionId: "ses_1",
        projectRoot: "E:/Projects/orriven",
        open: true,
        width: 360,
        themeMode: "light",
        requestedFile: {
          path: "src/app.py",
          startLine: 12,
          endLine: 18,
          nonce: 1,
        },
        onToggleOpen: () => undefined,
        onResizeWidth: () => undefined,
      })
    );
    expect(html).toContain("Workspace Files");
  });
});
