import os
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_deepseek import ChatDeepSeek

DEFAULT_MODEL = "deepseek-flash"
DEFAULT_BASE_URL = "https://api.deepseek.com/v1"


def build_chat_model(**overrides: Any) -> BaseChatModel:
    """Собирает клиент DeepSeek: без рассуждений, без ретраев SDK и с таймаутом 30 с.

    Ключ берётся из `DEEPSEEK_API_KEY`, модель — из `DEEPSEEK_MODEL`, адрес — из
    `DEEPSEEK_API_BASE` (по умолчанию официальный `https://api.deepseek.com/v1`).
    Аргументы `overrides` нужны тестам, чтобы подменить HTTP-транспорт.
    """
    params: dict[str, Any] = {
        "model": os.getenv("DEEPSEEK_MODEL") or DEFAULT_MODEL,
        "api_key": os.getenv("DEEPSEEK_API_KEY"),
        "base_url": os.getenv("DEEPSEEK_API_BASE") or DEFAULT_BASE_URL,
        "temperature": 0,
        "max_retries": 0,
        "timeout": 30,
        "http_socket_options": (),
        # Рассуждения DeepSeek включены по умолчанию и дают лишние токены и задержку:
        # для извлечения полей заявки они не нужны.
        "extra_body": {"thinking": {"type": "disabled"}},
    }
    params.update(overrides)
    return ChatDeepSeek(**params)
