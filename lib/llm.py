"""Job screening and summarising with any OpenAI-compatible chat API (Groq, OpenAI, Ollama...)."""
import json
import logging
import re
import time

import requests

from config.settings import config

logger = logging.getLogger(__name__)

# Almost every LinkedIn posting fits; longer ones keep their start plus the
# sentences about salary, visas and relocation (see _shorten).
MAX_DESCRIPTION_CHARS = 10000
MAX_RETRIES = 5
# Wait for the per-minute token budget to refill when fewer tokens than this are left.
MIN_TOKENS_LEFT = 6000

SYSTEM_PROMPT = """You screen job postings for a Telegram job channel.

Decide whether the posting matches the channel's criteria, then summarise it.

Criteria:
{criteria}

Reply with a JSON object only, with exactly these keys:
- "relevant": true if the posting matches the criteria, otherwise false
- "reason": one short sentence explaining the decision
- "company_about": one line (at most about 15 words) on what the company does, from the posting or well-known public facts about the company. If the poster is a recruitment agency hiring for a client, say so (e.g. "Recruitment agency hiring for a London trading firm"). "" if unknown.
- "role": one line (at most about 20 words) on what the person will actually do. Do not repeat the title, company or location.
- "responsibilities": a JSON array of 3 to 4 main day-to-day responsibilities, each at most about 14 words, starting with a verb.
- "seniority": one of "Intern", "Junior", "Mid-level", "Senior", "Lead", "Principal", "Manager", "Director", or "" if unclear.
- "employment": the employment type and contract as stated, short (e.g. "Full-time, permanent", "Contract, 12 months", "Part-time"); "" if not stated.
- "experience": the required years of experience and in what, as stated (e.g. "5+ years Linux/HPC administration"); "" if the posting gives no number of years.
- "tech": a JSON array of up to 8 must-have technical requirements, most important first, as names of specific tools, technologies or skills written normally (e.g. "Slurm", "Lustre", "InfiniBand", "Ansible", "Python", "distributed training"), not generic words like "APIs" or "GPU".
- "nice_to_have": a JSON array of up to 5 technologies or skills the posting lists as a plus, preferred or nice to have (not repeated from "tech"); empty array if none.
- "requirements": a JSON array of 0 to 3 other must-haves that are not technologies or years of experience: degree, languages, certifications, security clearance, travel. Empty array if none.
- "salary": the pay exactly as stated, with currency and period (e.g. "£100,000–£180,000 per year + bonus"). If the posting says the pay applies to a different country than the job's location, add it in brackets (e.g. "€3,060–€4,485 per month (for Slovakia)"). "" if the posting states no pay.
- "pay": only when "salary" is not "": an object {{"min": number, "max": number, "currency": ISO code like "GBP", "period": "year" | "month" | "day" | "hour", "country": the country the pay applies to}} using the base pay without bonus (use the same number for min and max if only one is given); otherwise null.
- "tax_rate": only when "pay" is given: an array [rate at min pay, rate at max pay] with the approximate percentage of gross pay a single employee with no dependants pays in income tax plus mandatory employee social contributions in that country at that pay level (e.g. [33, 41] for £100,000–£180,000 in the UK; [0, 0] in countries with no personal income tax such as the UAE, Saudi Arabia, Qatar, Bahrain or Kuwait); otherwise null.
- "visa_sponsorship": "yes" only if the posting explicitly offers visa or work-permit sponsorship; "no" if it says sponsorship is not available or candidates must already have the right to work there (citizenship, permanent residency, existing work permit, or a security clearance that requires citizenship); otherwise "not mentioned". Statements such as "a valid work permit is required for non-EU citizens", "applicants must be eligible to work in the UK", "no sponsorship" or "must be a US citizen" all mean "no". Generic equal-opportunity text about not discriminating by citizenship means nothing. Being on-site, in a given country or "must relocate" is not a visa statement.
- "relocation": "yes" only if the posting explicitly offers relocation support or a relocation package; "no" if it explicitly rules it out; otherwise "not mentioned".
- "visa_note": a few words quoting the relevant condition when visa or relocation is "yes" or "no" (e.g. "must hold UK right to work", "relocation package to Munich"), otherwise "".
- "perks": a JSON array of up to 4 notable stated benefits, short (e.g. "equity", "annual bonus", "30 days holiday", "4-day week", "relocation package"); no generic ones like "competitive salary" or "great team". Empty array if none.
- "deadline": the application closing date if stated, short (e.g. "4 Jan 2027"); "" otherwise.
Fill every key even when "relevant" is false. Apart from "company_about" and "tax_rate", only use information the posting states; never guess."""

