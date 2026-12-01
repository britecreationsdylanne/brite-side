"""
Claude (Anthropic) API Client
For content generation using Claude models
"""

import os
import time
from anthropic import Anthropic


class ClaudeClient:
    """Client for Claude API"""

    def __init__(self, api_key=None):
        """Initialize Claude client"""
        self.api_key = api_key or os.getenv('ANTHROPIC_API_KEY')
        # A placeholder-shaped value (the .env.example scaffold, anything
        # carrying '...') is NOT a credential - treat it as absent so a
        # receiver's verbatim .env keeps the honest 503s (D30-R1).
        if self.api_key and '...' in self.api_key:
            self.api_key = None
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY not found in environment")

        # timeout is in SECONDS for the Python SDK (default is 600s per attempt).
        # Cap it well under gunicorn's worker timeout and limit retries so a
        # stalled API call can't pin a worker for timeout x (max_retries + 1).
        self.client = Anthropic(api_key=self.api_key, timeout=90.0, max_retries=1)
        self.default_model = "claude-opus-4-5-20251101"  # Claude Opus 4.5

    def generate_content(
        self,
        prompt: str,
        system_prompt: str = None,
        temperature: float = 0.7,
        max_tokens: int = 2000,
        model: str = None
    ) -> dict:
        """
        Generate content using Claude

        Args:
            prompt: User prompt
            system_prompt: System instructions
            temperature: Creativity (0-1)
            max_tokens: Max response length
            model: Model to use (defaults to self.default_model)

        Returns:
            dict with content, model, tokens, cost_estimate, latency_ms
        """
        start_time = time.time()

        model_name = model or self.default_model

        # Build messages
        messages = [{"role": "user", "content": prompt}]

        # Call Claude API
        response = self.client.messages.create(
            model=model_name,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system_prompt if system_prompt else "",
            messages=messages
        )

        end_time = time.time()
        latency_ms = int((end_time - start_time) * 1000)

        # Extract content - guard against refusals (stop_reason 'refusal' can come
        # back with an empty content array) and non-text leading blocks, so we
        # never IndexError on response.content[0].
        if getattr(response, 'stop_reason', None) == 'refusal':
            content = ''
        else:
            content = next(
                (b.text for b in response.content if getattr(b, 'type', None) == 'text'),
                '',
            )

        # Calculate tokens
        input_tokens = response.usage.input_tokens
        output_tokens = response.usage.output_tokens
        total_tokens = input_tokens + output_tokens

        # Estimate cost
        cost_estimate = self._estimate_cost(model_name, input_tokens, output_tokens)

        return {
            "content": content,
            "model": model_name,
            "tokens": total_tokens,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_estimate": f"${cost_estimate:.4f}",
            "latency_ms": latency_ms
        }

    def _estimate_cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Estimate cost based on model pricing"""

        # Current Claude pricing per 1M tokens (input / output). Check "opus"
        # before the generic fallback so the default Opus model prices correctly.
        if "opus" in model.lower():
            input_cost = (input_tokens / 1_000_000) * 5.00    # Opus 4.x: $5 / $25
            output_cost = (output_tokens / 1_000_000) * 25.00
        elif "haiku" in model.lower():
            input_cost = (input_tokens / 1_000_000) * 1.00    # Haiku 4.5: $1 / $5
            output_cost = (output_tokens / 1_000_000) * 5.00
        elif "sonnet" in model.lower():
            input_cost = (input_tokens / 1_000_000) * 3.00    # Sonnet: $3 / $15
            output_cost = (output_tokens / 1_000_000) * 15.00
        else:
            input_cost = (input_tokens / 1_000_000) * 5.00
            output_cost = (output_tokens / 1_000_000) * 25.00

        return input_cost + output_cost
