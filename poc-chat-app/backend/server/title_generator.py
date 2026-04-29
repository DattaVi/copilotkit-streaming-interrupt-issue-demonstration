"""Utilities for generating thread titles from conversation messages."""

from __future__ import annotations

import logging
from typing import Any, Optional

import os

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

load_dotenv()

logger = logging.getLogger(__name__)

_title_llm: Optional[Any] = None


def _get_title_llm() -> Any:
    """Get or create the LLM instance for title generation."""
    global _title_llm
    if _title_llm is None:
        try:
            _title_llm = ChatGoogleGenerativeAI(
                model="gemini-2.5-flash-lite",
                temperature=0.3,
                google_api_key=os.environ.get("GOOGLE_API_KEY"),
            )
            logger.info("Title generation LLM initialized (Gemini)")
        except Exception as e:
            logger.warning(f"Failed to initialize title LLM: {e}. Titles will use fallback.")
    return _title_llm


def extract_first_user_message(messages: list[Any]) -> Optional[str]:
    """Extract the first user message from a list of messages."""
    for message in messages:
        msg_type = getattr(message, "type", None)
        content = getattr(message, "content", None)

        if isinstance(message, dict):
            msg_type = message.get("type", msg_type)
            content = message.get("content", content)

        if msg_type == "human" and content:
            return str(content)

    return None


async def generate_thread_title(first_message: str) -> str:
    """Generate a concise title (3-7 words) from the first user message."""
    llm = _get_title_llm()

    if llm is None:
        words = first_message.split()[:7]
        title = " ".join(words)
        if len(first_message) > len(title):
            title += "..."
        return title

    try:
        prompt = f"""Generate a concise, descriptive title (3-7 words) for this conversation starter:

"{first_message}"

Title (3-7 words only, no quotes):"""

        response = await llm.ainvoke(prompt)
        title = response.content.strip()

        if title.startswith('"') and title.endswith('"'):
            title = title[1:-1]
        elif title.startswith("'") and title.endswith("'"):
            title = title[1:-1]

        words = title.split()
        if len(words) > 7:
            title = " ".join(words[:7])

        return title if title else "New Conversation"
    except Exception as e:
        logger.warning(f"Failed to generate title with LLM: {e}. Using fallback.")
        words = first_message.split()[:7]
        title = " ".join(words)
        if len(first_message) > len(title):
            title += "..."
        return title
