import os
import yaml
from dotenv import load_dotenv

class Config:
    def __init__(self, config_file=None):
        load_dotenv()
        self.LINKEDIN_EMAIL = os.getenv('LINKEDIN_EMAIL')
        self.LINKEDIN_PASSWORD = os.getenv('LINKEDIN_PASSWORD')
        self.TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
        self.LINKEDIN_LI_AT = os.getenv('LINKEDIN_LI_AT')
        self.LINKEDIN_JSESSIONID = os.getenv('LINKEDIN_JSESSIONID')
        self.LLM_BASE_URL = os.getenv('LLM_BASE_URL')
        self.LLM_API_KEY = os.getenv('LLM_API_KEY')
        self.LLM_MODEL = os.getenv('LLM_MODEL')
        # Optional cheaper model for the first keep/drop check (defaults to LLM_MODEL).
        self.LLM_SCREEN_MODEL = os.getenv('LLM_SCREEN_MODEL')
        if config_file is None:
            config_file = os.path.join(os.path.dirname(__file__), 'config.yaml')
        self._load_yaml_config(config_file)
    def _load_yaml_config(self, config_file):
        with open(config_file, 'r') as file:
            self.config = yaml.safe_load(file)
        self.BOTS = self.config.get('bots', [])

    def get_linkedin_credentials(self):
        return self.LINKEDIN_EMAIL, self.LINKEDIN_PASSWORD

    def get_linkedin_cookies(self):
        return self.LINKEDIN_LI_AT, self.LINKEDIN_JSESSIONID

    def get_llm_settings(self):
        return self.LLM_BASE_URL, self.LLM_API_KEY, self.LLM_MODEL

    def get_bots_config(self):
        return self.BOTS

config = Config()
