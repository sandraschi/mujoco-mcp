import { expect, test } from "bun:test";
import { apiBase, withBase } from "../src/lib/api";

test("only the desktop app's page needs the backend's full address", () => {
  expect(apiBase("tauri.localhost")).toBe("http://127.0.0.1:11324");
  expect(apiBase("127.0.0.1")).toBe("");
});

test("the desktop app's parts agree on the port", async () => {
  const read = (path: string) => Bun.file(new URL(`../../${path}`, import.meta.url)).text();
  const address = apiBase("tauri.localhost");
  const port = new URL(address).port;
  expect(await read("native/src/backend.rs")).toContain(`else { ${port} }`);
  const csp: string = JSON.parse(await read("native/tauri.conf.json")).app.security.csp;
  expect(csp).toContain(`connect-src 'self' ${address} ${address.replace("http", "ws")} `);
  expect(csp).toContain(`img-src 'self' data: ${address};`);
  expect(String(JSON.parse(await read("scripts/cua-nsis-config.json")).backend_port)).toBe(port);
});

test("requests for a path go to the backend, full addresses stay as they are", async () => {
  const sent: unknown[] = [];
  const send = withBase((async (input: unknown) => sent.push(input)) as unknown as typeof fetch, "http://backend");
  await send("/api/jobs");
  await send("http://elsewhere/x");
  expect(sent).toEqual(["http://backend/api/jobs", "http://elsewhere/x"]);
});
