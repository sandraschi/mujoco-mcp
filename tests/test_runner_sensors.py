"""Regression: models with sensors crashed the sim runner on its first state write.

`_state_dict` read `data.sensor_adr`, which does not exist (sensor_adr and sensor_dim live on
MjModel). Found 2026-12-07 when robotcraft started the Saschibot MJCF, which has sensors.
"""

from __future__ import annotations

import pytest

mujoco = pytest.importorskip("mujoco")

from mujoco_mcp._sim_runner import _state_dict  # noqa: E402

MJCF_WITH_SENSORS = """
<mujoco>
  <worldbody>
    <body name="arm" pos="0 0 0.5">
      <joint name="hinge" type="hinge" axis="0 1 0"/>
      <geom type="capsule" size="0.02" fromto="0 0 0 0.3 0 0" mass="0.5"/>
      <site name="tip" pos="0.3 0 0"/>
    </body>
  </worldbody>
  <actuator>
    <motor name="m" joint="hinge"/>
  </actuator>
  <sensor>
    <jointpos name="hinge_pos" joint="hinge"/>
    <framepos name="tip_pos" objtype="site" objname="tip"/>
  </sensor>
</mujoco>
"""


def test_state_dict_reads_sensors_from_the_model():
    model = mujoco.MjModel.from_xml_string(MJCF_WITH_SENSORS)
    data = mujoco.MjData(model)
    data.qpos[0] = 0.25
    mujoco.mj_forward(model, data)
    sensor_map = {model.sensor(i).name: i for i in range(model.nsensor)}

    state = _state_dict(model, data, 0, {"m": 0}, sensor_map)

    assert state["sensor_readings"]["hinge_pos"] == pytest.approx([0.25])
    assert len(state["sensor_readings"]["tip_pos"]) == 3
    assert state["qpos"] == pytest.approx([0.25])
