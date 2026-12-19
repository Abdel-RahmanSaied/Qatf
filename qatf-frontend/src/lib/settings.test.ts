import { describe, expect, it } from "vitest";
import type { SettingItem } from "../api/types";
import { choices, groupSettings, numberOk, settingKind, toPatch } from "./settings";

const item = (key: string, value: SettingItem["value"]): SettingItem =>
  ({ key, value, source: "env", restart_required: false });

const ALL = [
  item("llm_base_url", null), item("llm_effort", "medium"), item("llm_max_tokens", 16000),
  item("llm_model", ""), item("llm_provider", "openrouter"), item("llm_thinking", true),
  item("llm_timeout", 600), item("workers", 1),
];

describe("settingKind", () => {
  it("reads the control off the value's type", () => {
    expect(settingKind(item("llm_thinking", false))).toBe("switch");
    expect(settingKind(item("some_new_flag", true))).toBe("switch");
    expect(settingKind(item("llm_timeout", 600))).toBe("number");
    expect(settingKind(item("some_new_count", 3))).toBe("number");
  });
  it("offers a list for the two with fixed choices, text for the rest", () => {
    expect(settingKind(item("llm_provider", "openai"))).toBe("provider");
    expect(settingKind(item("llm_effort", null))).toBe("effort");
    expect(settingKind(item("llm_model", "x"))).toBe("text");
    expect(settingKind(item("llm_base_url", null))).toBe("text");
  });
});

describe("groupSettings", () => {
  it("puts the everyday ones first, in a fixed order, and loses none", () => {
    const { main, more } = groupSettings(ALL);
    expect(main.map((i) => i.key)).toEqual(["llm_provider", "llm_model", "llm_thinking", "llm_effort"]);
    expect(more.map((i) => i.key)).toEqual(["llm_base_url", "llm_max_tokens", "llm_timeout", "workers"]);
    expect(main.length + more.length).toBe(ALL.length);
  });
  it("keeps a setting it has never heard of", () => {
    const { more } = groupSettings([...ALL, item("brand_new", "x")]);
    expect(more.map((i) => i.key)).toContain("brand_new");
  });
  it("copes with a server that sends fewer", () => {
    expect(groupSettings([item("workers", 1)])).toEqual({ main: [], more: [item("workers", 1)] });
  });
});

describe("choices", () => {
  it("offers the known ones", () => {
    expect(choices(["low", "high"], "low")).toEqual(["low", "high"]);
    expect(choices(["low", "high"], "")).toEqual(["low", "high"]);
  });
  it("keeps a value in use that is not among them", () => {
    expect(choices(["low", "high"], "xhigh")).toEqual(["xhigh", "low", "high"]);
  });
});

describe("numberOk", () => {
  it("takes a whole number above zero", () => {
    expect(numberOk("1")).toBe(true);
    expect(numberOk(" 16000 ")).toBe(true);
    expect(numberOk("٦٠٠")).toBe(true);
  });
  it("refuses everything else", () => {
    for (const bad of ["", " ", "0", "-1", "1.5", "1e3", "abc", "12a", "Infinity", "NaN"]) {
      expect(numberOk(bad)).toBe(false);
    }
  });
});

describe("toPatch", () => {
  it("sends only what changed, each in the server's type", () => {
    expect(toPatch(ALL, { llm_thinking: "false", llm_timeout: "300", llm_model: " gpt-5 " }))
      .toEqual({ llm_thinking: false, llm_timeout: 300, llm_model: "gpt-5" });
    expect(toPatch(ALL, {})).toEqual({});
  });
  it("sends a boolean as a boolean, never the string", () => {
    expect(toPatch(ALL, { llm_thinking: "true" })).toEqual({ llm_thinking: true });
  });
  it("reads Arabic digits", () => {
    expect(toPatch(ALL, { workers: "٢" })).toEqual({ workers: 2 });
  });
  it("keeps an emptied text setting as empty, which the server reads as its default", () => {
    expect(toPatch(ALL, { llm_model: "" })).toEqual({ llm_model: "" });
  });
  it("sends nothing at all when a number is not one", () => {
    expect(toPatch(ALL, { llm_model: "x", workers: "two" })).toBeNull();
    expect(toPatch(ALL, { llm_max_tokens: "" })).toBeNull();
  });
});
