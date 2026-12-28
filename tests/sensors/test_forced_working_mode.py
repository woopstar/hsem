"""Tests for executing a forced working mode (issue #1551).

While ``select.hsem_force_working_mode`` is not ``auto`` the planner does not
run and the coordinator publishes no current-slot recommendation.  The
working-mode sensor only issued battery writes for such a recommendation, so
a forced mode changed the published state and wrote nothing: forcing
``batteries_charge_grid`` left the inverter on its wait-mode TOU period.

Covers:
- :func:`build_forced_recommendation`: the slot a forced mode executes.
- ``_async_apply_hardware_writes``: a forced mode reaches the applier, with
  the data coming from a real coordinator cycle.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.core import State

from custom_components.hsem.const import (
    DEFAULT_HSEM_BATTERIES_WAIT_MODE,
    DEFAULT_HSEM_TOU_MODES_FORCE_CHARGE,
)
from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.coordinator_data import CoordinatorData
from custom_components.hsem.custom_sensors.applier_charge_power import (
    topup_charge_power_w,
)
from custom_components.hsem.custom_sensors.phase_charge_limiter import (
    build_phase_aware_charge_commands,
)
from custom_components.hsem.custom_sensors.recommendation_resolver import (
    build_forced_recommendation,
)
from custom_components.hsem.custom_sensors.working_mode_sensor import (
    HSEMWorkingModeSensor,
)
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.degraded_mode import DegradedMode
from custom_components.hsem.utils.inverter_verify import (
    ApplyResult,
    ApplyStatus,
    CycleApplySummary,
)
from custom_components.hsem.utils.recommendations import (
    DISCHARGE_RECS,
    USER_SELECTABLE_RECS,
    Recommendations,
)
from custom_components.hsem.utils.workingmodes import WorkingModes
from tests.coordinator_fixtures import make_real_coordinator
from tests.phase_fixtures import watts
from tests.test_ha_mock_integration import (
    _BASE_ENTITY_STATES,
    _patch_all_ha_helpers,
    make_fake_config_entry,
    make_fake_hass,
)

_NOW = datetime(2026, 12, 19, 12, 5, tzinfo=UTC)
_SLOT_START = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
_SENSOR_MODULE = "custom_components.hsem.custom_sensors.working_mode_sensor"
_APPLIER = "custom_components.hsem.custom_sensors.applier"
_FORCE_MODE_ENTITY = "select.hsem_force_working_mode"
_TOU_ENTITY = "sensor.batteries_tou_charging_and_discharging_periods"
_BATTERY_DEVICE_ID = "battery-device"
_CHARGE_GRID = Recommendations.BatteriesChargeGrid.value
_WAIT = Recommendations.BatteriesWaitMode.value
_HOLD_RECS = sorted(set(USER_SELECTABLE_RECS) - DISCHARGE_RECS - {_CHARGE_GRID})


def _slot(
    start: datetime = _SLOT_START,
    *,
    minutes: int = 15,
    grid_export_kwh: float = 0.0,
) -> HourlyRecommendation:
    """Return an unplanned slot, as the coordinator publishes in forced mode."""
    return HourlyRecommendation(
        start=start,
        end=start + timedelta(minutes=minutes),
        recommendation=None,
        avg_house_consumption_kwh=0.3,
        avg_house_consumption_1d_kwh=0.0,
        avg_house_consumption_3d_kwh=0.0,
        avg_house_consumption_7d_kwh=0.0,
        avg_house_consumption_14d_kwh=0.0,
        batteries_charged_kwh=0.0,
        batteries_discharged_kwh=0.0,
        estimated_battery_capacity_kwh=0.0,
        estimated_battery_soc_pct=0.0,
        estimated_cost_currency=0.0,
        estimated_net_consumption_kwh=0.0,
        export_price=0.1,
        grid_export_kwh=grid_export_kwh,
        grid_import_kwh=0.0,
        import_price=0.3,
        solcast_pv_estimate_kwh=0.0,
    )


def _live(mode: str) -> LiveState:
    """Return a 10 kWh battery with a 5000 W charge limit and *mode* forced."""
    live = LiveState()
    live.force_working_mode_state = mode
    live.huawei_batteries_rated_capacity_wh = 10000
    live.huawei_batteries_max_charge_power_w = 5000.0
    return live


def _forced(
    mode: str,
    *,
    live: LiveState | None = None,
    cfg: SensorConfig | None = None,
    slots: list[HourlyRecommendation] | None = None,
) -> HourlyRecommendation | None:
    """Build the forced recommendation for *mode* at ``_NOW``."""
    return build_forced_recommendation(
        slots if slots is not None else [_slot()],
        live or _live(mode),
        cfg or SensorConfig(),
        _NOW,
    )


class TestBuildForcedRecommendation:
    """The slot a forced working mode executes."""

    def test_auto_has_no_forced_recommendation(self) -> None:
        """The planner's own slot is executed while no mode is forced."""
        assert _forced("auto") is None

    @pytest.mark.parametrize("state", ["unavailable", "unknown", "time_passed", ""])
    def test_a_value_that_is_not_a_selectable_mode_is_ignored(self, state: str) -> None:
        """Only a mode a user can select is ever executed."""
        assert _forced(state) is None

    def test_no_slot_containing_now_has_no_forced_recommendation(self) -> None:
        """Without a live slot there is nothing to size the writes from."""
        later = [_slot(_SLOT_START + timedelta(hours=1))]
        assert _forced(_CHARGE_GRID, slots=later) is None

    @pytest.mark.parametrize("mode", USER_SELECTABLE_RECS)
    def test_every_selectable_mode_is_executed_under_its_own_label(
        self, mode: str
    ) -> None:
        """Each forceable mode yields the live slot, relabelled."""
        rec = _forced(mode)

        assert rec is not None
        assert rec.recommendation == mode
        assert (rec.start, rec.end) == (
            _SLOT_START,
            _SLOT_START + timedelta(minutes=15),
        )

    def test_the_live_slot_is_picked_and_left_untouched(self) -> None:
        """The result is a copy of the slot containing now."""
        slots = [
            _slot(_SLOT_START - timedelta(minutes=15)),
            _slot(),
            _slot(_SLOT_START + timedelta(minutes=15)),
        ]

        rec = _forced(_CHARGE_GRID, slots=slots)

        assert rec is not None
        assert rec is not slots[1]
        assert rec.start == _SLOT_START
        assert [s.recommendation for s in slots] == [None, None, None]
        assert slots[1].batteries_charged_kwh == pytest.approx(0.0)

    def test_grid_charge_runs_at_the_maximum_charging_power(self) -> None:
        """5000 W over a 15-minute slot is 1.25 kWh."""
        rec = _forced(_CHARGE_GRID)

        assert rec is not None
        assert rec.batteries_charged_kwh == pytest.approx(1.25)
        assert rec.batteries_discharged_kwh == pytest.approx(0.0)

    def test_grid_charge_respects_the_grid_charge_maximum_power(self) -> None:
        """The reporter's 2700 W limit gives 0.675 kWh in a 15-minute slot."""
        live = _live(_CHARGE_GRID)
        live.huawei_batteries_grid_charge_setting_w = 2700.0

        rec = _forced(_CHARGE_GRID, live=live)

        assert rec is not None
        assert rec.batteries_charged_kwh == pytest.approx(0.675)

    def test_grid_charge_scales_with_the_slot_length(self) -> None:
        """The same power over an hour is four times the energy."""
        rec = _forced(_CHARGE_GRID, slots=[_slot(minutes=60)])

        assert rec is not None
        assert rec.batteries_charged_kwh == pytest.approx(5.0)

    @pytest.mark.parametrize("mode", sorted(DISCHARGE_RECS))
    def test_a_discharge_mode_runs_at_the_rated_maximum(self, mode: str) -> None:
        """A 10 kWh battery discharges at 5000 W: 1.25 kWh per 15 minutes."""
        rec = _forced(mode)

        assert rec is not None
        assert rec.batteries_discharged_kwh == pytest.approx(1.25)
        assert rec.batteries_charged_kwh == pytest.approx(0.0)

    def test_a_discharge_mode_is_bounded_by_the_entity_maximum(self) -> None:
        """The discharging-power entity's ``max`` caps the rate (issue #1291)."""
        live = _live(Recommendations.BatteriesDischargeMode.value)
        live.huawei_batteries_max_discharge_power_limit_w = 4400.0

        rec = _forced(Recommendations.BatteriesDischargeMode.value, live=live)

        assert rec is not None
        assert rec.batteries_discharged_kwh == pytest.approx(1.1)

    @pytest.mark.parametrize("mode", _HOLD_RECS)
    def test_every_other_mode_carries_no_battery_energy(self, mode: str) -> None:
        """A held slot, with no export left over from the published slot."""
        rec = _forced(mode, slots=[_slot(grid_export_kwh=0.4)])

        assert rec is not None
        assert rec.batteries_charged_kwh == pytest.approx(0.0)
        assert rec.batteries_discharged_kwh == pytest.approx(0.0)
        assert rec.grid_export_kwh == pytest.approx(0.0)


