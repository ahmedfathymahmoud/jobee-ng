from html import escape
from datetime import datetime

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

    def _apply_info(self, job):
        apply_methods = job.get("applyMethod") or {}
        view_url = f'https://www.linkedin.com/jobs/view/{self.id}'
        if 'com.linkedin.voyager.jobs.OffsiteApply' in apply_methods:
            return 'company website', apply_methods['com.linkedin.voyager.jobs.OffsiteApply']['companyApplyUrl']
        if 'com.linkedin.voyager.jobs.ComplexOnsiteApply' in apply_methods:
            return 'easy apply', view_url
        if 'com.linkedin.voyager.jobs.SimpleOnsiteApply' in apply_methods:
            return 'one click easy apply', view_url
        return 'unknown', view_url

    def message(self, summary=None):
        """Telegram message (HTML parse mode); includes the AI summary when given."""
        job = self._get_job_details()
        post_time = datetime.fromtimestamp(int(job['listedAt']) / 1000).strftime('%Y-%m-%d %H:%M:%S')
        apply_method, apply_url = self._apply_info(job)

        lines = [f'<b>{escape(self.title)}</b>']
        if self.company:
            lines.append(f'Company: {escape(self.company)}')
        lines += [
            f'Location: {escape(self.location)}',
            f'Remote: {job.get("workRemoteAllowed")}',
        ]
        if summary:
            lines += ['', escape(summary)]
        lines += [
            '',
            f'Apply Method: {apply_method}',
            f'Apply URL: {escape(apply_url)}',
            f'Posted at: {post_time}',
            '',
            f'Linkedin post: https://www.linkedin.com/jobs/view/{self.id}',
        ]
        return '\n'.join(lines)
