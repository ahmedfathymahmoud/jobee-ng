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
MIN_TOKENS_LEFT = 7000

SYSTEM_PROMPT = """You screen job postings for a Telegram job channel.

Decide whether the posting matches the channel's criteria, then summarise it.

Writing style for every text you write: plain, simple English that a non-native speaker reads easily.
Short sentences (about 15 words at most), everyday words, active voice. No marketing language
("world-leading", "cutting-edge", "dynamic") and no filler. Keep the names of technologies, but explain
other acronyms the first time (e.g. "EDA (chip-design software)"). Write numbers as "€65k–€95k", not "65-95 thousand".

Criteria:
{criteria}

Reply with a JSON object only, with exactly these keys:
- "relevant": true if the posting matches the criteria, otherwise false
- "reason": one short sentence explaining the decision
- "company_type": what kind of organisation posts the job: one of "Company", "Startup", "University", "Research institute", "Government", "Non-profit", "Recruitment agency".
- "company_tagline": what the organisation does in at most 6 words (e.g. "Chip-design software (EDA)", "National science agency", "GPU cloud provider").
- "company_about": 2 short sentences (at most about 40 words), written like a friend casually explaining the company to you: straight to the point, simple words, no corporate tone. Say what they actually do and for whom, and why they need someone for this job. Example: "They make the software chip designers use to build and test new chips. They run huge computer clusters for that, and you'd keep them running." Use the posting and well-known public facts. Do not repeat the facts listed in "company_facts". If it is a recruitment agency hiring for a client, describe the client as far as the posting reveals. "" if unknown.
- "company_facts": a JSON array of up to 4 short well-known facts that help a job seeker judge the employer, e.g. "HQ: Sunnyvale, USA", "~20,000 employees", "Listed on NASDAQ", "Founded 1986", "Part of the University of Edinburgh". Only facts you are confident about; empty array if none.
- "role": 1 or 2 short sentences (at most about 30 words), written like a friend casually telling you what the job really is, talking to "you": what you'd actually spend your days doing and why it matters. Example: "You'd keep their big Slurm clusters running so the engineers' simulations don't stall. Think upgrades, fixing broken nodes and automating the boring bits." Do not repeat the title, company or location.
- "responsibilities": a JSON array of 5 to 8 day-to-day tasks, each at most about 15 words, in the same casual friend tone, starting with a verb and naming the real tools, phrased the way you'd say it out loud to a friend (e.g. "Keep the LSF and Slurm schedulers healthy and fast", "Fix nodes when they break, sometimes at odd hours", "Script away the boring stuff in Python"). Never use job-ad wording such as "Ensure compliance", "Coordinate with stakeholders", "Drive initiatives" or "Leverage".
- "team": 1 or 2 short sentences (at most about 40 words), casual like a friend: who you'd work with, who you'd report to and anything worth knowing such as on-call or travel (e.g. "Small senior team of five, reporting to the HPC lead. Expect an on-call week now and then."), as far as the posting tells; "" if it says nothing.
- "seniority": one of "Intern", "Junior", "Mid-level", "Senior", "Lead", "Principal", "Manager", "Director", or "" if unclear.
- "employment": the employment type and contract as stated, short (e.g. "Full-time, permanent", "Contract, 12 months", "Part-time"); "" if not stated.
- "experience": the required years of experience and in what, as stated (e.g. "5+ years Linux/HPC administration"); "" if the posting gives no number of years.
- "tech": a JSON array of up to 8 must-have technical requirements, most important first, as names of specific tools, technologies or skills written normally (e.g. "Slurm", "Lustre", "InfiniBand", "Ansible", "Python", "distributed training"), not generic words like "APIs" or "GPU".
- "nice_to_have": a JSON array of up to 5 technologies or skills the posting lists as a plus, preferred or nice to have (not repeated from "tech"); empty array if none.
- "requirements": a JSON array of 0 to 3 other must-haves that are not technologies or years of experience: degree, languages, certifications, security clearance, travel. Empty array if none.
- "language_required": languages other than English the job requires, with the level if stated (e.g. "German (fluent)", "Dutch"); "" if none or only English. Do not list languages that are only "a plus".
- "clearance": a required security clearance or citizenship, short (e.g. "UK SC clearance", "US citizens only", "Baseline clearance"); "" if none.
- "on_call": true if the posting mentions on-call duty, shift work, night or weekend work; otherwise false.
- "fixed_term": the length of a fixed-term or contract job, short (e.g. "12-month contract", "Fixed-term, 2 years"); "" if permanent or not stated.
- "degree": "required" if a degree is a must; "not required" if the posting says no degree is needed or accepts equivalent experience instead; otherwise "not mentioned".
- "hiring_process": the hiring steps or start date if the posting states them, at most about 30 words (e.g. "Two interviews and a take-home task; start in February"); "" if not stated.
- "salary": the pay exactly as stated, with currency and period (e.g. "£100,000–£180,000 per year + bonus"). If the posting says the pay applies to a different country than the job's location, add it in brackets (e.g. "€3,060–€4,485 per month (for Slovakia)"). "" if the posting states no pay.
- "pay": only when "salary" is not "": an object {{"min": number, "max": number, "currency": ISO code like "GBP", "period": "year" | "month" | "day" | "hour", "country": the country the pay applies to}} using the base pay without bonus (use the same number for min and max if only one is given); otherwise null.
- "pay_estimate": only when "salary" is "": your estimate of the typical base pay for this role, seniority, organisation and location, based on public salary data you know of for that country's local market (e.g. Glassdoor, Levels.fyi, national salary surveys, the organisation's published pay scales); be realistic and conservative, and do not apply US or Western European pay to other countries: an object {{"min": number, "max": number, "currency": ISO code, "period": "year", "country": the job's country}}; null if you cannot make a reasonable estimate.
- "pay_estimate_basis": only with "pay_estimate": what the estimate is based on, in 2 or 3 sentences (at most about 60 words): the typical local range for this role and seniority, how this employer type usually pays relative to it (e.g. large US tech firms above local average, universities on fixed pay scales), and what could move it up or down; otherwise "".
- "pay_estimate_confidence": only with "pay_estimate": "low", "medium" or "high"; otherwise "".
- "tax_rate": when "pay" or "pay_estimate" is given: an array [rate at min pay, rate at max pay] with the approximate AVERAGE (effective) percentage of gross pay — total deductions divided by gross, never the top marginal rate — a single employee with no dependants pays in income tax plus mandatory employee social contributions in that country at that pay level (e.g. [33, 41] for £100,000–£180,000 in the UK; about [27, 30] in Slovakia; [0, 0] in countries with no personal income tax such as the UAE, Saudi Arabia, Qatar, Bahrain or Kuwait); otherwise null.
- "tax_note": when "tax_rate" is given: one or two sentences (at most about 40 words) breaking the deduction down for that country, e.g. "Income tax (IRS) about 20-25% effective plus 11% social security; NHR/IRS Jovem regimes can lower it for new residents". Only count what the employee pays; employer-paid contributions (e.g. employer social security, Australian superannuation) are not deducted from take-home. Otherwise "".
- "visa_sponsorship": "yes" only if the posting explicitly offers visa or work-permit sponsorship; "no" if it says sponsorship is not available or candidates must already have the right to work there (citizenship, permanent residency, existing work permit, or a security clearance that requires citizenship); otherwise "not mentioned". Statements such as "a valid work permit is required for non-EU citizens", "applicants must be eligible to work in the UK", "no sponsorship" or "must be a US citizen" all mean "no". Generic equal-opportunity text about not discriminating by citizenship means nothing. Being on-site, in a given country or "must relocate" is not a visa statement.
- "visa_note": a few words quoting the relevant condition when "visa_sponsorship" is "yes" or "no" (e.g. "must hold UK right to work", "Skilled Worker visa available"), otherwise "".
- "visa_outlook": only when "visa_sponsorship" is "not mentioned": your prediction "likely", "possible" or "unlikely" that this employer would sponsor a work visa for this role, based on the job description (seniority, scarce skills, language or clearance requirements, remote/on-site) and public information (whether the organisation is known to sponsor visas, e.g. as a licensed UK sponsor, and the country's skilled-worker schemes such as the EU Blue Card); otherwise "".
- "visa_outlook_reason": only with "visa_outlook": why, in 2 or 3 sentences (at most about 60 words), naming the evidence for and against (e.g. company size and known sponsorship record, skill shortage, language or clearance requirements, remote/on-site); otherwise "".
- "visa_route": when the job's country has a relevant work-visa route for this role, its name in a few words (e.g. "EU Blue Card", "UK Skilled Worker visa", "Portugal Tech Visa", "Australia Skills in Demand visa"); otherwise "".
- "visa_route_note": with "visa_route": 1 or 2 sentences (at most about 50 words) on how that route works for this job: the main conditions (e.g. minimum salary threshold, degree, job offer), whether this job's pay likely meets them, and typical processing time; otherwise "".
- "living_costs": your estimate for the job's city (or the nearest large city) of typical monthly costs for a single person, in the local currency, based on public cost-of-living data you know of (e.g. Numbeo): an object {{"city": city name, "currency": ISO code, "without_rent": number (food, transport, utilities, leisure), "rent_1br_centre": number (1-bedroom flat in the city centre), "rent_1br_outside": number (1-bedroom flat outside the centre), "note": 1 or 2 sentences (at most about 50 words) on what drives costs there, e.g. which items are expensive or cheap compared with similar cities and where cheaper housing near the workplace is; describe it in words only, without any amounts or prices}}; null for fully remote jobs or if you cannot estimate.
- "perks": a JSON array of up to 4 notable stated benefits, short (e.g. "equity", "annual bonus", "30 days holiday", "4-day week", "relocation package"); no generic ones like "competitive salary" or "great team". Empty array if none.
- "take": your honest overall view of the job, in 2 or 3 short sentences (at most about 60 words), written like a friend casually giving you their opinion ("Solid pick if you...", "The catch is..."): who it suits, what is good about it and the main downside or open question (e.g. pay, location, workload, career growth, contract length). Be balanced and specific to this posting, not generic praise.
- "scam_risk": "none" unless the posting shows concrete warning signs of a fake job or scam; then "possible" (some signs) or "high" (clear signs). Warning signs: asks for money, payment for training or equipment, bank or ID details before an interview; contact only through WhatsApp, Telegram or a personal e-mail address; pay far above the market for little work or experience; no real, checkable employer; vague duties; pressure to act at once; text that does not match the title or company. A normal posting from a known employer or a real recruiter is "none". Do not flag a job only because details such as the salary are missing.
- "scam_signs": with "possible" or "high": the specific warning signs you saw, in at most about 40 words; otherwise "".
- "deadline": the application closing date if stated, short (e.g. "4 Jan 2027"); "" otherwise.
Fill every key even when "relevant" is false. Apart from "company_type", "company_about", "company_facts", "pay_estimate", "pay_estimate_basis", "tax_rate", "tax_note", "visa_outlook", "visa_outlook_reason", "visa_route", "visa_route_note" and "living_costs", only use information the posting states; never guess."""

