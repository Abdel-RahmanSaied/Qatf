import { afterEach, expect, it, vi } from "vitest";
import { pageLoader } from "./pageLoader";

afterEach(() => vi.unstubAllGlobals());

it("reopens the job URL once if a deployment removed its page during upload", async () => {
  const location = { pathname: "/new", reload: vi.fn() };
  vi.stubGlobal("window", { location });
  const unavailable = () => null;
  const missing = async () => { throw new TypeError("Failed to fetch dynamically imported module"); };
  const open = pageLoader(missing, unavailable);
  location.pathname = "/jobs/abc";
  await open();
  expect(location.reload).toHaveBeenCalledOnce();

  // A fresh document starts at the job itself. Never reload in a loop.
  const retry = pageLoader(missing, unavailable);
  expect((await retry()).default).toBe(unavailable);
  expect(location.reload).toHaveBeenCalledOnce();
});

it("leaves a newer navigation alone if an earlier import fails late", async () => {
  const location = { pathname: "/new", reload: vi.fn() };
  vi.stubGlobal("window", { location });
  const open = pageLoader(async () => { throw new Error(); }, () => null);
  location.pathname = "/jobs/abc";
  const pending = open();
  location.pathname = "/settings";
  await pending;
  expect(location.reload).not.toHaveBeenCalled();
});
