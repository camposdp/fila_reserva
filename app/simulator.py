from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from datetime import datetime
from statistics import mean
from typing import Any

import numpy as np

from .models import SimulationConfig


EPS = 1e-9


def parse_hhmm(value: str) -> int:
    hour, minute = value.strip().split(":")
    h = int(hour)
    m = int(minute)
    if h < 0 or h > 23 or m < 0 or m > 59:
        raise ValueError(f"Invalid HH:MM value: {value}")
    return h * 60 + m


def format_hhmm(minute_abs: float) -> str:
    m = int(round(minute_abs)) % 1440
    hour = m // 60
    minute = m % 60
    return f"{hour:02d}:{minute:02d}"


def clip_prob(value: float) -> float:
    return max(0.0, min(1.0, value))


def avg(values: list[float]) -> float:
    return float(mean(values)) if values else 0.0


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values), q))


@dataclass(order=True)
class Event:
    time: float
    priority: int
    seq: int
    kind: str = field(compare=False)
    party_id: int | None = field(compare=False, default=None)
    payload: dict[str, Any] | None = field(compare=False, default=None)


@dataclass
class Party:
    id: int
    arrival_time: float
    size: int
    reserved: bool
    state: str = "waiting_table"
    table_id: int | None = None
    table_capacity: int | None = None
    table_queue_enter: float = 0.0
    table_assigned_time: float | None = None
    buffet_queue_enter: float | None = None
    buffet_start_time: float | None = None
    buffet_end_time: float | None = None
    departure_time: float | None = None
    left_time: float | None = None


@dataclass
class Table:
    id: int
    capacity: int
    occupied_by: int | None = None
    total_occupied_minutes: float = 0.0


