#!/usr/bin/env python3
"""Summarize synthetic scheduler runs without disclosing tenant content."""
import json
import os
from pathlib import Path


bots = os.environ['T4PANEL_CAPACITY_IDS'].split()
runs, states = [], []
for bot in bots:
    tree = Path('/t4panel') / bot
    starts = [int(value) for value in (tree / 'starts').read_text().splitlines()]
    ends = [int(value) for value in (tree / 'ends').read_text().splitlines()]
    if not starts or not ends or len(starts) < len(ends) or (tree / 'overlap').exists():
        raise SystemExit('invalid or overlapping synthetic cron run')
    if ends[0] <= starts[0]:
        raise SystemExit('invalid synthetic cron timestamps')
    runs.append((starts[0], ends[0]))
    states.append(json.loads((Path('/var/lib/t4panel-scheduler') / (bot + '.json')).read_text()))
first = min(start for start, _ in runs)
last = max(end for _, end in runs)
spreads = sorted((start - first) / 1_000_000 for start, _ in runs)
events = sorted([(start, 1) for start, _ in runs] + [(end, -1) for _, end in runs])
active, peak = 0, 0
for _, change in events:
    active += change
    peak = max(peak, active)
if peak > 4:
    raise SystemExit('scheduler exceeded four worker slots')
cgroup = Path('/sys/fs/cgroup')
memory_limit = int((cgroup / 'memory.max').read_text())
swap_limit = int((cgroup / 'memory.swap.max').read_text())
cpu_quota = (cgroup / 'cpu.max').read_text().strip()
if memory_limit != 1024 ** 3 or swap_limit != 0 or cpu_quota != '200000 100000':
    raise SystemExit('container hardware limits were not applied')
result = {
    'tenants': len(bots), 'workload': os.getenv('T4PANEL_CAPACITY_WORKLOAD', 'sleep'), 'worker_limit': 4,
    'first_start_spread_p50_ms': round(spreads[(len(spreads) - 1) // 2], 1),
    'first_start_spread_p95_ms': round(spreads[((len(spreads) * 95 + 99) // 100) - 1], 1),
    'first_start_spread_max_ms': round(spreads[-1], 1),
    'first_start_to_last_completion_ms': round((last - first) / 1_000_000, 1),
    'peak_first_run_concurrency': peak,
    'cpu_seconds_since_scheduler_start': round(int(os.environ['T4PANEL_CAPACITY_CPU_US']) / 1_000_000, 3),
    'cpu_seconds_from_first_start_to_completion_observation': round(int(os.environ['T4PANEL_CAPACITY_BUSY_CPU_US']) / 1_000_000, 3),
    'container_memory_peak_bytes_including_setup': int((cgroup / 'memory.peak').read_text()),
    'capacity_skips': sum(state.get('capacity_skips', 0) for state in states),
    'capacity_coalesced': sum(state.get('capacity_coalesced', 0) for state in states),
}
if result['workload'] == 'sleep':
    result['fake_cron_seconds'] = 1
else:
    durations = sorted((end - start) / 1_000_000 for start, end in runs)
    result['php_transaction_job_p95_ms'] = round(durations[(len(durations) * 95 + 99) // 100 - 1], 1)
print('CAPACITY_JSON=' + json.dumps(result, sort_keys=True), flush=True)
