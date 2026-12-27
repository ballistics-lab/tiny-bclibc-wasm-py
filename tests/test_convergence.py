"""Convergence of tiny_bclibc (as WebAssembly) with the Python spec.

The fixture ``convergence.json`` (bclibc ``tests/convergence/``, README there) holds shots and, for every integration
method and operation, the numbers the pure-Python engines of py_ballisticcalc produce, with the tolerance each must meet.
This test runs the cases through this package's own API (``tiny_bclibc.Shot``/``Request``/``integrate``/...), built from
the fixture's raw units with the conversions below (no py_ballisticcalc, no code shared with the other consumers), and
compares the numbers.  A case that fails is a disagreement between tiny_bclibc and the spec: do not loosen the tolerance
to hide it, report it.

tiny_bclibc is a SUBSET of the full bclibc core, so not every case of the fixture can be run.  What is supported is an
explicit, asserted matrix (``SUPPORTED_METHODS``, ``SUPPORTED_OPS``, ``CONFIG_KEYS``, ``test_support_matrix``): every
other combination is a skip that names its reason, never a silent pass.

Where the fixture is looked for: ``$TINY_BCLIBC_CONVERGENCE_DIR`` (a directory with ``convergence.json``), else the
bclibc submodule (``<repo>/bclibc/tests/convergence``).  A missing fixture skips the tests, with the reason; with ``CI``
set it fails them instead, so that the check can never be skipped silently there.

The precision is the double build (``tiny_bclibc_dp.wasm``): the fixture's tolerances apply unchanged.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest

import tiny_bclibc as bc

ENV_DIR = "TINY_BCLIBC_CONVERGENCE_DIR"
FIXTURE_NAME = "convergence.json"
SUPPORTED_SCHEMA = 1

REPO = Path(__file__).resolve().parent.parent


def fixture_dir() -> Path | None:
    """The directory with convergence.json, or None."""
    override = os.environ.get(ENV_DIR)
    if override:
        return Path(override)
    sub = REPO / "bclibc" / "tests" / "convergence"
    return sub if (sub / FIXTURE_NAME).exists() else None


def _load():
    directory = fixture_dir()
    if directory is None:
        return None, f"no {FIXTURE_NAME}: set {ENV_DIR} or init the bclibc submodule (tests/convergence)"
    path = directory / FIXTURE_NAME
    if not path.exists():
        return None, f"{path} does not exist"
    doc = json.loads(path.read_text())
    if doc["meta"]["schema_version"] != SUPPORTED_SCHEMA:
        raise AssertionError(
            f"convergence.json schema {doc['meta']['schema_version']}, this test reads {SUPPORTED_SCHEMA}"
        )
    return doc, ""


DOC, MISSING_REASON = _load()
IN_CI = os.environ.get("CI", "").lower() in ("1", "true", "yes")

CASES = DOC["cases"] if DOC else []
SHOTS = {s["id"]: s for s in DOC["shots"]} if DOC else {}

# --------------------------------------------------------------------------------------------------------------------
# What tiny_bclibc supports (the asserted matrix)
# --------------------------------------------------------------------------------------------------------------------

_NO_INTEGRATOR = (
    "tiny_bclibc has no {name} integrator: every entry point (integrate, zero, apex, max range, integrate_at) runs "
    "its one Tsitouras 5(4) adaptive core (tiny_bclibc__run_tsitouras)"
)

#: method -> None (supported) or the reason it is skipped.
METHODS: dict[str, str | None] = {
    "euler": _NO_INTEGRATOR.format(name="Euler"),
    "rk4": _NO_INTEGRATOR.format(name="fixed-step RK4"),
    "verlet": _NO_INTEGRATOR.format(name="velocity-Verlet"),
    "rkck": _NO_INTEGRATOR.format(name="Cash-Karp"),
    "dopri": _NO_INTEGRATOR.format(name="Dormand-Prince"),
    "tsitouras": None,
}

_NO_RIDDER_EXPORT = (
    "the C core has tiny_bclibc_{c}_ridder (plain Ridder, no Newton), but the wasm module (bclibc "
    "tiny_bclibc/wasm/tiny_bclibc_wasm.c) exports only the Newton-first tiny_bclibc_{c}, so this package cannot "
    "call it; there is no lofted mode either"
)

#: op -> None (supported) or the reason it is skipped.
OPS: dict[str, str | None] = {
    "integrate": None,
    "zero_angle": None,  # bc.find_zero_angle: Newton with Ridder fallback
    "zero_point": None,  # bc.zero_point: Newton with Ridder fallback, angle and terminal row
    "integrate_raw_at": None,  # bc.integrate_at
    "find_apex": None,
    "find_max_range": None,
    "find_zero_angle": _NO_RIDDER_EXPORT.format(c="find_zero_angle"),
    "find_zero_point": _NO_RIDDER_EXPORT.format(c="find_zero_point"),
}

#: Config overrides of the fixture's shots (core names) -> tiny Config() keyword.
CONFIG_KEYS = {
    "cGravityConstant": "gravity_constant",
    "cMinimumVelocity": "minimum_velocity",
}

#: The defaults of the spec's engines (py_ballisticcalc base_engine), which ``config: {}`` stands for.
SPEC_CONFIG = {
    "step_multiplier": 1.0,
    "zero_finding_accuracy": 0.000005,
    "minimum_velocity": 50.0,
    "maximum_drop": -10000.0,
    "max_iterations": 40,
    "gravity_constant": -9.80665 / 0.3048,
    "minimum_altitude": -1500.0,
}

#: The shot options the fixture exercises, and how this wrapper maps each (all supported; coriolis is excluded by the fixture).
SHOT_OPTIONS = (
    "G1/G7 and custom drag tables",
    "powder sensitivity",
    "twist (left-hand: negative)",
    "atmosphere (altitude, pressure, temperature, humidity, vacuum)",
    "multiple wind segments",
    "look angle",
    "relative angle (hold)",
    "cant",
    "config overrides cGravityConstant, cMinimumVelocity",
)

M = 0.3048  # metres per foot (exact)
INTERP_KEYS = {
    "time": bc.INTERP_TIME,
    "position.x": bc.INTERP_POS_X,
    "position.y": bc.INTERP_POS_Y,
    "position.z": bc.INTERP_POS_Z,
    "velocity.x": bc.INTERP_VEL_X,
    "velocity.y": bc.INTERP_VEL_Y,
    "velocity.z": bc.INTERP_VEL_Z,
}


def skip_reason(case: dict) -> str | None:
    """Why this case is not run, or None when it is."""
    return METHODS[case["method"]] or OPS[case["op"]]


# --------------------------------------------------------------------------------------------------------------------
# Shot spec (raw units) -> tiny_bclibc.Shot
# --------------------------------------------------------------------------------------------------------------------


def barrel_direction(look: float, cant: float, pitch: float) -> tuple[float, float]:
    """(elevation above the horizon, azimuth from the line-of-sight plane) of a barrel pitched by `pitch` in the sight
    plane canted by `cant`, with the look angle `look` (the exact canted-frame composition of the spec's Shot)."""
    if math.sin(cant) == 0.0:
        return look + pitch, 0.0
    x = math.cos(look) * math.cos(pitch) - math.sin(look) * math.sin(pitch) * math.cos(cant)
    y = math.sin(look) * math.cos(pitch) + math.cos(look) * math.sin(pitch) * math.cos(cant)
    z = math.sin(pitch) * math.sin(cant)
    return math.atan2(y, math.hypot(x, z)), math.atan2(z, x)


def build_shot(spec: dict) -> bc.ShotData:
    unknown = set(spec["config"]) - set(CONFIG_KEYS)
    assert not unknown, f"{spec['id']}: config overrides {sorted(unknown)} are not mapped to tiny_bclibc.Config"
    cfg = dict(SPEC_CONFIG)
    for key, value in spec["config"].items():
        cfg[CONFIG_KEYS[key]] = value

    b, w, a, p = spec["bullet"], spec["weapon"], spec["atmo"], spec["powder"]
    mv_mps = spec["muzzle_velocity_mps"]
    if p["use_sensitivity"]:
        mv_mps += mv_mps * p["temp_modifier_per_15c"] * (a["powder_temp_c"] - p["baseline_powder_temp_c"]) / 15.0

    drag_type = {"G1": bc.DRAG_G1, "G7": bc.DRAG_G7, "custom": bc.DRAG_CUSTOM}[b["drag_model"]]
    table = b["drag_table"] or []

    winds = sorted(spec["winds"], key=lambda x: math.inf if x["until_m"] is None else x["until_m"])
    pitch = math.radians(w["zero_elevation_deg"] + spec["relative_angle_deg"])
    look, cant = math.radians(spec["look_angle_deg"]), math.radians(spec["cant_deg"])
    elevation, azimuth = barrel_direction(look, cant, pitch)
    return bc.Shot(
        bc=b["bc"],
        weight_grain=b["weight_gr"],
        diameter_inch=b["diameter_in"],
        length_inch=b["length_in"],
        muzzle_velocity_fps=mv_mps / M,
        sight_height_ft=w["sight_height_in"] / 12.0,
        twist_inch=w["twist_in"],
        temp_c=a["temperature_c"],
        pressure_hpa=a["pressure_hpa"],
        altitude_ft=a["altitude_m"] / M,
        humidity=a["humidity_pct"] / 100.0,
        look_angle_rad=look,
        barrel_elevation_rad=elevation,
        barrel_azimuth_rad=azimuth,
        cant_angle_rad=cant,
        winds=[
            bc.Wind(
                velocity_fps=x["speed_mps"] / M,
                direction_from_rad=math.radians(x["direction_from_deg"]),
                until_distance_ft=math.inf if x["until_m"] is None else x["until_m"] / M,
            )
            for x in winds
        ],
        config=bc.Config(**cfg),
        drag_type=drag_type,
        drag_mach=[m for m, _ in table] or None,
        drag_cd=[cd for _, cd in table] or None,
    )


# --------------------------------------------------------------------------------------------------------------------
# Results -> the fixture's expected structure
# --------------------------------------------------------------------------------------------------------------------


def _row(r) -> dict:
    return {
        "time": r[bc.T_TIME],
        "distance": r[bc.T_DISTANCE],
        "height": r[bc.T_HEIGHT],
        "slant_height": r[bc.T_SLANT_HEIGHT],
        "drop_angle": r[bc.T_DROP_ANGLE],
        "windage": r[bc.T_WINDAGE],
        "windage_angle": r[bc.T_WINDAGE_ANGLE],
        "slant_distance": r[bc.T_SLANT_DISTANCE],
        "angle": r[bc.T_ANGLE],
        "velocity": r[bc.T_VELOCITY],
        "mach": r[bc.T_MACH],
        "energy": r[bc.T_ENERGY],
        "density_ratio": r[bc.T_DENSITY_RATIO],
        "drag": r[bc.T_DRAG],
        "flag": int(r[bc.T_FLAG]),
    }


class Partial(dict):
    """A result row with only some fields (the terminal row of a flight stopped early): ``compare`` checks just these."""


#: tiny_bclibc's TERM_NO_TERMINATE and TERM_TARGET_RANGE_REACHED: the flight ended by reaching the requested range.
_REACHED_RANGE = (0, 1)


def _terminal(final) -> Partial:
    """The terminal row of a flight that stopped before its range limit, from the exact final raw state.

    The spec (and bclibc's C++ trajectory filter) closes such a flight with one more row (flag NONE) at the stop; tiny's
    ``integrate`` returns only the rows the filter emitted and gives the final state apart (``integrate_ex``), and turning
    it into a full row is the caller's job (``tiny_bclibc.pybc._maybe_finalize`` does it with py_ballisticcalc). Here the
    fields of that row that follow from the raw state alone are compared.
    """
    t, px, py, pz, vx, vy, vz, _mach = final
    return Partial(time=t, distance=px, height=py, windage=pz, velocity=math.sqrt(vx * vx + vy * vy + vz * vz), flag=0)


def _raw(r) -> dict:
    """The raw state of integrate_at.  Its ``mach`` is tiny_bclibc's Mach number (the speed relative to the air over the
    speed of sound), whereas the core's ``BaseTrajData.mach`` (the fixture's ``raw.mach``) is the speed of sound in ft/s;
    ``check_case`` compares it with the fixture's row ``mach`` of the same case instead."""
    t, px, py, pz, vx, vy, vz, mach = r
    return {"time": t, "position": [px, py, pz], "velocity": [vx, vy, vz], "mach": mach}


def run_case(shot: bc.ShotData, case: dict) -> dict:
    """Run the operation of `case` through tiny_bclibc; the result has the shape of ``case["expected"]``."""
    op, p = case["op"], case["params"]
    if op == "integrate":
        traj = bc.integrate_ex(
            shot,
            bc.Request(
                range_limit_ft=p["max_range_m"] / M,
                range_step_ft=p["step_m"] / M,
                time_step=p["time_step_s"],
                filter_flags=p["flags"],
            ),
        )
        # the module emits rows per integration interval (a zero or apex row can come after the next range row, and a
        # tied time keeps the emission order); the spec's order is by time: a stable sort, as pybc does
        rows = [_row(r) for r in sorted(traj.rows, key=lambda r: r[bc.T_TIME])]
        if traj.reason not in _REACHED_RANGE and (not rows or rows[-1]["time"] < traj.final[0]):
            rows.append(_terminal(traj.final))
        return {"rows": rows}
    if op == "find_apex":
        return {"row": _row(bc.find_apex(shot))}
    if op == "find_max_range":
        lo, hi = p["angle_bracket_deg"]
        dist, ang = bc.find_max_range(shot, lo, hi)
        return {"max_range": dist, "max_range_angle": ang}
    if op == "zero_angle":
        return {"zero_angle": bc.find_zero_angle(shot, p["distance_m"] / M)}
    if op == "zero_point":
        angle, row = bc.zero_point(shot, p["distance_m"] / M)
        return {"zero_angle": angle, "row": _row(row)}
    if op == "integrate_raw_at":
        raw, row = bc.integrate_at(shot, INTERP_KEYS[p["key"]], p["value"])
        return {"raw": _raw(raw), "row": _row(row)}
    raise AssertionError(f"unsupported operation {op!r} reached run_case")


# --------------------------------------------------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------------------------------------------------

# raw.mach is tiny's Mach number (see _raw), so it is held to the tolerance of a Mach number, not of a speed
_RAW_KINDS = {"time": "raw_time", "position": "raw_position", "velocity": "raw_velocity", "mach": "mach"}


def compare(actual, expected, path: str, doc: dict, tol: dict, out: list) -> None:
    """Append (path, actual, expected, error, allowed) for every number outside its tolerance (flags and counts exactly):
    ``|a - e| <= abs + rel * |e|``."""
    if isinstance(expected, dict):
        if isinstance(actual, Partial):
            assert set(actual) <= set(expected), f"{path}: fields {sorted(actual)} not in {sorted(expected)}"
            expected = {k: expected[k] for k in actual}
        else:
            assert set(actual) == set(expected), f"{path}: fields {sorted(actual)} != {sorted(expected)}"
        for key, value in expected.items():
            compare(actual[key], value, f"{path}.{key}", doc, tol, out)
        return
    if isinstance(expected, list):
        if len(actual) != len(expected):
            out.append((f"{path} (length)", len(actual), len(expected), math.inf, 0.0))
            return
        for i, (a, e) in enumerate(zip(actual, expected)):
            compare(a, e, f"{path}[{i}]", doc, tol, out)
        return
    field = path.rsplit(".", 1)[-1].split("[")[0]
    if field == "flag":
        if actual != expected:
            out.append((path, actual, expected, math.inf, 0.0))
        return
    parent = path.split(".")
    kind_key = field
    if ".raw." in path or path.startswith("raw."):
        kind_key = _RAW_KINDS[parent[parent.index("raw") + 1].split("[")[0]]
    t = tol[doc["field_kinds"][kind_key]]
    allowed = t["abs"] + t["rel"] * abs(expected)
    error = abs(actual - expected)
    if not (error <= allowed):  # also catches NaN
        out.append((path, actual, expected, error, allowed))


def check_case(doc: dict | None, case: dict, shots: dict) -> list:
    assert doc is not None
    actual = run_case(build_shot(shots[case["shot"]]), case)
    expected = case["expected"]
    if case["op"] == "integrate_raw_at":
        # tiny's raw mach is the Mach number; the spec's counterpart is the Mach number of the row at the same state
        expected = {**expected, "raw": {**expected["raw"], "mach": expected["row"]["mach"]}}
    out: list = []
    compare(actual, expected, "", doc, doc["tolerances"][case["tolerance"]], out)
    return out


# --------------------------------------------------------------------------------------------------------------------
# Known disagreements with the spec (findings)
# --------------------------------------------------------------------------------------------------------------------
#
# A mismatch that belongs to a finding below does not fail ``test_convergence``; it is asserted, case by case, by
# ``test_known_disagreement``, which is a STRICT xfail: while the core still disagrees it is reported as xfailed, and as
# soon as the core agrees with the spec it fails ("XPASS(strict)") so that the entry is removed. Nothing is hidden by a
# looser tolerance. To see them as plain failures, empty FINDINGS.


class Finding(NamedTuple):
    id: str
    reason: str
    applies: Callable[[dict], bool]  # the case is affected
    covers: Callable[[str, dict], bool]  # this mismatch path of the case belongs to the finding


# Against bclibc ab68dd7 the one open finding is ``adaptive-stop-overshoot``: tiny_bclibc has the core's behaviour (its
# Tsitouras core is the same algorithm): the numbers match the ones the fixture README gives for the C++ engines.
FINDINGS: list[Finding] = [
    Finding(
        "adaptive-stop-overshoot",
        "a flight that ends on cMinimumAltitude or cMinimumVelocity is carried by the adaptive engine to the end of the "
        "last accepted (large) step, where the spec stops within one small step of the limit: the last row is off by "
        "~10 % in a steep downhill shot, and one more range row is emitted past the speed limit",
        lambda c: (
            c["op"] == "integrate"
            and c["shot"] in ("steep_down_45", "min_velocity_stop")
            and c["tolerance"] == "adaptive"
        ),
        lambda path, c: path.startswith(".rows"),
    ),
    Finding(
        "raw-mach-with-wind",
        "the raw Mach number of integrate_at is derived from the ground speed over a speed of sound backed out of the "
        "endpoints' wind-relative Mach (engine.h tiny_bclibc__hermite_at_time: speed_a / a->mach, while step_end.mach = "
        "|vr| * inv_mach is relative to the air), so with a wind it is off by 0.4-1.1 %; the row built from the same "
        "state (its own Mach) is right, and the core's raw value is the speed of sound, which has no such error",
        lambda c: (
            c["id"]
            in (
                "rifle223_g1_short/tsitouras/integrate_raw_at:position.x=984.25",
                "multi_wind/tsitouras/integrate_raw_at:position.x=2625",
            )
        ),
        lambda path, c: path == ".raw.mach",
    ),
]


def split_mismatches(case: dict, bad: list) -> tuple[list, dict[str, list]]:
    """The mismatches that no finding explains, and those each finding explains."""
    unexplained, explained = [], {}
    for item in bad:
        for f in FINDINGS:
            if f.applies(case) and f.covers(item[0], case):
                explained.setdefault(f.id, []).append(item)
                break
        else:
            unexplained.append(item)
    return unexplained, explained


def describe(case: dict, bad: list) -> str:
    bad = sorted(bad, key=lambda b: -(b[3] / b[4] if b[4] else math.inf))
    lines = [
        f"{path or '<root>'}: actual {a!r} expected {e!r} |err| {err:.3e} > allowed {allowed:.3e}"
        for path, a, e, err, allowed in bad[:8]
    ]
    return (
        f"{case['id']} ({case['tolerance']} tolerance, oracle {case['oracle']}): {len(bad)} value(s) outside tolerance\n"
        + "\n".join(lines)
    )


# --------------------------------------------------------------------------------------------------------------------
# The tests
# --------------------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def double_precision():
    """The fixture's tolerances are for double precision; restore whatever the session had afterwards."""
    previous = bc.precision()
    bc.set_precision("double")
    yield
    bc.set_precision(previous)


def test_fixture_available():
    """The fixture is there (skipped locally, failed in CI, when it is not)."""
    if DOC is None:
        (pytest.fail if IN_CI else pytest.skip)(f"convergence fixture missing: {MISSING_REASON}")
    assert CASES, "convergence.json has no cases"
    assert {c["method"] for c in CASES} == set(METHODS), "the fixture must cover all six methods"
    assert {c["op"] for c in CASES} == set(OPS), "the fixture has an operation this test does not classify"
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)), "case ids are not unique"


