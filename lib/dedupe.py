"""Spot jobs that were already posted under another LinkedIn id.

The posted-jobs tables stop the same id from being posted twice, but the same job often comes
back with a new id: a repost, the same role listed for several cities, or a recruiter copying
the employer's ad. Each posted job gets a fingerprint:
  - its company and title, normalised ("Synopsys Inc" -> "synopsys", "(m/f/d)" dropped), plus country;
  - a bottom-k MinHash sketch of its description (5-word shingles), to catch copies whose
    title or company name differs.
A new job is a duplicate of one posted to the same channel in the last WINDOW_DAYS when
  - company, title and country all match, or
  - the descriptions are at least DESCRIPTION_SIMILARITY alike (estimated Jaccard similarity).
"""
import hashlib
import json
import re
import sqlite3
import time

DB_PATH = "jobs.db"
WINDOW_DAYS = 30
DESCRIPTION_SIMILARITY = 0.8
SKETCH_SIZE = 128
SHINGLE_WORDS = 5
MIN_DESCRIPTION_WORDS = 60      # shorter texts are too generic to compare

COMPANY_SUFFIXES = r"\b(inc|incorporated|ltd|limited|llc|llp|plc|gmbh|ag|sa|sas|bv|nv|corp|corporation|co|company|group|holdings|pty|the)\b"
TITLE_NOISE = r"\((?:[mfwdx]\s*/\s*)+[mfwdx]\)|\b[mfwdx]\s*/\s*[mfwdx](?:\s*/\s*[mfwdx])?\b|\b(?:all genders|hybrid|remote|on-?site)\b"


def _normalise(text, noise):
    text = re.sub(noise, " ", (text or "").lower())
    return " ".join(re.findall(r"[a-z0-9]+", text))


def company_key(company):
    return _normalise(company, COMPANY_SUFFIXES)


def title_key(title):
    return _normalise(title, TITLE_NOISE)


def sketch(description):
    """Bottom-k MinHash sketch: the SKETCH_SIZE smallest hashes of the description's 5-word shingles."""
    words = re.findall(r"[a-z0-9]+", (description or "").lower())
    if len(words) < MIN_DESCRIPTION_WORDS:
        return []
    hashes = {int.from_bytes(hashlib.blake2b(" ".join(words[i:i + SHINGLE_WORDS]).encode(), digest_size=8).digest(), "big")
              for i in range(len(words) - SHINGLE_WORDS + 1)}
    return sorted(hashes)[:SKETCH_SIZE]


def similarity(a, b):
    """Estimated Jaccard similarity of two bottom-k sketches."""
    if not a or not b:
        return 0.0
    k = min(SKETCH_SIZE, len(a), len(b))
    union_smallest = sorted(set(a) | set(b))[:k]
    sa, sb = set(a), set(b)
    return sum(1 for h in union_smallest if h in sa and h in sb) / k


def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""CREATE TABLE IF NOT EXISTS job_fingerprints (
        channel TEXT, job_id TEXT, company TEXT, title TEXT, country TEXT, sketch TEXT, posted_at REAL,
        PRIMARY KEY (channel, job_id))""")
    return conn


def find_duplicate(channel, job_id, company, title, country, description):
    """(job_id it duplicates, why) or None."""
    ckey, tkey, country = company_key(company), title_key(title), (country or "").lower()
    mine = sketch(description)
    since = time.time() - WINDOW_DAYS * 86400
    with _db() as conn:
        rows = conn.execute("SELECT job_id, company, title, country, sketch FROM job_fingerprints "
                            "WHERE channel = ? AND posted_at > ? AND job_id != ?", (channel, since, job_id)).fetchall()
    for other_id, other_company, other_title, other_country, other_sketch in rows:
        if ckey and tkey and (ckey, tkey, country) == (other_company, other_title, other_country):
            return other_id, "same company, title and country"
        score = similarity(mine, json.loads(other_sketch or "[]"))
        if score >= DESCRIPTION_SIMILARITY:
            return other_id, f"description {score:.0%} the same"
    return None


def remember(channel, job_id, company, title, country, description, posted_at=None):
    with _db() as conn:
        conn.execute("INSERT OR REPLACE INTO job_fingerprints VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (channel, job_id, company_key(company), title_key(title), (country or "").lower(),
                      json.dumps(sketch(description)), posted_at or time.time()))
