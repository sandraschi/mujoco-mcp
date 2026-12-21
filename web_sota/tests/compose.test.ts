import { describe, expect, test } from "bun:test";
import {
  type Catalogue,
  type DraftItem,
  checkScene,
  composeScene,
  footprint,
  fromComposition,
  hexFromRgba,
  loadCatalogue,
  loadFootprints,
  newItem,
  rgbaFromHex,
  toRequestItems,
} from "../src/lib/compose";

const catalogue: Catalogue = {
  props: {
    box: {
      description: "A box.",
      fixed: false,
      mass: 1,
      rgba: [0.85, 0.45, 0.2, 1],
      params: { size: { default: [0.2, 0.2, 0.2], description: "Full extents" } },
    },
    ball: {
      description: "A ball.",
      fixed: false,
      mass: 0.5,
      rgba: [0.85, 0.2, 0.2, 1],
      params: { radius: { default: 0.1, description: "Radius" } },
    },
    ramp: {
      description: "A ramp.",
      fixed: true,
      mass: 20,
      rgba: [0.6, 0.6, 0.65, 1],
      params: {
        length: { default: 2, description: "Length" },
        width: { default: 1, description: "Width" },
        angle: { default: 15, description: "Slope" },
        thickness: { default: 0.05, description: "Thickness" },
      },
    },
    stairs: {
      description: "Stairs.",
      fixed: true,
      mass: 50,
      rgba: [0.6, 0.6, 0.65, 1],
      params: {
        steps: { default: 5, description: "Steps" },
        rise: { default: 0.12, description: "Rise" },
        run: { default: 0.3, description: "Run" },
        width: { default: 1, description: "Width" },
      },
    },
    wall: {
      description: "A wall.",
      fixed: true,
      mass: 100,
      rgba: [0.7, 0.7, 0.72, 1],
      params: {
        length: { default: 2, description: "Length" },
        height: { default: 1, description: "Height" },
        thickness: { default: 0.1, description: "Thickness" },
      },
    },
  },
};

function fakeFetch(answer: unknown, status = 200) {
  const calls: { url: string; body: unknown }[] = [];
  const fetcher = async (url: string, init?: { body?: string }) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body) : undefined });
    return { ok: status >= 200 && status < 300, status, json: async () => answer };
  };
  return { fetcher, calls };
}

describe("newItem", () => {
  test("a prop starts with the catalogue's defaults", () => {
    const item = newItem(catalogue, "prop", "ramp", []);

    expect(item.kind).toBe("prop");
    expect(item.what).toBe("ramp");
    expect(item.name).toBe("ramp1");
    expect(item.yaw).toBe(0);
    expect(item.fixed).toBe(true);
    expect(item.mass).toBe(20);
    expect(item.rgba).toEqual([0.6, 0.6, 0.65, 1]);
    expect(item.params).toEqual({ length: 2, width: 1, angle: 15, thickness: 0.05 });
  });

  test("names are numbered per kind and never reuse one in the scene", () => {
    const first = newItem(catalogue, "prop", "box", []);
    const second = newItem(catalogue, "prop", "box", [first]);
    const third = newItem(catalogue, "prop", "box", [{ ...first, name: "box2" }]);

    expect(second.name).toBe("box2");
    expect(third.name).toBe("box1");
  });

  test("a model name with characters a body name cannot hold is cleaned up", () => {
    const item = newItem(catalogue, "model", "franka-panda.v2", []);

    expect(item.name).toBe("franka_panda_v2_1");
    expect(item.params).toEqual({});
  });

  test("a model whose name starts with a digit gets a letter in front", () => {
    expect(newItem(catalogue, "model", "2link", []).name).toBe("m2link1");
  });

  test("ids are unique", () => {
    const first = newItem(catalogue, "prop", "box", []);
    const second = newItem(catalogue, "prop", "ball", [first]);

    expect(second.id).not.toBe(first.id);
  });

  test("a new item is not put on top of one already there", () => {
    const first = newItem(catalogue, "prop", "box", []);
    const second = newItem(catalogue, "prop", "box", [first]);

    expect(first.pos).toEqual([0, 0, 0]);
    expect(Math.hypot(second.pos[0] - first.pos[0], second.pos[1] - first.pos[1])).toBeGreaterThanOrEqual(1);
  });

  test("changing a new item's parameters leaves the catalogue alone", () => {
    const item = newItem(catalogue, "prop", "box", []);
    (item.params.size as number[])[0] = 9;
    (item.rgba as number[])[0] = 0;

    expect(catalogue.props.box.params.size.default).toEqual([0.2, 0.2, 0.2]);
    expect(catalogue.props.box.rgba[0]).toBe(0.85);
  });
});

