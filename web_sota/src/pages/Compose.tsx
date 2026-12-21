import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  type Catalogue,
  checkScene,
  composeScene,
  type DraftItem,
  footprint,
  fromComposition,
  hexFromRgba,
  loadCatalogue,
  loadFootprints,
  newItem,
  type Outlines,
  type ParamValue,
  type RequestItem,
  rgbaFromHex,
} from "../lib/compose";

type DepotEntry = {
  uri?: string;
  composition?: { base?: string; items?: RequestItem[] };
  metadata?: { joint_count?: number; body_count?: number; actuator_count?: number };
};

type Built = {
  name: string;
  bodies: number;
  joints: number;
  actuators: number;
  files: number;
  physicsFrom: string;
  notes: string[];
};

const ZOOMS = [2, 4, 8, 16, 32];
const SNAP = 0.05;
const inputClass = "w-full bg-slate-700 border border-slate-600 rounded-lg px-2 py-1 text-sm text-slate-100";
const labelClass = "block text-xs text-slate-300 mb-1";
const buttonClass =
  "bg-slate-700 hover:bg-slate-600 disabled:opacity-50 border border-slate-600 rounded-lg px-3 py-1.5 text-sm text-slate-100";

const snap = (v: number) => Math.round(Math.round(v / SNAP) * SNAP * 100) / 100;

function NumberField(props: {
  label: string;
  value: number;
  step?: number;
  testId?: string;
  onChange: (value: number) => void;
}) {
  return (
    <label className="block">
      <span className={labelClass}>{props.label}</span>
      <input
        type="number"
        className={inputClass}
        step={props.step ?? 0.05}
        value={Number.isFinite(props.value) ? props.value : ""}
        onChange={(e) => props.onChange(e.target.value === "" ? Number.NaN : Number(e.target.value))}
        data-testid={props.testId}
      />
    </label>
  );
}

