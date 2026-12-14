"""Every planning assumption, in one place.

Orbit, recorder, playback, booking minimum, and antenna turnaround come from
sire. Prices and lead times are a fictional Helios contract. They are not
KSAT or AWS tariffs.
"""

from __future__ import annotations

from dataclasses import dataclass

from sire.assumptions import (
    GSDA_COMMIT,
    MIN_BOOKING_DURATION_S,
    MIN_BOOKING_ELEVATION_DEG,
    NOMINAL_PLAYBACK_FRACTION,
    SETUP_SECONDS,
    SSR_CAPACITY_BYTES,
    TEARDOWN_SECONDS,
)

SIRE_COMMIT = "4482324f570b03b66daa368030376dbb5d2e5b9a"

# Fictional Helios contract. Not a published provider price.
KSAT_X_USD_PER_MIN = 42.0
KSAT_S_USD_PER_MIN = 8.0
AWS_X_USD_PER_MIN = 22.0

# Inside this window a change is refused and the invoice stands.
KSAT_LEAD_S = 12 * 3600.0
AWS_LEAD_S = 1 * 3600.0
PLAN_LEAD_S = 0.0
EXTERNAL_LEAD_S = 0.0

# Contract billing minimum. Not sire's 120 s rule for counting a second invoice.
BILLING_MINIMUM_S = 60.0

# Repoint margin when a handover is shortened. Inside the 30-60 s class.
HANDOVER_GUARD_S = 45.0

# How many of the earliest requested shortens the provider declines.
PROVIDER_DECLINED_TRIMS = 1

# A handover remnant shorter than this is dropped. Acquisition would use it up.
REMAINDER_MIN_S = 60.0

# One orbit to uplink a new playback list. sire's period, not a new orbit model.
PLAYBACK_UPLINK_ORBITS = 1.0

# Prior-orbit backlog is the recorder's initial fill. It is not a customer order.
PRIOR_CUSTOMER_ID = "prior-orbit"
PRIOR_VALUE = 1.0
PRIOR_DEADLINE_S = 72 * 3600.0

# Tie break only. The Helios week does not sample.
SEED = 20270118

# Local search cap. The Helios week settles in a handful of passes.
SEARCH_PASSES = 12


@dataclass(frozen=True)
class Customer:
    """One imaging customer. Value is a weight, not a price."""

    id: str
    name: str
    value: float
    deadline_s: float


# Orbit index modulo this tuple. Explainable, and the same on every run.
CUSTOMERS: tuple[Customer, ...] = (
    Customer("aurora-agri", "Aurora Agri", 5.0, 6 * 3600.0),
    Customer("harbor-watch", "Harbor Watch", 3.0, 12 * 3600.0),
    Customer("atlas-map", "Atlas Map", 2.0, 24 * 3600.0),
    Customer("archive-coop", "Archive Co-op", 1.0, 72 * 3600.0),
)


def customer_for_index(index: int) -> Customer:
    """The customer for collect ``index``, starting at zero."""
    if index < 0:
        raise ValueError("collect index must be >= 0")
    return CUSTOMERS[index % len(CUSTOMERS)]


def tie_rank(seed: int, key: str) -> int:
    """Stable tie break. Python's hash() is not stable across processes."""
    acc = seed & 0xFFFFFFFF
    for char in key:
        acc = ((acc * 16777619) ^ ord(char)) & 0xFFFFFFFF
    return acc


