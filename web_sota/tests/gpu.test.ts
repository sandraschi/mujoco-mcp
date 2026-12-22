import { describe, expect, test } from "bun:test";
import { type GpuStatus, clearableMib, freeGpu, gib, level, loadGpu, summary } from "../src/lib/gpu";

const busy: GpuStatus = {
  available: true,
  name: "NVIDIA GeForce RTX 4090",
  utilization: 6,
  temperature: 49,
  memory_used_mib: 14619,
  memory_total_mib: 24564,
  memory_free_mib: 9945,
  note: "",
  ollama_models: [{ name: "gemma4:12b", vram_mib: 9536 }],
  holders: [
    { pid: 113624, label: "llama-server", memory_mib: 10897, kind: "ollama", can_end: false, why_not: "unload its models instead" },
    { pid: 22140, label: "dwm", memory_mib: 1388, kind: "system", can_end: false, why_not: "a system process" },
    { pid: 14204, label: "firefox", memory_mib: 432, kind: "app", can_end: true, why_not: "" },
    { pid: 16232, label: "kyutai-mcp (python)", memory_mib: 206, kind: "app", can_end: true, why_not: "" },
  ],
};

const none: GpuStatus = { available: false, note: "No NVIDIA GPU found", holders: [], ollama_models: [] };

function answering(body: unknown, ok = true, status = 200) {
  const calls: { url: string; body: unknown }[] = [];
  const fetcher = async (url: string, init?: { body?: string }) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body) : undefined });
    return { ok, status, json: async () => body };
  };
  return { fetcher, calls };
}

describe("reading the GPU status", () => {
  test("memory is shown in GB with one decimal", () => {
    expect(gib(14619)).toBe("14.3");
    expect(gib(0)).toBe("0.0");
  });

  test("the summary says how much is free", () => {
    expect(summary(busy)).toBe("9.7 of 24.0 GB free");
    expect(summary(none)).toBe("No NVIDIA GPU found");
  });

  test("what can be cleared is Ollama plus the programs that may be ended", () => {
    expect(clearableMib(busy)).toBe(10897 + 432 + 206);
  });

  test("the system's own share does not count as clearable", () => {
    expect(clearableMib({ ...busy, holders: busy.holders.filter((h) => h.kind === "system") })).toBe(0);
  });

  test("a card with a loaded model on it is busy", () => {
    expect(level(busy)).toBe("busy");
  });

  test("a card holding only the desktop is clear", () => {
    expect(level({ ...busy, holders: busy.holders.slice(1, 3), ollama_models: [] })).toBe("clear");
  });

  test("no card is neither", () => {
    expect(level(none)).toBe("none");
  });
});

describe("talking to the backend", () => {
  test("status comes from the gpu_status tool", async () => {
    const { fetcher, calls } = answering({ success: true, ...busy });
    const status = await loadGpu(fetcher);
    expect(calls[0].url).toBe("/api/mcp/gpu_status");
    expect(status.holders.length).toBe(4);
  });

  test("a backend that does not answer reads as no GPU, with the reason", async () => {
    const status = await loadGpu(async () => {
      throw new Error("offline");
    });
    expect(status.available).toBe(false);
    expect(status.note).toContain("offline");
  });

  test("a backend error reads as no GPU", async () => {
    const { fetcher } = answering({}, false, 500);
    expect((await loadGpu(fetcher)).note).toContain("500");
  });

  test("freeing sends what to unload and which programs to end", async () => {
    const { fetcher, calls } = answering({ success: true, freed_mib: 10600, unloaded: ["gemma4:12b"], ended: [], refused: [], after: busy });
    const result = await freeGpu({ unloadOllama: true, endPids: [] }, fetcher);
    expect(calls[0].url).toBe("/api/mcp/free_gpu");
    expect(calls[0].body).toEqual({ unload_ollama: true, end_pids: [] });
    expect(result.message).toBe("Freed 10.4 GB: unloaded gemma4:12b.");
  });

  test("a refusal is passed on in words", async () => {
    const { fetcher } = answering({ success: false, freed_mib: 0, unloaded: [], ended: [], refused: [{ pid: 22140, reason: "a system process" }], after: busy });
    const result = await freeGpu({ unloadOllama: false, endPids: [22140] }, fetcher);
    expect(result.message).toContain("22140 was not ended: a system process");
  });

  test("ending a program is named in the message", async () => {
    const { fetcher } = answering({ success: true, freed_mib: 206, unloaded: [], ended: [16232], refused: [], after: busy });
    const result = await freeGpu({ unloadOllama: false, endPids: [16232] }, fetcher);
    expect(result.message).toBe("Freed 0.2 GB: ended 1 program.");
  });

  test("when nothing was held the message says so", async () => {
    const { fetcher } = answering({ success: true, freed_mib: 0, unloaded: [], ended: [], refused: [], after: busy });
    expect((await freeGpu({ unloadOllama: true, endPids: [] }, fetcher)).message).toBe("Nothing to clear.");
  });
});
