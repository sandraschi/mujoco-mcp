// The scene composer's logic: drafts of the items in a scene, what they look like from
// above, and the calls to the list_props and compose_scene tools. No React in here.

export type ParamValue = number | number[];

export type PropSpec = {
  description: string;
  fixed: boolean;
  mass: number;
  rgba: number[];
  params: Record<string, { default: ParamValue; description: string }>;
};

export type Catalogue = { props: Record<string, PropSpec> };

export type DraftItem = {
  id: number;
  kind: "prop" | "model";
  // The prop's kind or the depot model's name.
  what: string;
  name: string;
  pos: [number, number, number];
  yaw: number;
  // Props only.
  fixed?: boolean;
  mass?: number;
  rgba?: number[];
  params: Record<string, ParamValue>;
};

export type RequestItem = Record<string, unknown>;

// Seen from above, in the item's own frame (before yaw), relative to its origin.
export type Footprint =
  | { shape: "rect"; cx: number; cy: number; w: number; h: number }
  | { shape: "circle" | "marker"; cx: number; cy: number; r: number }
  | { shape: "polygon"; points: number[][] };

// A depot model's outline seen from above, in its own file's frame, by model name.
export type Outlines = Record<string, number[][]>;

type Fetcher = (
  url: string,
  init?: { method?: string; headers?: Record<string, string>; body?: string },
) => Promise<{ ok: boolean; status: number; json: () => Promise<unknown> }>;

const BODY_NAME = /^[A-Za-z][A-Za-z0-9_]{0,39}$/;
const DEPOT_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/;

const copy = <T extends ParamValue>(value: T): T => (Array.isArray(value) ? ([...value] as T) : value);

const same = (a: unknown, b: unknown): boolean =>
  Array.isArray(a) && Array.isArray(b) ? a.length === b.length && a.every((v, i) => v === b[i]) : a === b;

// A body name is stricter than a depot name: letters, digits and '_' after a first letter.
function nameStem(kind: DraftItem["kind"], what: string): string {
  if (kind === "prop") return what;
  const cleaned = what.replace(/[^A-Za-z0-9_]/g, "_");
  const stem = /^[A-Za-z]/.test(cleaned) ? cleaned : `m${cleaned}`;
  // A name that was changed ends in '_' so its number reads apart from the model's own digits.
  return cleaned === what ? stem.slice(0, 36) : `${stem.slice(0, 35)}_`;
}

function freeName(stem: string, taken: Set<string>): string {
  for (let n = 1; ; n++) {
    if (!taken.has(`${stem}${n}`)) return `${stem}${n}`;
  }
}

// The first spot on a widening square ring, a metre apart, that no item stands near.
function freeSpot(items: DraftItem[]): [number, number, number] {
  const clear = (x: number, y: number) => items.every((it) => Math.hypot(it.pos[0] - x, it.pos[1] - y) >= 1);
  for (let ring = 0; ring < 20; ring++) {
    for (let x = -ring; x <= ring; x++) {
      for (let y = -ring; y <= ring; y++) {
        if (Math.max(Math.abs(x), Math.abs(y)) === ring && clear(x, y)) return [x || 0, y || 0, 0];
      }
    }
  }
  return [0, 0, 0];
}

function draft(
  catalogue: Catalogue,
  kind: DraftItem["kind"],
  what: string,
  id: number,
  name: string,
  pos: [number, number, number],
): DraftItem {
  if (kind === "model") return { id, kind, what, name, pos, yaw: 0, params: {} };
  const spec = catalogue.props[what];
  return {
    id,
    kind,
    what,
    name,
    pos,
    yaw: 0,
    fixed: spec.fixed,
    mass: spec.mass,
    rgba: [...spec.rgba],
    params: Object.fromEntries(Object.entries(spec.params).map(([key, p]) => [key, copy(p.default)])),
  };
}

export function newItem(catalogue: Catalogue, kind: DraftItem["kind"], what: string, items: DraftItem[]): DraftItem {
  const id = items.reduce((highest, it) => Math.max(highest, it.id), 0) + 1;
  const name = freeName(nameStem(kind, what), new Set(items.map((it) => it.name)));
  return draft(catalogue, kind, what, id, name, freeSpot(items));
}