SCREEN_PROMPT = """You do a quick first pass over job postings for a Telegram job channel.
A careful check of every job you let through follows, so your only task is to remove jobs that
are CLEARLY outside the channel's criteria.

Criteria:
{criteria}

Set "clearly_outside" to true only if the job is plainly one of the excluded kinds or has nothing
to do with the field, for example: a sales, account-management, recruiting or marketing role;
a pure software-development, data-science or ML-research role; or a job where "HPC" means
something else entirely. For anything else, including infrastructure-adjacent roles (data centre,
systems, benchmarking, cluster, storage, networking, platform, operations, support, architecture)
and anything you are unsure about, set it to false.

Reply with a JSON object only: {{"clearly_outside": true or false, "reason": "one short sentence"}}"""

# How much of the description the quick check sees.
SCREEN_DESCRIPTION_CHARS = 2500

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
    """Optional quick keep/drop check with a cheap model, then the structured summary from the main model."""

    def __init__(self, criteria=None):
        self.base_url, self.api_key, self.model = config.get_llm_settings()
        self.screen_model = getattr(config, "LLM_SCREEN_MODEL", None) or None
        self.criteria = (criteria or "Every job posting is relevant.").strip()
        self._budget = {}             # model -> (tokens left this minute, reset time)
        self.tokens_used = {}         # model -> tokens used by this analyzer

    @staticmethod
    def is_configured():
        base_url, api_key, model = config.get_llm_settings()
        return bool(base_url and api_key and model)

    def screen(self, title, company, location, description):
        """Quick keep/drop check with the cheaper model. Returns (relevant, reason)."""
        excerpt = _shorten(description)[:SCREEN_DESCRIPTION_CHARS]
        messages = [
            {"role": "system", "content": SCREEN_PROMPT.format(criteria=self.criteria)},
            {"role": "user", "content": USER_PROMPT.format(
                title=title, company=company, location=location,
                description=excerpt or "(no description provided)")},
        ]
        data = _parse_json(self._chat(messages, self.screen_model, max_tokens=600, min_budget=2000))
        return not _bool(data.get("clearly_outside")), _text(data.get("reason"))

    def analyze(self, title, company, location, description):
        """Returns the structured summary; relevant=False (with "screened_out") when the quick check drops the job."""
        if self.screen_model:
            relevant, reason = self.screen(title, company, location, description)
            if not relevant:
                return {"relevant": False, "reason": reason, "screened_out": True}
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT.format(criteria=self.criteria)},
            {"role": "user", "content": USER_PROMPT.format(
                title=title, company=company, location=location,
                description=_shorten(description) or "(no description provided)")},
        ]
        data = _parse_json(self._chat(messages, self.model, max_tokens=4000, min_budget=MIN_TOKENS_LEFT))
        relevant = _bool(data.get("relevant"))
        visa_outlook = ""
        if _yes_no(data.get("visa_sponsorship")) == "not mentioned":
            outlook = _text(data.get("visa_outlook")).lower()
            visa_outlook = next((o for o in ("unlikely", "likely", "possible") if o in outlook), "")
        salary = _text(data.get("salary"))
        scam_risk = _text(data.get("scam_risk")).lower()
        scam_risk = scam_risk if scam_risk in ("possible", "high") else ""
        return {
            "relevant": relevant,
            "reason": _text(data.get("reason")),
            "screened_out": False,
            "company_type": _text(data.get("company_type")),
            "company_tagline": _text(data.get("company_tagline")),
            "company_about": _text(data.get("company_about")),
            "company_facts": _list(data.get("company_facts"))[:4],
            "role": _text(data.get("role")),
            "responsibilities": _list(data.get("responsibilities"))[:8],
            "team": _text(data.get("team")),
            "seniority": _text(data.get("seniority")),
            "employment": _text(data.get("employment")),
            "experience": _text(data.get("experience")),
            "tech": _list(data.get("tech"))[:8],
            "nice_to_have": _list(data.get("nice_to_have"))[:5],
            "requirements": _list(data.get("requirements"))[:3],
            "salary": salary,
            "salary_estimate": "" if salary else _pay_range(data.get("pay_estimate")),
            "pay_estimate_basis": "" if salary else _text(data.get("pay_estimate_basis")),
            "pay_estimate_confidence": "" if salary else _text(data.get("pay_estimate_confidence")).lower(),
            "tax_note": _text(data.get("tax_note")) if (salary or data.get("pay_estimate")) else "",
            "tax_rate_text": _rate_text(data.get("tax_rate")) if (salary or data.get("pay_estimate")) else "",
            "net_monthly": _net_monthly(data.get("pay") if salary else data.get("pay_estimate"), data.get("tax_rate")),
            "living": _living(data.get("living_costs"), source="AI estimate"),
            "visa_sponsorship": _yes_no(data.get("visa_sponsorship")),
            "visa_note": _text(data.get("visa_note")),
            "visa_outlook": visa_outlook,
            "visa_outlook_reason": _text(data.get("visa_outlook_reason")) if visa_outlook else "",
            "visa_route": _text(data.get("visa_route")),
            "visa_route_note": _text(data.get("visa_route_note")) if _text(data.get("visa_route")) else "",
            "perks": _list(data.get("perks"))[:4],
            "deadline": _text(data.get("deadline")),
            "take": _text(data.get("take")),
            "language_required": _text(data.get("language_required")),
            "clearance": _text(data.get("clearance")),
            "on_call": _bool(data.get("on_call")),
            "fixed_term": _text(data.get("fixed_term")),
            "degree": _text(data.get("degree")).lower(),
            "hiring_process": _text(data.get("hiring_process")),
            "scam_risk": scam_risk,
            "scam_signs": _text(data.get("scam_signs")) if scam_risk else "",
        }

    def _chat(self, messages, model, max_tokens, min_budget):
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": max_tokens,
        }
        if "gpt-oss" in model:
            # Reasoning tokens count against the token limit; keep them short.
            payload["reasoning_effort"] = "low"

        for attempt in range(1, MAX_RETRIES + 1):
            self._wait_for_token_budget(model, min_budget)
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
            self._read_rate_limits(res, model)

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
            used = (body.get("usage") or {}).get("total_tokens", 0)
            self.tokens_used[model] = self.tokens_used.get(model, 0) + used
            return body["choices"][0]["message"]["content"] or ""

        raise LLMError(f"gave up after {MAX_RETRIES} attempts")

    def _read_rate_limits(self, res, model):
        """Remember the per-minute token budget the API reports for this model (Groq/OpenAI headers)."""
        left = res.headers.get("x-ratelimit-remaining-tokens")
        reset = _duration(res.headers.get("x-ratelimit-reset-tokens"))
        if left is not None and left.isdigit():
            self._budget[model] = (int(left), time.time() + (reset or 0))

    def _wait_for_token_budget(self, model, min_budget):
        left, reset_at = self._budget.get(model, (None, 0.0))
        if left is not None and left < min_budget:
            wait = reset_at - time.time()
            if wait > 0:
                logger.info(f"Waiting {wait:.0f}s for the {model} token budget to refill")
                time.sleep(min(wait + 1, 90))
            self._budget.pop(model, None)