class TestForcedGridChargeSizing:
    """What the applier's charge-power helpers make of a forced grid charge."""

    def test_the_charging_power_is_not_left_on_the_top_up_floor(self) -> None:
        """A slot without planned energy would charge at the 10 % floor."""
        rec = _forced(_CHARGE_GRID)
        assert rec is not None

        assert topup_charge_power_w(rec, rated_w=5000.0, min_power_pct=10.0) == 5000

    def test_the_phase_limiter_caps_the_charge_to_the_live_headroom(self) -> None:
        """A loaded phase lowers the forced charge instead of blocking it."""
        cfg = SensorConfig()
        cfg.phase_aware_charging_enabled = True
        cfg.main_fuse_amps = 25
        cfg.main_fuse_phases = 3
        live = _live(_CHARGE_GRID)
        live.huawei_batteries_charge_discharge_power_w = 0.0
        live.grid_phase_readings = watts(700.0, 1200.0, 5500.0)

        rec = _forced(_CHARGE_GRID, live=live, cfg=cfg)
        assert rec is not None
        commands = build_phase_aware_charge_commands(cfg, live, rec)

        assert commands.primary_grid_charge_power_w is not None
        assert 0.0 < commands.primary_grid_charge_power_w < 5000.0


def _coordinator(
    mode: str,
    *,
    overrides: dict[str, Any] | None = None,
    states: dict[str, str | dict] | None = None,
    tou_periods: list[str] | None = None,
) -> tuple[HSEMDataUpdateCoordinator, list[CoordinatorData]]:
    """Build a real coordinator with *mode* forced, and its published data.

    The inverter starts in Time Of Use on *tou_periods* (the wait-mode period
    by default), which is the state the reporter's inverter was left in.
    """
    config_entry = make_fake_config_entry(
        {
            "hsem_read_only": False,
            "hsem_huawei_solar_device_id_batteries": _BATTERY_DEVICE_ID,
            **(overrides or {}),
        }
    )
    hass = make_fake_hass(
        {**_BASE_ENTITY_STATES, _FORCE_MODE_ENTITY: mode, **(states or {})}
    )
    periods = DEFAULT_HSEM_BATTERIES_WAIT_MODE if tou_periods is None else tou_periods
    hass.states._states[_TOU_ENTITY] = State(
        _TOU_ENTITY,
        str(len(periods)),
        {f"Period {index}": period for index, period in enumerate(periods, start=1)},
    )
    coordinator = make_real_coordinator(hass=hass, config_entry=config_entry)
    coordinator._force_working_mode_entity = _FORCE_MODE_ENTITY
    published: list[CoordinatorData] = []
    coordinator.async_set_updated_data = published.append  # type: ignore[method-assign, assignment]  # test monkey-patch
    return coordinator, published


