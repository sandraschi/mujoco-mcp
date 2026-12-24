// The installed app's own port (the dev server uses 11046); same as in native/src/backend.rs.
const BACKEND = "http://127.0.0.1:11324";

/** The backend's address for a page served from `hostname`: "" when it is the page's own origin. */
export function apiBase(hostname: string): string {
  // The desktop app serves the page itself, without the proxy Vite has in development.
  return hostname === "tauri.localhost" ? BACKEND : "";
}

export const API_BASE = apiBase(globalThis.location?.hostname ?? "");

/** Sends requests for a path on this site ("/api/...") to the backend at `base`. */
export function withBase(send: typeof fetch, base: string): typeof fetch {
  const based = (input: RequestInfo | URL, init?: RequestInit) =>
    send(typeof input === "string" && input.startsWith("/") ? base + input : input, init);
  return based as typeof fetch;
}
