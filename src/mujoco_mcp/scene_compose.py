"""Compose a scene: a base, plus props and depot robots dropped into it.

A simulation is one compiled model, so nothing can be added to a running one. This module
builds a new model instead, with MuJoCo's ``MjSpec``, and writes it as a self-contained
folder (``scene.xml`` and ``assets/<model>/...``) that the depot stores like any other model.

A prop's origin is the centre of its footprint on its underside: ``pos`` is where that point
goes, so ``pos=[x, y, 0]`` stands the prop on the floor.
"""

from __future__ import annotations

import math
import re
import shutil
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mujoco

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")

EMPTY_SCENE = """<mujoco model="scene">
  <visual>
    <headlight diffuse="0.6 0.6 0.6" ambient="0.3 0.3 0.3" specular="0 0 0"/>
    <rgba haze="0.15 0.25 0.35 1"/>
    <global azimuth="120" elevation="-20" offwidth="1280" offheight="720"/>
  </visual>
  <asset>
    <texture type="skybox" builtin="gradient" rgb1="0.3 0.5 0.7" rgb2="0 0 0" width="512" height="3072"/>
    <texture type="2d" name="groundplane" builtin="checker" mark="edge" rgb1="0.2 0.3 0.4"
      rgb2="0.1 0.2 0.3" markrgb="0.8 0.8 0.8" width="300" height="300"/>
    <material name="groundplane" texture="groundplane" texuniform="true" texrepeat="5 5" reflectance="0.2"/>
  </asset>
  <worldbody>
    <light pos="0 0 3.5" dir="0 0 -1" directional="true"/>
    <geom name="floor" type="plane" size="0 0 0.05" material="groundplane"/>
  </worldbody>
</mujoco>
"""


class SceneError(Exception):
    """The scene cannot be built as asked."""


@dataclass(frozen=True)
class Param:
    default: Any
    description: str
    maximum: float | None = None


@dataclass(frozen=True)
class Prop:
    description: str
    fixed: bool
    mass: float
    rgba: tuple[float, float, float, float]
    params: dict[str, Param]
    # Adds the prop's geoms to its body and returns (geom, volume) pairs, for sharing out mass.
    build: Callable[[Any, dict], list[tuple[Any, float]]]


def _box(body, half: list[float], pos: list[float], quat: list[float] | None = None):
    geom = body.add_geom(type=mujoco.mjtGeom.mjGEOM_BOX, size=half, pos=pos)
    if quat is not None:
        geom.quat = quat
    return geom, 8 * half[0] * half[1] * half[2]


def _build_box(body, p: dict):
    x, y, z = (v / 2 for v in p["size"])
    return [_box(body, [x, y, z], [0, 0, z])]


def _build_ball(body, p: dict):
    r = p["radius"]
    geom = body.add_geom(type=mujoco.mjtGeom.mjGEOM_SPHERE, size=[r, 0, 0], pos=[0, 0, r])
    return [(geom, 4 / 3 * math.pi * r**3)]


def _build_cylinder(body, p: dict):
    r, h = p["radius"], p["height"]
    geom = body.add_geom(type=mujoco.mjtGeom.mjGEOM_CYLINDER, size=[r, h / 2, 0], pos=[0, 0, h / 2])
    return [(geom, math.pi * r * r * h)]


def _build_capsule(body, p: dict):
    r, length = p["radius"], p["length"]
    if length <= 2 * r:
        raise SceneError("capsule 'length' is its full length and must exceed twice the radius")
    straight = length - 2 * r
    # Lying on its side along x, so it does not topple when it is put down.
    geom = body.add_geom(
        type=mujoco.mjtGeom.mjGEOM_CAPSULE,
        size=[r, straight / 2, 0],
        pos=[0, 0, r],
        quat=[math.sqrt(0.5), 0, math.sqrt(0.5), 0],
    )
    return [(geom, math.pi * r * r * straight + 4 / 3 * math.pi * r**3)]


def _build_ramp(body, p: dict):
    length, width, thick = p["length"], p["width"], p["thickness"]
    a = math.radians(p["angle"])
    along = [math.cos(a), 0, math.sin(a)]
    normal = [-math.sin(a), 0, math.cos(a)]
    # The upper surface starts on the floor at the origin and climbs towards +x.
    centre = [along[i] * length / 2 - normal[i] * thick / 2 for i in range(3)]
    quat = [math.cos(-a / 2), 0, math.sin(-a / 2), 0]
    return [_box(body, [length / 2, width / 2, thick / 2], centre, quat)]