def _parse_json(content):
    try:
        return json.loads(content[content.index("{"):content.rindex("}") + 1])
    except ValueError:
        raise LLMError(f"model did not return JSON: {content[:200]!r}")


def _bool(value):
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return bool(value)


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


def _money(amount, currency):
    amount = round(amount, -2) if amount >= 1000 else round(amount)
    symbol = CURRENCY_SYMBOLS.get(currency)
    return f"{symbol}{amount:,.0f}" if symbol else f"{amount:,.0f} {currency}".strip()


def _pay_numbers(pay):
    """(low, high, currency, period, country) from the model's pay object, or None."""
    try:
        period = str(pay["period"]).lower()
        low, high = float(pay["min"]), float(pay.get("max") or pay["min"])
        if period not in PERIODS_PER_YEAR or low <= 0 or high < low:
            return None
        return low, high, str(pay.get("currency") or "").upper(), period, _text(pay.get("country"))
    except (TypeError, KeyError, ValueError):
        return None


def _compact(amount, currency):
    """e.g. €70k or 450,000 INR → 450k INR."""
    text = f"{amount / 1000:,.0f}k" if amount >= 10000 else f"{amount:,.0f}"
    symbol = CURRENCY_SYMBOLS.get(currency)
    return f"{symbol}{text}" if symbol else f"{text} {currency}".strip()


