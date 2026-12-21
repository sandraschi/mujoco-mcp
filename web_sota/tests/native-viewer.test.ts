import { describe, expect, test } from "bun:test";
import { nativeViewer } from "../src/lib/native-viewer";

type Call = { url: string; body: unknown };

function fakeFetch(answer: unknown, status = 200) {
  const calls: Call[] = [];
  const fetcher = async (url: string, init?: { body?: string }) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body) : undefined });
    return { ok: status >= 200 && status < 300, status, json: async () => answer };
  };
  return { fetcher, calls };
}

describe("nativeViewer", () => {
  test("asks the native_viewer tool for the job and action", async () => {
    const { fetcher, calls } = fakeFetch({ success: true, state: "open", message: "window is open" });

    await nativeViewer("job1", "open", fetcher);

    expect(calls).toEqual([{ url: "/api/mcp/native_viewer", body: { job_id: "job1", action: "open" } }]);
  });

  test("reports an open window", async () => {
    const { fetcher } = fakeFetch({ success: true, state: "open", message: "window is open" });

    expect(await nativeViewer("job1", "open", fetcher)).toEqual({ open: true, state: "open", note: "" });
  });

  test("reports a closed window", async () => {
    const { fetcher } = fakeFetch({ success: true, state: "closed", message: "closed" });

    expect(await nativeViewer("job1", "close", fetcher)).toEqual({ open: false, state: "closed", note: "" });
  });

  test("passes on why the window could not be opened", async () => {
    const { fetcher } = fakeFetch({
      success: false,
      state: "unavailable",
      error: "no display or OpenGL on this machine",
    });

    expect(await nativeViewer("job1", "open", fetcher)).toEqual({
      open: false,
      state: "unavailable",
      note: "no display or OpenGL on this machine",
    });
  });

  test("a refusal without a state (job not running) leaves the window closed", async () => {
    const { fetcher } = fakeFetch({ success: false, error: "Job 'job1' is not running (stopped)" });

    expect(await nativeViewer("job1", "open", fetcher)).toEqual({
      open: false,
      state: "closed",
      note: "Job 'job1' is not running (stopped)",
    });
  });

  test("an error from the bridge itself is passed on", async () => {
    const { fetcher } = fakeFetch({ error: "Tool 'native_viewer' not found" });

    expect((await nativeViewer("job1", "open", fetcher)).note).toBe("Tool 'native_viewer' not found");
  });

  test("an unreachable backend is reported, not thrown", async () => {
    const fetcher = async () => {
      throw new Error("Failed to fetch");
    };

    expect(await nativeViewer("job1", "status", fetcher)).toEqual({
      open: false,
      state: "closed",
      note: "Backend not reachable: Failed to fetch",
    });
  });

  test("an HTTP error is reported with its status", async () => {
    const { fetcher } = fakeFetch({}, 502);

    expect((await nativeViewer("job1", "open", fetcher)).note).toBe("Backend answered 502");
  });

  test("a status check carries no note when nothing is wrong", async () => {
    const { fetcher } = fakeFetch({ success: true, state: "closed", message: "closed" });

    expect((await nativeViewer("job1", "status", fetcher)).note).toBe("");
  });
});
