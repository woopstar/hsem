"""Two battery stacks on two inverters, behind an EMMA (issue #1521).

The report: two 20.7 kWh LUNA stacks report 41400 Wh and fell back to 2500 W,
and the discharge cap was written to the first inverter's number entity only.
During an EV session the second stack kept discharging at 10500 W and went
from 71 % to 5 %.

These tests cover the two-stack capacity entries, the combined entity limit
the planner gets, the split of the cap over both entities, the reading of the
second entity and the per-device forcible-discharge power.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError

from custom_components.hsem.coordinator_builder import _resolve_max_discharge_power_w
from custom_components.hsem.custom_sensors.applier import (
    async_apply_battery_settings,
)
from custom_components.hsem.custom_sensors.applier_discharge_cap import (
    discharge_cap_targets,
)
from custom_components.hsem.custom_sensors.applier_forcible_discharge import (
    _device_discharge_powers,
)
from custom_components.hsem.custom_sensors.discharge_power_inputs import (
    read_max_discharge_power,
)
from custom_components.hsem.flows.huawei_solar import get_huawei_solar_step_schema
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.degraded_mode import DegradedMode
from custom_components.hsem.utils.inverter_verify import (
    ApplyResult,
    ApplyStatus,
    CycleApplySummary,
)
from custom_components.hsem.utils.misc import (
    combined_discharge_limit_w,
    get_max_discharge_power,
    resolve_max_discharge_power,
    split_discharge_cap_w,
)
from custom_components.hsem.utils.recommendations import Recommendations
from custom_components.hsem.utils.workingmodes import WorkingModes

_APPLIER = "custom_components.hsem.custom_sensors.applier"
_NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
_INPUTS_MODULE = "custom_components.hsem.custom_sensors.discharge_power_inputs"
_FIRST = "number.batteries_maximum_discharging_power"
_SECOND = "number.batteries_maximum_discharging_power_2"


def _cfg(*, second: bool = True) -> SensorConfig:
    cfg = SensorConfig()
    cfg.huawei_solar_batteries_maximum_discharging_power = _FIRST
    cfg.huawei_solar_device_id_batteries = "battery_1"
    cfg.huawei_solar_device_id_batteries_2 = "battery_2"
    if second:
        cfg.huawei_solar_batteries_maximum_discharging_power_2 = _SECOND
    return cfg


def _live(
    *,
    first_w: float | None = 10500.0,
    second_w: float | None = 10500.0,
    first_max: float | None = 10500.0,
    second_max: float | None = 10500.0,
    second: bool = True,
) -> LiveState:
    live = LiveState()
    live.huawei_batteries_rated_capacity_wh = 41400
    live.huawei_batteries_max_discharge_power_w = first_w
    live.huawei_batteries_max_discharge_power_limit_w = first_max
    live.huawei_batteries_2_max_discharge_power_configured = second
    live.huawei_batteries_2_max_discharge_power_w = second_w
    live.huawei_batteries_2_max_discharge_power_limit_w = second_max
    return live


def _result(entity_id: str, desired: Any, status: ApplyStatus) -> ApplyResult:
    return ApplyResult(entity_id=entity_id, desired=desired, actual=None, status=status)


class TestTwoStackCapacityTable:
    """Two S1 stacks no longer fall back to 2500 W."""

    @pytest.mark.parametrize(
        ("capacity_wh", "expected_w"),
        [
            (41400, 21000),  # the report: 2 x 20.7 kWh
            (42000, 21000),
            (27600, 14000),  # 2 x 13.8 kWh
            (28000, 14000),
            (20700, 10500),  # one stack is unchanged
            (30000, 10000),  # two S0 stacks are unchanged
        ],
    )
    def test_capacity_maps_to_the_sum_of_both_stacks(
        self, capacity_wh: int, expected_w: int
    ) -> None:
        assert get_max_discharge_power(capacity_wh) == expected_w

    def test_two_entities_do_not_clamp_to_the_first_entity(self) -> None:
        """The combined 21000 W maximum bounds the table value, not 10500 W."""
        combined = combined_discharge_limit_w(10500.0, 10500.0, second_configured=True)
        assert resolve_max_discharge_power(41400, combined) == 21000

    def test_one_entity_still_bounds_the_battery(self) -> None:
        """Without a second entity only the first stack is controllable."""
        assert resolve_max_discharge_power(41400, 10500.0) == 10500


class TestCombinedDischargeLimit:
    """The planner's bound is the sum of both entities' maxima."""

    def test_without_a_second_entity_the_first_maximum_is_kept(self) -> None:
        assert combined_discharge_limit_w(
            4400.0, None, second_configured=False
        ) == pytest.approx(4400.0)
        assert combined_discharge_limit_w(None, None, second_configured=False) is None

    def test_both_maxima_are_summed(self) -> None:
        assert combined_discharge_limit_w(
            10500.0, 7000.0, second_configured=True
        ) == pytest.approx(17500.0)

    @pytest.mark.parametrize(
        ("first", "second"),
        [(None, 10500.0), (10500.0, None), (10500.0, 0.0), (float("nan"), 10500.0)],
    )
    def test_an_unknown_maximum_gives_no_entity_bound(
        self, first: float | None, second: float | None
    ) -> None:
        """The capacity table alone applies, as for one unknown maximum."""
        assert combined_discharge_limit_w(first, second, second_configured=True) is None

    def test_live_state_property(self) -> None:
        live = _live()
        assert live.huawei_batteries_max_discharge_power_total_limit_w == (
            pytest.approx(21000.0)
        )
        live.huawei_batteries_2_max_discharge_power_configured = False
        assert live.huawei_batteries_max_discharge_power_total_limit_w == (
            pytest.approx(10500.0)
        )

    def test_planner_input_uses_both_stacks(self) -> None:
        """The report's planner input: 21000 W instead of 2500 W."""
        assert _resolve_max_discharge_power_w(_live()) == pytest.approx(21000.0)


