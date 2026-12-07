from src.models.source import Source
from src.models.channel import Channel
from src.models.job_bot import JobBot
import importlib
import logging
from lib.llm import JobAnalyzer

logger = logging.getLogger(__name__)

class JobBotFactory:
    def create_source(self, source_config):
        source_type = list(source_config.keys())[0]
        params = source_config[source_type]
        module_name = f"src.sources.{source_type.lower()}_source"
        class_name = f"{source_type}Source"
        source_module = importlib.import_module(module_name)
        source_class = getattr(source_module, class_name)
        return source_class(), params


    def create_channel(self, channel_config):
        channel_type = list(channel_config.keys())[0]
        params = channel_config[channel_type]
        module_name = f"src.channels.{channel_type.lower()}_channel"
        class_name = f"{channel_type.capitalize()}Channel"
        channel_module = importlib.import_module(module_name)
        channel_class = getattr(channel_module, class_name)
        return channel_class(**params)

    def create_bot(self, bot_config):
        name = bot_config['name']
        sources = [self.create_source(src) for src in bot_config['from']]
        channels = [self.create_channel(ch) for ch in bot_config['to']]
        return JobBot(name, sources, channels, self.create_analyzer(bot_config),
                      exclude_locations=bot_config.get('exclude_locations'))

    def create_analyzer(self, bot_config):
        # AI filter + summary, when an OpenAI-compatible model is configured in .env.
        if not JobAnalyzer.is_configured():
            logger.info(f"Bot {bot_config['name']}: no LLM configured, posting jobs without AI filter/summary")
            return None
        criteria = (bot_config.get('ai') or {}).get('criteria')
        analyzer = JobAnalyzer(criteria)
        logger.info(f"Bot {bot_config['name']}: AI summary on ({analyzer.model}), filter {'on' if criteria else 'off (no criteria)'}"
                    + (f", quick check with {analyzer.screen_model}" if analyzer.screen_model and criteria else ""))
        if not criteria:
            analyzer.screen_model = None  # nothing to screen against
        return analyzer
