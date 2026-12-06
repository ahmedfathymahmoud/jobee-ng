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
```

Create the cookies from the same IP the bot runs on (for example, browse through
`ssh -D 1080 <server>`), otherwise LinkedIn may revoke the session. Logging out of
that browser session invalidates the cookies; when the log says the cookies were
rejected, copy fresh ones into `.env` and restart the service.