async def _forced_cycle(
    mode: str,
    **kwargs: Any,
) -> tuple[HSEMWorkingModeSensor, CoordinatorData]:
    """Return the working-mode sensor and the data of a real forced cycle."""
    coordinator, published = _coordinator(mode, **kwargs)
    with _patch_all_ha_helpers():
        await coordinator._async_run_update_cycle()
    data = published[-1]
    coordinator.data = data
    sensor = HSEMWorkingModeSensor(coordinator._config_entry, coordinator)
    sensor.hass = coordinator.hass
    return sensor, data


class _Writes:
    """Records every verified write the applier issues."""

    def __init__(self) -> None:
        self.verified: dict[str, Any] = {}
        self.tou = AsyncMock()

    async def verify(self, **kwargs: Any) -> ApplyResult:
        """Run the writer and report the write as verified."""
        await kwargs["writer"]()
        self.verified[kwargs["entity_id"]] = kwargs["desired"]
        return ApplyResult(
            entity_id=kwargs["entity_id"],
            desired=kwargs["desired"],
            actual=kwargs["desired"],
            status=ApplyStatus.OK,
        )


async def _apply(sensor: HSEMWorkingModeSensor, data: CoordinatorData) -> _Writes:
    """Run the hardware-write pass with the Huawei service calls recorded."""
    writes = _Writes()
    with (
        patch(
            f"{_APPLIER}.async_write_and_verify", AsyncMock(side_effect=writes.verify)
        ),
        patch(f"{_APPLIER}.async_set_select_option", AsyncMock()),
        patch(f"{_APPLIER}.async_set_number_value", AsyncMock()),
        patch(f"{_APPLIER}.async_set_tou_periods", writes.tou),
    ):
        await sensor._async_apply_hardware_writes(data)
    return writes


