# JoBEE


## Setup


### Steps

1. **Clone the Repository**

   ```bash
   git clone https://github.com/ahmedfathymahmoud/jobee-ng.git
   cd job-bot
   ```

2. **Run the Makefile**

   This will create a Python virtual environment, install dependencies, and set up the systemd service.

   ```bash
   make
   ```

3. **Clean Up**

   To remove the virtual environment and the systemd service, run:

   ```bash
   make clean
   ```


## Configuration (.env)

Put these in a `.env` file in the repo root (never commit it):

```
TELEGRAM_TOKEN=<bot token from @BotFather>

# Preferred: LinkedIn browser session cookies (avoids the CHALLENGE on password login)
LINKEDIN_LI_AT=<li_at cookie>
LINKEDIN_JSESSIONID='"ajax:..."'
LINKEDIN_USER_AGENT='<User-Agent of the browser that created the session>'

# Fallback when the cookies above are not set
LINKEDIN_EMAIL=
LINKEDIN_PASSWORD=

# Optional: AI filter + job summary with any OpenAI-compatible API
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=openai/gpt-oss-120b
LLM_API_KEY=<api key>
```

Create the cookies from the same IP the bot runs on (for example, browse through
`ssh -D 1080 <server>`), otherwise LinkedIn may revoke the session. Logging out of
that browser session invalidates the cookies; when the log says the cookies were
rejected, copy fresh ones into `.env` and restart the service.

## AI filter and summary

When `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` are set, every new job is sent to the model,
which decides whether it matches the bot's criteria and writes a short summary for the Telegram post:
what the company does, what the role does, required years of experience, key technologies,
the salary when stated (with a rough monthly take-home estimate for that country), whether visa
sponsorship and relocation are offered (yes / no / not mentioned) and other stated details.
The model only extracts the pay and an approximate tax rate; the take-home figure is calculated in
`lib/llm.py`, and it is an estimate, not tax advice. Write the criteria in plain language per bot in `config/config.yaml`:

```yaml
  - name: 'HPC'
    ai:
      criteria: |
        Keep the job only if High Performance Computing is a core part of the role ...
```

- Without `ai.criteria` a bot keeps every job and only adds the summary.
- `exclude_locations` (a list of words, e.g. `Israel`) drops jobs whose location contains any of them, before the AI check.
- Without the `LLM_*` settings the bot posts as before, with no filter or summary.
- Rejected jobs are remembered (table `<channel>_rejected` in `jobs.db`) so they are not checked again.
- If the model or Telegram fails, the job is not marked as handled and is retried on the next run.
