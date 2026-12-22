// The GPU as the gpu_status and free_gpu tools report it. Only RL training and rendering
// use it; the point of the panel is to see what else is on the card and clear it first.

export type GpuHolder = {
  pid: number;
  label: string;
  memory_mib: number;
  // "ollama": cleared by unloading its models. "system" and "mujoco" are never ended.
  kind: "ollama" | "system" | "mujoco" | "app";
  can_end: boolean;
  why_not: string;
};

export type GpuStatus = {
  available: boolean;
  note: string;
  holders: GpuHolder[];
  ollama_models: { name: string; vram_mib: number }[];
  name?: string;
  utilization?: number | null;
  temperature?: number | null;
  memory_used_mib?: number;
  memory_total_mib?: number;
  memory_free_mib?: number;
};

export type FreeResult = { ok: boolean; message: string; status: GpuStatus | null };

type Fetcher = (
  url: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

// Below this, clearing would not change what a training run can have.
const WORTH_CLEARING_MIB = 1024;

export function gib(mib: number): string {
  return (mib / 1024).toFixed(1);
}

export function summary(status: GpuStatus): string {
  if (!status.available) return status.note || "No GPU";
  return `${gib(status.memory_free_mib ?? 0)} of ${gib(status.memory_total_mib ?? 0)} GB free`;
}

export function clearableMib(status: GpuStatus): number {
  return status.holders.filter((h) => h.kind === "ollama" || h.can_end).reduce((sum, h) => sum + h.memory_mib, 0);
}

export function level(status: GpuStatus): "none" | "clear" | "busy" {
  if (!status.available) return "none";
  return clearableMib(status) >= WORTH_CLEARING_MIB ? "busy" : "clear";
}

function unavailable(note: string): GpuStatus {
  return { available: false, note, holders: [], ollama_models: [] };
}

async function call(tool: string, body: object, fetcher: Fetcher): Promise<Record<string, unknown>> {
  const response = await fetcher(`/api/mcp/${tool}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`Backend answered ${response.status}`);
  return (await response.json()) as Record<string, unknown>;
}

function reason(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export async function loadGpu(fetcher: Fetcher = fetch): Promise<GpuStatus> {
  try {
    const answer = await call("gpu_status", {}, fetcher);
    if (typeof answer.available !== "boolean") return unavailable(String(answer.error ?? "No answer"));
    return { holders: [], ollama_models: [], note: "", ...answer } as unknown as GpuStatus;
  } catch (e) {
    return unavailable(`GPU status not available: ${reason(e)}`);
  }
}

export async function freeGpu(
  what: { unloadOllama: boolean; endPids: number[] },
  fetcher: Fetcher = fetch,
): Promise<FreeResult> {
  let answer: {
    success?: boolean;
    error?: string;
    freed_mib?: number;
    unloaded?: string[];
    unload_failed?: string[];
    ended?: number[];
    refused?: { pid: number; reason: string }[];
    after?: GpuStatus;
  };
  try {
    answer = await call("free_gpu", { unload_ollama: what.unloadOllama, end_pids: what.endPids }, fetcher);
  } catch (e) {
    return { ok: false, message: reason(e), status: null };
  }
  const parts: string[] = [];
  const done: string[] = [];
  if (answer.unloaded?.length) done.push(`unloaded ${answer.unloaded.join(", ")}`);
  if (answer.ended?.length) done.push(`ended ${answer.ended.length} program${answer.ended.length === 1 ? "" : "s"}`);
  if (done.length) parts.push(`Freed ${gib(Math.max(0, answer.freed_mib ?? 0))} GB: ${done.join(", ")}.`);
  for (const name of answer.unload_failed ?? []) parts.push(`${name} could not be unloaded.`);
  for (const r of answer.refused ?? []) parts.push(`${r.pid} was not ended: ${r.reason}.`);
  if (answer.error) parts.push(answer.error);
  return {
    ok: answer.success === true,
    message: parts.join(" ") || "Nothing to clear.",
    status: answer.after ?? null,
  };
}