def assumption_lines() -> list[str]:
    """Sentences printed by ``fss assumptions`` and copied into the HTML page."""
    customers = ", ".join(
        f"{item.name} value {item.value:.0f} deadline {item.deadline_s / 3600:.0f} h"
        for item in CUSTOMERS
    )
    return [
        (
            "Times are UTC. Bytes are decimal, rates are information rates. The timeline "
            "is gsda schema 1.1.0 from ground-system-data-adapter commit "
            f"{GSDA_COMMIT}, as vendored by satellite-incident-replay commit {SIRE_COMMIT}."
        ),
        (
            "Orbit, recorder, one-shot playback, steered-beam antenna, and the "
            f"{MIN_BOOKING_DURATION_S:.0f} s / {MIN_BOOKING_ELEVATION_DEG:.0f} deg booking "
            "minimum are sire's. They are not restated as different numbers. "
            f"The recorder is {SSR_CAPACITY_BYTES / 1e9:.0f} GB with a 45% initial fill. "
            "One 360 s collect per orbit at 400 Mbit/s is also the imaging duty cycle. "
            "A second collect in the same orbit is not scheduled. No battery, thermal, "
            "or transmitter-current samples are invented. S-band does not touch the recorder. "
            f"Future payload delivery is {NOMINAL_PLAYBACK_FRACTION:.0%} of the information "
            "rate over the window that is actually scheduled. CCSDS framing overhead is "
            "folded into that fraction, not applied again."
        ),
        (
            "The site mask is gsda's site table, 5 deg, strict. A pass under the mask is "
            "not kept. The booking minimum is sire's rule for calling a second invoice "
            "real, not a second mask. A single pass between 5 and 10 deg stays."
        ),
        (
            "One commercial network per visibility. The CCSDS row is the operator plan "
            "and is not an invoice. A Svalbard plan row that matches one KSAT booking "
            "stays; it is the same reservation. A second commercial booking is cancelled "
            "when that provider's lead time still allows it."
        ),
        (
            "Lead times are a fictional Helios contract. KSAT refuses a change inside "
            f"{KSAT_LEAD_S / 3600:.0f} h of AOS. AWS refuses a change inside "
            f"{AWS_LEAD_S / 3600:.0f} h. The operator plan and an external spacecraft "
            "pass have no lead time. Inside the lead time the booking is frozen and the "
            "invoice stands. A contact that has already ended is frozen too."
        ),
        (
            "Prices are fictional, in a commercial LEO range, and are not a KSAT or AWS "
            f"quote. KSAT X-band is ${KSAT_X_USD_PER_MIN:.0f} per minute, KSAT S-band is "
            f"${KSAT_S_USD_PER_MIN:.0f} per minute, AWS X-band is ${AWS_X_USD_PER_MIN:.0f} "
            f"per minute. The billing minimum is {BILLING_MINIMUM_S / 60:.0f} minute, "
            "separate from the booking minimum above. "
            "A contact that was attempted is billed, including a failed pass. "
            "failed_to_schedule is not billed. A cancellation outside the lead time is "
            "not billed. A shortened booking is refunded pro rata on the minutes given "
            "back. Many providers bill the reserved minutes anyway, so that trim line "
            "is a saving only when the provider agrees."
        ),
        (
            "An unresolved station conflict keeps the higher-elevation spacecraft for the "
            "whole pass. The other keeps the seconds that do not overlap. sire's "
            "storage-stress rule drops the whole lower pass; that rule is a fill check, "
            "and it is not this delivery model. A same-spacecraft X-band overlap, under "
            "the steered beam, keeps the faster side and withholds the overlap on the "
            "slower side. "
            f"The replan moves the lower spacecraft to a free sibling dish when "
            f"{SETUP_SECONDS / 60:.0f} min of setup and {TEARDOWN_SECONDS / 60:.0f} min of "
            "teardown are clear for both the moved pass and the neighbours already on "
            "that dish. The same AOS and LOS are used: visibility belongs to the site. "
            f"A shorten leaves a {HANDOVER_GUARD_S:.0f} s repoint gap, inside the "
            "30-60 s class. "
            f"A remainder under {REMAINDER_MIN_S:.0f} s is dropped. The provider must "
            f"accept a move or a shorten. This run declines the earliest "
            f"{PROVIDER_DECLINED_TRIMS} shorten and accepts the rest. A real network "
            "can refuse any of them."
        ),
        (
            "There is no playback log in the file. Oldest-first is a reference queue, "
            "not a claim about the list Helios flew. The scheduling comparison plays "
            "both plans value-first, so a latency change is the bookings, not the queue. "
            "The playback-policy comparison is the booked plan only. Value-first after "
            f"the frame-sync review can be on board {PLAYBACK_UPLINK_ORBITS:.0f} orbit "
            "later. That list is a counterfactual: it re-labels products inside passes "
            "the file already shows as completed, and it does not change their byte "
            "counts. It dumps higher customer value first, then least slack, then oldest. "
            "The prior-orbit backlog is the 45% initial fill at value "
            f"{PRIOR_VALUE:.0f}. It is in the recorder and out of the customer latency "
            "figure. Latency runs from the end of the collect to the LOS that finishes "
            "the product. Unweighted latency weights bytes, not customer value."
        ),
        (
            "Customers and their deadlines are synthetic. They rotate with the orbit "
            f"index: {customers}. No random draw. The seed breaks exact ties only. "
            "A provider on an avoid list loses a tie against an equal window. This week "
            "the KSAT window is already longer, so no avoid list is applied. "
            "The recorder does not bind this week: the peak stays near half of "
            f"{SSR_CAPACITY_BYTES / 1e9:.0f} GB, and free space at that peak is not a "
            "scheduling result."
        ),
        (
            "One-shot playback does not restore bytes already missing. The Svalbard "
            "maintenance overlap already flew; sire reads that outage as a stale "
            "UNALLOCATED row on the operator plan, and the KSAT contact completed. "
            "This scheduler does not move it."
        ),
        (
            "An external spacecraft is another fleet member. A pass arrives as an offer, "
            "a requirement, or a refusal. A requirement is pinned. A refusal is a "
            "blackout. This week includes none. Nothing here describes a flight experiment."
        ),
        (
            "The search is greedy and then local: one invoice, the mask, maintenance, "
            "antenna conflicts, handovers, then any external offer, repeated until the "
            f"plan stops changing or {SEARCH_PASSES} passes. It is explainable. It is "
            "not a claim of a global optimum."
        ),
    ]
