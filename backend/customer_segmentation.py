"""Hand-rolled k-means over standardized recency/frequency/monetary (RFM)
features -- genuine unsupervised ML, same "no external ML packages, show the
working" spirit as demand_planning.py's hand-rolled ridge regression.

Clustering finds the groups on its own; a small, transparent rule then names
each resulting cluster from its own averages (most recent + most frequent +
highest spend = "VIP", etc.) so the labels mean the same thing every run
instead of being an arbitrary cluster index.
"""
from __future__ import annotations

import random
from datetime import date
from statistics import mean, pstdev

# Ordered worst -> best; a cluster is mapped onto this list by its own rank
# among the other clusters, not by any fixed numeric threshold, so it adapts
# to this campus's actual spending/frequency scale instead of someone else's.
SEGMENT_ORDER = ["At Risk", "Occasional", "Regular", "VIP"]


def _standardize(values: list[float]) -> list[float]:
    """Z-score each feature so recency (days), frequency (orders) and spend
    (RM) -- wildly different scales -- contribute comparably to distance."""
    avg = mean(values)
    spread = pstdev(values) or 1.0
    return [(v - avg) / spread for v in values]


def _sq_dist(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b))


def _kmeanspp_init(points: list[tuple[float, ...]], k: int, rng: random.Random) -> list[tuple[float, ...]]:
    """k-means++: spreads initial centroids out instead of picking k random
    points, which makes Lloyd's algorithm converge faster and more reliably."""
    centroids = [rng.choice(points)]
    while len(centroids) < k:
        distances = [min(_sq_dist(p, c) for c in centroids) for p in points]
        total = sum(distances)
        if total <= 0:
            centroids.append(rng.choice(points))
            continue
        pick = rng.uniform(0, total)
        cumulative = 0.0
        for point, distance in zip(points, distances):
            cumulative += distance
            if cumulative >= pick:
                centroids.append(point)
                break
    return centroids


def _kmeans(points: list[tuple[float, ...]], k: int, seed: int = 42,
           restarts: int = 8, max_iter: int = 100) -> tuple[list[int], list[tuple[float, ...]], float]:
    """Lloyd's algorithm, best of several random restarts by inertia (total
    squared distance to each point's own centroid) -- a single run of k-means
    can land in a mediocre local optimum, so this keeps the best of several."""
    rng = random.Random(seed)
    best_assignment: list[int] | None = None
    best_centroids: list[tuple[float, ...]] | None = None
    best_inertia = float("inf")
    for _ in range(restarts):
        centroids = _kmeanspp_init(points, k, rng)
        assignment = [0] * len(points)
        for _ in range(max_iter):
            changed = False
            for i, point in enumerate(points):
                distances = [_sq_dist(point, c) for c in centroids]
                nearest = distances.index(min(distances))
                if assignment[i] != nearest:
                    assignment[i] = nearest
                    changed = True
            centroids = [
                tuple(mean(dim) for dim in zip(*(points[i] for i in range(len(points)) if assignment[i] == cluster)))
                if cluster in assignment else centroids[cluster]
                for cluster in range(k)
            ]
            if not changed:
                break
        inertia = sum(_sq_dist(points[i], centroids[assignment[i]]) for i in range(len(points)))
        if inertia < best_inertia:
            best_inertia, best_assignment, best_centroids = inertia, assignment[:], centroids
    return best_assignment, best_centroids, best_inertia


def _describe_segment(label: str, customer_count: int, avg_recency: float, avg_orders: float, avg_spent: float) -> str:
    base = (f"{customer_count} customer(s), averaging {avg_orders:.1f} paid order(s), "
           f"RM{avg_spent:.2f} spent, and last ordered {avg_recency:.0f} day(s) ago on average.")
    if label == "VIP":
        return f"Your most valuable customers. {base} Worth prioritising for loyalty perks or early access to new dishes."
    if label == "Regular":
        return f"Steady, dependable customers. {base} A small nudge (a targeted deal) could grow them into VIPs."
    if label == "Occasional":
        return f"Infrequent, but not gone. {base} A reminder or a deal notification could bring them back more often."
    return f"Haven't ordered in a while. {base} A win-back promotion is worth trying before they're lost for good."


def segment_customers(rows: list[dict], today: date, k: int = 4) -> dict:
    """rows: [{"customer_id", "name", "email", "last_order": date, "orders": int, "spent": float}, ...],
    one row per customer with at least one paid order."""
    if len(rows) < k * 3:
        return {"segmented": False, "reason": "not_enough_customers",
                "customers_considered": len(rows), "method": None, "segments": [], "customers": []}

    recency_days = [(today - row["last_order"]).days for row in rows]
    orders = [row["orders"] for row in rows]
    spent = [row["spent"] for row in rows]
    # Recency is "lower is better" -- negate it before standardizing so every
    # feature here points the same direction (higher standardized value =
    # more valuable), which keeps the later value-score simple and honest.
    points = list(zip(_standardize([-value for value in recency_days]), _standardize(orders), _standardize(spent)))

    assignment, centroids, inertia = _kmeans(points, k)

    # Rank the resulting clusters by their own centroid (all three dimensions
    # already point "higher = more valuable") -- this is what turns arbitrary
    # cluster indices into stable, meaningful labels.
    cluster_order = sorted(range(k), key=lambda cluster: sum(centroids[cluster]))
    rank_to_label = {cluster: SEGMENT_ORDER[min(rank, len(SEGMENT_ORDER) - 1)] for rank, cluster in enumerate(cluster_order)}

    buckets: dict[str, dict] = {}
    for i, row in enumerate(rows):
        label = rank_to_label[assignment[i]]
        bucket = buckets.setdefault(label, {"recency": [], "orders": [], "spent": []})
        bucket["recency"].append(recency_days[i])
        bucket["orders"].append(orders[i])
        bucket["spent"].append(spent[i])

    segments = []
    for label in SEGMENT_ORDER:
        if label not in buckets:
            continue
        bucket = buckets[label]
        avg_recency, avg_orders, avg_spent = mean(bucket["recency"]), mean(bucket["orders"]), mean(bucket["spent"])
        segments.append({
            "label": label, "customer_count": len(bucket["recency"]),
            "avg_recency_days": round(avg_recency, 1), "avg_orders": round(avg_orders, 1),
            "avg_spent": round(avg_spent, 2),
            "story": _describe_segment(label, len(bucket["recency"]), avg_recency, avg_orders, avg_spent),
        })

    customers = [{
        "customer_id": str(row["customer_id"]), "name": row["name"], "email": row["email"],
        "segment": rank_to_label[assignment[i]], "recency_days": recency_days[i],
        "orders": orders[i], "spent": round(spent[i], 2),
    } for i, row in enumerate(rows)]

    return {
        "segmented": True, "customers_considered": len(rows), "inertia": round(inertia, 2),
        "method": (f"k-means (k={k}) on standardized recency/frequency/spend, best of 8 restarts. "
                  "Segments are named from each cluster's own averages, not fixed thresholds."),
        "segments": segments, "customers": customers,
    }
