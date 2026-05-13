"""RETIRED — thin /supervisor/* Agent Protocol shim.

This was the receiving end for the completion notifier: it accepted
`POST /supervisor/threads/{tid}/runs` from the FinOps subagent (after a
completed run) and fired the supervisor graph with the notification
text so the supervisor could surface the result to the user without
polling.

Retired alongside the async-subagent flow. FinOps is now sync; results
flow directly back through the supervisor's normal LLM loop. No
secondary protocol surface needed.

The original implementation is preserved at
`server/supervisor_protocol.py.preserved` for reference.
"""

from __future__ import annotations
