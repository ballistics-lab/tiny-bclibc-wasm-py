"""tiny_bclibc.pybc is registered with py-ballisticcalc under both entry-point layouts.

The engines' behaviour is tested by py-ballisticcalc's own suite (`uv run pytest py-ballisticcalc/tests
--engine=tiny_bclibc_wasm+tsitouras-dp`); this only checks that each name resolves to the right class.
"""

import warnings

import pytest

pytest.importorskip("py_ballisticcalc")

from py_ballisticcalc.interface import _EngineLoader

from tiny_bclibc import pybc


@pytest.mark.parametrize(
    ("name", "engine"),
    [
        ("tiny_bclibc_wasm+tsitouras-dp", pybc.TinyBclibcWasmTsitourasEngineDP),
        ("tiny_bclibc_wasm.tsitouras-dp", pybc.TinyBclibcWasmTsitourasEngineDP),
        ("tiny_bclibc_wasm+tsitouras-sp", pybc.TinyBclibcWasmTsitourasEngineSP),
        ("tiny_bclibc.pybc:TinyBclibcWasmTsitourasEngineDP", pybc.TinyBclibcWasmTsitourasEngineDP),
        # legacy flat group: the only one py-ballisticcalc 3.0.0b1/b2 read
        ("tiny_bclibc_wasm_engine", pybc.TinyBclibcWasmTsitourasEngineDP),
        ("tiny_bclibc_wasm_sp_engine", pybc.TinyBclibcWasmTsitourasEngineSP),
    ],
)
def test_engine_names(name: str, engine: type) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # legacy names
        assert _EngineLoader.load(name) is engine


# --- wrapper behaviour the py-ballisticcalc suite covers only for some of its cases -----------------------------

from py_ballisticcalc import (
    Ammo,
    Atmo,
    Calculator,
    Distance,
    DragModel,
    Shot,
    TableG7,
    Velocity,
    Weapon,
    Weight,
)
from py_ballisticcalc.engines.base_engine import BaseIntegrationEngine
from py_ballisticcalc.exceptions import SolverRuntimeError, ZeroFindingError

_ENGINES = [pybc.TinyBclibcWasmTsitourasEngineDP, pybc.TinyBclibcWasmTsitourasEngineSP]


def _shot() -> Shot:
    dm = DragModel(0.25, TableG7, Weight.Grain(168), Distance.Inch(0.308), Distance.Inch(1.282))
    return Shot(
        weapon=Weapon(sight_height=Distance.Inch(2.0)),
        ammo=Ammo(dm, Velocity.FPS(2600)),
        atmo=Atmo.icao(),
    )


@pytest.mark.parametrize("engine_cls", _ENGINES)
@pytest.mark.parametrize("method", ["find_zero_angle", "find_zero_point"])
def test_lofted_zero_is_not_supported(engine_cls: type, method: str) -> None:
    engine = engine_cls(None)
    with pytest.raises(NotImplementedError, match="lofted"):
        getattr(engine, method)(_shot(), Distance.Yard(200), lofted=True)


@pytest.mark.parametrize("engine_cls", _ENGINES)
@pytest.mark.parametrize("method", ["find_zero_angle", "find_zero_point"])
def test_negative_zero_distance_raises_zero_finding_error(engine_cls: type, method: str) -> None:
    with pytest.raises(ZeroFindingError):
        getattr(engine_cls(None), method)(_shot(), Distance.Yard(-100))


@pytest.mark.parametrize("engine_cls", _ENGINES)
@pytest.mark.parametrize(
    "inches", [1.0, 3.0, 3.9]
)  # closer than 2 x the 2 in sight height (+ calc step): no native solve
def test_close_target_is_the_specs_straight_line(engine_cls: type, inches: float) -> None:
    engine, shot, distance = engine_cls(None), _shot(), Distance.Inch(inches)
    spec = BaseIntegrationEngine.find_zero_angle(engine, shot, distance)  # the spec's own (geometric) answer
    assert engine.find_zero_angle(shot, distance) == spec
    assert engine.zero_angle(shot, distance) == spec
    with pytest.raises(SolverRuntimeError):  # spec: a fast path has no trajectory point to return
        engine.find_zero_point(shot, distance)


@pytest.mark.parametrize("engine_cls", _ENGINES)
def test_adaptive_config_keys_are_accepted_and_validated(engine_cls: type) -> None:
    default = engine_cls(None)
    assert (default.relative_tolerance, default.absolute_tolerance) == (1e-6, 1e-6)
    engine = engine_cls({"relative_tolerance": 1e-3, "absolute_tolerance": 1e-3, "cMinimumVelocity": 0.0})
    assert (engine.relative_tolerance, engine.absolute_tolerance) == (1e-3, 1e-3)
    assert engine._config.cMinimumVelocity == 0.0
    for key, value in [
        ("relative_tolerance", 0.0),
        ("relative_tolerance", float("nan")),
        ("absolute_tolerance", -1.0),
        ("absolute_tolerance", float("inf")),
    ]:
        with pytest.raises(ValueError):
            engine_cls({key: value})


def test_config_dict_is_not_mutated() -> None:
    config = {"relative_tolerance": 1e-3}
    pybc.TinyBclibcWasmTsitourasEngineSP(config)  # type: ignore[arg-type]
    assert config == {"relative_tolerance": 1e-3}


def test_advisory_tolerances_leave_results_unchanged() -> None:
    shot = _shot()
    a = Calculator(engine="tiny_bclibc.pybc:TinyBclibcWasmTsitourasEngineDP").fire(shot, Distance.Yard(500))
    b = Calculator(engine="tiny_bclibc.pybc:TinyBclibcWasmTsitourasEngineDP", config={"relative_tolerance": 1e-3}).fire(
        shot, Distance.Yard(500)
    )
    assert [r.height >> Distance.Foot for r in a.records] == [r.height >> Distance.Foot for r in b.records]
