"""Curve bootstrap invariants and vectorized-vs-scalar numerical parity."""
import math
import random

import numpy as np
import pytest

from bondpricer import batch
from bondpricer.curve import DiscountCurve, ParInstrument
from bondpricer.pricing import (curve_dirty_price, dirty_price, risk_measures,
                                yield_from_dirty, z_spread)

INSTS = [ParInstrument(0.25, 0.056, 2), ParInstrument(0.5, 0.057, 2), ParInstrument(1, 0.058, 2),
         ParInstrument(2, 0.0595, 2), ParInstrument(5, 0.0625, 2), ParInstrument(10, 0.0655, 2),
         ParInstrument(30, 0.0695, 2)]


@pytest.fixture(scope="module")
def curve():
    return DiscountCurve.bootstrap(INSTS)


def test_bootstrap_reprices_every_input_to_par(curve):
    for inst in INSTS:
        if inst.tenor_years < 1 / inst.frequency:
            assert float(curve.df(inst.tenor_years)) == pytest.approx(1 / (1 + inst.par_yield * inst.tenor_years), abs=1e-14)
            continue
        n = round(inst.tenor_years * inst.frequency)
        dfs = curve.df(np.arange(1, n + 1) / inst.frequency)
        assert inst.par_yield / inst.frequency * dfs.sum() + dfs[-1] == pytest.approx(1.0, abs=1e-12)


def test_flat_annual_par_curve_gives_flat_zero_curve():
    c = DiscountCurve.bootstrap([ParInstrument(t, 0.05, 1) for t in (1, 2, 3, 5, 10)])
    assert np.allclose(c.zero_rates, math.log(1.05), atol=1e-12)


def test_df_properties(curve):
    assert float(curve.df(0.0)) == 1.0
    t = np.linspace(0, 50, 2001)
    d = curve.df(t)
    assert np.all(d > 0) and np.all(np.diff(d) < 0)   # positive forwards on this curve


def test_bootstrap_input_validation():
    with pytest.raises(ValueError):
        DiscountCurve.bootstrap([])
    with pytest.raises(ValueError):
        DiscountCurve.bootstrap([ParInstrument(2, 0.05), ParInstrument(2, 0.06)])
    with pytest.raises(ValueError):
        DiscountCurve.bootstrap([ParInstrument(1.3, 0.05, 2)])   # not whole periods
    with pytest.raises(ValueError):
        ParInstrument(-1, 0.05)
    with pytest.raises(ValueError):
        DiscountCurve([2.0, 1.0], [0.05, 0.05])


def test_z_spread_round_trip(curve, random_book):
    rng = random.Random(5)
    for _, cfs in random_book[:150]:
        s = rng.uniform(-0.01, 0.05)
        dirty = curve_dirty_price(cfs, curve, s)
        assert z_spread(cfs, curve, dirty) == pytest.approx(s, abs=1e-9)
    _, cfs = random_book[0]
    assert z_spread(cfs, curve, curve_dirty_price(cfs, curve)) == pytest.approx(0.0, abs=1e-12)


# ----------------------------------------------------------- vector parity
@pytest.fixture(scope="module")
def flat(random_book):
    return batch.FlatBook.from_cashflow_sets([c for _, c in random_book])


def test_vector_price_parity(random_book, flat):
    y = np.random.default_rng(1).uniform(-0.01, 0.2, flat.n)
    vec = batch.dirty_from_yield(flat, y)
    ref = np.array([dirty_price(c, yi) for (_, c), yi in zip(random_book, y)])
    assert np.max(np.abs(vec - ref)) <= 1e-10


def test_vector_yield_solver_parity_and_convergence(random_book, flat):
    y_true = np.random.default_rng(2).uniform(-0.01, 0.2, flat.n)
    dirty = batch.dirty_from_yield(flat, y_true)
    y, conv, feas = batch.yields_from_dirty(flat, dirty)
    assert conv.all() and feas.all()
    assert np.max(np.abs(batch.dirty_from_yield(flat, y) - dirty)) <= 1e-10
    ref = np.array([yield_from_dirty(c, d) for (_, c), d in zip(random_book, dirty)])
    assert np.max(np.abs(y - ref)) <= 1e-9


def test_vector_risk_parity(random_book, flat):
    y = np.full(flat.n, 0.07)
    rk = batch.risk(flat, y)
    for i, (_, c) in enumerate(random_book):
        r = risk_measures(c, 0.07)
        assert rk["modified_duration"][i] == pytest.approx(r.modified_duration, rel=1e-12)
        assert rk["convexity"][i] == pytest.approx(r.convexity, rel=1e-12)


def test_vector_z_spread_parity(curve, random_book, flat):
    dirty = batch.dirty_from_curve(flat, curve, np.full(flat.n, 0.0123))
    zs, conv, _ = batch.z_spreads(flat, curve, dirty)
    assert conv.all() and np.max(np.abs(zs - 0.0123)) <= 1e-9


def test_infeasible_targets_isolated(flat):
    dirty = batch.dirty_from_yield(flat, np.full(flat.n, 0.07))
    bad = dirty.copy()
    bad[[0, 5, 9]] = [-1.0, np.nan, 1e9]
    y, conv, feas = batch.yields_from_dirty(flat, bad)
    assert not feas[[0, 5, 9]].any() and np.isnan(y[[0, 5, 9]]).all()
    mask = np.ones(flat.n, bool)
    mask[[0, 5, 9]] = False
    assert conv[mask].all() and np.allclose(y[mask], 0.07, atol=1e-9)


def test_vector_kernel_is_bitwise_deterministic(flat):
    dirty = batch.dirty_from_yield(flat, np.full(flat.n, 0.08))
    a = batch.yields_from_dirty(flat, dirty)[0]
    b = batch.yields_from_dirty(flat, dirty)[0]
    assert np.array_equal(a, b)
