# Changelog

## Unreleased

- bclibc submodule: pinned to `6d62dbd` (tiny_bclibc 2.2.1-134). From it: adaptive stop events end within one small step
  (bclibc #64); the raw `mach` of `integrate_at` is the speed of sound in ft/s as in the full core, and the MACH-flag row where
  ground speed equals the speed of sound is found (#65); the rows of one step come out time-ordered with flags ALL (#66); the
  ZERO_DOWN root at the end of a truncated step is kept, and `find_apex` returns status 5 (INVALID_ARG) for a barrel
  elevation <= 0 instead of an OK row at distance 0 (#67).
- New: `find_zero_angle_ridder(shot, dist_ft)` and `find_zero_point_ridder(shot, dist_ft)`, the plain-Ridder zero searches
  (no Newton step; a target beyond the maximum range is an error, status 2) with the same return values as `find_zero_angle`
  and `zero_point`. They wrap the module's new `tbw_find_zero_angle_ridder` / `tbw_find_zero_point_ridder` exports.
- Changed: `find_apex` raises `ValueError` (`find_apex rc=5: ...`) for a shot with barrel elevation <= 0.
- tests/test_convergence.py: the two strict-xfail findings (`adaptive-stop-overshoot`, `raw-mach-with-wind`), the raw `mach`
  adaptation and the sort of rows by time are gone; the order of the rows is asserted instead. The plain-Ridder zero ops are
  now compared (209 supported cases, 0 xfail); only the lofted zero cases and the five other integrators stay skipped.