class TestForcedModeReachesTheInverter:
    """A forced mode is written, from the data of a real coordinator cycle."""

    @pytest.mark.asyncio
    async def test_the_cycle_publishes_no_planned_slot(self) -> None:
        """The premise of the bug: forced mode leaves no slot to apply."""
        _sensor, data = await _forced_cycle(_CHARGE_GRID)

        assert data.state == _CHARGE_GRID
        assert data.hourly_recommendation is None

    @pytest.mark.asyncio
    async def test_forced_grid_charge_replaces_the_wait_period(self) -> None:
        """The reporter's case: the wait-mode TOU period becomes a charge period."""
        sensor, data = await _forced_cycle(_CHARGE_GRID)

        writes = await _apply(sensor, data)

        writes.tou.assert_awaited_once_with(
            sensor, _BATTERY_DEVICE_ID, DEFAULT_HSEM_TOU_MODES_FORCE_CHARGE
        )
        assert writes.verified[f"{_TOU_ENTITY}:{_BATTERY_DEVICE_ID}"] == list(
            DEFAULT_HSEM_TOU_MODES_FORCE_CHARGE
        )
        assert data.apply_summary is not None
        assert data.apply_summary.overall_status == ApplyStatus.OK
        assert data.state == _CHARGE_GRID

    @pytest.mark.asyncio
    async def test_forced_grid_charge_switches_to_time_of_use(self) -> None:
        """From self-consumption the working mode is written as well."""
        sensor, data = await _forced_cycle(
            _CHARGE_GRID,
            states={"select.batteries_working_mode": "maximise_self_consumption"},
        )

        writes = await _apply(sensor, data)

        assert writes.verified["select.batteries_working_mode"] == (
            WorkingModes.TimeOfUse.value
        )
        writes.tou.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_forced_wait_holds_the_battery(self) -> None:
        """Wait is a 0 W discharge cap in self-consumption, as a planned hold."""
        sensor, data = await _forced_cycle(_WAIT)

        writes = await _apply(sensor, data)

        assert writes.verified["number.batteries_maximum_discharging_power"] == 0
        assert writes.verified["select.batteries_working_mode"] == (
            WorkingModes.MaximizeSelfConsumption.value
        )

    @pytest.mark.asyncio
    async def test_the_published_slots_are_left_unplanned(self) -> None:
        """Executing a forced mode does not relabel the published slots."""
        sensor, data = await _forced_cycle(_CHARGE_GRID)

        await _apply(sensor, data)

        assert data.hourly_recommendation is None
        assert {rec.recommendation for rec in data.hourly_recommendations} == {None}

    @pytest.mark.asyncio
    async def test_read_only_still_blocks_a_forced_mode(self) -> None:
        """The read-only gate is not weakened by a forced mode."""
        sensor, data = await _forced_cycle(
            _CHARGE_GRID, overrides={"hsem_read_only": True}
        )

        writes = await _apply(sensor, data)

        assert writes.verified == {}
        writes.tou.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_auto_keeps_executing_the_planned_slot(self) -> None:
        """Without a forced mode the applier receives the coordinator's slot."""
        sensor, data = await _forced_cycle("auto")
        assert data.hourly_recommendation is not None

        apply = AsyncMock(return_value=CycleApplySummary())
        with patch(f"{_SENSOR_MODULE}.async_apply_battery_settings", apply):
            await sensor._async_apply_hardware_writes(data)

        assert apply.await_args is not None
        assert apply.await_args.args[3] is data.hourly_recommendation