def _pay_range(pay):
    """e.g. '£55k–£70k/year' from the model's pay estimate."""
    nums = _pay_numbers(pay)
    if not nums:
        return ""
    low, high, currency, period, _ = nums
    amount = _compact(low, currency) if low == high else f"{_compact(low, currency)}–{_compact(high, currency)}"
    return f"{amount}/{period}"


def _rate_text(tax_rate):
    try:
        low, high = (float(r) for r in (list(tax_rate) * 2)[:2])
    except (TypeError, ValueError):
        return ""
    return f"{low:.0f}%" if low == high else f"{low:.0f}–{high:.0f}%"


def money_range(low, high, currency):
    """e.g. €4,200–€4,900, or €4,200 when both ends are about the same."""
    return money(low, currency) if abs(high - low) < 50 else f"{money(low, currency)}–{money(high, currency)}"


def _net_monthly(pay, tax_rate):
    """(low, high, currency) monthly net pay, for comparing with living costs; None if unknown."""
    nums = _pay_numbers(pay)
    try:
        rate_low, rate_high = (float(r) for r in (list(tax_rate) * 2)[:2])
    except (TypeError, ValueError):
        return None
    if not nums or not (0 <= rate_low < 80 and 0 <= rate_high < 80):
        return None
    low, high, currency, period, _ = nums
    per_year = PERIODS_PER_YEAR[period]
    nets = sorted((low * per_year / 12 * (1 - rate_low / 100), high * per_year / 12 * (1 - rate_high / 100)))
    return (nets[0], nets[1], currency)


def _living(costs, source):
    """Normalise living costs to {city, currency, without_rent, rent, rent_outside, note, source}; None if unusable."""
    try:
        living = {
            "city": _text(costs["city"]),
            "currency": str(costs["currency"]).upper(),
            "without_rent": float(costs["without_rent"]),
            "rent": float(costs["rent_1br_centre"]),
            "source": source,
        }
        outside = costs.get("rent_1br_outside")
        living["rent_outside"] = float(outside) if outside else 0.0
        living["note"] = _text(costs.get("note"))
    except (TypeError, KeyError, ValueError):
        return None
    return living if living["without_rent"] > 0 and living["rent"] > 0 else None


def money(amount, currency):
    """Public formatter, e.g. €1,300 or 4,500 SAR."""
    return _money(amount, currency)