def _build_stairs(body, p: dict):
    steps, rise, run, width = p["steps"], p["rise"], p["run"], p["width"]
    built = []
    for i in range(steps):
        height = rise * (i + 1)
        built.append(
            _box(body, [run / 2, width / 2, height / 2], [run * i + run / 2, 0, height / 2])
        )
    return built


def _build_table(body, p: dict):
    length, width, height = p["length"], p["width"], p["height"]
    top, leg = 0.04, 0.05
    if height <= top or min(length, width) <= 2 * leg:
        raise SceneError("table is too small: height must exceed 0.04, length and width 0.1")
    built = [_box(body, [length / 2, width / 2, top / 2], [0, 0, height - top / 2])]
    leg_height = height - top
    for sx in (-1, 1):
        for sy in (-1, 1):
            at = [sx * (length / 2 - leg), sy * (width / 2 - leg), leg_height / 2]
            built.append(_box(body, [leg / 2, leg / 2, leg_height / 2], at))
    return built


def _build_wall(body, p: dict):
    length, height, thick = p["length"], p["height"], p["thickness"]
    return [_box(body, [length / 2, thick / 2, height / 2], [0, 0, height / 2])]


def _build_hurdle(body, p: dict):
    width, height = p["width"], p["height"]
    post, bar = 0.04, 0.02
    built = [
        _box(body, [post / 2, post / 2, height / 2], [0, side * width / 2, height / 2])
        for side in (-1, 1)
    ]
    # The bar lies across the direction of travel (x), on top of the posts.
    geom = body.add_geom(
        type=mujoco.mjtGeom.mjGEOM_CYLINDER,
        size=[bar, width / 2, 0],
        pos=[0, 0, height],
        quat=[math.sqrt(0.5), -math.sqrt(0.5), 0, 0],
    )
    built.append((geom, math.pi * bar * bar * width))
    return built


PROPS: dict[str, Prop] = {
    "box": Prop(
        "A box. Loose by default.",
        False,
        1.0,
        (0.85, 0.45, 0.2, 1),
        {"size": Param([0.2, 0.2, 0.2], "Full extents [x, y, z] in metres")},
        _build_box,
    ),
    "ball": Prop(
        "A ball. Loose by default.",
        False,
        0.5,
        (0.85, 0.2, 0.2, 1),
        {"radius": Param(0.1, "Radius in metres")},
        _build_ball,
    ),
    "cylinder": Prop(
        "An upright cylinder. Loose by default.",
        False,
        1.0,
        (0.2, 0.6, 0.85, 1),
        {"radius": Param(0.1, "Radius in metres"), "height": Param(0.3, "Height in metres")},
        _build_cylinder,
    ),
    "capsule": Prop(
        "A capsule lying on its side along x. Loose by default.",
        False,
        1.0,
        (0.3, 0.75, 0.4, 1),
        {"radius": Param(0.06, "Radius in metres"), "length": Param(0.4, "Full length in metres")},
        _build_capsule,
    ),
    "ramp": Prop(
        "A sloped board climbing towards +x from the floor at its origin. Fixed by default.",
        True,
        20.0,
        (0.6, 0.6, 0.65, 1),
        {
            "length": Param(2.0, "Length along the slope in metres"),
            "width": Param(1.0, "Width in metres"),
            "angle": Param(15.0, "Slope in degrees, below 80", maximum=80),
            "thickness": Param(0.05, "Board thickness in metres"),
        },
        _build_ramp,
    ),
    "stairs": Prop(
        "A flight of solid steps climbing towards +x from its origin. Fixed by default.",
        True,
        50.0,
        (0.6, 0.6, 0.65, 1),
        {
            "steps": Param(5, "Number of steps, at most 50", maximum=50),
            "rise": Param(0.12, "Height of each step in metres"),
            "run": Param(0.3, "Depth of each step in metres"),
            "width": Param(1.0, "Width in metres"),
        },
        _build_stairs,
    ),
    "table": Prop(
        "A four-legged table centred on its origin. Loose by default.",
        False,
        10.0,
        (0.55, 0.4, 0.25, 1),
        {
            "length": Param(1.0, "Length (x) in metres"),
            "width": Param(0.6, "Width (y) in metres"),
            "height": Param(0.7, "Height of the top surface in metres"),
        },
        _build_table,
    ),
    "wall": Prop(
        "A wall running along x, centred on its origin. Fixed by default.",
        True,
        100.0,
        (0.7, 0.7, 0.72, 1),
        {
            "length": Param(2.0, "Length (x) in metres"),
            "height": Param(1.0, "Height in metres"),
            "thickness": Param(0.1, "Thickness (y) in metres"),
        },
        _build_wall,
    ),
    "hurdle": Prop(
        "Two posts with a bar across the direction of travel (x). Fixed by default.",
        True,
        3.0,
        (0.9, 0.8, 0.2, 1),
        {
            "width": Param(1.0, "Distance between the posts (y) in metres"),
            "height": Param(0.3, "Height of the bar in metres"),
        },
        _build_hurdle,
    ),
}

