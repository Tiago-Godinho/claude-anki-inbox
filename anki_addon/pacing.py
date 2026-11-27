"""How many new cards the Claude Inbox shows each day. No Anki imports, so it can be tested alone.

The count grows with the log of the days since you last approved a card, rather than piling
up: with the defaults, 12 after a day away, 20 after two, 25 after three, 35 after a week,
44 after two weeks, and never more than 60.
"""
import math

BASE = 12  # new cards on a normal day, when you approved some the day before
MOST = 60  # never more than this in one day
LOOKBACK = 365


def daily_limit(days, base=BASE, most=MOST):
    """New cards to show today, given the days since a card was last approved (None: never)."""
    if days is None:
        return max(0, most)
    return max(0, min(most, round(base * (1 + math.log(max(days, 1))))))


def days_since_last_approval(approved_within, lookback=LOOKBACK):
    """Days since you last approved a card: 0 is today, 1 yesterday, None never (or not this year).

    approved_within(n) says whether any card was first answered in the last n days, counting
    today as day 1, like Anki's `introduced:n` search. It only grows with n, so binary search
    finds the most recent day in a few queries.
    """
    if not approved_within(lookback):
        return None
    low, high = 1, lookback
    while low < high:
        middle = (low + high) // 2
        if approved_within(middle):
            high = middle
        else:
            low = middle + 1
    return low - 1


def limit_for_today(today, settings, saved, compute):
    """Work the limit out once per Anki day and then keep it, so approving cards today doesn't
    shrink what's left of today's allowance. Returns (limit, state to save)."""
    settings = list(settings)
    if saved.get("day") == today and saved.get("settings") == settings and isinstance(saved.get("limit"), int):
        return saved["limit"], saved
    limit = compute()
    return limit, {"day": today, "settings": settings, "limit": limit}
