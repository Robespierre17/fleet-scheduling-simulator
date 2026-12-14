![Helios week, booked against the replan](examples/replan.png)

Helios Imaging, 18-24 Jan 2027. Two wakes replan the booked week: the Troll frame-sync holes switch playback to customer value, and the Tuesday review deconflicts what the lead time still allows.

## Run it

Python 3.11+.

```bash
uv sync --group dev
uv run fss summary
uv run fss plan --html /tmp/helios-plan.html
uv run pytest
```

The checked-in page is [examples/helios-plan.html](examples/helios-plan.html).

## Headline

+10.04 GB delivered. Customer latency 11.9 h to 7.4 h. On-time bytes 35% to 89%. $830.83 saved. Station conflict 8 min to 0. The 1.06 GB already missing stays missing.

Recorder free space at the peak stays 174.57 GB. The rescued pass is after that peak, so the fleet ends 10.04 GB emptier.

The search is greedy, then local: one invoice, the mask, a free dish, a shortened handover. It is explainable, and it is not a global optimum. Assumptions: `fss assumptions`. Synthetic, not for operations.
