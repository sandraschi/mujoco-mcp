import { useEffect, useState } from "react";
import GpuPanel from "../components/GpuPanel";

export default function RLPlayground() {
  const [models, setModels] = useState<string[]>([]);
  const [selectedModel, setSelectedModel] = useState("");
  const [algorithm, setAlgorithm] = useState("PPO");
  const [timesteps, setTimesteps] = useState(50000);
  const [reward, setReward] = useState("auto");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch("/api/models")
      .then((r) => r.json())
      .then((d) => {
        if (d.models) {
          const keys = Object.keys(d.models);
          setModels(keys);
          if (keys.length > 0) setSelectedModel((current) => current || keys[0]);
        }
      })
      .catch(() => {});
  }, []);

  const post = async (tool: string, body: object) => {
    const r = await fetch(`/api/mcp/${tool}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return r.json();
  };

  // train_policy returns at once with a job id; training_status is polled until it ends.
  const startTraining = async () => {
    setRunning(true);
    setResult(null);
    setError("");
    try {
      const started = await post("train_policy", {
        model_name: selectedModel,
        algorithm,
        total_timesteps: timesteps,
        reward,
      });
      if (started.error) {
        setError(started.error);
        setRunning(false);
        return;
      }
      setResult(started);
      const poll = async () => {
        try {
          const status = await post("training_status", { job_id: started.job_id });
          if (status.error) {
            setError(status.error);
            setRunning(false);
            return;
          }
          setResult(status);
          if (status.state === "running") setTimeout(poll, 2000);
          else setRunning(false);
        } catch (e: any) {
          setError(String(e));
          setRunning(false);
        }
      };
      setTimeout(poll, 2000);
    } catch (e: any) {
      setError(String(e));
      setRunning(false);
    }
  };

  return (
    <div className="max-w-4xl" data-testid="rl-page">
      <h1 className="text-2xl font-bold mb-6">RL Training Playground</h1>

      <GpuPanel />

      <div className="bg-slate-800 rounded-xl p-5 border border-slate-700 space-y-4 mb-6" data-testid="rl-config">
        <div className="grid grid-cols-4 gap-4">
          <div>
            <label className="block text-sm text-slate-300 mb-1">Model</label>
            <select
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm"
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
            >
              {models.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-sm text-slate-300 mb-1">Algorithm</label>
            <select
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm"
              value={algorithm}
              onChange={(e) => setAlgorithm(e.target.value)}
            >
              <option value="PPO">PPO</option>
              <option value="SAC">SAC</option>
            </select>
          </div>
          <div>
            <label className="block text-sm text-slate-300 mb-1">Reward</label>
            <select
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm"
              value={reward}
              onChange={(e) => setReward(e.target.value)}
              data-testid="rl-reward"
            >
              <option value="auto">auto (robot task if known, else upright)</option>
              <optgroup label="Generic, any model">
                <option value="upright">upright (centre-of-mass height)</option>
                <option value="forward">forward (centre-of-mass speed +x)</option>
                <option value="still">still (hold position)</option>
              </optgroup>
              <optgroup label="Robot tasks (end when it falls)">
                {["cartpole", "hopper", "walker2d", "ant", "humanoid", "go2", "h1"].map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </optgroup>
            </select>
          </div>
          <div>
            <label className="block text-sm text-slate-300 mb-1">Timesteps</label>
            <input
              type="number"
              min={1000}
              step={1000}
              value={timesteps}
              onChange={(e) => setTimesteps(Number(e.target.value))}
              className="w-full bg-slate-700 border border-slate-600 rounded-lg px-3 py-2 text-sm"
            />
          </div>
        </div>
        <button
          onClick={startTraining}
          disabled={running || !selectedModel}
          data-testid="rl-start"
          className="bg-emerald-700 hover:bg-emerald-600 disabled:bg-slate-700 text-white px-5 py-2 rounded-lg text-sm font-medium"
        >
          {running ? "Training..." : "Start Training"}
        </button>
        {running && (
          <div className="flex items-center gap-2 text-sm text-slate-400">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            Training {algorithm} on {selectedModel}: {(result?.timesteps_done ?? 0).toLocaleString()} /{" "}
            {timesteps.toLocaleString()} steps
          </div>
        )}
      </div>

      {error && (
        <div className="bg-amber-900/30 border border-amber-700/50 rounded-xl p-4 mb-6">
          <p className="text-sm text-amber-300">{error}</p>
          <p className="text-xs text-amber-500 mt-1">
            Install RL extras: <code className="bg-slate-900 px-1.5 py-0.5 rounded">uv sync --group rl</code>
          </p>
        </div>
      )}

      {result && (
        <div className="bg-slate-800 rounded-xl p-5 border border-slate-700" data-testid="rl-result">
          <h2
            className={`text-lg font-semibold mb-3 ${result.state === "failed" ? "text-red-400" : "text-emerald-400"}`}
            data-testid="rl-state"
          >
            {result.state === "completed"
              ? "Training complete"
              : result.state === "failed"
                ? "Training failed"
                : "Training running"}
          </h2>
          <table className="w-full text-xs text-left">
            <tbody>
              {Object.entries(result)
                .filter(([k]) => k !== "success")
                .map(([k, v]) => (
                  <tr key={k} className="border-t border-slate-700">
                    <td className="py-2 text-slate-400 font-medium w-1/3">{k}</td>
                    <td className="py-2 font-mono text-slate-200">{String(v)}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
