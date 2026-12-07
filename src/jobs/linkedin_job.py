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

    VISA_ICONS = {"yes": "✅ Yes", "no": "❌ No", "not mentioned": "➖ Not mentioned"}
    OUTLOOK_ICONS = {"likely": "🟢 likely", "possible": "🟡 possible", "unlikely": "🔴 unlikely"}
    COMPANY_ICONS = {"company": "🏢", "startup": "🚀", "university": "🎓", "research institute": "🔬",
                     "government": "🏛", "non-profit": "🤝", "recruitment agency": "🧲"}
    DIVIDER = "───────────────"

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
        bullet = lambda items: [f'  • {escape(i)}' for i in items]

        # ── Header: who and what
        lines = [f'💼 <b>{escape(self.title)}</b>']
        if self.company:
            kind = ai.get("company_type", "")
            icon = self.COMPANY_ICONS.get(kind.lower(), "🏢")
            lines.append(f'{icon} <b>{escape(self.company)}</b>' + (f' · <i>{escape(kind)}</i>' if kind else ''))
            if ai.get("company_about"):
                lines.append(f'<i>{escape(ai["company_about"])}</i>')

        # ── Key facts card
        card = []
        place = escape(self.location)
        if self.workplace:
            place += f' · {self.workplace}'
        card.append(f'📍 {place}')
        level = " · ".join(escape(x) for x in (ai.get("seniority"), ai.get("employment")) if x)
        if level:
            card.append(f'🏷 {level}')
        if ai.get("salary"):
            card.append(f'💰 <b>{escape(ai["salary"])}</b>')
            if ai.get("take_home"):
                card.append(f'      ↳ <i>take-home {escape(ai["take_home"])}</i>')
        elif ai.get("salary_estimate"):
            card.append(f'💰 Not stated · <b>~{escape(ai["salary_estimate"])}</b> <i>(AI estimate)</i>')
            if ai.get("take_home_estimate"):
                card.append(f'      ↳ <i>take-home {escape(ai["take_home_estimate"])}</i>')
        if ai:
            visa = self.VISA_ICONS.get(ai.get("visa_sponsorship"), "➖ Not mentioned")
            if ai.get("visa_outlook"):
                visa = f'➖ Not stated · {self.OUTLOOK_ICONS[ai["visa_outlook"]]} <i>(AI guess)</i>'
            card.append(f'🛂 Visa sponsorship: {visa}')
            if ai.get("visa_outlook_reason"):
                card.append(f'      ↳ <i>{escape(ai["visa_outlook_reason"])}</i>')
            card.append(f'✈️ Relocation: {self.VISA_ICONS.get(ai.get("relocation"), "➖ Not mentioned")}')
            if ai.get("visa_note"):
                card.append(f'      ↳ <i>{escape(ai["visa_note"])}</i>')
        lines += ['', *card]

        # ── The role
        if ai.get("role") or ai.get("responsibilities"):
            lines += ['', self.DIVIDER, '📝 <b>THE ROLE</b>']
            if ai.get("role"):
                lines.append(escape(ai["role"]))
            if ai.get("responsibilities"):
                tasks = "\n".join(f'• {escape(r)}' for r in ai["responsibilities"])
                lines.append(f'<blockquote expandable><b>What you\'ll do</b>\n{tasks}</blockquote>')

        # ── Requirements
        needs = []
        if ai.get("experience"):
            needs.append(f'🎓 <b>Experience:</b> {escape(ai["experience"])}')
        if ai.get("tech"):
            needs.append(f'🛠 <b>Must-have:</b> {" · ".join(escape(t) for t in ai["tech"])}')
        if ai.get("nice_to_have"):
            needs.append(f'➕ <b>Nice to have:</b> {" · ".join(escape(t) for t in ai["nice_to_have"])}')
        if ai.get("requirements"):
            needs.append('📋 <b>Also:</b>')
            needs += bullet(ai["requirements"])
        if needs:
            lines += ['', self.DIVIDER, '🎯 <b>REQUIREMENTS</b>', *needs]

        # ── Perks and dates
        footer = []
        if ai.get("perks"):
            footer.append(f'🎁 <b>Perks:</b> {" · ".join(escape(p) for p in ai["perks"])}')
        dates = f'🗓 Posted {posted.strftime("%-d %b %Y")}'
        if ai.get("deadline"):
            dates += f' · ⏳ <b>Apply by {escape(ai["deadline"])}</b>'
        footer.append(dates)
        lines += ['', self.DIVIDER, *footer]

        label, url = self._apply_info(job)
        lines += ['', f'👉 <a href="{escape(url, quote=True)}"><b>{label}</b></a>']
        tags = self.hashtags(tag, ai)
        if tags:
            lines += ['', tags]
        return '\n'.join(lines)
