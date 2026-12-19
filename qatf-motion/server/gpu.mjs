// Drawing and encoding on the graphics card. Pure, so it is tested without one.

/**
 * What the environment asks for. MOTION_GPU=1 is the one switch: Chrome draws
 * through ANGLE on EGL, and NVENC encodes. MOTION_GL still names a backend by hand.
 * Three pages at once: four was no faster, and sixteen never started on 12 GB.
 * @param {Record<string, string | undefined>} env
 */
export const gpuSettings = (env) => {
  const gpu = env.MOTION_GPU === "1";
  return { gpu, gl: env.MOTION_GL || (gpu ? "angle-egl" : "swangle"), concurrency: gpu ? 3 : null };
};

/** Mesa and ANGLE fall back to these without an error. @param {string} renderer */
export const drawsInSoftware = (renderer) => /llvmpipe|softpipe|swiftshader|no webgl/i.test(renderer);

/** The manifest's `crf` as an NVENC `-cq`. Same offset as encode.py's GPU_CQ_OFFSET. @param {number} crf */
export const cqFor = (crf) => Math.max(1, Math.min(51, crf + 6));

/**
 * What renderMedia needs to encode on the card. Remotion refuses `crf` there and
 * takes only a bitrate, so the bitrate it writes is swapped for a quality target.
 * It encodes while drawing ("pre-stitcher") or after ("stitcher"); whichever
 * comes first holds the encoder's arguments. Not finding the bitrate is an error:
 * the clip would otherwise ship at a quality nobody asked for.
 * @param {number} crf
 */
export const nvencOptions = (crf) => {
  let done = false;
  return {
    hardwareAcceleration: /** @type {const} */ ("required"),
    videoBitrate: /** @type {const} */ ("20M"),
    /** @param {{ type: string, args: string[] }} call */
    ffmpegOverride: ({ args }) => {
      if (done) return args;
      const at = args.indexOf("-b:v");
      if (at < 0) throw new Error("no bitrate to replace in the encoder's arguments");
      done = true;
      return [
        ...args.slice(0, at),
        "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", String(cqFor(crf)), "-b:v", "0",
        "-spatial-aq", "1", "-temporal-aq", "1", "-rc-lookahead", "32",
        ...args.slice(at + 2),
      ];
    },
  };
};
