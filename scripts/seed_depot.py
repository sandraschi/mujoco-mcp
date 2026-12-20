"""Seed the mujoco-mcp model depot with the starter models the README promises.

Run from repo root with the project venv:
    .venv\\Scripts\\python.exe scripts\\seed_depot.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mujoco_mcp.server import MODEL_DIR, _register_model

GYM_RAW = "https://raw.githubusercontent.com/Farama-Foundation/Gymnasium/main/gymnasium/envs/mujoco/assets"

DOWNLOAD = {
    "cartpole": f"{GYM_RAW}/inverted_pendulum.xml",
    "hopper": f"{GYM_RAW}/hopper.xml",
    "walker": f"{GYM_RAW}/walker2d.xml",
    "ant": f"{GYM_RAW}/ant.xml",
    "humanoid": f"{GYM_RAW}/humanoid.xml",
    "unitree_h1": "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/main/unitree_h1/scene.xml",
    "unitree_go2": "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/main/unitree_go2/scene.xml",
}

HANDWRITTEN = {
    "pendulum": """<mujoco model="pendulum">
  <option timestep="0.002" gravity="0 0 -9.81"/>
  <worldbody>
    <light pos="0 0 3" dir="0 0 -1"/>
    <geom type="plane" size="2 2 0.1" rgba="0.85 0.85 0.85 1"/>
    <body pos="0 0 1.2">
      <joint name="hinge" type="hinge" axis="0 1 0" damping="0.05"/>
      <geom type="capsule" size="0.04" fromto="0 0 0 0 0 -0.6" rgba="0.2 0.4 0.8 1"/>
      <body pos="0 0 -0.6">
        <geom type="sphere" size="0.08" mass="1.0" rgba="0.8 0.3 0.2 1"/>
      </body>
    </body>
  </worldbody>
  <actuator>
    <motor name="hinge_motor" joint="hinge" gear="1" ctrlrange="-3 3"/>
  </actuator>
</mujoco>
""",
    "double_pendulum": """<mujoco model="double_pendulum">
  <option timestep="0.002" gravity="0 0 -9.81"/>
  <worldbody>
    <light pos="0 0 3" dir="0 0 -1"/>
    <geom type="plane" size="2 2 0.1" rgba="0.85 0.85 0.85 1"/>
    <body pos="0 0 1.5">
      <joint name="hinge1" type="hinge" axis="0 1 0" damping="0.02"/>
      <geom type="capsule" size="0.035" fromto="0 0 0 0 0 -0.5" rgba="0.2 0.4 0.8 1"/>
      <body pos="0 0 -0.5">
        <joint name="hinge2" type="hinge" axis="0 1 0" damping="0.02"/>
        <geom type="capsule" size="0.03" fromto="0 0 0 0 0 -0.5" rgba="0.3 0.7 0.3 1"/>
        <body pos="0 0 -0.5">
          <geom type="sphere" size="0.06" mass="0.5" rgba="0.8 0.3 0.2 1"/>
        </body>
      </body>
    </body>
  </worldbody>
  <actuator>
    <motor name="hinge1_motor" joint="hinge1" gear="1" ctrlrange="-3 3"/>
    <motor name="hinge2_motor" joint="hinge2" gear="1" ctrlrange="-3 3"/>
  </actuator>
</mujoco>
""",
}


def main() -> None:
    ok, failed = [], []
    sources = dict(DOWNLOAD)
    for name, xml in HANDWRITTEN.items():
        src = MODEL_DIR / ".seed" / f"{name}.xml"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text(xml, encoding="utf-8")
        sources[name] = str(src)

    # _register_model fetches includes and meshes and compiles each model before registering.
    for name, uri in sources.items():
        result = _register_model(uri, name)
        if result.get("success"):
            ok.append(name)
        else:
            failed.append((name, result.get("error")))

    print(f"seeded: {ok}")
    if failed:
        print(f"FAILED: {failed}")
        sys.exit(1)


if __name__ == "__main__":
    main()
