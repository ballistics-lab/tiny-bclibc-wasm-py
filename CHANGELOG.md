# Changelog

## Unreleased

- py-ballisticcalc submodule: moved to master `784d26d` (from `d57d7c7`), and `tiny_bclibc.pybc` follows its spec (its suite on
  `tiny_bclibc_wasm+tsitouras-dp`, wasmtime and node: 920 passed, 227 skipped, 0 failed; before: 846 / 216 / 85):
  - `find_zero_angle` / `find_zero_point` fall back to py-ballisticcalc's own solver when the module cannot solve (a target
    closer than ~2x the sight height: the module answers rc=1 "Zero-angle fast path did not evaluate a trajectory point", which
    the spec solves geometrically; a negative distance: rc=3 "no bracket", where the spec raises `ZeroFindingError`), as
    `zero_angle` already did. `find_zero_point` of a close target raises `SolverRuntimeError`, as the spec's does.
  - `lofted=True` raises `NotImplementedError` (the module has no lofted search; before, it silently returned the low zero).
  - The engines accept `relative_tolerance` / `absolute_tolerance`, the config keys of py-ballisticcalc's adaptive engines
    (validated alike, readable as attributes). ADVISORY only: the module's step controller has rtol = atol = 1e-6 fixed, so other
    values are logged (warning) and have no effect.

- bclibc submodule: moved to `8b49e3f` (#68). `integrate` / `integrate_ex` / `integrate_stream` now emit the terminal row of a
  flight stopped by a limit (minimum velocity, maximum drop, minimum altitude) natively, flag NONE, as the C++ trajectory filter
  does at its finalize, and always record the start row (before, with neither a range step nor a time step requested it was
  dropped). `Trajectory.total` counts the terminal row; `Trajectory.final` is unchanged.
- `tiny_bclibc.pybc`: no more `_maybe_finalize` (appending the terminal row from `final`) and no more stable sort of the
  rows by time: the module emits both. Verified: py-ballisticcalc's suite on `tiny_bclibc_wasm+tsitouras-dp` is unchanged
  (385 passed, 34 skipped), and neither piece of code ever fired on it.
- tests/test_convergence.py: the terminal row built from `integrate_ex().final` (and the partial-row comparison it needed) is
  gone; `steep_down_45` and `min_velocity_stop` pass with their 6 and 10 rows at the fixture's tolerances. tests/test_api.py:
  new checks for the always-present start row and the native terminal row (not doubled, counted in `total`).

- bclibc submodule: pinned to `6d62dbd` (tiny_bclibc 2.2.1-134). From it: adaptive stop events end within one small step
  (bclibc #64); the raw `mach` of `integrate_at` is the speed of sound in ft/s as in the full core, and the MACH-flag row where
  ground speed equals the speed of sound is found (#65); the rows of one step come out time-ordered with flags ALL (#66); the
  ZERO_DOWN root at the end of a truncated step is kept, and `find_apex` returns status 5 (INVALID_ARG) for a barrel
  elevation <= 0 instead of an OK row at distance 0 (#67).
- New: `find_zero_angle_ridder(shot, dist_ft)` and `zero_point_ridder(shot, dist_ft)`, the plain-Ridder zero searches
  (no Newton step; a target beyond the maximum range is an error, status 2) with the same return values as `find_zero_angle`
  and `zero_point`. The names mirror micropython-bclibc (`find_zero_angle_ridder`, `zero_point_ridder`). They wrap the module's new `tbw_find_zero_angle_ridder` / `tbw_find_zero_point_ridder` exports.
- Changed: `find_apex` raises `ValueError` (`find_apex rc=5: ...`) for a shot with barrel elevation <= 0.
- tests/test_convergence.py: the two strict-xfail findings (`adaptive-stop-overshoot`, `raw-mach-with-wind`), the raw `mach`
  adaptation and the sort of rows by time are gone; the order of the rows is asserted instead. The plain-Ridder zero ops are
  now compared (209 supported cases, 0 xfail); only the lofted zero cases and the five other integrators stay skipped.
