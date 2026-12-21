"""LLM-only structured intent classification."""

import logging

from google import genai
from google.genai import types

from app.core.config import get_settings
from app.schemas.intent import StructuredIntent

logger = logging.getLogger(__name__)


class IntentAnalyzer:
    """Classify a request with an LLM and validate its structured response."""

    def __init__(self) -> None:
        self._client = genai.Client()
        self._model = get_settings().intent_model

    async def analyze(self, request: str, conversation_context: str = "") -> StructuredIntent:
        """Return intent fields for a natural-language request."""
        if not request.strip():
            raise ValueError("request must not be empty")

        try:
            response = await self._client.aio.models.generate_content(
                model=self._model,
                contents=(
                    "Classify this request for an enterprise assistant. Return all fields "
                    "in the required schema. Include primary and secondary intents, all "
                    "relevant domains, complexity, whether decomposition or clarification "
                    "is required, confidence from 0 to 1, extracted entities, potentially "
                    "sensitive actions, and a concise classification summary. Ask for "
                    "clarification only when missing or ambiguous information materially "
                    "affects the outcome; low confidence alone is not sufficient. Do not "
                    "include chain-of-thought.\n\nConversation context:\n"
                    + (conversation_context or "No prior conversation.")
                    + "\n\nCurrent request:\n" + request
                ),
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=StructuredIntent,
                ),
            )
        except Exception:
            logger.exception("Intent model request failed")
            raise
        if response.parsed is not None:
            return StructuredIntent.model_validate(response.parsed)
        if response.text is not None:
            return StructuredIntent.model_validate_json(response.text)
        raise ValueError("Intent model returned no structured response")
