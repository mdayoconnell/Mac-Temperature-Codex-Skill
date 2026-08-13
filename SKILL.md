---
name: thermal-guard
description: Read and monitor Apple Silicon CPU and GPU temperatures with macmon before and during long-running local work. Use when the user asks about Mac temperature, heat, thermal pressure, overheating, cooling, throttling, or safe execution of CPU/GPU-intensive commands such as builds, tests, benchmarks, media processing, or local model workloads.
---

# Thermal Guard

Use the bundled reader to collect compact, machine-readable thermal snapshots without `sudo`. Treat its thresholds as user-configurable operating guardrails, not hardware damage limits.

## Check the dependency

Run:

```bash
command -v macmon
```

If it is missing on an Apple Silicon Mac with Homebrew, ask before installing it, then use:

```bash
brew install macmon
```

Do not use this workflow on Intel Macs. Report that `macmon` requires Apple Silicon and choose another documented reader only with the user's approval.

## Take a baseline

Prefer three readings so one transient sample does not drive the decision:

```bash
python3 "$HOME/.agents/skills/thermal-guard/scripts/read_thermals.py" --samples 3 --interval 1
```

The default guardrails are 85 C for `elevated` and 95 C for `critical`. A sensor value of zero is reported as unavailable. Interpret results as follows:

- `below_guardrail`: observed temperatures are below the configured warning guardrail.
- `elevated`: at least one observed temperature reached the warning guardrail.
- `critical`: at least one observed temperature reached the critical guardrail.
- `unavailable`: no usable CPU or GPU temperature was present in that sample.

Do not describe `below_guardrail` as a guarantee of safety. Do not diagnose hardware damage from these readings.

## Monitor interruptible work

For an interruptible CPU/GPU-heavy command, start the reader in a separate execution session before starting the workload:

```bash
python3 "$HOME/.agents/skills/thermal-guard/scripts/read_thermals.py" --samples 0 --interval 5 --critical-consecutive 2
```

Then run the workload separately and poll both sessions at reasonable intervals. The reader exits with status 2 after the configured number of consecutive critical samples. If that happens, interrupt an ordinary build, test, benchmark, media encode, or local model workload; report the readings and let the Mac cool before asking whether to resume.

Never automatically interrupt firmware or OS updates, disk repair, database migration, or another operation that may be corrupted by cancellation. Warn the user instead, and do not claim that the operation is thermally guarded.

Stop the monitoring session when the workload ends. Do not leave an indefinite reader running.

## Adjust or automate output

Pass different guardrails only when the user requests them or the workload has a documented reason:

```bash
python3 "$HOME/.agents/skills/thermal-guard/scripts/read_thermals.py" --samples 3 --warn-cpu 90 --critical-cpu 100
```

Use JSON lines when another script will consume the readings:

```bash
python3 "$HOME/.agents/skills/thermal-guard/scripts/read_thermals.py" --samples 3 --json
```

Exit statuses are 0 for a completed readable run, 2 when the consecutive critical guardrail is reached, and 3 for an unavailable reader or unusable metrics.