_PLACEMENT = {
    "name": "Body name: a letter, then letters, digits or '_' (default: the kind and a number)",
    "pos": "[x, y, z] in metres; z = 0 stands the item on the floor (default [0, 0, 0])",
    "yaw": "Rotation about the vertical in degrees (default 0)",
}
_PROP_COMMON = {
    **_PLACEMENT,
    "fixed": "true = part of the world, false = loose with a free joint (default: per prop)",
    "mass": "Total mass in kg (default: per prop)",
    "rgba": "Colour [r, g, b, a], each 0 to 1 (default: per prop)",
}


def _name_stem(what: str) -> str:
    """The start of a default body name. A depot name may hold what a body name may not."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", what)
    stem = cleaned if re.match(r"[A-Za-z]", cleaned) else f"m{cleaned}"
    # A name that was changed ends in '_' so its number reads apart from the model's digits.
    return stem[:36] if cleaned == what else f"{stem[:35]}_"


def catalogue() -> dict:
    """The props and what each item of a scene may say, JSON-ready."""
    return {
        "props": {
            name: {
                "description": prop.description,
                "fixed": prop.fixed,
                "mass": prop.mass,
                "rgba": list(prop.rgba),
                "params": {
                    key: {"default": param.default, "description": param.description}
                    for key, param in prop.params.items()
                },
            }
            for name, prop in PROPS.items()
        },
        "prop_item": {"prop": "One of the props", **_PROP_COMMON},
        "model_item": {"model": "The name of a model in the depot", **_PLACEMENT},
    }


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SceneError(f"{what} must be a number, got {value!r}")
    return float(value)


def _positive(value: Any, what: str, maximum: float | None = None) -> float:
    number = _number(value, what)
    if number <= 0 or (maximum is not None and number >= maximum):
        limit = f" and below {maximum:g}" if maximum is not None else ""
        raise SceneError(f"{what} must be greater than 0{limit}, got {value!r}")
    return number


def _vector(value: Any, n: int, what: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != n:
        raise SceneError(f"{what} must be a list of {n} numbers, got {value!r}")
    return [_number(v, what) for v in value]


def _param(value: Any, param: Param, what: str) -> Any:
    if isinstance(param.default, list):
        return [_positive(v, what) for v in _vector(value, len(param.default), what)]
    if isinstance(param.default, int):
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 1 <= value <= (param.maximum or value)
        ):
            limit = f" up to {param.maximum:g}" if param.maximum else ""
            raise SceneError(f"{what} must be a whole number from 1{limit}, got {value!r}")
        return value
    return _positive(value, what, param.maximum)


def _yaw_quat(degrees: float) -> list[float]:
    half = math.radians(degrees) / 2
    return [math.cos(half), 0, 0, math.sin(half)]


def _adopt_assets(spec, dest: Path, bucket: str) -> None:
    """Copy the files a spec refers to into ``dest/assets/<bucket>/`` and point it at them.

    After attaching, every asset is resolved against one folder, so two robots that each ship
    a ``base.stl`` would otherwise collide.
    """
    root = Path(spec.modelfiledir or ".")
    groups = (
        (spec.meshes, spec.meshdir),
        (spec.hfields, spec.meshdir),
        (spec.skins, spec.meshdir),
        (spec.textures, spec.texturedir),
    )
    for assets, folder in groups:
        for asset in assets:
            if not asset.file:
                continue
            source = Path(asset.file)
            if not source.is_absolute():
                source = root / (folder or "") / asset.file
            relative = Path(asset.file).name if Path(asset.file).is_absolute() else asset.file
            relative = "/".join(part for part in Path(relative).parts if part not in ("..", "."))
            target = dest / "assets" / bucket / relative
            if not target.exists():
                if not source.is_file():
                    raise SceneError(f"Model '{bucket}' refers to a missing file: {asset.file}")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            asset.file = f"{bucket}/{relative}"
    for texture in spec.textures:
        if any(texture.cubefiles):
            raise SceneError(
                f"Model '{bucket}' uses a six-file cube texture, which is not supported"
            )
    spec.modelfiledir = str(dest)
    spec.meshdir = "assets"
    spec.texturedir = "assets"


def _strip_surroundings(spec) -> None:
    """Remove a robot file's own floor, lights and sky: the scene it joins has those."""
    for geom in list(spec.worldbody.geoms):
        if geom.type == mujoco.mjtGeom.mjGEOM_PLANE:
            spec.delete(geom)
    for light in list(spec.worldbody.lights):
        spec.delete(light)
    for texture in list(spec.textures):
        if texture.type == mujoco.mjtTexture.mjTEXTURE_SKYBOX:
            spec.delete(texture)