# Sentences worth keeping from the cut-off part of a very long posting.
KEEP_KEYWORDS = ("visa", "sponsor", "relocat", "work permit", "right to work", "work authori",
                 "citizen", "permanent resident", "clearance", "eligible to work",
                 "salary", "compensation", "pay range", "per annum", "per year", "per hour",
                 "£", "€", "$", "aud", "chf", "sek", "years of experience", "years' experience")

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
        self._tokens_left = None
        self._tokens_reset_at = 0.0
        self.tokens_used = 0

    @staticmethod
    def is_configured():
        base_url, api_key, model = config.get_llm_settings()
        return bool(base_url and api_key and model)

    def analyze(self, title, company, location, description):
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT.format(criteria=self.criteria)},
            {"role": "user", "content": USER_PROMPT.format(
                title=title, company=company, location=location,
                description=_shorten(description) or "(no description provided)")},
        ]
        content = self._chat(messages)
        try:
            data = json.loads(content[content.index("{"):content.rindex("}") + 1])
        except ValueError:
            raise LLMError(f"model did not return JSON: {content[:200]!r}")
        relevant = data.get("relevant")
        if isinstance(relevant, str):
            relevant = relevant.strip().lower() == "true"
        salary = _text(data.get("salary"))
        return {
            "relevant": bool(relevant),
            "reason": _text(data.get("reason")),
            "company_about": _text(data.get("company_about")),
            "role": _text(data.get("role")),
            "responsibilities": _list(data.get("responsibilities"))[:4],
            "seniority": _text(data.get("seniority")),
            "employment": _text(data.get("employment")),
            "experience": _text(data.get("experience")),
            "tech": _list(data.get("tech"))[:8],
            "nice_to_have": _list(data.get("nice_to_have"))[:5],
            "requirements": _list(data.get("requirements"))[:3],
            "salary": salary,
            "take_home": _take_home(data.get("pay"), data.get("tax_rate")) if salary else "",
            "visa_sponsorship": _yes_no(data.get("visa_sponsorship")),
            "relocation": _yes_no(data.get("relocation")),
            "visa_note": _text(data.get("visa_note")),
            "perks": _list(data.get("perks"))[:4],
            "deadline": _text(data.get("deadline")),
        }

    def _chat(self, messages):
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 2000,
        }
        if "gpt-oss" in self.model:
            # Reasoning tokens count against the token limit; keep them short.
            payload["reasoning_effort"] = "low"

        for attempt in range(1, MAX_RETRIES + 1):
            self._wait_for_token_budget()
            try:
                res = requests.post(
                    f"{self.base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                    timeout=120,
                )
            except requests.RequestException as e:
                wait = 5 * attempt
                logger.warning(f"LLM request error ({e}); retrying in {wait}s")
                time.sleep(wait)
                continue
            self._read_rate_limits(res)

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
            body = res.json()
            self.tokens_used += (body.get("usage") or {}).get("total_tokens", 0)
            return body["choices"][0]["message"]["content"] or ""

        raise LLMError(f"gave up after {MAX_RETRIES} attempts")

    def _read_rate_limits(self, res):
        """Remember the per-minute token budget the API reports (Groq/OpenAI headers)."""
        left = res.headers.get("x-ratelimit-remaining-tokens")
        reset = _duration(res.headers.get("x-ratelimit-reset-tokens"))
        if left is not None and left.isdigit():
            self._tokens_left = int(left)
            self._tokens_reset_at = time.time() + (reset or 0)

    def _wait_for_token_budget(self):
        if self._tokens_left is not None and self._tokens_left < MIN_TOKENS_LEFT:
            wait = self._tokens_reset_at - time.time()
            if wait > 0:
                logger.info(f"Waiting {wait:.0f}s for the LLM token budget to refill")
                time.sleep(min(wait + 1, 90))
            self._tokens_left = None


