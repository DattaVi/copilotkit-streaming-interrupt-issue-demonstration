"""RETIRED — full Agent Protocol router (used to host /finops/* HTTP routes).

This was a generic router exposing the LangGraph SDK's Agent Protocol
surface (POST /threads, POST /threads/{id}/runs, GET .../runs/{rid},
GET /threads/{id}, POST .../cancel). It existed because FinOps used to be
a remote async subagent reached by the supervisor over HTTP via the SDK.

FinOps is now an *inline sync subagent* of the supervisor — no HTTP hop,
no agent_threads / agent_runs bookkeeping needed for it. Retired.

The original implementation is preserved at
`server/agent_protocol.py.preserved` for reference. If we ever want to
host a remote subagent on this backend again, restore from there.
"""

from __future__ import annotations