// What compose_scene is sent: only what differs from the prop's defaults, so a stored
// composition stays readable.
export function toRequestItems(items: DraftItem[], catalogue: Catalogue): RequestItem[] {
  return items.map((item) => {
    const out: RequestItem = { [item.kind]: item.what, name: item.name, pos: [...item.pos] };
    if (item.yaw !== 0) out.yaw = item.yaw;
    if (item.kind === "model") return out;
    const spec = catalogue.props[item.what];
    if (item.fixed !== spec.fixed) out.fixed = item.fixed;
    if (item.mass !== spec.mass) out.mass = item.mass;
    if (!same(item.rgba, spec.rgba)) out.rgba = [...(item.rgba ?? spec.rgba)];
    for (const [key, param] of Object.entries(spec.params)) {
      if (!same(item.params[key], param.default)) out[key] = copy(item.params[key]);
    }
    return out;
  });
}

// The other way: the items a composed model was built from, as the depot stores them.
export function fromComposition(stored: RequestItem[], catalogue: Catalogue): DraftItem[] {
  const drafts: DraftItem[] = [];
  for (const entry of stored) {
    const kind = typeof entry.model === "string" ? "model" : "prop";
    const what = String(entry[kind] ?? "");
    if (kind === "prop" && !catalogue.props[what]) continue;
    const pos =
      Array.isArray(entry.pos) && entry.pos.length === 3 ? (entry.pos.map(Number) as [number, number, number]) : null;
    const item = newItem(catalogue, kind, what, drafts);
    if (typeof entry.name === "string") item.name = entry.name;
    item.pos = pos ?? [0, 0, 0];
    if (typeof entry.yaw === "number") item.yaw = entry.yaw;
    if (kind === "prop") {
      if (typeof entry.fixed === "boolean") item.fixed = entry.fixed;
      if (typeof entry.mass === "number") item.mass = entry.mass;
      if (Array.isArray(entry.rgba)) item.rgba = entry.rgba.map(Number);
      for (const key of Object.keys(item.params)) {
        const value = entry[key];
        if (typeof value === "number") item.params[key] = value;
        else if (Array.isArray(value)) item.params[key] = value.map(Number);
      }
    }
    drafts.push(item);
  }
  return drafts;
}

const num = (value: ParamValue | undefined, fallback: number): number =>
  typeof value === "number" && Number.isFinite(value) ? Math.max(0, value) : fallback;

// A robot is drawn as its outline when the backend could work one out, else as a marker.
export function footprint(item: DraftItem, outline?: number[][]): Footprint {
  const p = item.params;
  if (item.kind === "model") {
    if (outline && outline.length >= 3) return { shape: "polygon", points: outline };
    return { shape: "marker", cx: 0, cy: 0, r: 0.3 };
  }
  switch (item.what) {
    case "box": {
      const size = Array.isArray(p.size) ? p.size : [0.2, 0.2, 0.2];
      return { shape: "rect", cx: 0, cy: 0, w: num(size[0], 0.2), h: num(size[1], 0.2) };
    }
    case "ball":
    case "cylinder":
      return { shape: "circle", cx: 0, cy: 0, r: num(p.radius, 0.1) };
    case "capsule":
      return { shape: "rect", cx: 0, cy: 0, w: num(p.length, 0.4), h: 2 * num(p.radius, 0.06) };
    case "ramp": {
      const run = num(p.length, 2) * Math.cos((num(p.angle, 15) * Math.PI) / 180);
      return { shape: "rect", cx: run / 2, cy: 0, w: run, h: num(p.width, 1) };
    }
    case "stairs": {
      const run = num(p.steps, 5) * num(p.run, 0.3);
      return { shape: "rect", cx: run / 2, cy: 0, w: run, h: num(p.width, 1) };
    }
    case "table":
      return { shape: "rect", cx: 0, cy: 0, w: num(p.length, 1), h: num(p.width, 0.6) };
    case "wall":
      return { shape: "rect", cx: 0, cy: 0, w: num(p.length, 2), h: num(p.thickness, 0.1) };
    case "hurdle":
      return { shape: "rect", cx: 0, cy: 0, w: 0.04, h: num(p.width, 1) };
    default:
      return { shape: "circle", cx: 0, cy: 0, r: 0.15 };
  }
}