describe("toRequestItems", () => {
  test("an untouched prop sends its kind, name and position only", () => {
    const item = newItem(catalogue, "prop", "box", []);

    expect(toRequestItems([item], catalogue)).toEqual([{ prop: "box", name: "box1", pos: [0, 0, 0] }]);
  });

  test("changed values are sent", () => {
    const item: DraftItem = {
      ...newItem(catalogue, "prop", "ramp", []),
      pos: [1, -2, 0.5],
      yaw: 90,
      fixed: false,
      mass: 5,
      rgba: [1, 0, 0, 1],
      params: { length: 3, width: 1, angle: 15, thickness: 0.05 },
    };

    expect(toRequestItems([item], catalogue)).toEqual([
      { prop: "ramp", name: "ramp1", pos: [1, -2, 0.5], yaw: 90, fixed: false, mass: 5, rgba: [1, 0, 0, 1], length: 3 },
    ]);
  });

  test("a changed vector parameter is sent whole", () => {
    const item = newItem(catalogue, "prop", "box", []);
    item.params.size = [0.2, 0.4, 0.2];

    expect(toRequestItems([item], catalogue)[0].size).toEqual([0.2, 0.4, 0.2]);
  });

  test("a model sends only placement", () => {
    const item = { ...newItem(catalogue, "model", "unitree_go2", []), name: "dog", yaw: 45 };

    expect(toRequestItems([item], catalogue)).toEqual([{ model: "unitree_go2", name: "dog", pos: [0, 0, 0], yaw: 45 }]);
  });
});

describe("fromComposition", () => {
  test("turns stored items back into drafts with defaults filled in", () => {
    const drafts = fromComposition(
      [
        { prop: "ramp", pos: [1, 2, 0], yaw: 30, length: 3 },
        { model: "unitree_go2", name: "dog" },
      ],
      catalogue,
    );

    expect(drafts).toHaveLength(2);
    expect(drafts[0]).toMatchObject({
      kind: "prop",
      what: "ramp",
      name: "ramp1",
      pos: [1, 2, 0],
      yaw: 30,
      fixed: true,
      mass: 20,
      params: { length: 3, width: 1, angle: 15, thickness: 0.05 },
    });
    expect(drafts[1]).toMatchObject({ kind: "model", what: "unitree_go2", name: "dog", pos: [0, 0, 0], yaw: 0 });
    expect(drafts[0].id).not.toBe(drafts[1].id);
  });

  test("survives a round trip", () => {
    const item = { ...newItem(catalogue, "prop", "ramp", []), yaw: 12, mass: 3 };
    const sent = toRequestItems([item], catalogue);

    expect(toRequestItems(fromComposition(sent, catalogue), catalogue)).toEqual(sent);
  });

  test("skips a prop the catalogue does not know", () => {
    expect(fromComposition([{ prop: "piano" }, { prop: "box" }], catalogue).map((d) => d.what)).toEqual(["box"]);
  });
});

describe("footprint", () => {
  test("a box is its x and y extents about the origin", () => {
    const item = newItem(catalogue, "prop", "box", []);
    item.params.size = [0.4, 0.2, 1];

    expect(footprint(item)).toEqual({ shape: "rect", cx: 0, cy: 0, w: 0.4, h: 0.2 });
  });

  test("a ball is a circle", () => {
    expect(footprint(newItem(catalogue, "prop", "ball", []))).toEqual({ shape: "circle", cx: 0, cy: 0, r: 0.1 });
  });

  test("a ramp starts at its origin and covers its horizontal run", () => {
    const item = newItem(catalogue, "prop", "ramp", []);
    item.params.angle = 60;
    const shape = footprint(item);

    expect(shape.shape).toBe("rect");
    if (shape.shape !== "rect") return;
    expect(shape.w).toBeCloseTo(1, 6);
    expect(shape.cx).toBeCloseTo(0.5, 6);
    expect(shape.h).toBe(1);
  });

  test("stairs start at their origin and run steps times run", () => {
    expect(footprint(newItem(catalogue, "prop", "stairs", []))).toEqual({ shape: "rect", cx: 0.75, cy: 0, w: 1.5, h: 1 });
  });

  test("a wall is long and thin", () => {
    expect(footprint(newItem(catalogue, "prop", "wall", []))).toEqual({ shape: "rect", cx: 0, cy: 0, w: 2, h: 0.1 });
  });

  test("a size typed below zero draws as nothing rather than as a negative shape", () => {
    const item = newItem(catalogue, "prop", "wall", []);
    item.params.thickness = -1;
    item.params.length = Number.NaN;

    expect(footprint(item)).toEqual({ shape: "rect", cx: 0, cy: 0, w: 2, h: 0 });
  });

  test("a robot whose outline is known is drawn as that outline", () => {
    const outline = [
      [-0.28, -0.19],
      [0.34, -0.19],
      [0.34, 0.19],
      [-0.28, 0.19],
    ];

    expect(footprint(newItem(catalogue, "model", "unitree_go2", []), outline)).toEqual({ shape: "polygon", points: outline });
  });

  test("an outline with fewer than three points is no outline", () => {
    expect(footprint(newItem(catalogue, "model", "unitree_go2", []), [[0, 0]]).shape).toBe("marker");
  });

  test("a prop ignores an outline", () => {
    expect(footprint(newItem(catalogue, "prop", "ball", []), [[0, 0], [1, 0], [0, 1]]).shape).toBe("circle");
  });

  test("a robot whose outline is not known is a marker", () => {
    expect(footprint(newItem(catalogue, "model", "unitree_go2", []))).toEqual({ shape: "marker", cx: 0, cy: 0, r: 0.3 });
  });
});