def _duration(value):
    """Parse '22.4s', '1m26.4s' or '450ms' into seconds."""
    if not value:
        return None
    total = 0.0
    for amount, unit in re.findall(r"([\d.]+)(ms|h|m|s)", value):
        total += float(amount) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
    return total


def _retry_after(res, default):
    try:
        return min(float(res.headers.get("retry-after")) + 1, 120)
    except (TypeError, ValueError):
        return default


def _text(value):
    return " ".join(str(value or "").split())


def _list(value):
    if isinstance(value, str):
        value = re.split(r"[\n;]", value)
    return [_text(v).strip(" -•*") for v in (value or []) if _text(v).strip(" -•*")]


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
    """Tidy whitespace; cut very long postings but keep salary/visa/relocation sentences."""
    description = re.sub(r"[ \t]+", " ", description or "")
    description = re.sub(r"\n\s*\n+", "\n", description).strip()
    if len(description) <= MAX_DESCRIPTION_CHARS:
        return description
    head, rest = description[:MAX_DESCRIPTION_CHARS], description[MAX_DESCRIPTION_CHARS:]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", rest) if s.strip()]
    keep = [s for s in sentences if any(k in s.lower() for k in KEEP_KEYWORDS)]
    text = head + " [...]"
    if keep:
        text += "\n\nLater in the posting:\n" + "\n".join(keep)[:1500]
    return text


# Working time used to turn day/hour rates into a monthly figure.
PERIODS_PER_YEAR = {"year": 1, "month": 12, "day": 220, "hour": 1760}
CURRENCY_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "AUD": "A$", "NZD": "NZ$", "CAD": "C$",
                    "SGD": "S$", "HKD": "HK$", "JPY": "¥", "INR": "₹", "CHF": "CHF "}


def _take_home(pay, tax_rate):
    """Monthly net pay range from the model's pay numbers and estimated tax rates, e.g. '≈ £5,600–£8,900/month'."""
    try:
        period = str(pay["period"]).lower()
        low, high = float(pay["min"]), float(pay.get("max") or pay["min"])
        rate_low, rate_high = (float(r) for r in (list(tax_rate) * 2)[:2])
        per_year = PERIODS_PER_YEAR[period]
    except (TypeError, KeyError, ValueError):
        return ""
    if not (0 <= rate_low < 80 and 0 <= rate_high < 80) or low <= 0:
        return ""
    net_low = low * per_year / 12 * (1 - rate_low / 100)
    net_high = high * per_year / 12 * (1 - rate_high / 100)
    currency = str(pay.get("currency") or "").upper()
    symbol = CURRENCY_SYMBOLS.get(currency)

    def money(x):
        x = round(x, -2) if x >= 1000 else round(x)
        return f"{symbol}{x:,.0f}" if symbol else f"{x:,.0f} {currency}".strip()

    amount = money(net_low) if abs(net_high - net_low) < 1 else f"{money(net_low)}–{money(net_high)}"
    rates = f"{rate_low:.0f}%" if rate_low == rate_high else f"{rate_low:.0f}–{rate_high:.0f}%"
    country = _text(pay.get("country"))
    return f"≈ {amount}/month after ~{rates} tax" + (f" in {country}" if country else "")
