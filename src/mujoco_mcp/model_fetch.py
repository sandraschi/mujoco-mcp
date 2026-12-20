"""Bring a model into the depot whole: the top-level file, what it includes, and its assets.

A model lands in ``<model_dir>/<name>/`` under its original file names, so relative includes
and mesh paths keep working and a depot name can never collide with an included file. It is
compiled before it is registered; a model that does not compile is not kept.
"""

from __future__ import annotations

import posixpath
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
_REMOTE = ("http://", "https://")
_MAX_FILES = 2000
# asset element -> compiler attribute that names its directory
_ASSET_DIRS = {"mesh": "meshdir", "hfield": "meshdir", "skin": "meshdir", "texture": "texturedir"}


class ModelFetchError(Exception):
    """The model could not be fetched, or it does not compile."""


def safe_model_name(name: str) -> str:
    """A depot name is one path component: letters, digits, ``_``, ``-``, ``.``."""
    if not isinstance(name, str) or not _NAME_RE.match(name) or name.endswith("."):
        raise ModelFetchError(
            f"Invalid model name {name!r}: use letters, digits, '_', '-', '.' (max 80, "
            "starting with a letter or digit)"
        )
    return name


def _http_get(url: str) -> bytes:
    import httpx

    resp = httpx.get(url, follow_redirects=True, timeout=60)
    resp.raise_for_status()
    return resp.content


def _inside(rel: str) -> str:
    """Normalise a path relative to the model folder; refuse one that leaves it."""
    rel = rel.replace("\\", "/")
    norm = posixpath.normpath(rel)
    if posixpath.isabs(norm) or norm == ".." or norm.startswith("../") or ":" in norm:
        raise ModelFetchError(f"Model references a file outside its own folder: {rel}")
    return norm


def _is_absolute(path: str) -> bool:
    path = path.replace("\\", "/")
    return path.startswith("/") or bool(re.match(r"^[A-Za-z]:/", path))


def _references(xml_bytes: bytes, here: str) -> tuple[list[str], list[tuple[str, str]], dict]:
    """Return (includes, [(asset tag, file)], compiler dirs) of one XML file."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ModelFetchError(f"{here} is not valid XML: {e}") from e
    includes = [el.get("file", "") for el in root.iter("include") if el.get("file")]
    dirs = {}
    for comp in root.iter("compiler"):
        for key in ("assetdir", "meshdir", "texturedir"):
            if comp.get(key) is not None:
                dirs[key] = comp.get(key)
    assets = []
    for tag in (*_ASSET_DIRS, "model"):
        for el in root.iter(tag):
            for attr, value in el.attrib.items():
                if attr.startswith("file") and value:
                    assets.append((tag, value))
    return includes, assets, dirs


def _xml_metadata(paths: list[Path]) -> dict:
    """Counts read from the XML, for when MuJoCo is not installed to compile the model."""
    joints = bodies = actuators = 0
    for path in paths:
        root = ET.parse(path).getroot()
        joints += sum(1 for _ in root.iter("joint")) + sum(1 for _ in root.iter("freejoint"))
        bodies += sum(1 for _ in root.iter("body"))
        actuators += sum(len(act) for act in root.iter("actuator"))
    return {"joint_count": joints, "body_count": bodies, "actuator_count": actuators}


def _compile(main: Path) -> dict | None:
    """Compile with MuJoCo and return its counts; None when MuJoCo is not installed."""
    try:
        import mujoco
    except ImportError:
        return None
    try:
        model = mujoco.MjModel.from_xml_path(str(main))
    except Exception as e:  # noqa: BLE001 - any compile failure rejects the model
        raise ModelFetchError(f"Model does not compile: {str(e).strip()}") from e
    return {
        "joint_count": int(model.njnt),
        "body_count": int(model.nbody) - 1,  # without the world body
        "actuator_count": int(model.nu),
    }


def fetch_model(
    uri: str,
    name: str,
    model_dir: Path,
    http_get: Callable[[str], bytes] | None = None,
) -> dict:
    """Fetch ``uri`` and everything it references into ``model_dir/name`` and compile it.

    Returns ``{"path", "files", "metadata", "validated"}``. Raises :class:`ModelFetchError`
    and leaves any previous model of that name untouched when anything is missing or the model
    does not compile.
    """
    name = safe_model_name(name)
    model_dir = Path(model_dir)

    if uri.startswith(_REMOTE):
        base, _, main = uri.rpartition("/")
        get = http_get or _http_get
        remote = True

        def read(rel: str) -> bytes:
            return get(f"{base}/{rel}")
    else:
        src = Path(uri)
        if not src.is_file():
            raise ModelFetchError(f"File not found: {uri}")
        main = src.name
        remote = False

        def read(rel: str) -> bytes:
            return (src.parent / rel).read_bytes()

    main = _inside(main)
    stage = model_dir / f".staging-{name}-{uuid.uuid4().hex[:8]}"
    stage.mkdir(parents=True)
    try:
        files: dict[str, bytes] = {}

        def pull(candidates: list[str], wanted: str) -> str:
            last: Exception | None = None
            for rel in candidates:
                if rel in files:
                    return rel
                try:
                    data = read(rel)
                except Exception as e:  # noqa: BLE001 - try the next candidate location
                    last = e
                    continue
                if len(files) >= _MAX_FILES:
                    raise ModelFetchError(f"Model references more than {_MAX_FILES} files")
                files[rel] = data
                dest = stage / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                return rel
            raise ModelFetchError(f"Could not fetch {wanted!r} referenced by the model: {last}")

        pull([main], main)
        queue = [main]
        assets: list[tuple[str, str]] = []
        dirs: dict[str, str] = {}
        seen = {main}
        while queue:
            current = queue.pop()
            includes, found, found_dirs = _references(files[current], current)
            assets += found
            dirs.update(found_dirs)
            here = posixpath.dirname(current)
            for inc in includes:
                # Relative to the including file first, then to the top-level file.
                options = list(dict.fromkeys([_inside(posixpath.join(here, inc)), _inside(inc)]))
                rel = pull(options, inc)
                if rel not in seen:
                    seen.add(rel)
                    queue.append(rel)
        for tag, ref in assets:
            asset_dir = dirs.get(_ASSET_DIRS.get(tag, ""), dirs.get("assetdir", ""))
            if not remote and (_is_absolute(asset_dir) or _is_absolute(ref)):
                continue  # a local model's absolute asset path stays valid where it is
            pull([_inside(posixpath.join(asset_dir, ref))], ref)

        compiled = _compile(stage / main)
        metadata = compiled or _xml_metadata([stage / rel for rel in seen])

        dest = model_dir / name
        old = model_dir / f".old-{name}-{uuid.uuid4().hex[:8]}"
        if dest.exists():
            dest.rename(old)
        stage.rename(dest)
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise

    return {
        "path": str((dest / main).resolve()),
        "files": sorted(files),
        "metadata": metadata,
        "validated": compiled is not None,
    }