class TestSplitDischargeCap:
    """The cap is split over both entities in proportion to their maxima."""

    @pytest.mark.parametrize(
        ("cap_w", "first_max", "second_max", "expected"),
        [
            (21000, 10500.0, 10500.0, (10500, 10500)),
            (0, 10500.0, 10500.0, (0, 0)),
            (2501, 10500.0, 10500.0, (1250, 1251)),
            (17500, 10500.0, 7000.0, (10500, 7000)),
            (1000, 10500.0, 7000.0, (600, 400)),
            (3000, None, None, (1500, 1500)),
            (21000, None, 5000.0, (10500, 5000)),
            (21000, 5000.0, None, (5000, 16000)),
            (-5, 10500.0, 10500.0, (0, 0)),
        ],
    )
    def test_split(
        self,
        cap_w: int,
        first_max: float | None,
        second_max: float | None,
        expected: tuple[int, int],
    ) -> None:
        first_w, second_w = split_discharge_cap_w(cap_w, first_max, second_max)
        assert (first_w, second_w) == expected
        assert first_w + second_w <= max(cap_w, 0)


class TestReadSecondEntity:
    """The second entity is optional and never a missing entity."""

    @staticmethod
    def _sensor(states: dict[str, State]) -> MagicMock:
        sensor = MagicMock()
        sensor.hass.states.get.side_effect = states.get
        return sensor

    @staticmethod
    def _read(cfg: SensorConfig, sensor: MagicMock, second: Any) -> LiveState:
        state = LiveState()
        with patch(
            f"{_INPUTS_MODULE}.ha_get_entity_state_and_convert",
            side_effect=[second] if not isinstance(second, Exception) else second,
        ):
            read_max_discharge_power(sensor, cfg, state, lambda *a, **k: 2500.0)
        return state

    def test_configured_entity_is_read(self) -> None:
        sensor = self._sensor(
            {
                _FIRST: State(_FIRST, "2500", {"max": 10500}),
                _SECOND: State(_SECOND, "10500", {"max": 10500}),
            }
        )
        state = self._read(_cfg(), sensor, "10500")

        assert state.huawei_batteries_2_max_discharge_power_configured
        assert state.huawei_batteries_2_max_discharge_power_w == pytest.approx(10500.0)
        assert state.huawei_batteries_2_max_discharge_power_limit_w == pytest.approx(
            10500.0
        )
        assert state.huawei_batteries_max_discharge_power_total_limit_w == (
            pytest.approx(21000.0)
        )
        assert state.missing_entities_list == []

    def test_unreadable_entity_is_none(self) -> None:
        sensor = self._sensor({_FIRST: State(_FIRST, "2500", {"max": 10500})})
        state = self._read(_cfg(), sensor, HomeAssistantError("unavailable"))

        assert state.huawei_batteries_2_max_discharge_power_w is None
        assert state.huawei_batteries_2_max_discharge_power_limit_w is None
        assert state.huawei_batteries_max_discharge_power_total_limit_w is None
        assert state.missing_entities_list == []

    def test_unconfigured_entity_is_not_read(self) -> None:
        sensor = self._sensor({_FIRST: State(_FIRST, "2500", {"max": 10500})})
        state = self._read(_cfg(second=False), sensor, AssertionError("read"))

        assert not state.huawei_batteries_2_max_discharge_power_configured
        assert state.huawei_batteries_max_discharge_power_total_limit_w == (
            pytest.approx(10500.0)
        )


