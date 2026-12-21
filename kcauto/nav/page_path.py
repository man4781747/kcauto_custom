"""Shortest click sequence through a paged list's navigation bar.

Pure logic, no game access, so it can be unit tested. NavigateList.to_page
clicks the buttons this returns.

Two kinds of navigation bar are modelled, matching what NavigateList.to_page
has always assumed about them:

* five-digit bar (ship comp, repair, equipment lists): first, prev, 5 page
  numbers, next, last. prev/next move 5 pages. The page numbers show 1..5 while
  the current page is <= 3, the last 5 pages while it is within 2 of the end,
  otherwise the current page sits in the middle (position 3).
* three-digit bar (ship list of the equipment screen): prev, 3 page numbers,
  next; no first/last. prev/next move 3 pages, clamped to the list. The numbers
  show 1..3 on page 1, the last 3 pages on the last page, otherwise the current
  page sits in the middle (position 2).

prev/next on the five-digit bar are only used when they stay inside the list,
as the old greedy navigation did; what the game does past the ends is not
modelled.
"""

from collections import deque

FIVE_DIGIT = 5
THREE_DIGIT = 3


def _digit_window_start(kind, page_count, current):
    if page_count <= kind:
        return 1
    if kind == FIVE_DIGIT:
        if current <= 3:
            return 1
        if current >= page_count - 2:
            return page_count - 4
        return current - 2
    if current == 1:
        return 1
    if current == page_count:
        return page_count - 2
    return current - 1


def apply_button(kind, page_count, current, button):
    """Page reached by clicking button on current page, or None if not usable."""
    if isinstance(button, int):
        if not 1 <= button <= min(kind, page_count):
            return None
        return _digit_window_start(kind, page_count, current) + button - 1
    if kind == FIVE_DIGIT:
        if button == "first":
            return 1
        if button == "last":
            return page_count
        if button == "prev":
            return current - 5 if current - 5 >= 1 else None
        if button == "next":
            return current + 5 if current + 5 <= page_count else None
        return None
    if button == "prev":
        return max(1, current - 3)
    if button == "next":
        return min(page_count, current + 3)
    return None


def _buttons(kind):
    digits = list(range(1, kind + 1))
    if kind == FIVE_DIGIT:
        return digits + ["first", "last", "prev", "next"]
    return digits + ["prev", "next"]


def shortest_path(kind, page_count, current, target):
    """List of buttons that reaches target from current in the fewest clicks.

    Raises ValueError when target cannot be reached (e.g. out of range).
    """
    if not 1 <= target <= page_count or not 1 <= current <= page_count:
        raise ValueError(
            f"page out of range: current {current}, target {target}, count {page_count}"
        )
    previous = {current: None}
    queue = deque([current])
    while queue:
        page = queue.popleft()
        if page == target:
            break
        for button in _buttons(kind):
            nxt = apply_button(kind, page_count, page, button)
            if nxt is None or nxt in previous:
                continue
            previous[nxt] = (page, button)
            queue.append(nxt)
    if target not in previous:
        raise ValueError(f"page {target} unreachable from {current}")
    path = []
    page = target
    while previous[page] is not None:
        page, button = previous[page]
        path.append(button)
    path.reverse()
    return path