// What would make the tool refuse, found before asking it. The tool checks again.
export function checkScene(name: string, items: DraftItem[]): string[] {
  const problems: string[] = [];
  if (!name) problems.push("Give the scene a name.");
  else if (!DEPOT_NAME.test(name) || name.endsWith("."))
    problems.push("Scene name: use letters, digits, '_', '-', '.', starting with a letter or digit.");
  const seen = new Set<string>();
  for (const item of items) {
    if (!BODY_NAME.test(item.name))
      problems.push(`Item name '${item.name}': a letter, then letters, digits or '_' (max 40).`);
    else if (seen.has(item.name)) problems.push(`The name '${item.name}' is used twice.`);
    seen.add(item.name);
    const numbers = [...item.pos, item.yaw, ...(item.mass === undefined ? [] : [item.mass])];
    for (const value of Object.values(item.params)) numbers.push(...(Array.isArray(value) ? value : [value]));
    const label = item.name || item.what;
    if (numbers.some((n) => !Number.isFinite(n))) {
      problems.push(`${label}: a number is missing.`);
      continue;
    }
    if (item.mass !== undefined && item.mass <= 0) problems.push(`${label}: mass must be above 0.`);
    for (const [key, value] of Object.entries(item.params)) {
      if ((Array.isArray(value) ? value : [value]).some((n) => n <= 0))
        problems.push(`${label}: ${key} must be above 0.`);
    }
  }
  return problems;
}

const channel = (v: number) =>
  Math.round(Math.min(1, Math.max(0, v)) * 255)
    .toString(16)
    .padStart(2, "0");

export function hexFromRgba(rgba: number[]): string {
  return `#${channel(rgba[0])}${channel(rgba[1])}${channel(rgba[2])}`;
}

export function rgbaFromHex(hex: string, alpha = 1): number[] {
  const part = (at: number) => Math.round((Number.parseInt(hex.slice(at, at + 2), 16) / 255) * 1000) / 1000;
  return [part(1), part(3), part(5), alpha];
}

async function callTool(tool: string, body: unknown, fetcher: Fetcher) {
  const response = await fetcher(`/api/mcp/${tool}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`Backend answered ${response.status}`);
  return (await response.json()) as Record<string, unknown>;
}

export async function loadCatalogue(fetcher: Fetcher = fetch): Promise<Catalogue> {
  const answer = await callTool("list_props", {}, fetcher);
  if (!answer.props || typeof answer.props !== "object")
    throw new Error(typeof answer.error === "string" ? answer.error : "list_props did not answer with props");
  return { props: answer.props as Catalogue["props"] };
}

// The outlines are a nicety: without them the map falls back to markers.
export async function loadFootprints(fetcher: Fetcher = fetch): Promise<Outlines> {
  try {
    const response = await fetcher("/api/models/footprints");
    if (!response.ok) return {};
    const answer = (await response.json()) as { footprints?: Record<string, { outline?: number[][] } | null> };
    const outlines: Outlines = {};
    for (const [name, shape] of Object.entries(answer.footprints ?? {})) {
      if (shape?.outline && shape.outline.length >= 3) outlines[name] = shape.outline;
    }
    return outlines;
  } catch {
    return {};
  }
}

export type ComposeResult = { ok: boolean; error: string; answer: Record<string, unknown> | null };

export async function composeScene(
  name: string,
  base: string,
  items: DraftItem[],
  catalogue: Catalogue,
  fetcher: Fetcher = fetch,
): Promise<ComposeResult> {
  let answer: Record<string, unknown>;
  try {
    answer = await callTool("compose_scene", { name, base, items: toRequestItems(items, catalogue) }, fetcher);
  } catch (e) {
    const reason = e instanceof Error ? e.message : String(e);
    return {
      ok: false,
      error: reason.startsWith("Backend answered") ? reason : `Backend not reachable: ${reason}`,
      answer: null,
    };
  }
  if (answer.success) return { ok: true, error: "", answer };
  return { ok: false, error: typeof answer.error === "string" ? answer.error : "compose_scene failed", answer };
}
