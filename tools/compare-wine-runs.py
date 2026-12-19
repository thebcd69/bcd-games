#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Compare private BCD traces. Input is one plain-text log per completed run.

Keep device, scene, graphics settings, cache state and controller activity
constant. Report medians of individual sessions, never pooled percentiles.
Do not echo game names, log lines, filenames or personal data.
"""
import argparse
import re
from pathlib import Path
from statistics import median

ENGINES = ("11.4", "12.0-rc2")


def fields(text):
    values = {}
    for token in text.strip().split():
        key, sep, value = token.partition("=")
        if not key or not sep or not value or key in values:
            raise ValueError("Malformed or repeated trace field.")
        values[key] = value
    return values


def number(row, name):
    text = row.get(name, "")
    if not text.isascii() or not text.isdecimal() or len(text) > 20 or int(text) >= 2 ** 64:
        raise ValueError("Missing or invalid " + name)
    return int(text)


def rpc_metrics(perf, frames):
    """Active clocks are available on the experimental engine only."""
    paths = (("pipe", "Server pipe"), ("direct", "Direct RPC"), ("acquire", "Section lock"))
    present = any(k.startswith(tuple(name + "_" for name, _ in paths)) for k in perf)
    if "rpc_snapshot" in perf:
        if perf["engine"] != ENGINES[1] or perf["rpc_snapshot"] != "busy" or present:
            raise ValueError("Conflicting Wine clock snapshot.")
        return {}
    if not present:
        return None
    if perf["engine"] != ENGINES[1]:
        raise ValueError("Unexpected active clocks in a control run.")
    values = {}
    for name, label in paths:
        calls, elapsed, maximum, slow = (number(perf, name + suffix)
                                        for suffix in ("_n", "_us", "_max_us", "_ge1ms"))
        if slow > calls or maximum > elapsed or (not calls and elapsed):
            raise ValueError("Inconsistent Wine 12 clock totals.")
        values[label + " calls/1k"] = calls * 1000 / frames
        values[label + " ms/1k"] = elapsed / frames
        values[label + " mean us"] = elapsed / calls if calls else None
        values[label + " max ms"] = maximum / 1000 if calls else None
        values[label + " >=1 ms/1k"] = slow * 1000 / frames
    return values


def environment(line, seen):
    # The launch banner and Wine's announcement exist independently of the
    # perf trace. Never compare the changing 'available' memory estimate.
    if "[device] model=" in line:
        banner = line.partition("[device] model=")[2].strip()
        match = re.match(r"(\S+) idiom=\S+( on-mac=1)? os=(.+?) ram=(\d+MB)\b", banner)
        if match:
            seen["device"].add(match.groups())
    elif "[fastsync] mode=" in line:
        match = re.search(r"\[fastsync\] mode=(auto|on|cells) peek=(on|off) sem=(on|off) "
                          r"cells=(\d+) cap=(\d+)us spin=(\d+)us auto=(\d+)/10s\b", line)
        if match:
            seen["sync"].add(match.groups())
    elif "[madsync] ml1058 in-process synchronisation ENABLED" in line:
        seen["sync"].add(("madsync",))


def sample(lines):
    session = result = None
    seen = {"device": set(), "sync": set()}
    for line in lines:
        if result is None:
            environment(line, seen)
        if "[session] " in line:
            session = None
            text = line.split("[session] ", 1)[1].strip()
            if text.startswith("length=") and " game=" in text:
                head, game = text.split(" game=", 1)
                session = dict(fields(head), game=game)
        elif "[wine-perf] " in line:
            perf = fields(line.split("[wine-perf] ", 1)[1])
            summary, session = session, None
            if perf.get("partial") == "1":
                continue
            if result:
                raise ValueError("Use one completed run per log.")
            if (not summary or not summary["game"] or summary.get("partial", "0") != "0"
                    or perf.get("partial") != "0" or perf.get("engine") not in ENGINES
                    or perf.get("sync_cfg") not in {"wine", "madsync", "fastsync"}):
                raise ValueError("Unpaired summary or unexpected Wine engine.")
            frames = number(perf, "frames")
            if frames != number(summary, "frames") or frames < 100:
                raise ValueError("Inconsistent frame counts or fewer than 100 render intervals.")
            active = number(perf, "active_us")
            p50, p90, p99, slow = (number(perf, k) for k in ("p50_us", "p90_us", "p99_us", "slow1_mean_us"))
            if not active or not 0 < p50 <= p90 <= p99 or slow < p99:
                raise ValueError("Invalid frame times.")
            if summary.get("lpm") not in {"0", "1"} or summary.get("thermal") not in {
                    "nominal", "fair", "serious", "critical"}:
                raise ValueError("Missing thermal or power state.")
            identity = tuple(summary.get(k) for k in ("game", "api", "res", "mfx", "cap", "lpm"))
            identity += (perf["sync_cfg"], "made" in summary)
            p999 = number(perf, "p999_us") if frames >= 1000 else None
            # Historical traces recorded P99.9 only. A missing mean is not the percentile.
            slow01 = number(perf, "slow01_mean_us") if "slow01_mean_us" in perf else None
            if p999 is not None and p999 < p99 or (slow01 is not None and
                    (p999 is None or slow01 < max(slow, p999))):
                raise ValueError("Inconsistent 0.1% tail.")
            metrics = {"Active FPS": 1e6 * frames / active,
                       "Low FPS from P99": 1e6 / p99,
                       "Slowest 1% FPS": 1e6 / slow,
                       "P50 ms": p50 / 1000, "P90 ms": p90 / 1000, "P99 ms": p99 / 1000,
                       "P99.9 ms": p999 / 1000 if p999 else None,
                       "Slowest 0.1% FPS": 1e6 / slow01 if slow01 else None}
            # 1 us per frame equals 1 ms per thousand frames.
            for key, label in (("stall_us", "Stall ms"), ("main_wait_us", "Main wait ms"),
                               ("ms_lock_us", "Madsync lock ms"), ("alert_us", "Alert ms"),
                               ("wake_us", "Wake ms")):
                metrics[label + "/1k"] = number(perf, key) / frames
            for key, label in (("req", "Requests"), ("waits", "Waits"), ("timeouts", "Timeouts"),
                               ("ms_lock_n", "Lock calls"), ("stalls", "Stalls")):
                metrics[label + "/1k"] = number(perf, key) * 1000 / frames
            metrics["Requested ms/1k"] = number(perf, "requested_us") / frames if "requested_us" in perf else None
            for key, label in (("alert_n", "Alerts"), ("wake_n", "Wakes")):
                metrics[label + "/1k"] = number(perf, key) * 1000 / frames if key in perf else None
            result = (identity, perf["engine"], summary["thermal"], metrics, rpc_metrics(perf, frames))
    if result is None:
        raise ValueError("No complete Performance trace. End the game and save the log.")
    if any(len(values) > 1 for values in seen.values()):
        raise ValueError("Conflicting device or sync announcements in one run.")
    return result + (next(iter(seen["device"]), None), next(iter(seen["sync"]), None))


def compare(samples):
    if len({row[0] for row in samples}) != 1:
        raise ValueError("Check the game, API, resolution, upscaling, cap, power, sync and generated frames.")
    for index, label in ((5, "device model, OS or RAM"), (6, "effective sync mode or parameters")):
        if len({row[index] for row in samples if row[index] is not None}) > 1:
            raise ValueError("Runs differ in " + label + ".")
    groups = [[row[3] for row in samples if row[1] == e] for e in ENGINES]
    if not all(groups):
        raise ValueError("Supply at least one complete run from each engine.")
    result = ["Run medians     11.4 (n=%d)      12.0-rc2 (n=%d)" % tuple(map(len, groups))]
    for label in groups[0][0]:
        values = [[row[label] for row in group] for group in groups]
        if any(None in group for group in values):
            continue
        a, b = map(median, values)
        result.append(f"{label:<21} {a:12.3f} {b:12.3f}")
    clocks = [row[4] for row in samples if row[1] == ENGINES[1]]
    if all(clocks):
        result.append("Wine 12.0-rc2 only     Run medians")
        for label in clocks[0]:
            values = [row[label] for row in clocks]
            if None not in values:
                result.append(f"{label:<24} {median(values):10.3f}")
    elif any(clock is not None for clock in clocks):
        result.append("Active clocks incomplete for some Wine 12 runs. Detailed comparison omitted.")
    if len({row[2] for row in samples}) > 1 or any(row[2] in ("serious", "critical") for row in samples):
        result.append("Thermal states differ or reached serious. Repeat with the device cool.")
    if min(map(len, groups)) < 3:
        result.append("Preliminary. Collect at least three alternating runs per engine.")
    if not all(samples[0][0][i] for i in (1, 2)):
        result.append("API or resolution missing. Match both manually.")
    if not all(row[5] for row in samples):
        result.append("Device banner unavailable for some runs. Check hardware and OS manually.")
    if not all(row[6] for row in samples):
        result.append("Check actual sync overrides manually. A silent fastsync log does not prove it was disabled.")
    result.append("Confirm the same device, scene and settings. Wait counters overlap. /1k means per 1,000 render intervals.")
    return "\n".join(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", type=Path)
    args = parser.parse_args()
    samples = []
    seen = set()
    for n, path in enumerate(args.logs, 1):
        try:
            st = path.stat()
            key = (st.st_dev, st.st_ino)
            if not path.is_file() or key in seen:
                raise ValueError("Use distinct regular files.")
            seen.add(key)
            with path.open(encoding="utf-8", errors="replace") as log:
                samples.append(sample(log))
        except OSError:
            parser.error(f"Cannot read log {n}.")
        except ValueError as error:
            parser.error(f"Log {n}. {error}")
    try:
        print(compare(samples))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