class TestDischargeCapTargets:
    def test_single_entity_gets_the_whole_cap(self) -> None:
        targets = discharge_cap_targets(_cfg(second=False), _live(second=False), 2500)
        assert targets == [(_FIRST, 2500, pytest.approx(10500.0))]

    def test_two_entities_get_their_shares(self) -> None:
        targets = discharge_cap_targets(_cfg(), _live(), 0)
        assert [(entity, desired) for entity, desired, _ in targets] == [
            (_FIRST, 0),
            (_SECOND, 0),
        ]


def _discharge_rec() -> HourlyRecommendation:
    """A planned discharge slot."""
    return HourlyRecommendation(
        start=_NOW,
        end=_NOW + timedelta(hours=1),
        recommendation=Recommendations.BatteriesDischargeMode.value,
        avg_house_consumption_kwh=0.5,
        avg_house_consumption_1d_kwh=0.0,
        avg_house_consumption_3d_kwh=0.0,
        avg_house_consumption_7d_kwh=0.0,
        avg_house_consumption_14d_kwh=0.0,
        batteries_charged_kwh=0.0,
        batteries_discharged_kwh=1.5,
        estimated_battery_capacity_kwh=1.0,
        estimated_battery_soc_pct=50.0,
        estimated_cost_currency=0.0,
        estimated_net_consumption_kwh=0.5,
        export_price=0.05,
        grid_export_kwh=0.0,
        grid_import_kwh=0.0,
        import_price=0.20,
        solcast_pv_estimate_kwh=0.0,
    )


def _applier_cfg(*, second: bool = True) -> SensorConfig:
    cfg = _cfg(second=second)
    cfg.read_only = False
    cfg.huawei_solar_batteries_working_mode = "select.wm"
    cfg.huawei_solar_batteries_excess_pv_energy_use_in_tou = "select.excess"
    cfg.huawei_solar_batteries_tou_charging_and_discharging_periods = "sensor.tou"
    return cfg


def _applier_live(*, ev_charging: bool, **kwargs: Any) -> LiveState:
    live = _live(**kwargs)
    live._degraded_mode = DegradedMode.OK
    live.battery_current_capacity_kwh = 20.0
    live.huawei_batteries_working_mode = WorkingModes.MaximizeSelfConsumption.value
    live.huawei_batteries_excess_pv_use_in_tou = "charge"
    # The report: an EV session without the discharge permission.
    live.ev.is_charging = ev_charging
    live.ev.is_connected = ev_charging
    live.ev.force_max_discharge_power = False
    return live


