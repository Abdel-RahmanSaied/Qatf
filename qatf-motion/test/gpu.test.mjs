import { describe, expect, it } from "vitest";
import { cqFor, drawsInSoftware, gpuSettings, nvencOptions } from "../server/gpu.mjs";

describe("gpuSettings", () => {
  it("is software unless asked, and only by exactly 1", () => {
    for (const env of [{}, { MOTION_GPU: "" }, { MOTION_GPU: "0" }])
      expect(gpuSettings(env)).toEqual({ gpu: false, gl: "swangle", concurrency: null });
  });
  it("draws through EGL with three pages on the card", () => {
    expect(gpuSettings({ MOTION_GPU: "1" })).toEqual({ gpu: true, gl: "angle-egl", concurrency: 3 });
  });
  it("lets MOTION_GL name the backend", () => {
    expect(gpuSettings({ MOTION_GPU: "1", MOTION_GL: "vulkan" }).gl).toBe("vulkan");
    expect(gpuSettings({ MOTION_GL: "angle" })).toMatchObject({ gpu: false, gl: "angle" });
  });
});

it("knows a software renderer by its name", () => {
  expect(drawsInSoftware("ANGLE (Microsoft Corporation, D3D12 (NVIDIA GeForce RTX 5070), OpenGL ES 3.1)")).toBe(false);
  for (const name of ["ANGLE (Mesa, llvmpipe (LLVM 19.1.7))", "ANGLE (Google, Vulkan (SwiftShader Device))", "no webgl"])
    expect(drawsInSoftware(name)).toBe(true);
});

describe("nvencOptions", () => {
  it("swaps the bitrate for a quality target, once", () => {
    const { ffmpegOverride } = nvencOptions(20);
    const out = ffmpegOverride({ type: "pre-stitcher", args: ["-c:v", "hevc_nvenc", "-b:v", "20M", "-y", "o.mp4"] });
    expect(out[out.indexOf("-cq") + 1]).toBe("26");
    expect(out[out.indexOf("-b:v") + 1]).toBe("0");
    expect(out).not.toContain("20M");
    expect(out.slice(-2)).toEqual(["-y", "o.mp4"]);
    // the stitcher then only copies, and has no bitrate to find
    expect(ffmpegOverride({ type: "stitcher", args: ["-c:v", "copy"] })).toEqual(["-c:v", "copy"]);
  });
  it("fails rather than encode at the wrong quality", () => {
    expect(() => nvencOptions(20).ffmpegOverride({ type: "pre-stitcher", args: ["-c:v", "x"] })).toThrow(/bitrate/);
  });
  it("keeps cq inside NVENC's range", () => {
    expect([cqFor(0), cqFor(20), cqFor(51)]).toEqual([6, 26, 51]);
  });
});