class TestForcedModeBypassesThePlan:
    """A forced mode is executed as selected, without plan-derived inputs."""

    @staticmethod
    async def _applied(
        sensor: HSEMWorkingModeSensor, data: CoordinatorData
    ) -> tuple[HourlyRecommendation, float, float | None]:
        """Return the slot, reserve and wait reserve the applier was given."""
        apply = AsyncMock(return_value=CycleApplySummary())
        with patch(f"{_SENSOR_MODULE}.async_apply_battery_settings", apply):
            await sensor._async_apply_hardware_writes(data)
        assert apply.await_args is not None
        return (
            apply.await_args.args[3],
            apply.await_args.args[4],
            apply.await_args.kwargs["wait_mode_reserve_kwh"],
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", USER_SELECTABLE_RECS)
    async def test_every_selectable_mode_reaches_the_applier(self, mode: str) -> None:
        """No forceable mode is left as a label that writes nothing."""
        sensor, data = await _forced_cycle(mode)

        rec, _required, _reserve = await self._applied(sensor, data)

        assert rec.recommendation == mode

    @pytest.mark.asyncio
    async def test_a_negative_import_price_does_not_replace_the_forced_mode(
        self,
    ) -> None:
        """The real-time override to force export is for planned slots only."""
        sensor, data = await _forced_cycle(
            _WAIT,
            overrides={"hsem_batteries_enable_excess_export": True},
            states={"sensor.stromligning_current_price_vat": "-0.10"},
        )
        assert data.live is not None
        assert data.live.import_electricity_price == pytest.approx(-0.10)
        assert data.live.export_electricity_price_available is True

        rec, _required, _reserve = await self._applied(sensor, data)

        assert rec.recommendation == _WAIT
        assert data.state == _WAIT

    @pytest.mark.asyncio
    async def test_the_reserves_of_the_last_plan_are_not_applied(self) -> None:
        """The planner did not run, so its reserves describe an older plan."""
        sensor, data = await _forced_cycle(_WAIT)
        data.current_required_battery = 4.0
        data.current_wait_mode_reserve = 2.5

        _rec, required, reserve = await self._applied(sensor, data)

        assert required == pytest.approx(0.0)
        assert reserve is None

    @pytest.mark.asyncio
    async def test_error_mode_can_stop_a_forced_grid_charge(self) -> None:
        """The emergency stop sees the forced charge as HSEM's own (issue #840)."""
        sensor, data = await _forced_cycle(_CHARGE_GRID)
        assert data.live is not None
        data.live.add_missing_entity(
            "Error reading soc (entity_id=sensor.batteries_state_of_capacity)"
        )
        assert data.live.degraded_mode == DegradedMode.Error
        emergency_stop = AsyncMock(return_value=CycleApplySummary())

        with patch.object(
            sensor, "_async_run_error_mode_emergency_stop", emergency_stop
        ):
            await sensor._async_apply_hardware_writes(data)

        assert emergency_stop.await_args is not None
        assert emergency_stop.await_args.args[3].recommendation == _CHARGE_GRID

    @pytest.mark.asyncio
    async def test_a_forced_mode_keeps_the_phase_transition_tracking(self) -> None:
        """Only a cycle without any slot to execute clears the transition."""
        sensor, data = await _forced_cycle(
            _CHARGE_GRID, overrides={"hsem_phase_aware_charging_enabled": True}
        )
        clear = MagicMock()

        with (
            patch.object(sensor, "_clear_primary_grid_charge_transition", clear),
            patch(
                f"{_SENSOR_MODULE}.async_apply_battery_settings",
                AsyncMock(return_value=CycleApplySummary()),
            ),
        ):
            await sensor._async_apply_hardware_writes(data)

        clear.assert_not_called()