@pytest.mark.skipif(DOC is None, reason="convergence fixture missing (see test_fixture_available)")
def test_support_matrix():
    """The matrix of what tiny_bclibc supports is explicit and complete: nothing is classified by accident."""
    supported = [c for c in CASES if skip_reason(c) is None]
    # every supported combination is exactly (tsitouras x the six ops it can run)
    assert {(c["method"], c["op"]) for c in supported} == {("tsitouras", op) for op, why in OPS.items() if why is None}
    per_op = Counter(c["op"] for c in supported)
    assert per_op == {
        "integrate": 40,
        "zero_angle": 37,
        "zero_point": 23,
        "integrate_raw_at": 28,
        "find_apex": 12,
        "find_max_range": 9,
    }, per_op
    assert len(supported) == 149 and len(CASES) == 1278
    # every config override and every raw key of the fixture is mapped (an unknown one fails, it is never ignored)
    assert {k for s in SHOTS.values() for k in s["config"]} <= set(CONFIG_KEYS)
    assert {c["params"]["key"] for c in CASES if c["op"] == "integrate_raw_at"} <= set(INTERP_KEYS)
    # the tolerance class of every supported case is the adaptive one (tsitouras), as in the fixture
    assert {c["tolerance"] for c in supported} == {"adaptive"}
    # the shot options the fixture exercises are all inside what build_shot maps
    assert {s["bullet"]["drag_model"] for s in SHOTS.values()} <= {"G1", "G7", "custom"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_convergence(case):
    """tiny_bclibc reproduces the spec within the tolerance of the case (known disagreements aside)."""
    reason = skip_reason(case)
    if reason:
        pytest.skip(reason)
    bad = check_case(DOC, case, SHOTS)
    unexplained, _ = split_mismatches(case, bad)
    if unexplained:
        pytest.fail(describe(case, unexplained))


_KNOWN = [
    pytest.param(f, c, id=f"{f.id}::{c['id']}", marks=pytest.mark.xfail(strict=True, reason=f.reason))
    for f in FINDINGS
    for c in CASES
    if skip_reason(c) is None and f.applies(c)
]


@pytest.mark.skipif(not _KNOWN, reason="no known disagreements are registered")
@pytest.mark.parametrize("finding, case", _KNOWN)
def test_known_disagreement(finding, case):
    """Strict xfail: the core still disagrees with the spec here. Passing means it was fixed: drop the finding."""
    bad = check_case(DOC, case, SHOTS)
    explained = [b for b in bad if finding.covers(b[0], case)]
    assert not explained, describe(case, explained)