_OPTION_FIELDS = (
    "timestep",
    "impratio",
    "cone",
    "integrator",
    "solver",
    "jacobian",
    "iterations",
    "ls_iterations",
    "noslip_iterations",
    "tolerance",
    "gravity",
    "density",
    "viscosity",
)


def _option_value(option, field: str):
    value = getattr(option, field)
    return [float(v) for v in value] if hasattr(value, "__len__") else value


def _copy_options(source, target) -> None:
    for field in _OPTION_FIELDS:
        setattr(target, field, getattr(source, field))


def _option_differences(theirs, ours) -> list[str]:
    differences = []
    for field in _OPTION_FIELDS:
        a, b = _option_value(theirs, field), _option_value(ours, field)
        if a != b:
            differences.append(
                f"{field} {a:g} (scene {b:g})"
                if isinstance(a, float)
                else f"{field} {a} (scene {b})"
            )
    return differences


def _load(path: Path, what: str):
    try:
        return mujoco.MjSpec.from_file(str(path))
    except Exception as e:  # noqa: BLE001 - any parse failure is the caller's to hear about
        raise SceneError(f"{what} could not be read: {str(e).strip()}") from e


def compose(
    dest: Path,
    items: list,
    base: str = "empty",
    model_path: Callable[[str], Path | None] = lambda name: None,
) -> dict:
    """Build the scene into ``dest`` (``scene.xml`` plus ``assets/``).

    Returns ``{"items", "physics_from", "notes"}``: what was placed, whose physics options the
    scene runs with, and which robots' options were not carried over.

    ``model_path`` maps a depot model name to its main file, or None when there is no such
    model. Raises :class:`SceneError`; ``dest`` may then hold partial files and is the
    caller's to remove.
    """
    if not isinstance(items, list):
        raise SceneError("items must be a list")
    dest.mkdir(parents=True, exist_ok=True)

    def depot_file(name: Any, role: str) -> Path:
        path = model_path(name) if isinstance(name, str) else None
        if path is None or not Path(path).is_file():
            raise SceneError(f"{role} '{name}' is not a model in the depot")
        return Path(path)

    if base == "empty":
        spec = mujoco.MjSpec.from_string(EMPTY_SCENE)
        spec.modelfiledir = str(dest)
        spec.meshdir = "assets"
        spec.texturedir = "assets"
    else:
        spec = _load(depot_file(base, "Base"), f"Base '{base}'")
        _adopt_assets(spec, dest, base)

    counts: dict[str, int] = {}
    taken: set[str] = set()
    placed: list[dict] = []
    notes: list[str] = []
    physics_from = "defaults" if base == "empty" else base

    for index, item in enumerate(items, start=1):
        where = f"item {index}"
        if not isinstance(item, dict):
            raise SceneError(f"{where} must be an object with 'prop' or 'model', got {item!r}")
        if ("prop" in item) == ("model" in item):
            raise SceneError(f"{where} must have either 'prop' or 'model'")
        kind = "prop" if "prop" in item else "model"
        what = item[kind]

        if kind == "prop":
            if what not in PROPS:
                raise SceneError(f"{where}: Unknown prop '{what}'. Props: {', '.join(PROPS)}")
            prop = PROPS[what]
            allowed = {"prop", *_PROP_COMMON, *prop.params}
        else:
            source = depot_file(what, f"{where}: model")
            allowed = {"model", *_PLACEMENT}
        unknown = sorted(set(item) - allowed)
        if unknown:
            raise SceneError(
                f"{where} ({what}): unknown {', '.join(repr(k) for k in unknown)}. "
                f"Allowed: {', '.join(sorted(allowed))}"
            )

        counts[what] = counts.get(what, 0) + 1
        name = item.get("name", f"{_name_stem(what)}{counts[what]}")
        if not isinstance(name, str) or not _NAME_RE.match(name):
            raise SceneError(
                f"{where}: name {name!r} is not valid: a letter, then letters, digits or '_' (max 40)"
            )
        if name in taken:
            raise SceneError(f"{where}: the name '{name}' is used twice")
        taken.add(name)
        pos = _vector(item.get("pos", [0, 0, 0]), 3, f"{where}: pos")
        yaw = _number(item.get("yaw", 0), f"{where}: yaw")

        if kind == "prop":
            values = {
                key: _param(item.get(key, param.default), param, f"{where}: {key}")
                for key, param in prop.params.items()
            }
            fixed = item.get("fixed", prop.fixed)
            if not isinstance(fixed, bool):
                raise SceneError(f"{where}: fixed must be true or false, got {fixed!r}")
            mass = _positive(item.get("mass", prop.mass), f"{where}: mass")
            rgba = _vector(item.get("rgba", list(prop.rgba)), 4, f"{where}: rgba")
            if any(not 0 <= c <= 1 for c in rgba):
                raise SceneError(f"{where}: rgba values must be between 0 and 1, got {rgba!r}")
            body = spec.worldbody.add_body(name=name, pos=pos, quat=_yaw_quat(yaw))
            built = prop.build(body, values)
            volume = sum(v for _, v in built)
            for geom, part in built:
                geom.rgba = rgba
                geom.mass = mass * part / volume
            if not fixed:
                body.add_freejoint()
            placed.append({"name": name, "prop": what, "pos": pos, "yaw": yaw, "fixed": fixed})
        else:
            child = _load(source, f"Model '{what}'")
            _strip_surroundings(child)
            _adopt_assets(child, dest, what)
            # Attaching keeps the scene's physics options and drops the robot's. A robot is
            # tuned for its own (the Go2 ships impratio 100 and an elliptic cone), so an empty
            # scene takes those of its first robot, and any later disagreement is reported.
            if physics_from == "defaults":
                _copy_options(child.option, spec.option)
                physics_from = name
            else:
                differences = _option_differences(child.option, spec.option)
                if differences:
                    notes.append(
                        f"{name} ({what}): its physics options differ from the scene's "
                        f"(from {physics_from}) and were not carried over: {'; '.join(differences)}"
                    )
            frame = spec.worldbody.add_frame(pos=pos, quat=_yaw_quat(yaw))
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")  # the conflicts are reported in notes
                    spec.attach(child, prefix=f"{name}_", frame=frame)
            except Exception as e:  # noqa: BLE001
                raise SceneError(f"{where}: model '{what}' could not be attached: {e}") from e
            placed.append(
                {"name": name, "model": what, "pos": pos, "yaw": yaw, "prefix": f"{name}_"}
            )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            xml = spec.to_xml()
    except Exception as e:  # noqa: BLE001 - MuJoCo's compile error is the message
        raise SceneError(f"The scene does not compile: {str(e).strip()}") from e
    (dest / "scene.xml").write_text(xml, encoding="utf-8")
    return {"items": placed, "physics_from": physics_from, "notes": notes}


