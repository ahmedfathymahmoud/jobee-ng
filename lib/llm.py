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
- "role": one line (at most about 20 words) on what the person will actually do. Do not repeat the title, company or location.
- "requirements": a JSON array of 3 to 5 key requirements, most important first, each at most about 12 words: must-have skills and technologies, years of experience, degree, languages, security clearance or citizenship.
- "visa_sponsorship": "yes" only if the posting explicitly offers visa or work-permit sponsorship; "no" if it says sponsorship is not available or candidates must already have the right to work there (citizenship, permanent residency, existing work permit, or a security clearance that requires citizenship); otherwise "not mentioned". Statements such as "a valid work permit is required for non-EU citizens", "applicants must be eligible to work in the UK", "no sponsorship" or "must be a US citizen" all mean "no". Generic equal-opportunity text about not discriminating by citizenship means nothing. Being on-site, in a given country or "must relocate" is not a visa statement.
- "relocation": "yes" only if the posting explicitly offers relocation support or a relocation package; "no" if it explicitly rules it out; otherwise "not mentioned".
- "visa_note": a few words quoting the relevant condition when visa or relocation is "yes" or "no" (e.g. "must hold UK right to work", "relocation package to Munich"), otherwise "".
- "details": one short line with other notable facts that are stated: seniority, contract type, salary, travel, start date. Use "" if none.
Fill every key even when "relevant" is false. Only use information the posting states; never guess."""

# Visa/relocation details often sit at the end of a posting; keep those sentences
# even when the description is cut to MAX_DESCRIPTION_CHARS.
VISA_KEYWORDS = ("visa", "sponsor", "relocat", "work permit", "right to work", "work authori",
                 "citizen", "permanent resident", "clearance", "eligible to work")

USER_PROMPT = """Title: {title}
Company: {company}
Location: {location}

Description:
{description}"""


class LLMError(Exception):
    pass


class JobAnalyzer:
    """Asks the model whether a job matches the criteria and for a structured summary."""

    def __init__(self, criteria=None):
        self.base_url, self.api_key, self.model = config.get_llm_settings()
        self.criteria = (criteria or "Every job posting is relevant.").strip()

    @staticmethod
    def is_configured():
        base_url, api_key, model = config.get_llm_settings()
        return bool(base_url and api_key and model)

    def analyze(self, title, company, location, description):
        description = _shorten(description)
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
        requirements = data.get("requirements") or []
        if isinstance(requirements, str):
            requirements = requirements.splitlines()
        requirements = [str(r).strip(" -•*\t") for r in requirements if str(r).strip(" -•*\t")]
        return {
            "relevant": bool(relevant),
            "reason": _text(data.get("reason")),
            "role": _text(data.get("role")),
            "requirements": requirements[:5],
            "visa_sponsorship": _yes_no(data.get("visa_sponsorship")),
            "relocation": _yes_no(data.get("relocation")),
            "visa_note": _text(data.get("visa_note")),
            "details": _text(data.get("details")),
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


def _text(value):
    return " ".join(str(value or "").split())


def _yes_no(value):
    """Normalise the model's answer to "yes", "no" or "not mentioned"."""
    if value is True:
        return "yes"
    if value is False:
        return "no"
    value = _text(value).lower()
    if value.startswith("yes"):
        return "yes"
    if value.startswith("no") and not value.startswith("not"):
        return "no"
    return "not mentioned"


def _shorten(description):
    description = (description or "").strip()
    if len(description) <= MAX_DESCRIPTION_CHARS:
        return description
    head, rest = description[:MAX_DESCRIPTION_CHARS], description[MAX_DESCRIPTION_CHARS:]
    sentences = [s.strip() for s in rest.replace("\n", ". ").split(". ") if s.strip()]
    keep = [s for s in sentences if any(k in s.lower() for k in VISA_KEYWORDS)]
    text = head + " [...]"
    if keep:
        text += "\n\nLater in the posting:\n" + "\n".join(keep)[:1000]
    return text
