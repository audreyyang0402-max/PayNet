"""Market-basket (association-rule) analysis: support, confidence and lift
over paid orders -- a third distinct ML technique alongside the regression
used for food-demand forecasting and the k-means clustering used for customer
segmentation, rounding out the FYP's ML coverage rather than duplicating it.

Plain-language recap of the three numbers this computes for an item pair
(X, Y), X being the item the customer is looking at:
- support:    how often X and Y are bought together, out of every order.
- confidence: of the orders that include X, what share also include Y.
- lift:       confidence, divided by how often Y shows up anyway. Lift > 1
              means the two are bought together genuinely more than chance;
              lift <= 1 means no real association.
"""
from __future__ import annotations

from uuid import UUID


def pair_statistics(order_items: list[tuple[UUID, UUID]], item_id: UUID,
                    min_co_occurrences: int = 3, limit: int = 5) -> dict:
    """order_items: [(order_id, menu_item_id), ...] from paid orders only,
    already restricted to whatever time window the caller wants."""
    orders_by_item: dict[UUID, set[UUID]] = {}
    items_by_order: dict[UUID, set[UUID]] = {}
    for order_id, menu_item_id in order_items:
        orders_by_item.setdefault(menu_item_id, set()).add(order_id)
        items_by_order.setdefault(order_id, set()).add(menu_item_id)

    total_orders = len(items_by_order)
    orders_with_x = orders_by_item.get(item_id, set())
    if total_orders == 0 or not orders_with_x:
        return {"item_id": str(item_id), "orders_considered": total_orders,
                "orders_with_item": len(orders_with_x), "pairs": []}

    co_counts: dict[UUID, int] = {}
    for order_id in orders_with_x:
        for other in items_by_order.get(order_id, ()):
            if other == item_id:
                continue
            co_counts[other] = co_counts.get(other, 0) + 1

    pairs = []
    for other_id, co_count in co_counts.items():
        # A pair seen only once or twice can show a wildly high lift purely
        # from a small denominator -- lift is a ratio, so it's noisy at tiny
        # sample sizes. Require a minimum count before trusting it at all.
        if co_count < min_co_occurrences:
            continue
        orders_with_y = len(orders_by_item.get(other_id, ()))
        if orders_with_y == 0:
            continue
        confidence = co_count / len(orders_with_x)
        support = co_count / total_orders
        expected_if_independent = orders_with_y / total_orders
        lift = confidence / expected_if_independent if expected_if_independent else 0.0
        pairs.append({"menu_item_id": str(other_id), "co_occurrences": co_count,
                      "confidence": round(confidence, 3), "support": round(support, 3),
                      "lift": round(lift, 2)})

    pairs.sort(key=lambda pair: (pair["lift"], pair["co_occurrences"]), reverse=True)
    return {"item_id": str(item_id), "orders_considered": total_orders,
            "orders_with_item": len(orders_with_x), "pairs": pairs[:limit]}
