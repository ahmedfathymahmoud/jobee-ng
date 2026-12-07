import re
from html import escape as _html_escape
from datetime import datetime, timezone


def escape(text, quote=False):
    # Telegram HTML only needs <, > and & escaped in text (and quotes inside attributes).
    return _html_escape(str(text), quote=quote)

from src.models.job import Job


class LinkedInJob(Job):
    def __init__(self, id, api):
        super().__init__(id)
        self.API = api
        self._details = None

    def _get_job_details(self):
        # Fetched once and reused by the AI filter and the message.
        if self._details is None:
            self._details = self.API.get_job(self.id) or {}
        return self._details

    @property
    def title(self):
        return self._get_job_details().get("title", "")

    @property
    def location(self):
        return self._get_job_details().get("formattedLocation", "")

    @property
    def description(self):
        return (self._get_job_details().get("description") or {}).get("text", "")

    @property
    def company(self):
        company = self._get_job_details().get("companyDetails") or {}
        for value in company.values():
            if isinstance(value, dict):
                name = (value.get("companyResolutionResult") or {}).get("name") or value.get("companyName")
                if name:
                    return name
        return ""

    WORKPLACE_TYPES = {"1": "On-site", "2": "Remote", "3": "Hybrid"}

    @property
    def workplace(self):
        job = self._get_job_details()
        kinds = [self.WORKPLACE_TYPES.get(str(urn).rsplit(":", 1)[-1]) for urn in job.get("workplaceTypes") or []]
        kinds = [k for k in kinds if k]
        if kinds:
            return " / ".join(kinds)
        return "Remote" if job.get("workRemoteAllowed") else ""

    @property
    def linkedin_url(self):
        return f'https://www.linkedin.com/jobs/view/{self.id}'

    def _apply_info(self, job):
        """(button label, url) for applying."""
        apply_methods = job.get("applyMethod") or {}
        offsite = apply_methods.get('com.linkedin.voyager.jobs.OffsiteApply')
        if offsite and offsite.get('companyApplyUrl'):
            return 'Apply on company site', offsite['companyApplyUrl']
        if ('com.linkedin.voyager.jobs.ComplexOnsiteApply' in apply_methods
                or 'com.linkedin.voyager.jobs.SimpleOnsiteApply' in apply_methods):
            return 'Easy Apply on LinkedIn', self.linkedin_url
        return 'Apply', self.linkedin_url

    def buttons(self):
        """Telegram inline keyboard: one row with Apply and the LinkedIn post."""
        label, url = self._apply_info(self._get_job_details())
        row = [{"text": f"✅ {label}", "url": url}]
        if url != self.linkedin_url:
            row.append({"text": "🔗 LinkedIn", "url": self.linkedin_url})
        return [row]

    VISA_TEXT = {"yes": "✅ Sponsorship offered", "no": "❌ No sponsorship"}
    OUTLOOK_TEXT = {"likely": "likely", "possible": "possible", "unlikely": "unlikely"}

    @property
    def country(self):
        """Last part of the LinkedIn location when it names a country, e.g. 'United Kingdom'."""
        parts = [p.strip() for p in (self.location or "").split(",") if p.strip()]
        return parts[-1] if len(parts) > 1 or (parts and " " not in parts[0]) else ""

    def hashtags(self, tag=None, ai=None):
        """e.g. '#HPC #Senior #Hybrid #UnitedKingdom' for searching the channel."""
        raw = [tag, (ai or {}).get("seniority"), *(self.workplace or "").split(" / "), self.country]
        out = []
        for t in raw:
            t = "".join(w[:1].upper() + w[1:] for w in re.split(r"[^0-9A-Za-z]+", t or "") if w)
            if t and t not in out:
                out.append(t)
        return " ".join(f"#{t}" for t in out)

    def message(self, ai=None, tag=None):
        """Telegram message (HTML parse mode); includes the AI summary (lib.llm result) when given."""
        job = self._get_job_details()
        ai = ai or {}
        posted = datetime.fromtimestamp(int(job['listedAt']) / 1000, tz=timezone.utc)
        join = lambda items: ", ".join(escape(i) for i in items)

        # Title, employer and what it does
        lines = [f'<b>{escape(self.title)}</b>']
        if self.company:
            kind = ai.get("company_type", "")
            lines.append(escape(self.company) + (f' · <i>{escape(kind)}</i>' if kind else ''))
        if ai.get("company_about"):
            lines += ['', f'<i>{escape(ai["company_about"])}</i>']

        # Key facts
        facts = []
        place = escape(self.location) + (f' · {self.workplace}' if self.workplace else '')
        facts.append(f'<b>Location:</b> {place}')
        level = " · ".join(escape(x) for x in (ai.get("seniority"), ai.get("employment")) if x)
        if level:
            facts.append(f'<b>Level:</b> {level}')
        if ai.get("salary"):
            facts.append(f'<b>Salary:</b> {escape(ai["salary"])}')
            if ai.get("take_home"):
                facts.append(f'<i>{escape(ai["take_home"])}</i>')
        elif ai.get("salary_estimate"):
            facts.append(f'<b>Salary:</b> not stated, est. {escape(ai["salary_estimate"])}')
            if ai.get("take_home_estimate"):
                facts.append(f'<i>{escape(ai["take_home_estimate"])}</i>')
        if ai:
            visa = ai.get("visa_sponsorship")
            if visa in self.VISA_TEXT:
                facts.append(f'<b>Visa:</b> {self.VISA_TEXT[visa]}')
                if ai.get("visa_note"):
                    facts.append(f'<i>{escape(ai["visa_note"])}</i>')
            elif ai.get("visa_outlook"):
                facts.append(f'<b>Visa:</b> not stated, sponsorship {self.OUTLOOK_TEXT[ai["visa_outlook"]]} (est.)')
                if ai.get("visa_outlook_reason"):
                    facts.append(f'<i>{escape(ai["visa_outlook_reason"])}</i>')
            else:
                facts.append('<b>Visa:</b> not stated')
        lines += [''] + facts

        # The role
        if ai.get("role") or ai.get("responsibilities"):
            lines += ['', '<b>The role</b>']
            if ai.get("role"):
                lines.append(escape(ai["role"]))
            if ai.get("responsibilities"):
                tasks = "\n".join(f'• {escape(r)}' for r in ai["responsibilities"])
                lines.append(f'<blockquote expandable>{tasks}</blockquote>')

        # Requirements
        needs = []
        if ai.get("experience"):
            needs.append(f'• {escape(ai["experience"])}')
        if ai.get("tech"):
            needs.append(f'• Must-have: {join(ai["tech"])}')
        if ai.get("nice_to_have"):
            needs.append(f'• Nice to have: {join(ai["nice_to_have"])}')
        needs += [f'• {escape(r)}' for r in ai.get("requirements") or []]
        if needs:
            lines += ['', '<b>Requirements</b>', *needs]

        # Perks and dates
        lines.append('')
        if ai.get("perks"):
            lines.append(f'<b>Perks:</b> {join(ai["perks"])}')
        dates = f'Posted {posted.strftime("%-d %b %Y")}'
        if ai.get("deadline"):
            dates += f' · <b>Apply by {escape(ai["deadline"])}</b>'
        lines.append(f'<i>{dates}</i>' if not ai.get("deadline") else dates)

        label, url = self._apply_info(job)
        lines += ['', f'<a href="{escape(url, quote=True)}"><b>{label} →</b></a>']
        tags = self.hashtags(tag, ai)
        if tags:
            lines.append(tags)
        return '\n'.join(lines)