function SceneMap(props: {
  items: DraftItem[];
  selectedId: number | null;
  half: number;
  outlines: Outlines;
  // The outline of a depot model used as the base, drawn behind the items.
  baseOutline?: number[][];
  onSelect: (id: number | null) => void;
  onMove: (id: number, x: number, y: number) => void;
}) {
  const { items, selectedId, half, outlines, baseOutline, onSelect, onMove } = props;
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ id: number; dx: number; dy: number } | null>(null);

  // Screen to world: the drawing is flipped so +y points up, as in MuJoCo's top view.
  const toWorld = (clientX: number, clientY: number): [number, number] => {
    const svg = svgRef.current;
    const matrix = svg?.getScreenCTM();
    if (!svg || !matrix) return [0, 0];
    const p = new DOMPoint(clientX, clientY).matrixTransform(matrix.inverse());
    return [p.x, -p.y];
  };

  const lines = [];
  const step = half <= 4 ? 0.5 : half <= 8 ? 1 : half <= 16 ? 2 : 4;
  for (let v = -half; v <= half + 1e-9; v += step) {
    const major = Math.abs(v) < 1e-9;
    const stroke = major ? "#64748b" : Math.abs(v % 1) < 1e-9 ? "#334155" : "#1e293b";
    lines.push(
      <line key={`x${v}`} x1={v} y1={-half} x2={v} y2={half} stroke={stroke} vectorEffect="non-scaling-stroke" />,
      <line key={`y${v}`} x1={-half} y1={v} x2={half} y2={v} stroke={stroke} vectorEffect="non-scaling-stroke" />,
    );
  }
  const labelSize = half / 28;

  return (
    <svg
      ref={svgRef}
      viewBox={`${-half} ${-half} ${2 * half} ${2 * half}`}
      className="w-full aspect-square bg-slate-900 rounded-xl border border-slate-700 touch-none select-none"
      onPointerDown={() => onSelect(null)}
      onPointerMove={(e) => {
        if (!drag.current) return;
        const [x, y] = toWorld(e.clientX, e.clientY);
        onMove(drag.current.id, snap(x - drag.current.dx), snap(y - drag.current.dy));
      }}
      onPointerUp={() => {
        drag.current = null;
      }}
      data-testid="compose-map"
      data-half={half}
    >
      <title>Top view of the scene. Drag an item to move it.</title>
      <g transform="scale(1,-1)" strokeWidth={1}>
        {lines}
        {baseOutline && (
          <polygon
            points={baseOutline.map((p) => p.join(",")).join(" ")}
            fill="#64748b"
            fillOpacity={0.15}
            stroke="#94a3b8"
            strokeDasharray="6 4"
            vectorEffect="non-scaling-stroke"
            pointerEvents="none"
            data-testid="compose-map-base"
          />
        )}
        {items.map((item) => {
          const shape = footprint(item, item.kind === "model" ? outlines[item.what] : undefined);
          const reach = shape.shape === "rect" || shape.shape === "polygon" ? 0 : shape.r;
          const selected = item.id === selectedId;
          const fill = item.rgba ? hexFromRgba(item.rgba) : "#22d3ee";
          const stroke = selected ? "#22d3ee" : "#e2e8f0";
          const common = {
            fill,
            fillOpacity: item.kind === "model" ? 0.25 : 0.75,
            stroke,
            strokeWidth: selected ? 2.5 : 1,
            strokeLinejoin: "round" as const,
            vectorEffect: "non-scaling-stroke" as const,
          };
          const grab = Math.max(half / 40, 0.08);
          const x = Number.isFinite(item.pos[0]) ? item.pos[0] : 0;
          const y = Number.isFinite(item.pos[1]) ? item.pos[1] : 0;
          const yaw = Number.isFinite(item.yaw) ? item.yaw : 0;
          return (
            <g
              key={item.id}
              transform={`translate(${x},${y}) rotate(${yaw})`}
              style={{ cursor: "grab" }}
              onPointerDown={(e) => {
                e.stopPropagation();
                onSelect(item.id);
                const [wx, wy] = toWorld(e.clientX, e.clientY);
                drag.current = { id: item.id, dx: wx - x, dy: wy - y };
                svgRef.current?.setPointerCapture(e.pointerId);
              }}
              data-testid={`compose-map-item-${item.name}`}
            >
              {shape.shape === "rect" ? (
                <>
                  <rect
                    x={shape.cx - shape.w / 2}
                    y={shape.cy - shape.h / 2}
                    width={shape.w}
                    height={shape.h}
                    {...common}
                  />
                  {/* A thin prop is hard to catch: a wider, invisible handle around it. */}
                  <rect
                    x={shape.cx - Math.max(shape.w, grab * 2) / 2}
                    y={shape.cy - Math.max(shape.h, grab * 2) / 2}
                    width={Math.max(shape.w, grab * 2)}
                    height={Math.max(shape.h, grab * 2)}
                    fill="transparent"
                  />
                </>
              ) : shape.shape === "polygon" ? (
                <>
                  <polygon points={shape.points.map((p) => p.join(",")).join(" ")} {...common} />
                  {/* The outline may lie away from the origin, which must stay catchable too. */}
                  <circle cx={0} cy={0} r={grab} fill="transparent" />
                </>
              ) : (
                <>
                  <circle cx={shape.cx} cy={shape.cy} r={shape.r} {...common} />
                  <circle cx={shape.cx} cy={shape.cy} r={Math.max(shape.r, grab)} fill="transparent" />
                </>
              )}
              {/* Which way the item faces: +x of its own frame. */}
              <line
                x1={0}
                y1={0}
                x2={Math.max(grab * 2.5, reach)}
                y2={0}
                stroke={stroke}
                strokeWidth={selected ? 2.5 : 1.5}
                vectorEffect="non-scaling-stroke"
              />
              <circle cx={0} cy={0} r={grab / 4} fill={stroke} />
            </g>
          );
        })}
      </g>
      {items.map((item) => (
        <text
          key={item.id}
          x={(Number.isFinite(item.pos[0]) ? item.pos[0] : 0) + labelSize * 0.6}
          y={-(Number.isFinite(item.pos[1]) ? item.pos[1] : 0) - labelSize * 0.6}
          fontSize={labelSize}
          fill={item.id === selectedId ? "#67e8f9" : "#cbd5e1"}
          pointerEvents="none"
        >
          {item.name}
        </text>
      ))}
      <text x={half - labelSize * 2.2} y={-labelSize * 0.5} fontSize={labelSize} fill="#94a3b8" pointerEvents="none">
        +x
      </text>
      <text x={labelSize * 0.4} y={-half + labelSize * 1.3} fontSize={labelSize} fill="#94a3b8" pointerEvents="none">
        +y
      </text>
    </svg>
  );
}

