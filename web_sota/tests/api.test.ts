import { expect, test } from "bun:test";
import { apiBase, withBase } from "../src/lib/api";

test("only the desktop app's page needs the backend's full address", () => {
  expect(apiBase("tauri.localhost")).toBe("http://127.0.0.1:11046");
  expect(apiBase("127.0.0.1")).toBe("");
});

test("requests for a path go to the backend, full addresses stay as they are", async () => {
  const sent: unknown[] = [];
  const send = withBase((async (input: unknown) => sent.push(input)) as unknown as typeof fetch, "http://backend");
  await send("/api/jobs");
  await send("http://elsewhere/x");
  expect(sent).toEqual(["http://backend/api/jobs", "http://elsewhere/x"]);
});
