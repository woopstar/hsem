"""House-load forecast population and readiness for the update cycle.

Extracted from ``coordinator_cycle.py`` to keep that module within the
repository's 30 KB / 1000-line limit (issue #1110). Mixed back into
``HSEMDataUpdateCoordinator`` in MRO order, so ``self`` and every attribute
reference are unchanged.

The rolling-average sensors fill the slots first. When the ML predictor is
enabled and succeeds, it replaces the forecast (``avg_house_consumption_kwh``)
and leaves the 1d/3d/7d/14d window averages in place (issue #1485). The
result is validated by
:func:`~coordinator_helpers.assess_load_forecast`. Hour blocks without a
stored sample are published in ``data_quality`` and logged once per change,
so a stuck forecast always names the hours it is waiting for (issue #1110).

An external load forecast, when one is configured, is then put into the
slots it covers (issue #1524, :mod:`.coordinator_external_load`).  It runs
before the forecast is validated, so the readiness check and the load
signature see the load the planner will plan with.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime

from custom_components.hsem.coordinator_external_load import (
    ExternalLoadForecaster,
    ExternalLoadReport,
)
from custom_components.hsem.coordinator_helpers import assess_load_forecast
from custom_components.hsem.coordinator_state import CoordinatorSharedState
from custom_components.hsem.custom_sensors.hourly_data_populator.consumption import (
    MAX_ESTIMATED_LOAD_HOURS,
    ConsumptionPopulation,
    populate_avg_house_consumption_from_snapshot,
)
from custom_components.hsem.ml.consumption_sensor_issue import sync_ml_sensor_issue
from custom_components.hsem.ml.history_status import MLHistoryState, MLHistoryStatus
from custom_components.hsem.models.data_quality import DataQuality
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.ha_helpers import failure_log_level
from custom_components.hsem.utils.logger import async_log


class CoordinatorLoadForecastMixin(CoordinatorSharedState):
    """Populate the house-load forecast and publish its readiness."""

    def _populate_from_avg_sensors(self, cfg: SensorConfig) -> ConsumptionPopulation:
        """Populate the slots from the rolling-average sensors."""
        assert self._snapshot is not None
        population = populate_avg_house_consumption_from_snapshot(
            self._hourly_recommendations,
            self._snapshot,
            cfg,
            self._avg_house_consumption_entity_id_cache,
            entry_id=self._config_entry.entry_id,
        )
        async_log(
            "debug",
            "[avg] populate_avg_house_consumption_from_snapshot returned %s "
            "(missing=%s estimated=%s), cache has %d entries, snapshot has %d "
            "energy_avg values",
            population.ok,
            list(population.missing_hours),
            list(population.estimated_hours),
            len(self._avg_house_consumption_entity_id_cache),
            len(self._snapshot.energy_average_values),
        )
        return population

    async def _populate_consumption(self, cfg: SensorConfig) -> ConsumptionPopulation:
        """Run ML consumption prediction when enabled, else the avg sensors."""
        # ML without a house consumption sensor plans with the averages and
        # says so in a repair issue (issue #1497).
        self._ml_sensor_issue_raised = sync_ml_sensor_issue(
            self.hass,
            self._config_entry.entry_id,
            cfg,
            getattr(self, "_ml_sensor_issue_raised", None),
        )
        if not cfg.ml_consumption_enabled:
            self._ml_history_status = MLHistoryStatus(MLHistoryState.DISABLED)
            return self._populate_from_avg_sensors(cfg)

        from custom_components.hsem.ml.history_status import last_history_status
        from custom_components.hsem.ml.populator import (
            populate_ml_house_consumption,
        )

        # The rolling averages go in first. ML then replaces the forecast
        # only, so the 1d/3d/7d/14d fields show the averages and not five
        # copies of the ML forecast (issue #1485). It is also the fallback
        # when ML is not ready or fails.
        averages = self._populate_from_avg_sensors(cfg)

        # A slow or failing ML populate must never take the whole update
        # cycle down with it: during initial setup this cycle is awaited
        # directly by async_setup_entry (issue #926), so an uncaught
        # exception here would fail the entire config entry and remove
        # every HSEM entity, not just the ML-driven ones. Fall back to
        # the legacy avg-consumption path instead, same as a clean
        # ``consumption_ok=False`` return, and keep any previously
        # trained predictor so the next cycle can retry without losing
        # its cache.
        try:
            ml_ok, self._ml_predictor = await populate_ml_house_consumption(
                self.hass,
                self._hourly_recommendations,
                cfg,
                self._ml_predictor,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Debug while Home Assistant stops: the executor is already shut
            # down and the cycle's result is thrown away (issue #1475).
            async_log(
                failure_log_level(self.hass, exc),
                "[ml] populate_ml_house_consumption raised %s —"
                " falling back to legacy avg sensors for this cycle.",
                exc,
            )
            ml_ok = False
            self._ml_history_status = MLHistoryStatus(
                MLHistoryState.FAILED, reason=f"raised {exc!r}"
            )
        else:
            self._ml_history_status = last_history_status(self.hass, cfg)

        # One line per cycle that says why (issue #1365): a site still
        # accumulating recorder history is waiting, not failing.
        status = self._ml_history_status
        if ml_ok:
            async_log(
                "debug",
                "[ml] ML consumption populated the slots (%s).",
                status.describe(cfg.ml_consumption_history_days),
            )
            return ConsumptionPopulation(ok=True, direct_forecast=True)
        if status.state is MLHistoryState.NO_CONSUMPTION_SENSOR:
            async_log(
                "debug",
                "[ml] ML consumption is on without a house consumption energy"
                " sensor — using legacy avg sensors.",
            )
        elif status.is_waiting_for_history:
            async_log(
                "debug",
                "[ml] ML consumption skipped: %s — using legacy avg sensors"
                " until then.",
                status.describe(cfg.ml_consumption_history_days),
            )
        else:
            async_log(
                "debug",
                "[ml] ML consumption failed (%s) — falling back to legacy avg sensors.",
                status.describe(cfg.ml_consumption_history_days),
            )
        return averages

    def _log_load_forecast_gaps(self, population: ConsumptionPopulation) -> None:
        """Warn once whenever the set of missing/estimated hours changes."""
        gaps = (population.missing_hours, population.estimated_hours)
        if gaps == getattr(self, "_last_load_forecast_gaps", ((), ())):
            return
        self._last_load_forecast_gaps = gaps
        if population.estimated_hours:
            async_log(
                "warning",
                "[load] No stored consumption sample for hour block(s) %s; "
                "planning with a conservative neighbour estimate until each "
                "block completes once.",
                list(population.estimated_hours),
            )
        elif population.missing_hours:
            async_log(
                "warning",
                "[load] No stored consumption sample for hour block(s) %s; "
                "more than %d hour(s) are missing, so the forecast is not ready.",
                list(population.missing_hours),
                MAX_ESTIMATED_LOAD_HOURS,
            )

    async def _async_populate_load_forecast(
        self, cfg: SensorConfig, live: LiveState, now: datetime
    ) -> bool:
        """Populate the house-load forecast and record its readiness.

        Returns:
            True when the future load profile is safe to optimise.
        """
        population = await self._populate_consumption(cfg)
        self._load_forecast_population = population
        self._log_load_forecast_gaps(population)
        self._external_load_report = await self._async_apply_external_load(
            cfg, population
        )

        load_readiness = assess_load_forecast(
            self._hourly_recommendations,
            now,
            population_succeeded=population.ok,
            live_house_demand_w=live.house_consumption_power_w,
            direct_forecast=population.direct_forecast,
        )
        consumption_ok = load_readiness.ready
        self._current_load_forecast_signature = load_readiness.signature
        readiness_reason = load_readiness.reason
        previous_reason = getattr(self, "_last_load_forecast_readiness_reason", None)
        if consumption_ok:
            self._data_quality = replace(
                self._data_quality,
                load_forecast_ready=True,
                load_forecast_reason=None,
            )
            if previous_reason is not None:
                async_log(
                    "info",
                    "[load] Forecast recovered (%s); a fresh plan is required.",
                    previous_reason,
                )
        else:
            assert readiness_reason is not None
            self._load_forecast_recovery_replan_pending = True
            self._data_quality = replace(
                self._data_quality,
                load_forecast_ready=False,
                load_forecast_reason=readiness_reason,
            )
            if readiness_reason != previous_reason:
                async_log(
                    "warning",
                    "[load] Forecast is not ready (%s); automatic control will "
                    "publish a strict storage hold.",
                    readiness_reason,
                )
        self._last_load_forecast_readiness_reason = readiness_reason
        return consumption_ok

    async def _async_apply_external_load(
        self, cfg: SensorConfig, population: ConsumptionPopulation
    ) -> ExternalLoadReport:
        """Put the external load forecast into the slots it covers (issue #1524).

        Skipped while the house-load forecast itself failed: there is nothing
        to add the external forecast to.
        """
        if not population.ok:
            return ExternalLoadReport()
        forecaster: ExternalLoadForecaster | None = getattr(
            self, "_external_load", None
        )
        if forecaster is None:
            forecaster = self._external_load = ExternalLoadForecaster()
        return await forecaster.async_apply(
            self.hass,
            cfg,
            self._hourly_recommendations,
            direct_forecast=population.direct_forecast,
        )

    def _published_data_quality(self) -> DataQuality:
        """Return the data-quality report with this cycle's load-forecast gaps.

        The planner phase replaces ``_data_quality`` with the planner's own
        report, so the gap lists and the external load forecast report are
        attached when the snapshot is published.
        """
        population: ConsumptionPopulation = getattr(
            self, "_load_forecast_population", ConsumptionPopulation(ok=False)
        )
        external: ExternalLoadReport = getattr(
            self, "_external_load_report", ExternalLoadReport()
        )
        return replace(
            self._data_quality,
            load_forecast_missing_hours=list(population.missing_hours),
            load_forecast_estimated_hours=list(population.estimated_hours),
            external_load_forecast_status=external.status,
            external_load_forecast_slots=external.slots,
            external_load_forecast_kwh=external.forecast_kwh,
            external_load_replaced_kwh=external.replaced_kwh,
        )