class TestApplyDischargeCap:
    """Both stacks receive the cap and both writes are verified."""

    @staticmethod
    async def _apply(
        cfg: SensorConfig,
        live: LiveState,
        failed: frozenset[str] = frozenset(),
        sensor: Any = None,
    ) -> tuple[CycleApplySummary, AsyncMock]:
        async def _verify(
            entity_id: str, desired: Any, writer: Any, reader: Any, **_: Any
        ) -> ApplyResult:
            await writer()
            status = ApplyStatus.FAILED if entity_id in failed else ApplyStatus.OK
            return _result(entity_id, desired, status)

        with (
            patch(f"{_APPLIER}.async_write_and_verify", side_effect=_verify),
            patch(f"{_APPLIER}.async_set_select_option", new_callable=AsyncMock),
            patch(
                f"{_APPLIER}.async_set_number_value", new_callable=AsyncMock
            ) as set_number,
        ):
            summary = await async_apply_battery_settings(
                sensor if sensor is not None else MagicMock(),
                cfg,
                live,
                _discharge_rec(),
                0.0,
                wait_mode_reserve_kwh=None,
            )
        return summary, set_number

    @staticmethod
    def _numbers(set_number: AsyncMock) -> dict[str, Any]:
        return {c.args[1]: c.args[2] for c in set_number.await_args_list}

    @pytest.mark.asyncio
    async def test_ev_cap_reaches_both_stacks(self) -> None:
        """The report: a 0 W EV cap left the second stack at 10500 W."""
        _, set_number = await self._apply(
            _applier_cfg(), _applier_live(ev_charging=True)
        )

        assert self._numbers(set_number) == {_FIRST: 0, _SECOND: 0}

    @pytest.mark.asyncio
    async def test_uncapped_slot_uses_both_stacks_maxima(self) -> None:
        """Rated 41400 Wh: 21000 W split as 10500 W per stack, not 2500 W."""
        _, set_number = await self._apply(
            _applier_cfg(),
            _applier_live(ev_charging=False, first_w=2500.0, second_w=0.0),
        )

        assert self._numbers(set_number) == {_FIRST: 10500, _SECOND: 10500}

    @pytest.mark.asyncio
    async def test_matching_entities_are_not_written(self) -> None:
        _, set_number = await self._apply(
            _applier_cfg(),
            _applier_live(ev_charging=True, first_w=0.0, second_w=0.0),
        )

        assert _FIRST not in self._numbers(set_number)
        assert _SECOND not in self._numbers(set_number)

    @pytest.mark.asyncio
    async def test_failed_first_write_still_writes_the_second(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A lowered cap must reach every stack whose write works."""
        with caplog.at_level(logging.ERROR):
            summary, set_number = await self._apply(
                _applier_cfg(),
                _applier_live(ev_charging=True),
                failed=frozenset({_FIRST}),
            )

        assert self._numbers(set_number) == {_FIRST: 0, _SECOND: 0}
        # The cycle stops after the discharge writes.
        assert [r.entity_id for r in summary.results] == [_FIRST, _SECOND]
        assert f"Max discharge power write FAILED for {_FIRST}" in caplog.text

    @pytest.mark.asyncio
    async def test_unconfigured_first_entity_without_cap_stops_the_cycle(
        self,
    ) -> None:
        cfg = _applier_cfg(second=False)
        cfg.huawei_solar_batteries_maximum_discharging_power = None
        summary, set_number = await self._apply(
            cfg, _applier_live(ev_charging=False, first_w=0.0, second=False)
        )

        assert summary.results == []
        set_number.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unconfigured_first_entity_with_cap_still_writes_the_second(
        self,
    ) -> None:
        cfg = _applier_cfg()
        cfg.huawei_solar_batteries_maximum_discharging_power = None
        _, set_number = await self._apply(cfg, _applier_live(ev_charging=True))

        assert self._numbers(set_number) == {_SECOND: 0}

    @pytest.mark.asyncio
    async def test_capped_write_is_logged_with_both_shares(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger="custom_components.hsem"):
            await self._apply(_applier_cfg(), _applier_live(ev_charging=True))

        assert f"({_FIRST}=0 W, {_SECOND}=0 W)" in caplog.text

    @pytest.mark.asyncio
    async def test_second_battery_without_entity_warns_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        sensor = MagicMock()
        sensor._hsem_latched_warnings = set()
        cfg = _applier_cfg(second=False)
        with caplog.at_level(logging.WARNING):
            for _ in range(2):
                await self._apply(
                    cfg, _applier_live(ev_charging=True, second=False), sensor=sensor
                )

        assert caplog.text.count("no second maximum discharging power entity") == 1


class TestForcibleDischargePerDevice:
    """Each battery device is commanded at its own stack's share."""

    def test_two_devices_and_two_entities_split_the_power(self) -> None:
        powers = _device_discharge_powers(
            _cfg(), _live(), ["battery_1", "battery_2"], 21000
        )
        assert powers == [10500, 10500]

    def test_without_a_second_entity_each_device_keeps_the_full_power(self) -> None:
        powers = _device_discharge_powers(
            _cfg(second=False), _live(second=False), ["battery_1", "battery_2"], 10500
        )
        assert powers == [10500, 10500]

    def test_single_device_keeps_the_full_power(self) -> None:
        assert _device_discharge_powers(_cfg(), _live(), ["battery_1"], 21000) == [
            21000
        ]


class TestFlowSchema:
    """The second entity is optional and clearable in the Huawei Solar step."""

    @staticmethod
    async def _description(config_entry: Any) -> Any:
        schema = await get_huawei_solar_step_schema(config_entry)
        key = next(
            k
            for k in schema.schema
            if k == "hsem_huawei_solar_batteries_maximum_discharging_power_2"
        )
        return key.description  # pyright: ignore[reportAttributeAccessIssue]

    @pytest.mark.asyncio
    async def test_unset_entity_has_no_suggestion(self) -> None:
        assert await self._description(None) is None

    @pytest.mark.asyncio
    async def test_stored_entity_is_suggested(self) -> None:
        entry = MagicMock()
        entry.options = {
            "hsem_huawei_solar_batteries_maximum_discharging_power_2": _SECOND
        }
        entry.data = {}
        assert await self._description(entry) == {"suggested_value": _SECOND}
