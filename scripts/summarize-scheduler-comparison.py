#!/usr/bin/env python3
"""Summarize repeated synthetic scheduler measurements from one CI runner."""
import json
from pathlib import Path
import statistics
import sys


root = Path(sys.argv[1])
metrics = ('first_start_spread_p95_ms', 'first_start_to_last_completion_ms',
           'cpu_seconds_since_scheduler_start', 'cpu_seconds_from_first_start_to_completion_observation',
           'container_memory_peak_bytes_including_setup')
summary = {}
for variant in ('baseline', 'candidate'):
    rows = [json.loads((root / f'{variant}-{index}.json').read_text()) for index in range(1, 4)]
    if any(row['tenants'] != 50 or row['fake_cron_seconds'] != 1 or row['worker_limit'] != 4 for row in rows):
        raise SystemExit('invalid comparison fixture')
    summary[variant] = {metric: statistics.median(row[metric] for row in rows) for metric in metrics}
    summary[variant]['capacity_skips'] = sum(row['capacity_skips'] for row in rows)
    summary[variant]['capacity_coalesced'] = sum(row['capacity_coalesced'] for row in rows)
    summary[variant]['peak_first_run_concurrency'] = max(row['peak_first_run_concurrency'] for row in rows)
summary['candidate_percent_change'] = {
    metric: round((summary['candidate'][metric] / summary['baseline'][metric] - 1) * 100, 1)
    for metric in metrics if summary['baseline'][metric]
}
text = json.dumps(summary, indent=2, sort_keys=True) + '\n'
(root / 'summary.json').write_text(text)
print(text, flush=True)
