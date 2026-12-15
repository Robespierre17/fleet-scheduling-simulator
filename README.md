![Helios week, scheduling delta](examples/replan.png)

Live demo: https://robespierre17.github.io/fleet-scheduling-simulator/

Helios Imaging, 18-24 Jan 2027. The tiles are the scheduling delta. Both plans play value-first. Oldest-first is a reference queue, not the headline.

## Run it

Python 3.11+.

```bash
uv sync --group dev
uv run fss summary
uv run fss plan --html /tmp/helios-plan.html
uv run pytest
```

The page is [examples/helios-plan.html](examples/helios-plan.html).

## Headline

Scheduling, both value-first. Net **−3.38 GB**: one rescued pass **+8.13 GB** (HELIOS-1, Troll TR-3 to TR-4, 24 Jan 05:15Z; the booked plan already keeps the 120 s that do not overlap), repoint gaps **−11.51 GB**. Value-weighted latency 7.4 h to 7.5 h. Unweighted 12.6 h to 12.8 h. On-time bytes stay 88%. Conflict 8 min to 0. Cancelled bookings **$198.73**. Trim refunds **$1,045.80**, pro rata, and only if the provider agrees.

Playback policy on the booked plan: value-weighted latency 11.9 h to 7.4 h, unweighted 11.9 h to 12.6 h, on time 35% to 88%. Archive Co-op still aboard goes 54 GB to 187.96 GB. Bytes left on board stay 234.01 GB.

A wake at 23 Jan 20:00Z is inside the KSAT 12 h lead, so the conflict stays 482 s and delivery is −1.52 GB. `fss assumptions`. Customers are synthetic and rotate by orbit index.
