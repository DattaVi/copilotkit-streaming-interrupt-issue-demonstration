"""A2A endpoint — wraps the supervisor graph as an A2A server and mounts it
on the FastAPI app at /a2a.

Once mounted, A2A clients can hit:
  - POST /a2a                              JSON-RPC: message/send, message/stream, tasks/get
  - GET  /a2a/.well-known/agent-card.json  agent discovery card

Built on top of `langgraph_a2a_server.A2AServer`, which itself uses the
python a2a-sdk to handle the protocol.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from a2a.types import AgentCapabilities, AgentCard, AgentSkill
from langgraph_a2a_server import A2AServer

logger = logging.getLogger(__name__)


def _build_agent_card(host: str, port: int) -> AgentCard:
    return AgentCard(
        name="FinOpsSupervisor",
        description=(
            "FinOps supervisor agent for AWS cloud cost analysis. Handles cost "
            "research, pricing questions, and delegates to a FinOps subagent "
            "with AWS WAR MCP tools for resource optimisation and "
            "Well-Architected reviews."
        ),
        url=f"http://{host}:{port}/a2a/",
        version="1.0.0",
        default_input_modes=["text"],
        default_output_modes=["text"],
        capabilities=AgentCapabilities(streaming=True),
        skills=[
            AgentSkill(
                id="finops_analysis",
                name="FinOps Analysis",
                description=(
                    "AWS cost analysis, resource optimisation, Well-Architected "
                    "reviews, rightsizing recommendations, spend anomaly detection."
                ),
                tags=["finops", "aws", "cost", "cloud", "optimization"],
                examples=[
                    "Analyze my AWS costs",
                    "Run a Well-Architected review",
                    "Find rightsizing opportunities",
                ],
            ),
            AgentSkill(
                id="cloud_research",
                name="Cloud Cost Research",
                description="Research AWS pricing, FinOps best practices, and cloud architecture.",
                tags=["research", "pricing", "aws"],
                examples=[
                    "Compare EC2 vs Fargate pricing",
                    "What are FinOps tagging best practices?",
                ],
            ),
        ],
    )


def mount_a2a(
    app: FastAPI,
    graph,
    *,
    path: str = "/a2a",
    host: str = "localhost",
    port: int = 8000,
) -> None:
    """Build the A2A starlette app from a compiled graph and mount it on FastAPI."""
    agent_card = _build_agent_card(host=host, port=port)

    # `http_url` tells A2AServer the public path so the published agent-card's
    # `url` field is correct. `serve_at_root=True` prevents the inner Starlette
    # from also mounting at /a2a (we already mount it at /a2a in FastAPI).
    public_url = f"http://{host}:{port}{path}/"

    server = A2AServer(
        graph=graph,
        agent_card=agent_card,
        host=host,
        port=port,
        http_url=public_url,
        serve_at_root=True,
    )

    a2a_app = server.to_starlette_app()
    app.mount(path, a2a_app)
    logger.info(f"[A2A] Mounted A2A endpoint at {path}")
    logger.info(f"[A2A] Card published with url={public_url}")
    logger.info(f"[A2A] Agent card → {public_url}.well-known/agent-card.json")
