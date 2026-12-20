# mujoco-mcp — TODO

All previously-listed items completed as of 2026-07-04. Defect pass and MuJoCo 4.x bump done 2026-12-20 (see CHANGELOG). Remaining stretch goals:

## Future Ideas

- [ ] **Nightly CI** — scheduled runs to catch regressions from dependency updates
- [ ] **`ty` in CI** — Astral type checker, add as dev dep with `continue-on-error: true` until clean
- [ ] **Windows arm64 NSIS build** — target for Surface Pro / ARM laptops
- [ ] **Scene composition** — props depot and `spawn_object` / `attach_robot` via `MjSpec`
- [ ] **Sim control** — reset, pause, single-step, keyframes, set qpos, external forces, contact list
- [ ] **`stop_sim` across restarts** — find runners by job folder, not only the in-memory table
- [ ] **Top-down view** — orthographic camera with robot poses and trails
- [ ] **FastMCP 4** — still pinned `<4`
- [ ] **Sim recording/replay** — record state trace for offline analysis
- [ ] **Multi-sim orchestration** — coordinate multiple sim jobs from one agentic workflow
