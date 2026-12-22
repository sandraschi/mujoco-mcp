import { useCallback, useEffect, useState } from "react";
import { freeGpu, type GpuHolder, type GpuStatus, gib, level, loadGpu, summary } from "../lib/gpu";

const KIND_NOTE: Record<GpuHolder["kind"], string> = {
  ollama: "Ollama model",
  system: "system",
  mujoco: "this server",
  app: "",
};

// What is on the GPU, with the means to clear it before a training run.
export default function GpuPanel() {
  const [status, setStatus] = useState<GpuStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [confirming, setConfirming] = useState<number | null>(null);

  const refresh = useCallback(async () => setStatus(await loadGpu()), []);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 10000);
    return () => clearInterval(timer);
  }, [refresh]);

  const free = async (what: { unloadOllama: boolean; endPids: number[] }) => {
    setBusy(true);
    setConfirming(null);
    const result = await freeGpu(what);
    setMessage(result.message);
    if (result.status) setStatus(result.status);
    else await refresh();
    setBusy(false);
  };

  if (!status) return null;
  const state = level(status);
  if (state === "none") {
    return (
      <div
        className="bg-slate-800 rounded-xl p-4 border border-slate-700 mb-6 text-sm text-slate-400"
        data-testid="gpu-panel"
        data-level="none"
      >
        GPU: {summary(status)}. Training runs on the CPU.
      </div>
    );
  }

  const used = status.memory_used_mib ?? 0;
  const total = status.memory_total_mib || 1;
  const ollamaMib = status.holders.filter((h) => h.kind === "ollama").reduce((sum, h) => sum + h.memory_mib, 0);
  const hasOllama = status.ollama_models.length > 0;

  return (
    <div
      className="bg-slate-800 rounded-xl p-5 border border-slate-700 mb-6"
      data-testid="gpu-panel"
      data-level={state}
    >
      <div className="flex items-center justify-between gap-4 mb-2">
        <div>
          <span className="font-medium">{status.name}</span>
          <span className="text-sm text-slate-400 ml-3" data-testid="gpu-summary">
            {summary(status)}
          </span>
          {status.utilization != null && (
            <span className="text-sm text-slate-500 ml-3">{status.utilization}% load</span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <span
            className={`text-xs px-2 py-1 rounded ${state === "busy" ? "bg-amber-900 text-amber-200" : "bg-emerald-900 text-emerald-200"}`}
            data-testid="gpu-level"
          >
            {state === "busy" ? "Other programs are on the GPU" : "Clear"}
          </span>
          <button
            type="button"
            className="text-xs px-2 py-1 rounded bg-slate-700 hover:bg-slate-600"
            onClick={refresh}
            disabled={busy}
          >
            Refresh
          </button>
        </div>
      </div>

      <div className="h-2 rounded bg-slate-700 overflow-hidden mb-3" title={`${gib(used)} GB in use`}>
        <div
          className={state === "busy" ? "h-full bg-amber-500" : "h-full bg-emerald-500"}
          style={{ width: `${Math.min(100, (used / total) * 100)}%` }}
        />
      </div>

      {status.holders.length > 0 && (
        <table className="w-full text-sm mb-3" data-testid="gpu-holders">
          <tbody>
            {status.holders.map((h) => (
              <tr key={h.pid} className="border-t border-slate-700" data-testid={`gpu-holder-${h.pid}`}>
                <td className="py-1.5 pr-3 w-20 text-right tabular-nums">{gib(h.memory_mib)} GB</td>
                <td className="py-1.5">
                  {h.label}
                  <span className="text-slate-500 ml-2">
                    {KIND_NOTE[h.kind]}
                    {h.kind === "ollama" && hasOllama ? `: ${status.ollama_models.map((m) => m.name).join(", ")}` : ""}
                  </span>
                </td>
                <td className="py-1.5 text-right whitespace-nowrap">
                  {h.kind === "ollama" && hasOllama && (
                    <button
                      type="button"
                      className="text-xs px-2 py-1 rounded bg-amber-700 hover:bg-amber-600 disabled:opacity-50"
                      disabled={busy}
                      onClick={() => free({ unloadOllama: true, endPids: [] })}
                      data-testid="gpu-unload-ollama"
                    >
                      Unload ({gib(ollamaMib)} GB)
                    </button>
                  )}
                  {h.can_end && confirming !== h.pid && (
                    <button
                      type="button"
                      className="text-xs px-2 py-1 rounded bg-slate-700 hover:bg-slate-600 disabled:opacity-50"
                      disabled={busy}
                      onClick={() => setConfirming(h.pid)}
                      data-testid={`gpu-end-${h.pid}`}
                    >
                      End
                    </button>
                  )}
                  {h.can_end && confirming === h.pid && (
                    <span className="text-xs">
                      <span className="text-amber-300 mr-2">Closes it without saving.</span>
                      <button
                        type="button"
                        className="px-2 py-1 rounded bg-red-800 hover:bg-red-700 mr-1"
                        onClick={() => free({ unloadOllama: false, endPids: [h.pid] })}
                        data-testid={`gpu-end-confirm-${h.pid}`}
                      >
                        End {h.label}
                      </button>
                      <button
                        type="button"
                        className="px-2 py-1 rounded bg-slate-700 hover:bg-slate-600"
                        onClick={() => setConfirming(null)}
                      >
                        Keep
                      </button>
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {(message || status.note) && (
        <p className="text-sm text-slate-300" data-testid="gpu-message">
          {message || status.note}
        </p>
      )}
    </div>
  );
}
