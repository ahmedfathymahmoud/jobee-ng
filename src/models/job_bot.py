import logging
import re
from lib.database import ensure_table_exists, job_already_posted, save_posted_job
from lib.llm import LLMError
from lib import cost_of_living, dedupe


class JobBot:
    def __init__(self, name, sources, channels, analyzer=None, exclude_locations=None):
        self.name = name
        self.sources = sources
        self.channels = channels
        self.analyzer = analyzer  # optional lib.llm.JobAnalyzer: AI filter + summary
        # Jobs whose location contains any of these (case-insensitive) are dropped
        # before the AI check, e.g. ["Israel"].
        self.exclude_locations = [loc.lower() for loc in (exclude_locations or [])]
        self.logger = logging.getLogger(self.name)

    @staticmethod
    def _get_table_name(channel_name, channel_uid):
        return f"{channel_name}_{channel_uid}".replace('@', '').replace('-', '_')

    def run(self):
        self.logger.info(f"Running job bot: {self.name}")
        stats = {"posted": 0, "rejected": 0, "duplicates": 0, "already_seen": 0, "errors": 0}
        for source, params in self.sources:
            jobs = source.fetch_jobs(**params)
            for job in jobs:
                try:
                    self._handle_job(job, stats)
                except Exception as e:
                    # One bad job must not stop the run (or crash the service).
                    stats["errors"] += 1
                    self.logger.exception(f"Job {job.id} failed: {e}")
        self.logger.info(f"Run finished: {stats}")

    def _handle_job(self, job, stats):
        # Channels that still need this job (not posted there and not rejected for it).
        pending = []
        for channel in self.channels:
            table = self._get_table_name(channel.name, channel.uid)
            rejected_table = f"{table}_rejected"
            ensure_table_exists(table)
            ensure_table_exists(rejected_table)
            if job_already_posted(job.id, table) or job_already_posted(job.id, rejected_table):
                continue
            pending.append((channel, table, rejected_table))

        if not pending:
            stats["already_seen"] += 1
            self.logger.info(f"Job {job.id} already handled")
            return

        location = (job.location or "").lower()
        blocked = next((loc for loc in self.exclude_locations if loc in location), None)
        if blocked:
            stats["rejected"] += 1
            self.logger.info(f"Rejected job {job.id} ({job.title}): location '{job.location}' is excluded")
            for _, _, rejected_table in pending:
                save_posted_job(job.id, rejected_table)
            return

        # Same job already posted under another id (repost, other city, recruiter copy)?
        # Checked before the AI step, so duplicates cost no tokens.
        country = getattr(job, "country", "")
        fresh = []
        for channel, table, rejected_table in pending:
            dup = dedupe.find_duplicate(table, job.id, job.company, job.title, country, job.description)
            if dup:
                self.logger.info(f"Skipped job {job.id} ({job.title}) for {table}: duplicate of job {dup[0]} ({dup[1]})")
                save_posted_job(job.id, rejected_table)
            else:
                fresh.append((channel, table, rejected_table))
        if not fresh:
            stats["duplicates"] += 1
            return
        pending = fresh

        ai = None
        if self.analyzer:
            try:
                verdict = self.analyzer.analyze(job.title, job.company, job.location, job.description)
            except LLMError as e:
                # Not saved anywhere, so the next run tries this job again.
                stats["errors"] += 1
                self.logger.warning(f"AI check failed for job {job.id}, will retry next run: {e}")
                return
            if not verdict["relevant"]:
                stats["rejected"] += 1
                step = "quick check" if verdict.get("screened_out") else "full check"
                self.logger.info(f"Rejected job {job.id} ({job.title}) at {step}: {verdict['reason']}")
                for _, _, rejected_table in pending:
                    save_posted_job(job.id, rejected_table)
                return
            self.logger.info(f"Accepted job {job.id} ({job.title}): {verdict['reason']}")
            ai = verdict
            if cost_of_living.is_configured() and getattr(job, "workplace", "") != "Remote":
                # Real Numbeo figures replace the AI estimate: the AI's nearest large city first
                # (Numbeo has no page for small towns), then the place named in the job's location.
                guess = ai.get("living") or {}
                cities = [guess.get("city"), (job.location or "").split(",")[0]]
                real = cost_of_living.get_living_costs(cities, getattr(job, "country", ""))
                if real:
                    real["note"] = guess.get("note", "") if guess.get("city") == real["city"] else ""
                    ai["living"] = real
                    self.logger.info(f"Living costs for job {job.id} from Numbeo ({real['city']})")

        tag = re.sub(r'\W+', '_', self.name).strip('_')
        text = job.message(ai, tag=tag)
        buttons = job.buttons() if hasattr(job, "buttons") else None
        for channel, table, _ in pending:
            if channel.post_txt(text, buttons):
                save_posted_job(job.id, table)
                dedupe.remember(table, job.id, job.company, job.title, country, job.description)
                stats["posted"] += 1
                self.logger.info(f"Posted job {job.id} to channel {table}")
            else:
                stats["errors"] += 1
                self.logger.warning(f"Posting job {job.id} to {table} failed; will retry next run")
