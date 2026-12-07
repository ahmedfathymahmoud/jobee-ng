import logging
import time

import requests
from src.models.channel import Channel
from requests.structures import CaseInsensitiveDict
from config.settings import config

logger = logging.getLogger(__name__)


class TelegramChannel:
    def __init__(self, chat_id):
        self.token = config.TELEGRAM_TOKEN
        self.chat_id = chat_id
        self.baseUrl = f'https://api.telegram.org/bot{self.token}'
        self.headers = CaseInsensitiveDict()
        self.headers["Content-Type"] = "application/json"
        self.name ='telegram'
        self.uid = chat_id.replace('@', '').replace('-', '_')

    def post_txt(self, text, buttons=None):
        """Send a message (optional inline URL buttons); returns True only when Telegram accepted it."""
        url = self.baseUrl + '/sendMessage'
        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        for attempt in range(3):
            try:
                res = requests.post(url, json=payload, timeout=30)
                data = res.json()
            except (requests.RequestException, ValueError) as e:
                logger.warning(f"Telegram request failed: {e}")
                time.sleep(5)
                continue
            if data.get("ok"):
                return True
            retry_after = (data.get("parameters") or {}).get("retry_after")
            if res.status_code == 429 and retry_after:
                logger.warning(f"Telegram rate limit; waiting {retry_after}s")
                time.sleep(retry_after + 1)
                continue
            logger.error(f"Telegram rejected message: {data.get('description')}")
            return False
        return False

    def post_job(self, job):
        url = self.baseUrl + '/sendMessage'
        tags = ''
        for t in job.tags:
            tags = tags + '#' + t.replace('/', ' ').strip().replace(' ', '_') + '   '
        text = (
                "<b>[Title]</b>: " + job.title + '\n'
                                                 "<b>[Company]</b>: " + job.company + '\n'
                                                                                      "<b>[Location]</b>: " + job.location + '\n'
                                                                                                                             "<b>[Exp]</b>: " + job.exp + ' (' + job.expLevel + ')' + '\n'
                                                                                                                                                                                      "<b>[Type]</b>: " + job.jobType + '\n'
                                                                                                                                                                                                                        "<b>[Posted]</b>: " + job.postTime + '\n'
                                                                                                                                                                                                                                                             "<b>[Tags]</b>: " + '\n' + tags + '\n'
                                                                                                                                                                                                                                                                                               "<b>[Link]</b>: " + '\n' + job.jobLink + '\n')
        data = '''
       {{ "chat_id":"{}",
          "text":"{}",
          "parse_mode":"HTML"}}
       '''.format(self.chat_id, text)
        requests.post(url, headers=self.headers, data=data.encode('utf-8'))
