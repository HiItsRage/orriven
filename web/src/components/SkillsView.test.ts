import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SkillsView } from "./SkillsView";

describe("SkillsView", () => {
  it("renders detected workspace stack, craft standards, anti-slop rules, and playbook", () => {
    const html = renderToStaticMarkup(
      createElement(SkillsView, {
        sessionId: "ses_1",
        initialPayload: {
          user_skills_dir: "C:/Users/demo/.orriven/skills",
          workspace_skills_dir: "E:/repo/.orriven/skills",
          stack: {
            detected_stacks: ["python", "react"],
            detected_tags: ["python", "react"],
            verification_hints: ["pytest -q"],
            sample_files: ["src/app.py"],
          },
          skills: [
            {
              skill_id: "game-development",
              name: "Game Systems & Playable Craft",
              description: "Fixed dt loop, collisions, WebAudio SFX, playtest checks.",
              domains: ["games"],
              categories: ["gameplay_systems"],
              tags: ["canvas", "game"],
              priority: 95,
              source: "builtin",
              enabled: true,
              planner_guidance: ["Decouple pure physics state from renderer."],
              craft_principles: ["Clamp delta time cleanly."],
              anti_slop_rules: ["Never ship static mockups without live controls."],
              verification_checklist: ["Verify start -> input -> gameover -> restart."],
              body: "### Playable Game Checklist\nKeep dt <= 0.05.",
              file_path: null,
            },
          ],
        },
      })
    );

    expect(html).toContain("Domain Skills");
    expect(html).toContain("Game Systems");
    expect(html).toContain("Craft Standards");
    expect(html).toContain("Anti-Slop Prohibitions");
    expect(html).toContain("Clamp delta time cleanly.");
    expect(html).toContain("Never ship static mockups without live controls.");
    expect(html).toContain("python");
    expect(html).toContain("react");
  });
});