describe("checkScene", () => {
  const box = newItem(catalogue, "prop", "box", []);

  test("a named scene with valid items has no problems", () => {
    expect(checkScene("yard", [box])).toEqual([]);
  });

  test("the scene needs a name", () => {
    expect(checkScene("", [box])).toEqual(["Give the scene a name."]);
  });

  test("the scene name must be a depot name", () => {
    expect(checkScene("my yard", [box])[0]).toContain("letters, digits");
  });

  test("an empty scene is allowed: a base alone is a scene", () => {
    expect(checkScene("yard", [])).toEqual([]);
  });

  test("item names must be body names", () => {
    expect(checkScene("yard", [{ ...box, name: "1box" }])[0]).toContain("1box");
  });

  test("item names must differ", () => {
    const twin = { ...newItem(catalogue, "prop", "box", [box]), name: "box1" };

    expect(checkScene("yard", [box, twin])[0]).toContain("used twice");
  });

  test("sizes and mass must be above zero", () => {
    const wall = newItem(catalogue, "prop", "wall", []);
    wall.params.thickness = -1;
    const heavy = { ...newItem(catalogue, "prop", "box", [wall]), mass: 0 };
    heavy.params.size = [0.2, 0, 0.2];

    expect(checkScene("yard", [wall, heavy])).toEqual([
      "wall1: thickness must be above 0.",
      "box1: mass must be above 0.",
      "box1: size must be above 0.",
    ]);
  });

  test("a position may be negative", () => {
    expect(checkScene("yard", [{ ...box, pos: [-1, -2, 0], yaw: -90 }])).toEqual([]);
  });

  test("numbers must be numbers", () => {
    expect(checkScene("yard", [{ ...box, pos: [0, Number.NaN, 0] }])[0]).toContain("box1");
  });
});

describe("colours", () => {
  test("rgba to hex and back", () => {
    expect(hexFromRgba([1, 0.5, 0, 1])).toBe("#ff8000");
    expect(rgbaFromHex("#ff8000", 0.4)).toEqual([1, 0.502, 0, 0.4]);
  });
});

describe("backend calls", () => {
  test("loadCatalogue asks list_props", async () => {
    const { fetcher, calls } = fakeFetch({ success: true, ...catalogue });

    const result = await loadCatalogue(fetcher);

    expect(calls[0].url).toBe("/api/mcp/list_props");
    expect(Object.keys(result.props)).toContain("ramp");
  });

  test("loadCatalogue throws when the backend does not answer with props", async () => {
    const { fetcher } = fakeFetch({ success: false, error: "nope" });

    expect(loadCatalogue(fetcher)).rejects.toThrow("nope");
  });

  test("loadFootprints gives each model's outline and leaves out those without one", async () => {
    const { fetcher, calls } = fakeFetch({
      footprints: { dog: { outline: [[0, 0], [1, 0], [0, 1]], height: 0.5 }, gone: null },
    });

    const result = await loadFootprints(fetcher);

    expect(calls[0].url).toBe("/api/models/footprints");
    expect(result).toEqual({ dog: [[0, 0], [1, 0], [0, 1]] });
  });

  test("loadFootprints gives nothing when the backend cannot answer", async () => {
    const { fetcher } = fakeFetch({}, 500);

    expect(await loadFootprints(fetcher)).toEqual({});
  });

  test("composeScene sends name, base and items to compose_scene", async () => {
    const { fetcher, calls } = fakeFetch({ success: true, name: "yard", body_count: 2, notes: [] });
    const box = newItem(catalogue, "prop", "box", []);

    const result = await composeScene("yard", "empty", [box], catalogue, fetcher);

    expect(calls).toEqual([
      {
        url: "/api/mcp/compose_scene",
        body: { name: "yard", base: "empty", items: [{ prop: "box", name: "box1", pos: [0, 0, 0] }] },
      },
    ]);
    expect(result).toEqual({ ok: true, error: "", answer: { success: true, name: "yard", body_count: 2, notes: [] } });
  });

  test("composeScene reports the tool's refusal", async () => {
    const { fetcher } = fakeFetch({ success: false, error: "item 1: mass must be above 0" });

    const result = await composeScene("yard", "empty", [], catalogue, fetcher);

    expect(result.ok).toBe(false);
    expect(result.error).toBe("item 1: mass must be above 0");
  });

  test("composeScene reports an unreachable backend", async () => {
    const fetcher = async () => {
      throw new Error("connection refused");
    };

    const result = await composeScene("yard", "empty", [], catalogue, fetcher);

    expect(result).toEqual({ ok: false, error: "Backend not reachable: connection refused", answer: null });
  });

  test("composeScene reports an HTTP error", async () => {
    const { fetcher } = fakeFetch({}, 500);

    expect((await composeScene("yard", "empty", [], catalogue, fetcher)).error).toBe("Backend answered 500");
  });
});