class RestaurantSimulator:
    EVENT_PRIORITY = {
        "departure": 0,
        "abandon": 1,
        "arrival": 2,
        "buffet_start": 3,
        "buffet_done": 4,
    }
    ACTIVE_STATES = {"waiting_table", "buffet_queue", "buffet_service", "eating"}

    def __init__(self, config: SimulationConfig, seed: int | None = None):
        self.config = config
        self.seed = int(config.seed if seed is None else seed)
        self.rng = np.random.default_rng(self.seed)

        self.open_time = parse_hhmm(config.open_time)
        self.close_time = parse_hhmm(config.close_time)
        if self.close_time <= self.open_time:
            self.close_time += 1440

        self.current_time = float(self.open_time)
        self.event_seq = 0
        self.next_party_id = 1
        self.events: list[Event] = []

        self.parties: dict[int, Party] = {}
        self.waiting_table: list[int] = []
        self.max_table_queue = 0
        self.max_buffet_queue = 0
        self.cumulative_served = 0
        self.cumulative_left = 0

        self.tables: list[Table] = []
        self.table_by_id: dict[int, Table] = {}
        self._build_tables()
        self.buffet_server_free = [float(self.open_time)] * self.config.buffet.stations

        self.group_sizes = [x.size for x in self.config.group_size_distribution]
        weight_sum = sum(x.weight for x in self.config.group_size_distribution)
        self.group_probs = [x.weight / weight_sum for x in self.config.group_size_distribution]

        self._arrival_rate_walk_state = 1.0
        self._schedule_arrivals()

    def _build_tables(self) -> None:
        tid = 1
        for spec in self.config.tables:
            for _ in range(spec.count):
                table = Table(id=tid, capacity=spec.capacity)
                self.tables.append(table)
                self.table_by_id[tid] = table
                tid += 1
        self.tables.sort(key=lambda t: t.capacity)

    def _push_event(
        self,
        time: float,
        kind: str,
        party_id: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        ev = Event(
            time=time,
            priority=self.EVENT_PRIORITY[kind],
            seq=self.event_seq,
            kind=kind,
            party_id=party_id,
            payload=payload,
        )
        self.event_seq += 1
        heapq.heappush(self.events, ev)

    def _align_time_to_service_window(self, hhmm: str) -> float:
        base = (self.open_time // 1440) * 1440
        m = parse_hhmm(hhmm)
        t = base + m
        if t < self.open_time - EPS:
            t += 1440
        return float(t)

    def _value_from_blocks(self, blocks: list[Any], now: float, default: float) -> float:
        for block in blocks:
            start = self._align_time_to_service_window(block.start)
            end = self._align_time_to_service_window(block.end)
            if end <= start:
                end += 1440
            if start <= now < end:
                return float(block.value)
            # Handle wrap-around comparisons in either direction.
            if start - 1440 <= now < end - 1440:
                return float(block.value)
            if start + 1440 <= now < end + 1440:
                return float(block.value)
        return float(default)

    def _arrival_base_rate(self, now: float) -> float:
        cfg = self.config.arrival
        if cfg.model == "piecewise":
            return max(0.0, self._value_from_blocks(cfg.piecewise_rates, now, default=0.0))

        # double_peak
        rate = cfg.double_peak_base_rate
        for peak in cfg.double_peaks:
            center = self._align_time_to_service_window(peak.center)
            dx = now - center
            rate += peak.amplitude * math.exp(-0.5 * (dx / peak.width_minutes) ** 2)
        return max(0.0, rate)

    def _arrival_multiplier(self, now: float, dt_minutes: float) -> float:
        cfg = self.config.arrival
        if cfg.multiplier_model == "none":
            return 1.0
        if cfg.multiplier_model == "sinusoidal":
            arg = (
                2.0
                * math.pi
                * ((now - self.open_time + cfg.sinusoidal_phase_minutes) / cfg.sinusoidal_period_minutes)
            )
            return max(0.05, 1.0 + cfg.sinusoidal_amplitude * math.sin(arg))

        # random_walk ~ Cox-like modulated intensity
        dt_hours = dt_minutes / 60.0
        drift = cfg.random_walk_mean_reversion * (1.0 - self._arrival_rate_walk_state) * dt_hours
        diffusion = cfg.random_walk_sigma * math.sqrt(max(dt_hours, EPS)) * float(self.rng.normal())
        self._arrival_rate_walk_state = max(0.05, self._arrival_rate_walk_state + drift + diffusion)
        return self._arrival_rate_walk_state

    def _reservation_probability(self, now: float) -> float:
        p = self._value_from_blocks(self.config.reservation_probability, now, default=0.5)
        return clip_prob(p)

    def _sample_group_size(self) -> int:
        return int(self.rng.choice(self.group_sizes, p=self.group_probs))

    def _sample_buffet_service_time(self) -> float:
        cfg = self.config.buffet
        if cfg.service_time_jitter_minutes <= 0:
            return cfg.service_time_minutes
        delta = float(self.rng.uniform(-cfg.service_time_jitter_minutes, cfg.service_time_jitter_minutes))
        return max(0.1, cfg.service_time_minutes + delta)

    def _sample_dining_time(self) -> float:
        cfg = self.config.dining_time
        if cfg.model == "uniform":
            return float(self.rng.uniform(cfg.min_minutes, cfg.max_minutes))
        if cfg.model == "triangular":
            return float(self.rng.triangular(cfg.min_minutes, cfg.mode_minutes, cfg.max_minutes))
        if cfg.model == "lognormal":
            sigma = cfg.lognormal_sigma
            mu = math.log(cfg.lognormal_mean_minutes) - (sigma**2) / 2.0
            return float(self.rng.lognormal(mean=mu, sigma=sigma))
        return float(self.rng.gamma(shape=cfg.gamma_shape, scale=cfg.gamma_scale_minutes))

    def _schedule_arrivals(self) -> None:
        cfg = self.config.arrival
        t = float(self.open_time)
        while t < self.close_time - EPS:
            dt = min(cfg.step_minutes, self.close_time - t)
            midpoint = t + 0.5 * dt
            rate_per_hour = self._arrival_base_rate(midpoint) * self._arrival_multiplier(midpoint, dt)
            lam = max(0.0, rate_per_hour) * (dt / 60.0)
            n_arrivals = int(self.rng.poisson(lam))
            if n_arrivals > 0:
                arrival_offsets = self.rng.uniform(0.0, dt, size=n_arrivals)
                for off in arrival_offsets:
                    at = float(t + float(off))
                    payload = {
                        "size": self._sample_group_size(),
                        "reserved": bool(self.rng.random() < self._reservation_probability(at)),
                    }
                    self._push_event(at, "arrival", payload=payload)
            t += dt

    def _queue_key(self, party_id: int) -> tuple[int, int]:
        party = self.parties[party_id]
        if self.config.reservation_priority:
            return (0 if party.reserved else 1, party.id)
        return (0, party.id)

    def _find_candidate_for_table(self, table: Table, ordered_waiting: list[int]) -> int | None:
        for party_id in ordered_waiting:
            party = self.parties.get(party_id)
            if not party or party.state != "waiting_table":
                continue
            if party.size <= table.capacity:
                return party_id
        return None

    def _assign_waiting_parties(self, now: float) -> None:
        changed = True
        while changed:
            changed = False
            ordered_waiting = sorted(self.waiting_table, key=self._queue_key)
            if not ordered_waiting:
                break
            free_tables = [t for t in self.tables if t.occupied_by is None]
            if not free_tables:
                break
            free_tables.sort(key=lambda x: x.capacity)
            for table in free_tables:
                candidate = self._find_candidate_for_table(table, ordered_waiting)
                if candidate is None:
                    continue
                if candidate in self.waiting_table:
                    self.waiting_table.remove(candidate)
                if candidate in ordered_waiting:
                    ordered_waiting.remove(candidate)
                self._assign_table(candidate, table, now)
                changed = True

    def _assign_table(self, party_id: int, table: Table, now: float) -> None:
        party = self.parties[party_id]
        party.table_assigned_time = now
        party.table_id = table.id
        party.table_capacity = table.capacity
        table.occupied_by = party.id
        self._enqueue_buffet(party, now)

    def _enqueue_buffet(self, party: Party, now: float) -> None:
        server_idx = int(np.argmin(self.buffet_server_free))
        start = max(now, self.buffet_server_free[server_idx])
        service = self._sample_buffet_service_time()
        end = start + service
        self.buffet_server_free[server_idx] = end

        party.buffet_queue_enter = now
        if start > now + EPS:
            party.state = "buffet_queue"
            self._push_event(start, "buffet_start", party_id=party.id)
        else:
            party.state = "buffet_service"
            party.buffet_start_time = now
        self._push_event(end, "buffet_done", party_id=party.id)

    def _handle_arrival(self, event: Event) -> None:
        payload = event.payload or {}
        size = int(payload.get("size", self._sample_group_size()))
        reserved = bool(payload.get("reserved", False))
        pid = self.next_party_id
        self.next_party_id += 1

        party = Party(
            id=pid,
            arrival_time=event.time,
            size=size,
            reserved=reserved,
            state="waiting_table",
            table_queue_enter=event.time,
        )
        self.parties[pid] = party
        self.waiting_table.append(pid)

        max_wait = (
            self.config.max_wait_reserved_minutes if reserved else self.config.max_wait_walkin_minutes
        )
        self._push_event(event.time + max_wait, "abandon", party_id=pid)
        self._assign_waiting_parties(event.time)

    def _handle_buffet_start(self, event: Event) -> None:
        party = self.parties.get(event.party_id or -1)
        if not party or party.state != "buffet_queue":
            return
        party.state = "buffet_service"
        party.buffet_start_time = event.time

    def _handle_buffet_done(self, event: Event) -> None:
        party = self.parties.get(event.party_id or -1)
        if not party:
            return
        if party.state not in {"buffet_queue", "buffet_service"}:
            return
        if party.buffet_start_time is None:
            party.buffet_start_time = event.time
        party.buffet_end_time = event.time
        party.state = "eating"
        departure_time = event.time + self._sample_dining_time()
        self._push_event(departure_time, "departure", party_id=party.id)

    def _handle_departure(self, event: Event) -> None:
        party = self.parties.get(event.party_id or -1)
        if not party or party.state != "eating":
            return

        party.state = "departed"
        party.departure_time = event.time
        self.cumulative_served += 1

        if party.table_id is not None:
            table = self.table_by_id.get(party.table_id)
            if table and table.occupied_by == party.id:
                table.occupied_by = None
                if party.table_assigned_time is not None:
                    table.total_occupied_minutes += event.time - party.table_assigned_time

        self._assign_waiting_parties(event.time)

    def _handle_abandon(self, event: Event) -> None:
        party = self.parties.get(event.party_id or -1)
        if not party or party.state != "waiting_table":
            return
        party.state = "left"
        party.left_time = event.time
        self.cumulative_left += 1
        if party.id in self.waiting_table:
            self.waiting_table.remove(party.id)

    def _process_event(self, event: Event) -> None:
        if event.kind == "arrival":
            self._handle_arrival(event)
            return
        if event.kind == "buffet_start":
            self._handle_buffet_start(event)
            return
        if event.kind == "buffet_done":
            self._handle_buffet_done(event)
            return
        if event.kind == "departure":
            self._handle_departure(event)
            return
        if event.kind == "abandon":
            self._handle_abandon(event)
            return
        raise ValueError(f"Unknown event kind: {event.kind}")

    def _active_parties(self) -> list[Party]:
        return [p for p in self.parties.values() if p.state in self.ACTIVE_STATES]

    def _buffet_queue_length(self) -> int:
        return sum(1 for p in self.parties.values() if p.state == "buffet_queue")

    def _update_queue_max(self) -> None:
        self.max_table_queue = max(self.max_table_queue, len(self.waiting_table))
        self.max_buffet_queue = max(self.max_buffet_queue, self._buffet_queue_length())

    def _snapshot(self, now: float) -> dict[str, Any]:
        active = []
        buffet_queue = 0
        buffet_service = 0
        waiting = 0
        eating = 0

        for p in self.parties.values():
            if p.state not in self.ACTIVE_STATES:
                continue
            active.append(
                {
                    "id": p.id,
                    "size": p.size,
                    "reserved": p.reserved,
                    "state": p.state,
                    "table_id": p.table_id,
                    "table_capacity": p.table_capacity,
                    "arrival_time": p.arrival_time,
                }
            )
            if p.state == "waiting_table":
                waiting += 1
            elif p.state == "buffet_queue":
                buffet_queue += 1
            elif p.state == "buffet_service":
                buffet_service += 1
            elif p.state == "eating":
                eating += 1

        tables_payload = [
            {
                "id": t.id,
                "capacity": t.capacity,
                "occupied": t.occupied_by is not None,
                "party_id": t.occupied_by,
            }
            for t in self.tables
        ]
        occupied_tables = sum(1 for t in self.tables if t.occupied_by is not None)

        return {
            "sim_minute": now - self.open_time,
            "clock": format_hhmm(now),
            "counts": {
                "table_queue": waiting,
                "buffet_queue": buffet_queue,
                "buffet_service": buffet_service,
                "eating": eating,
                "active_parties": len(active),
                "served_cumulative": self.cumulative_served,
                "left_cumulative": self.cumulative_left,
            },
            "tables": {
                "occupied": occupied_tables,
                "total": len(self.tables),
                "items": tables_payload,
            },
            "active_parties": active,
        }

    def iter_snapshots(self, snapshot_interval_minutes: float | None = None):
        interval = (
            float(snapshot_interval_minutes)
            if snapshot_interval_minutes is not None
            else float(self.config.snapshot_interval_minutes)
        )
        interval = max(0.1, interval)

        next_snapshot = float(self.open_time)
        self.current_time = float(self.open_time)
        self._update_queue_max()
        yield self._snapshot(self.current_time)

        while self.events:
            next_event_time = float(self.events[0].time)

            while next_snapshot + interval <= next_event_time - EPS:
                next_snapshot += interval
                self.current_time = next_snapshot
                self._update_queue_max()
                yield self._snapshot(self.current_time)

            event_time = float(self.events[0].time)
            self.current_time = event_time
            while self.events and abs(self.events[0].time - event_time) <= EPS:
                event = heapq.heappop(self.events)
                self._process_event(event)
            self._update_queue_max()

            while next_snapshot + interval <= self.current_time + EPS:
                next_snapshot += interval
                self._update_queue_max()
                yield self._snapshot(next_snapshot)

        final_time = max(self.current_time, float(self.close_time))
        self.current_time = final_time
        while next_snapshot + interval <= final_time + EPS:
            next_snapshot += interval
            self._update_queue_max()
            yield self._snapshot(next_snapshot)
        if final_time - next_snapshot > EPS:
            self._update_queue_max()
            yield self._snapshot(final_time)

    def _segment_metrics(self, parties: list[Party]) -> dict[str, float]:
        served = [p for p in parties if p.state == "departed" and p.departure_time is not None]
        left = [p for p in parties if p.state == "left" and p.left_time is not None]
        table_wait = [
            (p.table_assigned_time - p.arrival_time)
            for p in served
            if p.table_assigned_time is not None
        ]
        buffet_wait = [
            (p.buffet_start_time - p.buffet_queue_enter)
            for p in served
            if p.buffet_start_time is not None and p.buffet_queue_enter is not None
        ]
        total_time = [
            (p.departure_time - p.arrival_time) for p in served if p.departure_time is not None
        ]
        return {
            "arrivals_parties": float(len(parties)),
            "served_parties": float(len(served)),
            "left_parties": float(len(left)),
            "service_rate": float(len(served) / len(parties)) if parties else 0.0,
            "avg_table_wait_minutes": avg(table_wait),
            "avg_buffet_wait_minutes": avg(buffet_wait),
            "avg_total_time_minutes": avg(total_time),
            "p90_total_time_minutes": percentile(total_time, 90.0),
        }

    def build_report(self) -> dict[str, Any]:
        all_parties = list(self.parties.values())
        served = [p for p in all_parties if p.state == "departed" and p.departure_time is not None]
        left = [p for p in all_parties if p.state == "left" and p.left_time is not None]

        table_wait_served = [
            (p.table_assigned_time - p.arrival_time)
            for p in served
            if p.table_assigned_time is not None
        ]
        buffet_wait_served = [
            (p.buffet_start_time - p.buffet_queue_enter)
            for p in served
            if p.buffet_start_time is not None and p.buffet_queue_enter is not None
        ]
        buffet_service_time = [
            (p.buffet_end_time - p.buffet_start_time)
            for p in served
            if p.buffet_end_time is not None and p.buffet_start_time is not None
        ]
        dining_time = [
            (p.departure_time - p.buffet_end_time)
            for p in served
            if p.departure_time is not None and p.buffet_end_time is not None
        ]
        total_time = [
            (p.departure_time - p.arrival_time) for p in served if p.departure_time is not None
        ]
        lost_wait = [(p.left_time - p.arrival_time) for p in left if p.left_time is not None]

        sim_minutes = max(self.current_time - self.open_time, 1.0)
        table_minutes = sim_minutes * max(len(self.tables), 1)
        total_occupied = sum(t.total_occupied_minutes for t in self.tables)
        overall_util = total_occupied / table_minutes

        by_capacity: dict[int, dict[str, float]] = {}
        for table in self.tables:
            bucket = by_capacity.setdefault(
                table.capacity,
                {"count": 0.0, "occupied_minutes": 0.0, "utilization": 0.0},
            )
            bucket["count"] += 1.0
            bucket["occupied_minutes"] += table.total_occupied_minutes

        for cap, stats in by_capacity.items():
            denom = stats["count"] * sim_minutes
            stats["utilization"] = stats["occupied_minutes"] / denom if denom > 0 else 0.0
            stats["capacity"] = cap

        reserved_parties = [p for p in all_parties if p.reserved]
        walkin_parties = [p for p in all_parties if not p.reserved]

        return {
            "metadata": {
                "generated_at_utc": datetime.utcnow().isoformat() + "Z",
                "seed": self.seed,
                "open_time": self.config.open_time,
                "close_time": self.config.close_time,
            },
            "summary": {
                "arrivals_parties": len(all_parties),
                "arrivals_customers": int(sum(p.size for p in all_parties)),
                "served_parties": len(served),
                "served_customers": int(sum(p.size for p in served)),
                "left_parties": len(left),
                "service_rate": len(served) / len(all_parties) if all_parties else 0.0,
                "avg_table_wait_minutes": avg(table_wait_served),
                "avg_buffet_wait_minutes": avg(buffet_wait_served),
                "avg_buffet_service_minutes": avg(buffet_service_time),
                "avg_dining_minutes": avg(dining_time),
                "avg_total_time_minutes": avg(total_time),
                "p90_total_time_minutes": percentile(total_time, 90.0),
                "avg_wait_before_leaving_minutes": avg(lost_wait),
                "max_table_queue": self.max_table_queue,
                "max_buffet_queue": self.max_buffet_queue,
                "total_simulated_minutes": sim_minutes,
                "overtime_after_close_minutes": max(0.0, self.current_time - self.close_time),
                "table_utilization_overall": overall_util,
            },
            "segments": {
                "reserved": self._segment_metrics(reserved_parties),
                "walkin": self._segment_metrics(walkin_parties),
            },
            "table_utilization_by_capacity": sorted(by_capacity.values(), key=lambda x: x["capacity"]),
        }

    def run(
        self,
        include_timeseries: bool = True,
        snapshot_interval_minutes: float | None = None,
    ) -> dict[str, Any]:
        timeseries = []
        for snapshot in self.iter_snapshots(snapshot_interval_minutes=snapshot_interval_minutes):
            if include_timeseries:
                timeseries.append(snapshot)

        report = self.build_report()
        return {
            "report": report,
            "timeseries": timeseries,
        }


def aggregate_reports(reports: list[dict[str, Any]]) -> dict[str, Any]:
    if not reports:
        return {}

    key_names = [
        "arrivals_parties",
        "served_parties",
        "left_parties",
        "service_rate",
        "avg_table_wait_minutes",
        "avg_buffet_wait_minutes",
        "avg_total_time_minutes",
        "p90_total_time_minutes",
        "table_utilization_overall",
        "max_table_queue",
        "max_buffet_queue",
    ]
    values = {k: [] for k in key_names}
    for report in reports:
        summary = report.get("summary", {})
        for k in key_names:
            values[k].append(float(summary.get(k, 0.0)))

    aggregate = {}
    for k, arr in values.items():
        aggregate[k] = {
            "mean": avg(arr),
            "p10": percentile(arr, 10.0),
            "p50": percentile(arr, 50.0),
            "p90": percentile(arr, 90.0),
        }
    return aggregate