export default function Compose() {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null);
  const [models, setModels] = useState<Record<string, DepotEntry>>({});
  const [loadError, setLoadError] = useState<string | null>(null);
  const [items, setItems] = useState<DraftItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [sceneName, setSceneName] = useState("");
  const [base, setBase] = useState("empty");
  const [zoom, setZoom] = useState(1);
  const [addProp, setAddProp] = useState("box");
  const [addModel, setAddModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [built, setBuilt] = useState<Built | null>(null);
  const [starting, setStarting] = useState(false);
  const [jobId, setJobId] = useState("");
  const [outlines, setOutlines] = useState<Outlines>({});

  const fetchModels = useCallback(async () => {
    const r = await fetch("/api/models");
    if (!r.ok) throw new Error(`Backend answered ${r.status}`);
    const d = await r.json();
    setModels(d.models || {});
    // Not awaited: the first answer compiles every model, and the page works without it.
    loadFootprints().then(setOutlines);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const loaded = await loadCatalogue();
        if (cancelled) return;
        setCatalogue(loaded);
        await fetchModels();
      } catch (e) {
        if (!cancelled) setLoadError(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [fetchModels]);

  const modelNames = useMemo(() => Object.keys(models).sort(), [models]);
  const composedNames = useMemo(() => modelNames.filter((n) => models[n].composition?.items), [modelNames, models]);
  const selected = items.find((it) => it.id === selectedId) ?? null;
  const problems = useMemo(() => checkScene(sceneName, items), [sceneName, items]);
  const half = ZOOMS[zoom];

  // Any change to the scene makes the last build stale.
  const changeItems = (next: DraftItem[]) => {
    setItems(next);
    setBuilt(null);
    setJobId("");
  };
  const patch = (id: number, change: Partial<DraftItem>) =>
    changeItems(items.map((it) => (it.id === id ? { ...it, ...change } : it)));

  const add = (kind: DraftItem["kind"], what: string) => {
    if (!catalogue || !what) return;
    const item = newItem(catalogue, kind, what, items);
    changeItems([...items, item]);
    setSelectedId(item.id);
  };

  const duplicate = (source: DraftItem) => {
    if (!catalogue) return;
    const fresh = newItem(catalogue, source.kind, source.what, items);
    const twin: DraftItem = {
      ...source,
      id: fresh.id,
      name: fresh.name,
      pos: [snap(source.pos[0] + 0.5), snap(source.pos[1] + 0.5), source.pos[2]],
      rgba: source.rgba ? [...source.rgba] : undefined,
      params: Object.fromEntries(Object.entries(source.params).map(([k, v]) => [k, Array.isArray(v) ? [...v] : v])),
    };
    changeItems([...items, twin]);
    setSelectedId(twin.id);
  };

  const loadScene = (name: string) => {
    const entry = models[name];
    if (!catalogue || !entry?.composition) return;
    setSceneName(name);
    setBase(
      entry.composition.base && (entry.composition.base === "empty" || models[entry.composition.base])
        ? entry.composition.base
        : "empty",
    );
    changeItems(fromComposition(entry.composition.items ?? [], catalogue));
    setSelectedId(null);
    setError(null);
  };

  const build = async () => {
    if (!catalogue || problems.length > 0) return;
    setBusy(true);
    setError(null);
    setBuilt(null);
    setJobId("");
    const result = await composeScene(sceneName, base, items, catalogue);
    setBusy(false);
    if (!result.ok || !result.answer) {
      setError(result.error);
      return;
    }
    const a = result.answer;
    setBuilt({
      name: String(a.name ?? sceneName),
      bodies: Number(a.body_count ?? 0),
      joints: Number(a.joint_count ?? 0),
      actuators: Number(a.actuator_count ?? 0),
      files: Number(a.files ?? 0),
      physicsFrom: String(a.physics_from ?? ""),
      notes: Array.isArray(a.notes) ? a.notes.map(String) : [],
    });
    fetchModels().catch(() => {});
  };

  const start = async () => {
    if (!built) return;
    setStarting(true);
    setError(null);
    try {
      const r = await fetch("/api/simulations/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model_name: built.name, headless: true }),
      });
      const d = await r.json();
      if (d.job_id) setJobId(d.job_id);
      else setError(d.error || "The simulation did not start.");
    } catch (e) {
      setError(String(e));
    }
    setStarting(false);
  };

  if (loadError) {
    return (
      <div className="max-w-5xl" data-testid="compose-page">
        <h1 className="text-2xl font-bold mb-6">Compose</h1>
        <div
          className="bg-red-900/30 border border-red-700 text-red-300 px-4 py-3 rounded-xl text-sm"
          data-testid="compose-load-error"
        >
          Could not load the prop catalogue: {loadError}
        </div>
      </div>
    );
  }
  if (!catalogue) {
    return (
      <div className="max-w-5xl" data-testid="compose-page">
        <h1 className="text-2xl font-bold mb-6">Compose</h1>
        <p className="text-sm text-slate-300 animate-pulse">Loading props...</p>
      </div>
    );
  }

  const spec = selected?.kind === "prop" ? catalogue.props[selected.what] : null;

  return (
    <div data-testid="compose-page">
      <h1 className="text-2xl font-bold mb-2">Compose</h1>
      <p className="text-sm text-slate-300 mb-4 max-w-3xl">
        Build a scene from props and the robots in the depot. The map is a top view: drag an item to move it. A running
        simulation cannot take new objects, so building stores a new model that you then start.
      </p>

      {error && (
        <div
          className="bg-red-900/30 border border-red-700 text-red-300 px-4 py-3 rounded-xl mb-4 text-sm flex items-center justify-between"
          data-testid="compose-error"
        >
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="text-sm text-slate-300 hover:text-white ml-4">
            Dismiss
          </button>
        </div>
      )}

      <div className="flex flex-wrap gap-6 items-start">
        <div className="flex-1 min-w-80 max-w-3xl">
          <div className="flex items-center gap-2 mb-2">
            <button
              type="button"
              className={buttonClass}
              disabled={zoom === 0}
              onClick={() => setZoom(zoom - 1)}
              data-testid="compose-zoom-in"
            >
              Zoom in
            </button>
            <button
              type="button"
              className={buttonClass}
              disabled={zoom === ZOOMS.length - 1}
              onClick={() => setZoom(zoom + 1)}
              data-testid="compose-zoom-out"
            >
              Zoom out
            </button>
            <span className="text-sm text-slate-300">
              {2 * half} m across, grid {half <= 4 ? "0.5" : half <= 8 ? "1" : half <= 16 ? "2" : "4"} m
            </span>
          </div>
          <SceneMap
            items={items}
            selectedId={selectedId}
            half={half}
            outlines={outlines}
            baseOutline={base === "empty" ? undefined : outlines[base]}
            onSelect={setSelectedId}
            onMove={(id, x, y) => {
              const item = items.find((it) => it.id === id);
              if (item && (item.pos[0] !== x || item.pos[1] !== y)) patch(id, { pos: [x, y, item.pos[2]] });
            }}
          />
        </div>

        <div className="w-96 flex flex-col gap-4">
          <div className="bg-slate-800 rounded-xl p-4 border border-slate-700" data-testid="compose-scene-form">
            <h2 className="text-lg font-semibold mb-3 text-slate-100">Scene</h2>
            <div className="grid grid-cols-2 gap-3">
              <label className="block">
                <span className={labelClass}>Name</span>
                <input
                  className={inputClass}
                  value={sceneName}
                  placeholder="yard"
                  onChange={(e) => {
                    setSceneName(e.target.value);
                    setBuilt(null);
                    setJobId("");
                  }}
                  data-testid="compose-name"
                />
              </label>
              <label className="block">
                <span className={labelClass}>Base</span>
                <select
                  className={inputClass}
                  value={base}
                  onChange={(e) => {
                    setBase(e.target.value);
                    setBuilt(null);
                    setJobId("");
                  }}
                  data-testid="compose-base"
                >
                  <option value="empty">empty (floor, light, sky)</option>
                  {modelNames.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {composedNames.length > 0 && (
              <label className="block mt-3">
                <span className={labelClass}>Edit a scene built earlier</span>
                <select
                  className={inputClass}
                  value=""
                  onChange={(e) => loadScene(e.target.value)}
                  data-testid="compose-load"
                >
                  <option value="">-- pick one to load it --</option>
                  {composedNames.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          <div className="bg-slate-800 rounded-xl p-4 border border-slate-700" data-testid="compose-add">
            <h2 className="text-lg font-semibold mb-3 text-slate-100">Add</h2>
            <div className="flex gap-2 mb-2">
              <select
                className={inputClass}
                value={addProp}
                onChange={(e) => setAddProp(e.target.value)}
                data-testid="compose-prop-select"
              >
                {Object.keys(catalogue.props).map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className={`${buttonClass} whitespace-nowrap`}
                onClick={() => add("prop", addProp)}
                data-testid="compose-add-prop"
              >
                Add prop
              </button>
            </div>
            <p className="text-xs text-slate-300 mb-3">{catalogue.props[addProp]?.description}</p>
            <div className="flex gap-2">
              <select
                className={inputClass}
                value={addModel}
                onChange={(e) => setAddModel(e.target.value)}
                data-testid="compose-model-select"
              >
                <option value="">-- depot model --</option>
                {modelNames.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className={`${buttonClass} whitespace-nowrap`}
                disabled={!addModel}
                onClick={() => add("model", addModel)}
                data-testid="compose-add-model"
              >
                Add robot
              </button>
            </div>
            {modelNames.length === 0 && (
              <p className="text-xs text-slate-300 mt-2">
                No models in the depot yet. Load one on the{" "}
                <Link to="/models" className="text-cyan-400">
                  Models
                </Link>{" "}
                page.
              </p>
            )}
          </div>

          <div className="bg-slate-800 rounded-xl p-4 border border-slate-700" data-testid="compose-items">
            <h2 className="text-lg font-semibold mb-3 text-slate-100">Items ({items.length})</h2>
            {items.length === 0 && (
              <p className="text-sm text-slate-300">Nothing yet. An empty base alone is a valid scene.</p>
            )}
            <div className="flex flex-col gap-1 max-h-48 overflow-auto">
              {items.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  onClick={() => setSelectedId(item.id)}
                  className={`text-left px-2 py-1 rounded-lg text-sm ${
                    item.id === selectedId ? "bg-cyan-800 text-cyan-100" : "text-slate-300 hover:bg-slate-700"
                  }`}
                  data-testid={`compose-item-${item.name}`}
                >
                  {item.name}{" "}
                  <span className="text-slate-400">
                    ({item.kind === "model" ? "robot: " : ""}
                    {item.what})
                  </span>
                </button>
              ))}
            </div>
          </div>

          {selected && (
            <div className="bg-slate-800 rounded-xl p-4 border border-slate-700" data-testid="compose-editor">
              <div className="flex items-center justify-between mb-3">
                <h2 className="text-lg font-semibold text-slate-100">{selected.what}</h2>
                <div className="flex gap-2">
                  <button
                    type="button"
                    className={buttonClass}
                    onClick={() => duplicate(selected)}
                    data-testid="compose-duplicate"
                  >
                    Duplicate
                  </button>
                  <button
                    type="button"
                    className={buttonClass}
                    onClick={() => {
                      changeItems(items.filter((it) => it.id !== selected.id));
                      setSelectedId(null);
                    }}
                    data-testid="compose-remove"
                  >
                    Remove
                  </button>
                </div>
              </div>
              <label className="block mb-3">
                <span className={labelClass}>
                  Name{selected.kind === "model" ? " (prefix of the robot's bodies, joints and actuators)" : ""}
                </span>
                <input
                  className={inputClass}
                  value={selected.name}
                  onChange={(e) => patch(selected.id, { name: e.target.value })}
                  data-testid="compose-item-name"
                />
              </label>
              <div className="grid grid-cols-4 gap-2 mb-3">
                {(["x", "y", "z"] as const).map((axis, i) => (
                  <NumberField
                    key={axis}
                    label={`${axis} (m)`}
                    value={selected.pos[i]}
                    testId={`compose-pos-${axis}`}
                    onChange={(v) => {
                      const pos = [...selected.pos] as [number, number, number];
                      pos[i] = v;
                      patch(selected.id, { pos });
                    }}
                  />
                ))}
                <NumberField
                  label="yaw (deg)"
                  step={5}
                  value={selected.yaw}
                  testId="compose-yaw"
                  onChange={(v) => patch(selected.id, { yaw: v })}
                />
              </div>
              {selected.kind === "model" && (
                <p className="text-xs text-slate-300">
                  A robot's position is an offset from where its own file places it, so z = 0 keeps its own height.{" "}
                  {outlines[selected.what]
                    ? "The outline on the map is the robot in its starting pose, each part counted by the box around it."
                    : "No outline could be worked out for this model, so the marker on the map is not its real size."}
                </p>
              )}
              {spec && (
                <>
                  <div className="grid grid-cols-3 gap-2 mb-3 items-end">
                    <NumberField
                      label="mass (kg)"
                      step={0.1}
                      value={selected.mass ?? spec.mass}
                      testId="compose-mass"
                      onChange={(v) => patch(selected.id, { mass: v })}
                    />
                    <label className="block">
                      <span className={labelClass}>colour</span>
                      <input
                        type="color"
                        className="w-full h-8 bg-slate-700 border border-slate-600 rounded-lg"
                        value={hexFromRgba(selected.rgba ?? spec.rgba)}
                        onChange={(e) =>
                          patch(selected.id, {
                            rgba: rgbaFromHex(e.target.value, (selected.rgba ?? spec.rgba)[3] ?? 1),
                          })
                        }
                        data-testid="compose-colour"
                      />
                    </label>
                    <label className="flex items-center gap-2 text-sm text-slate-300 pb-1">
                      <input
                        type="checkbox"
                        checked={selected.fixed ?? spec.fixed}
                        onChange={(e) => patch(selected.id, { fixed: e.target.checked })}
                        data-testid="compose-fixed"
                      />
                      fixed
                    </label>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {Object.entries(spec.params).flatMap(([key, param]) => {
                      const value: ParamValue = selected.params[key] ?? param.default;
                      const set = (next: ParamValue) =>
                        patch(selected.id, { params: { ...selected.params, [key]: next } });
                      if (Array.isArray(value)) {
                        return value.map((part, i) => (
                          <div key={`${key}${i}`} title={param.description}>
                            <NumberField
                              label={`${key} ${"xyz"[i] ?? i}`}
                              value={part}
                              testId={`compose-param-${key}-${i}`}
                              onChange={(v) => set(value.map((old, j) => (j === i ? v : old)))}
                            />
                          </div>
                        ));
                      }
                      return [
                        <div key={key} title={param.description}>
                          <NumberField
                            label={key}
                            step={key === "steps" || key === "angle" ? 1 : 0.05}
                            value={value}
                            testId={`compose-param-${key}`}
                            onChange={set}
                          />
                        </div>,
                      ];
                    })}
                  </div>
                </>
              )}
            </div>
          )}

          <div className="bg-slate-800 rounded-xl p-4 border border-slate-700" data-testid="compose-build">
            {problems.length > 0 && (
              <ul className="text-sm text-amber-300 mb-3 list-disc pl-5" data-testid="compose-problems">
                {problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
            <button
              type="button"
              onClick={build}
              disabled={busy || problems.length > 0}
              className="bg-cyan-700 hover:bg-cyan-600 disabled:bg-slate-600 disabled:text-slate-400 text-white px-5 py-2 rounded-lg text-sm font-medium"
              data-testid="compose-build-btn"
            >
              {busy ? "Building..." : models[sceneName] ? `Build and replace '${sceneName}'` : "Build scene"}
            </button>
            {built && (
              <div className="mt-4 text-sm text-slate-300" data-testid="compose-result">
                <p>
                  Stored as <span className="text-cyan-300">{built.name}</span>: {built.bodies} bodies, {built.joints}{" "}
                  joints, {built.actuators} actuators, {built.files} files. Physics options from{" "}
                  {built.physicsFrom || "defaults"}.
                </p>
                {built.notes.length > 0 && (
                  <ul className="text-amber-300 mt-2 list-disc pl-5" data-testid="compose-notes">
                    {built.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                )}
                <div className="flex items-center gap-3 mt-3">
                  <button
                    type="button"
                    onClick={start}
                    disabled={starting || !!jobId}
                    className="bg-green-700 hover:bg-green-600 disabled:bg-slate-600 disabled:text-slate-400 text-white px-4 py-1.5 rounded-lg text-sm font-medium"
                    data-testid="compose-start-btn"
                  >
                    {starting ? "Starting..." : jobId ? `Running as ${jobId}` : "Start simulation"}
                  </button>
                  {jobId && (
                    <Link
                      to={`/viewer?job=${jobId}`}
                      className="text-cyan-400 hover:text-cyan-300"
                      data-testid="compose-view-link"
                    >
                      Open in 3D Viewer
                    </Link>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
