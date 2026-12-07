"""Job screening and summarising with any OpenAI-compatible chat API (Groq, OpenAI, Ollama...)."""
import json
import logging
import time

import requests

from config.settings import config

logger = logging.getLogger(__name__)

# Keeps each request well under small free-tier token-per-minute limits.
MAX_DESCRIPTION_CHARS = 4000
MAX_RETRIES = 5

SYSTEM_PROMPT = """You screen job postings for a Telegram job channel.

Decide whether the posting matches the channel's criteria, then summarise it.

Criteria:
{criteria}

Reply with a JSON object only, with exactly these keys:
- "relevant": true if the posting matches the criteria, otherwise false
- "reason": one short sentence explaining the decision
- "summary": a JSON array of 3 to 4 strings, one short line each (at most about 18 words), plain text with no markdown or bullets, in this order: what the role does; the key skills or experience required; then notable details such as seniority, contract type, salary, travel or relocation/visa support. Do not repeat the title, company or location, which are shown separately. Only include details the posting states, and never write that something is "not disclosed" or "not mentioned"."""

USER_PROMPT = """Title: {title}
Company: {company}
Location: {location}

Description:
{description}"""


class LLMError(Exception):
    pass


class JobAnalyzer:
    """Asks the model whether a job matches the criteria and for a 3-4 line summary."""

    def __init__(self, criteria=None):
        self.base_url, self.api_key, self.model = config.get_llm_settings()
        self.criteria = (criteria or "Every job posting is relevant.").strip()

    @staticmethod
    def is_configured():
        base_url, api_key, model = config.get_llm_settings()
        return bool(base_url and api_key and model)

    def analyze(self, title, company, location, description):
        description = (description or "").strip()
        if len(description) > MAX_DESCRIPTION_CHARS:
            description = description[:MAX_DESCRIPTION_CHARS] + " [...]"
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT.format(criteria=self.criteria)},
            {"role": "user", "content": USER_PROMPT.format(
                title=title, company=company, location=location,
                description=description or "(no description provided)")},
        ]
        content = self._chat(messages)
        try:
            data = json.loads(content[content.index("{"):content.rindex("}") + 1])
        except ValueError:
            raise LLMError(f"model did not return JSON: {content[:200]!r}")
        relevant = data.get("relevant")
        if isinstance(relevant, str):
            relevant = relevant.strip().lower() == "true"
        summary = data.get("summary") or ""
        if isinstance(summary, list):
            summary = "\n".join(str(line) for line in summary)
        lines = [l.strip(" -•*\t") for l in str(summary).splitlines() if l.strip()]
        return {
            "relevant": bool(relevant),
            "reason": str(data.get("reason", "")).strip(),
            "summary": "\n".join(lines[:4]),
        }

    def _chat(self, messages):
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 1000,
        }
        if "gpt-oss" in self.model:
            # Reasoning tokens count against the token limit; keep them short.
            payload["reasoning_effort"] = "low"

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                res = requests.post(
                    f"{self.base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                    timeout=90,
                )
            except requests.RequestException as e:
                wait = 5 * attempt
                logger.warning(f"LLM request error ({e}); retrying in {wait}s")
                time.sleep(wait)
                continue

            if res.status_code == 429 or res.status_code >= 500:
                wait = _retry_after(res, default=10 * attempt)
                logger.warning(f"LLM HTTP {res.status_code}; retrying in {wait:.0f}s")
                time.sleep(wait)
                continue
            if res.status_code == 400 and "json_validate_failed" in res.text and "response_format" in payload:
                # Some models fail strict JSON mode; fall back to parsing free text.
                payload.pop("response_format")
                continue
            if not res.ok:
                raise LLMError(f"HTTP {res.status_code}: {res.text[:300]}")
            return res.json()["choices"][0]["message"]["content"] or ""

        raise LLMError(f"gave up after {MAX_RETRIES} attempts")


def _retry_after(res, default):
    try:
        return min(float(res.headers.get("retry-after")) + 1, 120)
    except (TypeError, ValueError):
        return default
