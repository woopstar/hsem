"""Tests for the charge power limits the planner plans against (issue #1513)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hsem.coordinator_builder import build_planner_input
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.charge_power_limit import (
    DEFAULT_MAX_CHARGE_POWER_W,
    GridChargeLimit,
    commanded_charge_power_w,
    grid_charge_soc_cutoff_pct,
    planned_grid_charge_power_w,
    resolve_grid_charge_limit,
)
from custom_components.hsem.utils.charge_rate_learner import (
    ChargeRateLearner,
    ChargeRateSample,
    band_index,
)

_NOW = datetime(2026, 12, 11, 4, 0, tzinfo=UTC)


def _cfg(*, enabled: bool = True) -> SensorConfig:
    cfg = SensorConfig()
    cfg.batteries_cold_charge_limit_enabled = enabled
    cfg.batteries_topup_min_power_pct = 0.0
    return cfg


def _live(
    *,
    temperature_c: float | None = 16.4,
    max_charge_w: float | None = 5000.0,
    setting_w: float | None = None,
) -> LiveState:
    live = LiveState()
    live.battery_temperature_c = temperature_c
    live.huawei_batteries_max_charge_power_w = max_charge_w
    live.huawei_batteries_grid_charge_setting_w = setting_w
    return live


def _learner(power_w: float = 1200.0, temperature_c: float = 16.4) -> ChargeRateLearner:
    learner = ChargeRateLearner()
    learner.samples[band_index(temperature_c)] = [
        ChargeRateSample(_NOW - timedelta(days=i), power_w, temperature_c)
        for i in (3, 2, 1)
    ]
    return learner


class TestPlannedGridChargePower:
    """The power the planner plans grid charge with before temperature."""

    def test_maximum_charging_power(self) -> None:
        assert planned_grid_charge_power_w(_cfg(), _live()) == pytest.approx(5000.0)

    def test_lower_grid_charge_setting_wins(self) -> None:
        live = _live(setting_w=3000.0)
        assert planned_grid_charge_power_w(_cfg(), live) == pytest.approx(3000.0)

    @pytest.mark.parametrize("setting_w", [0.0, -5.0, float("nan")])
    def test_unusable_setting_is_no_limit(self, setting_w: float) -> None:
        live = _live(setting_w=setting_w)
        assert planned_grid_charge_power_w(_cfg(), live) == pytest.approx(5000.0)

    def test_nothing_known_is_the_default(self) -> None:
        live = _live(max_charge_w=None)
        assert planned_grid_charge_power_w(_cfg(), live) == pytest.approx(
            DEFAULT_MAX_CHARGE_POWER_W
        )


class TestCommandedChargePower:
    """The lowest charge power command in force."""

    def test_lowest_of_the_commands(self) -> None:
        live = _live(max_charge_w=4000.0, setting_w=2500.0)
        live.huawei_batteries_grid_charge_max_power_w = 3000.0
        assert commanded_charge_power_w(live) == pytest.approx(2500.0)

    def test_none_known(self) -> None:
        assert commanded_charge_power_w(_live(max_charge_w=None)) is None


class TestSocCutoff:
    """Grid charging stops at the lower of the two cutoffs."""

    def test_lower_cutoff(self) -> None:
        live = LiveState()
        live.huawei_batteries_grid_charge_cutoff_soc_pct = 80.0
        live.huawei_batteries_charging_cutoff_capacity_pct = 95.0
        assert grid_charge_soc_cutoff_pct(live) == pytest.approx(80.0)

    def test_unknown_cutoffs_are_full(self) -> None:
        assert grid_charge_soc_cutoff_pct(LiveState()) == pytest.approx(100.0)


class TestResolveGridChargeLimit:
    """The learned power only lowers the limit, and only when it may."""

    def test_applied(self) -> None:
        limit = resolve_grid_charge_limit(_cfg(), _live(), _learner(), _NOW)
        assert limit == GridChargeLimit(1200.0, "temperature", "applied", 16.4, 1200.0)

    def test_applied_below_the_user_setting(self) -> None:
        live = _live(setting_w=3000.0)
        limit = resolve_grid_charge_limit(_cfg(), live, _learner(), _NOW)
        assert limit.limit_w == pytest.approx(1200.0)

    def test_disabled_keeps_the_user_setting(self) -> None:
        live = _live(setting_w=3000.0)
        limit = resolve_grid_charge_limit(_cfg(enabled=False), live, _learner(), _NOW)
        assert limit == GridChargeLimit(3000.0, "inverter", "disabled", 16.4, 1200.0)

    def test_no_temperature(self) -> None:
        live = _live(temperature_c=None)
        limit = resolve_grid_charge_limit(_cfg(), live, _learner(), _NOW)
        assert limit == GridChargeLimit(None, "none", "no_temperature", None, None)

    def test_learning(self) -> None:
        limit = resolve_grid_charge_limit(_cfg(), _live(), ChargeRateLearner(), _NOW)
        assert (limit.limit_w, limit.reason) == (None, "learning")

    def test_no_learner(self) -> None:
        limit = resolve_grid_charge_limit(_cfg(), _live(), None, _NOW)
        assert limit.reason == "learning"

    def test_learned_power_above_the_plan_is_not_used(self) -> None:
        live = _live(setting_w=1000.0)
        limit = resolve_grid_charge_limit(_cfg(), live, _learner(), _NOW)
        assert limit == GridChargeLimit(
            1000.0, "inverter", "not_limiting", 16.4, 1200.0
        )

    def test_as_attributes(self) -> None:
        limit = resolve_grid_charge_limit(_cfg(), _live(), _learner(1234.4), _NOW)
        assert limit.as_attributes() == {
            "grid_charge_limit_w": 1234,
            "grid_charge_limit_source": "temperature",
            "grid_charge_limit_reason": "applied",
            "battery_temperature_c": 16.4,
            "temperature_band": "15–20 °C",
            "learned_power_w": 1234,
        }

    def test_as_attributes_without_values(self) -> None:
        attrs = GridChargeLimit(
            None, "none", "no_temperature", None, None
        ).as_attributes()
        assert attrs["grid_charge_limit_w"] is None
        assert attrs["temperature_band"] is None
        assert attrs["learned_power_w"] is None


class TestPlannerInput:
    """The planner input carries the learned limit (issue #1513)."""

    def _build(
        self, cfg: SensorConfig, learner: ChargeRateLearner | None
    ) -> float | None:
        live = _live()
        live.huawei_batteries_soc_pct = 5.0
        live.huawei_batteries_rated_capacity_wh = 10_000.0
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                "custom_components.hsem.coordinator_builder.hsem_now", lambda: _NOW
            )
            inp = build_planner_input(
                cfg=cfg,
                live=live,
                hourly_recommendations=[],
                previous_winner_name=None,
                previous_winner_score=0.0,
                charge_rate_learner=learner,
            )
        return inp.battery_max_grid_charge_power_w

    def test_learned_limit_reaches_the_planner(self) -> None:
        assert self._build(_cfg(), _learner()) == pytest.approx(1200.0)

    def test_off_plans_at_the_inverter_limits(self) -> None:
        assert self._build(_cfg(enabled=False), _learner()) is None
