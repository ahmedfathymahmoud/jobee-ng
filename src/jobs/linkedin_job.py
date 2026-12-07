from html import escape
from datetime import datetime, timezone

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

    def message(self, ai=None, tag=None):
        """Telegram message (HTML parse mode); includes the AI summary (lib.llm result) when given."""
        job = self._get_job_details()
        posted = datetime.fromtimestamp(int(job['listedAt']) / 1000, tz=timezone.utc)

        lines = [f'💼 <b>{escape(self.title)}</b>']
        if self.company:
            company = f'🏢 <b>{escape(self.company)}</b>'
            if ai and ai.get("company_about"):
                company += f' — {escape(ai["company_about"])}'
            lines.append(company)
        place = escape(self.location)
        if self.workplace:
            place += f' · <i>{self.workplace}</i>'
        lines.append(f'📍 {place}')
        lines.append(f'🗓 Posted {posted.strftime("%-d %b %Y, %H:%M")} UTC')

        if ai:
            if ai.get("role"):
                lines += ['', '<b>About the role</b>', escape(ai["role"])]

            needs = []
            if ai.get("experience"):
                needs.append(f'🎓 <b>Experience:</b> {escape(ai["experience"])}')
            if ai.get("tech"):
                needs.append(f'🛠 <b>Tech:</b> {" · ".join(escape(t) for t in ai["tech"])}')
            if ai.get("requirements"):
                needs.append('📋 <b>Also required:</b>')
                needs += [f'• {escape(r)}' for r in ai["requirements"]]
            if needs:
                lines += [''] + needs

            lines.append('')
            if ai.get("salary"):
                lines.append(f'💰 <b>Salary:</b> {escape(ai["salary"])}')
                if ai.get("take_home"):
                    lines.append(f"<i>Take-home {escape(ai['take_home'])} (rough estimate)</i>")
            lines += [
                f'🛂 <b>Visa sponsorship:</b> {self.VISA_ICONS.get(ai.get("visa_sponsorship"), "➖ Not mentioned")}',
                f'✈️ <b>Relocation:</b> {self.VISA_ICONS.get(ai.get("relocation"), "➖ Not mentioned")}',
            ]
            if ai.get("visa_note"):
                lines.append(f'<i>{escape(ai["visa_note"])}</i>')
            if ai.get("details"):
                lines += ['', f'ℹ️ {escape(ai["details"])}']

        label, url = self._apply_info(job)
        lines += ['', f'👉 <a href="{escape(url, quote=True)}">{label}</a>']
        if tag:
            lines += ['', f'#{tag}']
        return '\n'.join(lines)
