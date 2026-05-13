"""RETIRED — async-subagent A2A delegation has been replaced.

This module used to subclass deepagents' `AsyncSubAgentMiddleware` and
patch its `start_async_task` tool so the subagent would receive parent
IDs through `client.runs.create(config={"configurable": ...})`. That was
needed so the subagent's `CompletionNotifierMiddleware` could call back
to the supervisor's Agent Protocol endpoint.

That entire pattern (async subagent + completion notifier + supervisor
Agent Protocol shim) has been retired in favour of:

  1. FinOps as a *sync* subagent of the supervisor's deep agent —
     see agent/finops_agent.py and agent/supervisor.py.
  2. Cross-process collaboration with PEER agents via the A2A protocol —
     see (planned) agent/middleware/a2a_remote_agents.py.

The original implementation is preserved at
`agent/middleware/parent_aware_async_subagents.py.preserved` for reference.
"""

from __future__ import annotations
