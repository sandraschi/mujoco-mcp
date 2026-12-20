"""run_population must give each job its own parameters and let the jobs finish.

Before 2026-12-20 sweep.json was written and never read: every variant ran identical physics,
only the first job got any parameters at all, and no job ever completed on its own.
"""

from __future__ import annotations

import json
import time

import pytest

mujoco = pytest.importorskip("mujoco")

import mujoco_mcp.server as srv  # noqa: E402

PENDULUM = """<mujoco><option timestep="0.002"/><worldbody><body pos="0 0 1">
<joint name="hinge" type="hinge" axis="0 1 0"/>
<geom type="capsule" size="0.04" fromto="0 0 0 0.6 0 0"/></body></worldbody></mujoco>"""


@pytest.fixture
def depot(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(srv, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(srv, "DEPOT_FILE", tmp_path / "models" / ".depot" / "registry.json")
    srv.DEPOT_FILE.parent.mkdir(parents=True)
    (tmp_path / "jobs").mkdir()
    src = tmp_path / "pendulum.xml"
    src.write_text(PENDULUM)
    assert srv.load_model(uri=str(src), name="pendulum")["success"]
    return tmp_path


def test_one_sweep_with_several_values_gives_one_variant_per_value():
    sweeps = [{"param": "gravity", "values": [-9.81, -5.0, -1.0]}]
    assert srv._expand_sweeps(sweeps) == [{"gravity": -9.81}, {"gravity": -5.0}, {"gravity": -1.0}]


def test_webapp_shape_of_one_entry_per_value_gives_the_same_variants():
    sweeps = [{"param": "gravity", "values": [-9.81]}, {"param": "gravity", "values": [-1.0]}]
    assert srv._expand_sweeps(sweeps) == [{"gravity": -9.81}, {"gravity": -1.0}]


def test_two_parameters_are_crossed():
    sweeps = [{"param": "gravity", "values": [-9.81, -1.0]}, {"param": "damping", "values": [0, 1]}]
    assert srv._expand_sweeps(sweeps) == [
        {"gravity": -9.81, "damping": 0},
        {"gravity": -9.81, "damping": 1},
        {"gravity": -1.0, "damping": 0},
        {"gravity": -1.0, "damping": 1},
    ]


def test_no_sweeps_means_one_default_variant():
    assert srv._expand_sweeps([]) == [{}]


def test_population_jobs_finish_with_results_that_differ_by_parameter(depot):
    launched = srv.run_population(
        model_name="pendulum",
        param_sweeps=[{"param": "gravity", "values": [-9.81, -1.62]}],
        count=5,
        duration=0.5,
    )
    assert launched["success"] and launched["count"] == 2
    assert [j["params"] for j in launched["jobs"]] == [{"gravity": -9.81}, {"gravity": -1.62}]

    ids = [j["job_id"] for j in launched["jobs"]]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        results = srv.population_results(job_ids=ids)
        if results["completed"] == 2:
            break
        time.sleep(0.2)

    assert results["completed"] == 2 and results["failed"] == 0
    by_gravity = {r["params"]["gravity"]: r["final_state"]["qpos"][0] for r in results["results"]}
    assert abs(by_gravity[-9.81]) > abs(by_gravity[-1.62]) * 2


def test_population_refuses_an_unknown_parameter_before_launching(depot):
    result = srv.run_population(
        model_name="pendulum", param_sweeps=[{"param": "wind_speed", "values": [1, 2]}]
    )

    assert result["success"] is False and "wind_speed" in result["error"]
    assert list((depot / "jobs").iterdir()) == []


def test_count_caps_the_number_of_variants(depot):
    launched = srv.run_population(
        model_name="pendulum",
        param_sweeps=[{"param": "gravity", "values": [-1, -2, -3, -4]}],
        count=2,
        duration=0.1,
    )
    assert launched["count"] == 2 and launched["variants_total"] == 4


def test_crashed_population_job_is_reported_as_crashed_not_completed(depot):
    job = depot / "jobs" / "pop_x"
    job.mkdir()
    (job / "error.txt").write_text("boom")
    (job / "completed.txt").write_text("completed at step 0")  # the runner's finally block
    (job / "state.json").write_text(json.dumps({"qpos": [0]}))

    results = srv.population_results(job_ids=["pop_x"])

    assert results["failed"] == 1 and results["completed"] == 0


def test_every_parameter_the_server_accepts_is_one_the_runner_applies():
    from mujoco_mcp._sim_runner import apply_sweep

    model = mujoco.MjModel.from_xml_string(PENDULUM)
    vectors = {"wind": [1, 0, 0]}
    for param in srv.SWEEP_PARAMS:
        apply_sweep(model, {param: vectors.get(param, 0.5)})
