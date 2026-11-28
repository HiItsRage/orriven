import { describe, expect, it } from "vitest";
import { buildModelSelectOptions } from "./modelOptions";
import type { DiscoveredModelItem } from "../../types/orriven";

describe("buildModelSelectOptions", () => {
  it("excludes hardcoded catalog presets and includes only live models plus current selection", () => {
    const discovered: DiscoveredModelItem[] = [
      {
        id: "nvidia_nim/qwen/qwen2.5-coder-32b-instruct",
        raw_id: "qwen/qwen2.5-coder-32b-instruct",
        provider: "nvidia_nim",
        provider_label: "NVIDIA NIM",
        kind: "chat",
        source: "preset",
      },
      {
        id: "gemini/gemini-2.5-flash-lite",
        raw_id: "gemini-2.5-flash-lite",
        provider: "gemini",
        provider_label: "Google Gemini",
        kind: "chat",
        source: "preset",
      },
      {
        id: "nvidia_nim/meta/llama-3.3-70b-instruct",
        raw_id: "meta/llama-3.3-70b-instruct",
        provider: "nvidia_nim",
        provider_label: "NVIDIA NIM",
        kind: "chat",
        source: "live",
      },
      {
        id: "openai/text-embedding-3-small",
        raw_id: "text-embedding-3-small",
        provider: "openai",
        provider_label: "OpenAI",
        kind: "embedding",
        source: "live",
      },
    ];

    const chatOpts = buildModelSelectOptions(
      discovered,
      "nvidia_nim",
      "chat",
      "nvidia_nim/custom-model"
    );
    expect(chatOpts.map((o) => o.value)).toEqual([
      "nvidia_nim/custom-model",
      "nvidia_nim/meta/llama-3.3-70b-instruct",
    ]);
    expect(chatOpts.some((o) => o.value.includes("qwen2.5-coder"))).toBe(false);
    expect(chatOpts.some((o) => o.value.includes("gemini-2.5-flash-lite"))).toBe(false);

    const embOpts = buildModelSelectOptions(
      discovered,
      "nvidia_nim",
      "embedding",
      ""
    );
    expect(embOpts.map((o) => o.value)).toEqual(["openai/text-embedding-3-small"]);
  });
});
