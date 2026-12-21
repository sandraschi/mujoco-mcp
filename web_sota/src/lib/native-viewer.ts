// MuJoCo's own desktop viewer window, asked for through the native_viewer tool.
// The window opens on the machine the backend runs on, not in the browser.

export type NativeViewerAction = "open" | "close" | "status";

export type NativeViewerResult = {
  open: boolean;
  state: "open" | "closed" | "unavailable";
  // Why the request did not do what was asked; empty when it did.
  note: string;
};

type Fetcher = (
  url: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

export async function nativeViewer(
  jobId: string,
  action: NativeViewerAction,
  fetcher: Fetcher = fetch,
): Promise<NativeViewerResult> {
  let answer: { success?: boolean; state?: string; error?: string };
  try {
    const response = await fetcher("/api/mcp/native_viewer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId, action }),
    });
    if (!response.ok) return { open: false, state: "closed", note: `Backend answered ${response.status}` };
    answer = (await response.json()) as typeof answer;
  } catch (e) {
    const reason = e instanceof Error ? e.message : String(e);
    return { open: false, state: "closed", note: `Backend not reachable: ${reason}` };
  }
  const state = answer.state === "open" || answer.state === "unavailable" ? answer.state : "closed";
  return { open: state === "open", state, note: answer.success ? "" : (answer.error ?? "") };
}