def _hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Convex hull, counter-clockwise (Andrew's monotone chain)."""
    points = sorted(set(points))
    if len(points) < 3:
        return points

    def turn(o, a, b) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    def half(sequence) -> list[tuple[float, float]]:
        chain: list[tuple[float, float]] = []
        for p in sequence:
            while len(chain) >= 2 and turn(chain[-2], chain[-1], p) <= 1e-12:
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return half(points) + half(reversed(points))


def footprint(path: Path) -> dict | None:
    """A model seen from above, as ``compose`` would drop it in: ``{"outline", "height"}``.

    ``outline`` is the convex outline ``[[x, y], ...]`` of its geoms in the pose its file
    starts in, in the file's own frame, without its floor. ``height`` is its highest point.
    None when the model cannot be read or has nothing but a floor. Each geom counts by its
    bounding box, so the outline of a mesh is that of the box around it.
    """
    try:
        spec = _load(Path(path), f"Model '{Path(path).name}'")
        _strip_surroundings(spec)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = spec.compile()
    except (SceneError, ValueError, OSError):
        return None
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)

    points: list[tuple[float, float]] = []
    top = 0.0
    for g in range(model.ngeom):
        if model.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE:
            continue
        centre, half = model.geom_aabb[g, :3], model.geom_aabb[g, 3:]
        rotation = data.geom_xmat[g].reshape(3, 3)
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    corner = data.geom_xpos[g] + rotation @ (centre + half * (sx, sy, sz))
                    points.append((round(float(corner[0]), 3), round(float(corner[1]), 3)))
                    top = max(top, float(corner[2]))
    outline = _hull(points)
    if len(outline) < 3:
        return None
    return {"outline": [list(p) for p in outline], "height": round(top, 3)}
