import re
from html import escape as _html_escape
from datetime import datetime, timezone


def escape(text, quote=False):
    # Telegram HTML only needs <, > and & escaped in text (and quotes inside attributes).
    return _html_escape(str(text), quote=quote)

from src.models.job import Job
from lib.llm import money, money_range


class LinkedInJob(Job):
    def __init__(self, id, api):
        super().__init__(id)
        self.API = api
        self._details = None
        self._stats = None

    def _get_job_details(self):
        # Fetched once and reused by the AI filter and the message.
        if self._details is None:
            self._details = self.API.get_job(self.id) or {}
        return self._details

    FULL_DECORATION = "com.linkedin.voyager.deco.jobs.web.shared.WebFullJobPosting-65"

    def _get_stats(self):
        """Applicant count and first-posted date (not in the default job data); {} if unavailable."""
        if self._stats is None:
            self._stats = {}
            try:
                r = self.API._fetch(f"/jobs/jobPostings/{self.id}?decorationId={self.FULL_DECORATION}")
                if r.ok:
                    data = r.json()
                    self._stats = {k: data.get(k) for k in ("applies", "originalListedAt")}
            except Exception:
                pass
        return self._stats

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
    OUTLOOK_TEXT = {"likely": "🟢 Sponsorship likely", "possible": "🟡 Sponsorship possible",
                    "unlikely": "🔴 Sponsorship unlikely"}
    COMPANY_ICONS = {"company": "🏢", "startup": "🚀", "university": "🎓", "research institute": "🔬",
                     "government": "🏛", "non-profit": "🤝", "recruitment agency": "🧲"}
    GAP = ['', '']   # two blank lines between sections

    @property
    def country(self):
        """Last part of the LinkedIn location when it names a country, e.g. 'United Kingdom'."""
        parts = [p.strip() for p in (self.location or "").split(",") if p.strip()]
        return parts[-1] if len(parts) > 1 or (parts and " " not in parts[0]) else ""

    def hashtags(self, tag=None, ai=None):
        """e.g. '#HPC #Senior #Hybrid #UnitedKingdom' for searching the channel."""
        ai = ai or {}
        raw = [tag, ai.get("seniority"), *(self.workplace or "").split(" / "), self.country]
        if ai.get("visa_sponsorship") == "yes":
            raw.append("VisaSponsorship")
        elif ai.get("visa_outlook") == "likely":
            raw.append("VisaLikely")
        if ai.get("fixed_term") or "contract" in ai.get("employment", "").lower():
            raw.append("Contract")
        if ai.get("degree") == "not required":
            raw.append("NoDegree")
        out = []
        for t in raw:
            t = "".join(w[:1].upper() + w[1:] for w in re.split(r"[^0-9A-Za-z]+", t or "") if w)
            if t and t not in out:
                out.append(t)
        return " ".join(f"#{t}" for t in out)

    # Telegram rejects messages over 4096 characters (counted without HTML tags).
    MAX_MESSAGE_CHARS = 4096

    def _freshness(self, job, ai):
        """e.g. '🕒 Posted 5h ago · 👥 40 applicants · 🔁 First posted 11 Nov · ⏳ Apply by 4 Jan 2027'."""
        now = datetime.now(timezone.utc)
        posted = datetime.fromtimestamp(int(job['listedAt']) / 1000, tz=timezone.utc)
        age = now - posted
        hours = int(age.total_seconds() // 3600)
        when = "just now" if hours < 1 else f"{hours}h ago" if hours < 24 else f"{age.days} days ago" if age.days > 1 else "1 day ago"
        parts = [f'🕒 Posted {when}']
        stats = self._get_stats()
        if stats.get("applies"):
            parts.append(f'👥 {stats["applies"]} applicants')
        first = stats.get("originalListedAt")
        if first and (int(job['listedAt']) - int(first)) > 3 * 86400 * 1000:
            first_date = datetime.fromtimestamp(int(first) / 1000, tz=timezone.utc)
            parts.append(f'🔁 First posted {first_date.strftime("%-d %b")} (reposted)')
        if ai.get("deadline"):
            parts.append(f'⏳ <b>Apply by {escape(ai["deadline"])}</b>')
        return ' · '.join(parts)

    def message(self, ai=None, tag=None):
        """Telegram message (HTML parse mode); includes the AI summary (lib.llm result) when given.

        The collapsible boxes carry the long explanations; if the whole post is too long for
        Telegram, it is rebuilt with less detail."""
        for detail in (2, 1, 0):
            text = self._message(ai, tag, detail)
            if len(re.sub(r'<[^>]+>', '', text)) <= self.MAX_MESSAGE_CHARS - 50:
                break
        return text

    def _message(self, ai, tag, detail):
        """detail 2: everything; 1: drop the extra notes; 0: short boxes.

        Order: header (and a scam warning if any) -> money -> visa -> the job -> what they want
        -> our take -> how to apply.
        Long explanations sit in collapsible boxes so the post stays easy to scan."""
        job = self._get_job_details()
        ai = ai or {}
        join = lambda items: ", ".join(escape(i) for i in items)
        est = ' <i>(estimate)</i>'

        # ── Header: the lines people scan first
        lines = [f'💼 <b>{escape(self.title)}</b>']
        if self.company:
            icon = self.COMPANY_ICONS.get(ai.get("company_type", "").lower(), "🏢")
            tagline = ai.get("company_tagline") or ai.get("company_type")
            lines.append(f'{icon} <b>{escape(self.company)}</b>' + (f' · {escape(tagline)}' if tagline else ''))
        lines.append(f'📍 {escape(self.location)}' + (f' · {self.workplace}' if self.workplace else ''))
        level = " · ".join(escape(x) for x in (ai.get("seniority"), ai.get("employment")) if x)
        if level:
            lines.append(f'🏷 {level}')
        flags = []
        if ai.get("language_required"):
            flags.append(f'🗣 {escape(ai["language_required"])} required')
        if ai.get("clearance"):
            flags.append(f'🔒 {escape(ai["clearance"])}')
        if ai.get("on_call"):
            flags.append('📟 On-call')
        if ai.get("fixed_term"):
            flags.append(f'⏱ {escape(ai["fixed_term"])}')
        if flags:
            lines.append(' · '.join(flags))
        lines.append(self._freshness(job, ai))

        # ── Scam warning: shown only when the AI saw concrete warning signs
        if ai.get("scam_risk"):
            word = "Likely scam" if ai["scam_risk"] == "high" else "Possible scam"
            signs = f' {escape(ai["scam_signs"])}' if ai.get("scam_signs") else ''
            lines += ['', f'🚨 <b>{word}:</b>{signs} Check the employer before you share any details or money.']

        # ── About the employer (collapsed)
        about = []
        if ai.get("company_about"):
            about.append(escape(ai["company_about"] if detail else _first_sentences(ai["company_about"], 2)))
        if ai.get("company_facts"):
            about.append(f'<i>{" · ".join(escape(f) for f in ai["company_facts"])}</i>')
        if about:
            name = escape(self.company) if self.company else "the employer"
            lines += ['', f'<blockquote expandable><b>About {name}</b>\n' + "\n".join(about) + '</blockquote>']

        # ── Pay and living costs
        money_lines, notes = [], []
        net = ai.get("net_monthly")
        if ai.get("salary"):
            money_lines.append(f'Salary: <b>{escape(ai["salary"])}</b>')
        elif ai.get("salary_estimate"):
            money_lines.append(f'Salary: <b>~{escape(ai["salary_estimate"])}</b>{est}')
            if ai.get("pay_estimate_basis"):
                conf = ai.get("pay_estimate_confidence")
                notes.append('<b>Salary</b>' + (f' ({conf} confidence)' if conf else '') + f': {escape(ai["pay_estimate_basis"])}')
        if net:
            money_lines.append(f'Take-home: <b>≈ {money_range(net[0], net[1], net[2])}</b> a month')
            if ai.get("tax_rate_text"):
                note = f'<b>Take-home:</b> salary minus about {ai["tax_rate_text"]} for income tax and social security (single person).'
                if detail >= 2 and ai.get("tax_note"):
                    note += f' {escape(ai["tax_note"])}'
                notes.append(note)
        living = ai.get("living")
        if living:
            cur = living["currency"]
            total = living["without_rent"] + living["rent"]
            src = "" if living["source"] == "Numbeo" else est
            money_lines.append(f'Living costs: <b>≈ {money(total, cur)}</b> a month in {escape(living["city"])}{src}')
            money_lines.append(f'      ↳ rent {money(living["rent"], cur)} + everything else {money(living["without_rent"], cur)}')
            avg = living.get("avg_net_salary")
            if net and avg and net[2] == cur:
                ratio = (net[0] + net[1]) / 2 / avg
                money_lines.insert(money_lines.index(next(m for m in money_lines if m.startswith("Take-home"))) + 1,
                                   f'      ↳ {ratio:.1f}× the local average take-home ({money(avg, cur)})')
                notes.append(f'<b>Local average:</b> the average monthly take-home pay in {escape(living["city"])}, '
                             f'from Numbeo. {ratio:.1f}× means this job pays {ratio:.1f} times that.')
            if net and net[2] == cur:
                money_lines.append(f'Left after costs: <b>≈ {money_range(net[0] - total, net[1] - total, cur)}</b> a month')
            if living["source"] == "Numbeo":
                page = escape(living.get("url") or "https://www.numbeo.com", quote=True)
                note = (f'<b>Living costs:</b> from <a href="{page}">Numbeo</a>, prices shared by people in '
                        f'{escape(living["city"])}. One person, renting a 1-bed flat in the centre.')
            else:
                note = '<b>Living costs:</b> AI estimate for one person, renting a 1-bed flat in the centre.'
            if detail >= 1 and living.get("rent_outside"):
                note += f' Outside the centre, a 1-bed costs about {money(living["rent_outside"], cur)}.'
            if detail >= 2 and living.get("note"):
                note += f' {escape(living["note"])}'
            notes.append(note)
        if money_lines:
            lines += self.GAP + ['💰 <b>Money</b>', *money_lines]

        # ── Visa
        if ai:
            visa = ai.get("visa_sponsorship")
            route = ai.get("visa_route") if visa != "no" else ""
            if visa in self.VISA_TEXT:
                line = self.VISA_TEXT[visa]
            elif ai.get("visa_outlook"):
                line = self.OUTLOOK_TEXT[ai["visa_outlook"]] + est
                if ai.get("visa_outlook_reason"):
                    notes.append(f'<b>Visa chance:</b> {escape(ai["visa_outlook_reason"])}')
            else:
                line = '➖ Not stated'
            lines += self.GAP + ['🛂 <b>Visa</b>', line + (f' · {escape(route)}' if route else '')]
            if visa in self.VISA_TEXT and ai.get("visa_note"):
                lines.append(f'<i>"{escape(ai["visa_note"])}"</i>')
            if route and detail >= 1 and ai.get("visa_route_note"):
                notes.append(f'<b>{escape(route)}:</b> {escape(ai["visa_route_note"])}')

        if notes:
            lines += ['', '<blockquote expandable>ℹ️ <b>How we worked these out</b>\n\n' + '\n\n'.join(notes) + '</blockquote>']

        # ── The job
        if ai.get("role") or ai.get("responsibilities"):
            lines += self.GAP + ['📝 <b>The job</b>']
            if ai.get("role"):
                lines.append(escape(ai["role"]))
            box = []
            if ai.get("responsibilities"):
                tasks = ai["responsibilities"] if detail else ai["responsibilities"][:4]
                box.append("<b>What you'll do</b>\n" + "\n".join(f'• {escape(r)}' for r in tasks))
            if ai.get("team") and detail >= 1:
                box.append(f'<b>Your team</b>\n{escape(ai["team"])}')
            if box:
                lines.append(f'<blockquote expandable>{(chr(10) * 2).join(box)}</blockquote>')

        # ── What they want
        needs = []
        if ai.get("experience"):
            needs.append(f'• <b>Experience:</b> {escape(ai["experience"])}')
        if ai.get("tech"):
            needs.append(f'• <b>Must know:</b> {join(ai["tech"])}')
        if ai.get("nice_to_have"):
            needs.append(f'• <b>Nice to have:</b> {join(ai["nice_to_have"])}')
        needs += [f'• {escape(r)}' for r in ai.get("requirements") or []]
        if needs:
            lines += self.GAP + ['🎯 <b>What you need</b>', *needs]
        if ai.get("hiring_process"):
            lines += ['', f'🧭 <b>Hiring process:</b> {escape(ai["hiring_process"])}']

        # ── Our overall view
        if ai.get("take"):
            lines += self.GAP + ['💭 <b>Our take</b>', escape(ai["take"])]

        # ── Perks and apply
        if ai.get("perks"):
            lines += self.GAP + [f'🎁 {join(ai["perks"])}']
        label, url = self._apply_info(job)
        lines += self.GAP + [f'👉 <a href="{escape(url, quote=True)}"><b>{label}</b></a>']
        tags = self.hashtags(tag, ai)
        if tags:
            lines.append(tags)
        return '\n'.join(lines)


def _first_sentences(text, n):
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return " ".join(parts[:n])
