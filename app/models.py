from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ValueBlock(BaseModel):
    start: str = Field(description="Start time in HH:MM.")
    end: str = Field(description="End time in HH:MM.")
    value: float = Field(ge=0.0)


class ArrivalPeak(BaseModel):
    center: str = Field(description="Peak center in HH:MM.")
    amplitude: float = Field(ge=0.0, description="Additional arrivals/hour at peak center.")
    width_minutes: float = Field(gt=0.0, description="Standard deviation (minutes) for Gaussian peak.")


class ArrivalConfig(BaseModel):
    model: Literal["piecewise", "double_peak"] = "piecewise"
    step_minutes: float = Field(default=1.0, gt=0.0, le=30.0)

    piecewise_rates: list[ValueBlock] = Field(
        default_factory=lambda: [
            ValueBlock(start="11:00", end="12:00", value=6.0),
            ValueBlock(start="12:00", end="14:00", value=18.0),
            ValueBlock(start="14:00", end="18:00", value=7.0),
            ValueBlock(start="18:00", end="20:00", value=14.0),
            ValueBlock(start="20:00", end="23:00", value=8.0),
        ]
    )
    double_peak_base_rate: float = Field(default=3.5, ge=0.0)
    double_peaks: list[ArrivalPeak] = Field(
        default_factory=lambda: [
            ArrivalPeak(center="12:30", amplitude=14.0, width_minutes=45.0),
            ArrivalPeak(center="19:30", amplitude=11.0, width_minutes=55.0),
        ]
    )

    multiplier_model: Literal["none", "sinusoidal", "random_walk"] = "sinusoidal"
    sinusoidal_amplitude: float = Field(default=0.12, ge=0.0, le=0.95)
    sinusoidal_period_minutes: float = Field(default=90.0, gt=1.0, le=720.0)
    sinusoidal_phase_minutes: float = Field(default=0.0)
    random_walk_sigma: float = Field(default=0.15, ge=0.0, le=3.0)
    random_walk_mean_reversion: float = Field(default=0.3, ge=0.0, le=2.0)


class GroupSizeWeight(BaseModel):
    size: int = Field(ge=1, le=30)
    weight: float = Field(gt=0.0)


class TableSpec(BaseModel):
    capacity: int = Field(ge=1, le=40)
    count: int = Field(ge=1, le=500)


class BuffetConfig(BaseModel):
    stations: int = Field(default=2, ge=1, le=30)
    service_time_minutes: float = Field(default=5.0, gt=0.1, le=120.0)
    service_time_jitter_minutes: float = Field(default=0.6, ge=0.0, le=60.0)


class DiningTimeConfig(BaseModel):
    model: Literal["uniform", "triangular", "lognormal", "gamma"] = "triangular"
    min_minutes: float = Field(default=22.0, gt=0.1)
    mode_minutes: float = Field(default=35.0, gt=0.1)
    max_minutes: float = Field(default=55.0, gt=0.1)

    lognormal_mean_minutes: float = Field(default=35.0, gt=0.1)
    lognormal_sigma: float = Field(default=0.35, gt=0.01, le=2.0)

    gamma_shape: float = Field(default=5.0, gt=0.01)
    gamma_scale_minutes: float = Field(default=7.0, gt=0.01)

    @model_validator(mode="after")
    def validate_ranges(self) -> "DiningTimeConfig":
        if self.min_minutes > self.max_minutes:
            raise ValueError("min_minutes must be <= max_minutes")
        if not (self.min_minutes <= self.mode_minutes <= self.max_minutes):
            raise ValueError("mode_minutes must be between min_minutes and max_minutes")
        return self


class SimulationConfig(BaseModel):
    open_time: str = "11:00"
    close_time: str = "23:00"
    seed: int = 42

    arrival: ArrivalConfig = Field(default_factory=ArrivalConfig)
    reservation_probability: list[ValueBlock] = Field(
        default_factory=lambda: [
            ValueBlock(start="11:00", end="12:00", value=0.55),
            ValueBlock(start="12:00", end="14:00", value=0.35),
            ValueBlock(start="14:00", end="18:00", value=0.45),
            ValueBlock(start="18:00", end="20:30", value=0.62),
            ValueBlock(start="20:30", end="23:00", value=0.5),
        ]
    )
    reservation_priority: bool = True
    max_wait_walkin_minutes: float = Field(default=45.0, gt=0.0, le=300.0)
    max_wait_reserved_minutes: float = Field(default=30.0, gt=0.0, le=300.0)

    group_size_distribution: list[GroupSizeWeight] = Field(
        default_factory=lambda: [
            GroupSizeWeight(size=1, weight=0.18),
            GroupSizeWeight(size=2, weight=0.37),
            GroupSizeWeight(size=3, weight=0.12),
            GroupSizeWeight(size=4, weight=0.21),
            GroupSizeWeight(size=5, weight=0.07),
            GroupSizeWeight(size=6, weight=0.05),
        ]
    )
    tables: list[TableSpec] = Field(
        default_factory=lambda: [
            TableSpec(capacity=2, count=10),
            TableSpec(capacity=4, count=10),
            TableSpec(capacity=6, count=4),
            TableSpec(capacity=8, count=2),
        ]
    )

    buffet: BuffetConfig = Field(default_factory=BuffetConfig)
    dining_time: DiningTimeConfig = Field(default_factory=DiningTimeConfig)

    snapshot_interval_minutes: float = Field(default=1.0, gt=0.1, le=30.0)

    @model_validator(mode="after")
    def validate_probabilities(self) -> "SimulationConfig":
        for block in self.reservation_probability:
            if block.value < 0.0 or block.value > 1.0:
                raise ValueError("reservation_probability values must be between 0 and 1")
        return self


class RunRequest(BaseModel):
    config: SimulationConfig = Field(default_factory=SimulationConfig)
    replications: int = Field(default=1, ge=1, le=200)
    include_timeseries: bool = True


class StreamRequest(BaseModel):
    config: SimulationConfig = Field(default_factory=SimulationConfig)
    speed: float = Field(default=1.0, gt=0.05, le=200.0)
    base_ms_per_sim_minute: float = Field(default=22.0, ge=0.0, le=400.0)
