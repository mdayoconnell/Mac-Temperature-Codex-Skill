#!/usr/bin/env python3
"""Read Apple Silicon thermal metrics from macmon and apply guardrails."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
from collections.abc import Sequence
from typing import Any


EXIT_OK = 0
EXIT_CRITICAL = 2
EXIT_UNAVAILABLE = 3


def positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def nonnegative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read macmon temperatures and flag configurable thermal guardrails."
    )
    parser.add_argument(
        "--samples",
        type=nonnegative_int,
        default=1,
        help="number of samples; 0 monitors until interrupted (default: 1)",
    )
    parser.add_argument(
        "--interval",
        type=positive_float,
        default=1.0,
        help="seconds between samples (default: 1)",
    )
    parser.add_argument("--warn-cpu", type=positive_float, default=85.0)
    parser.add_argument("--critical-cpu", type=positive_float, default=95.0)
    parser.add_argument("--warn-gpu", type=positive_float, default=85.0)
    parser.add_argument("--critical-gpu", type=positive_float, default=95.0)
    parser.add_argument(
        "--critical-consecutive",
        type=positive_int,
        default=2,
        help="consecutive critical samples required for exit status 2 (default: 2)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit compact JSON lines instead of human-readable lines",
    )
    parser.add_argument(
        "--macmon",
        metavar="PATH",
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args(argv)

    if args.warn_cpu >= args.critical_cpu:
        parser.error("--warn-cpu must be lower than --critical-cpu")
    if args.warn_gpu >= args.critical_gpu:
        parser.error("--warn-gpu must be lower than --critical-gpu")
    return args


def usable_number(value: Any, *, temperature: bool = False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    parsed = float(value)
    if temperature and parsed <= 0:
        return None
    return parsed


def classify(
    cpu_temp: float | None,
    gpu_temp: float | None,
    args: argparse.Namespace,
) -> str:
    if cpu_temp is None and gpu_temp is None:
        return "unavailable"
    if (cpu_temp is not None and cpu_temp >= args.critical_cpu) or (
        gpu_temp is not None and gpu_temp >= args.critical_gpu
    ):
        return "critical"
    if (cpu_temp is not None and cpu_temp >= args.warn_cpu) or (
        gpu_temp is not None and gpu_temp >= args.warn_gpu
    ):
        return "elevated"
    return "below_guardrail"


def reading_from_payload(
    payload: dict[str, Any], args: argparse.Namespace, critical_streak: int
) -> dict[str, Any]:
    temp = payload.get("temp")
    if not isinstance(temp, dict):
        temp = {}

    cpu_temp = usable_number(temp.get("cpu_temp_avg"), temperature=True)
    gpu_temp = usable_number(temp.get("gpu_temp_avg"), temperature=True)
    status = classify(cpu_temp, gpu_temp, args)
    next_streak = critical_streak + 1 if status == "critical" else 0

    return {
        "timestamp": payload.get("timestamp"),
        "status": status,
        "cpu_temp_c": cpu_temp,
        "gpu_temp_c": gpu_temp,
        "cpu_power_w": usable_number(payload.get("cpu_power")),
        "gpu_power_w": usable_number(payload.get("gpu_power")),
        "soc_power_w": usable_number(payload.get("all_power")),
        "critical_streak": next_streak,
        "guardrails_c": {
            "cpu_warn": args.warn_cpu,
            "cpu_critical": args.critical_cpu,
            "gpu_warn": args.warn_gpu,
            "gpu_critical": args.critical_gpu,
            "critical_consecutive": args.critical_consecutive,
        },
    }


def display_number(value: float | None, suffix: str) -> str:
    return "n/a" if value is None else f"{value:.1f}{suffix}"


def emit(reading: dict[str, Any], json_output: bool) -> None:
    if json_output:
        print(json.dumps(reading, separators=(",", ":")), flush=True)
        return

    timestamp = reading["timestamp"] or "unknown-time"
    print(
        " ".join(
            [
                str(timestamp),
                f"status={reading['status']}",
                f"CPU={display_number(reading['cpu_temp_c'], 'C')}",
                f"GPU={display_number(reading['gpu_temp_c'], 'C')}",
                f"CPU_power={display_number(reading['cpu_power_w'], 'W')}",
                f"GPU_power={display_number(reading['gpu_power_w'], 'W')}",
                f"SoC_power={display_number(reading['soc_power_w'], 'W')}",
                f"critical_streak={reading['critical_streak']}",
            ]
        ),
        flush=True,
    )


def resolve_macmon(explicit_path: str | None) -> str | None:
    if explicit_path:
        return explicit_path
    return shutil.which("macmon")


def run(argv: Sequence[str]) -> int:
    args = parse_args(argv)

    if platform.system() != "Darwin" or platform.machine() != "arm64":
        print("thermal-guard requires an Apple Silicon Mac (Darwin arm64).", file=sys.stderr)
        return EXIT_UNAVAILABLE

    macmon = resolve_macmon(args.macmon)
    if not macmon:
        print("macmon is not installed. With Homebrew, run: brew install macmon", file=sys.stderr)
        return EXIT_UNAVAILABLE

    interval_ms = max(1, round(args.interval * 1000))
    command = [
        macmon,
        "pipe",
        "--samples",
        str(args.samples),
        "--interval",
        str(interval_ms),
    ]

    process: subprocess.Popen[str] | None = None
    usable_samples = 0
    critical_streak = 0
    reached_critical_guardrail = False
    parse_error: str | None = None

    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as error:
                parse_error = f"macmon returned invalid JSON: {error}"
                break
            if not isinstance(payload, dict):
                parse_error = "macmon returned JSON that was not an object"
                break

            reading = reading_from_payload(payload, args, critical_streak)
            critical_streak = int(reading["critical_streak"])
            emit(reading, args.json)

            if reading["status"] != "unavailable":
                usable_samples += 1
            if critical_streak >= args.critical_consecutive:
                reached_critical_guardrail = True
                break
    except FileNotFoundError:
        print(f"macmon executable was not found: {macmon}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    except KeyboardInterrupt:
        return EXIT_OK if usable_samples else EXIT_UNAVAILABLE
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    assert process is not None
    stderr = ""
    if process.stderr is not None:
        stderr = process.stderr.read().strip()

    if parse_error:
        print(parse_error, file=sys.stderr)
        return EXIT_UNAVAILABLE
    if reached_critical_guardrail:
        print(
            f"thermal-guard: critical guardrail reached for {critical_streak} consecutive samples",
            file=sys.stderr,
        )
        return EXIT_CRITICAL
    if process.returncode not in (0, -15) and not usable_samples:
        detail = f": {stderr}" if stderr else ""
        print(f"macmon failed with exit status {process.returncode}{detail}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    if not usable_samples:
        detail = f" macmon said: {stderr}" if stderr else ""
        print(f"no usable CPU or GPU temperature samples were returned.{detail}", file=sys.stderr)
        return EXIT_UNAVAILABLE
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
