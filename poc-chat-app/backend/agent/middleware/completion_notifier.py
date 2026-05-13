"""RETIRED — completion notifier middleware.

Used to fire on `aafter_agent` of the FinOps remote subagent and push a
notification run to the supervisor via the LangGraph SDK. Retired with
the async-subagent flow — FinOps is now a sync subagent that returns its
result inline, so no notification round-trip is needed.

The original implementation is preserved at
`agent/middleware/completion_notifier.py.preserved` for reference.

See also: agent/middleware/parent_aware_async_subagents.py (its sibling, also retired).
"""

from __future__ import annotations
