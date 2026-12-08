"""로컬(또는 사내) OpenAI 호환 서버 클라이언트. vLLM·Ollama·LM Studio·llama.cpp·SGLang 모두 같은 규격이다.

형식 변환(Anthropic ↔ OpenAI)은 AzureOpenAIClient와 같은 코드를 쓴다. 다른 점만 여기 둔다:
주소는 base_url 하나(배포 이름 대응표 없음), 키는 보통 검사하지 않아 자리만 채운다,
출력 길이는 max_tokens(로컬 서버가 max_completion_tokens를 거부할 수 있다), 호출 요금은 없다(free).

설정은 configs/llm.yaml의 local_llm 섹션. 환경변수 LLM_BASE_URL이 주소보다 우선한다.
도구 호출(function calling)은 서버를 띄울 때 켜야 한다 (vLLM: --enable-auto-tool-choice --tool-call-parser ...).
못 켜면 도구를 쓰지 않는 레벨(L0·L1)만 쓸 수 있다.
"""

import os
from pathlib import Path
from typing import Any

from core.llm.azure_openai import AzureOpenAIClient
from core.llm.client import ResponseCache, load_config, load_dotenv, retry_options

DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_KEY_ENVS = ("LOCAL_LLM_API_KEY", "OPENAI_API_KEY")
PLACEHOLDER_KEY = "local"   # 키를 검사하지 않는 서버용 자리값 (비밀이 아니다. SDK가 빈 값을 거부한다)


def local_setting(section: dict, name: str, default: str | None = None) -> str:
    """base_url 등: 환경변수(섹션의 *_env)가 있으면 그 값, 없으면 설정 값."""
    env_name = (section or {}).get(f"{name}_env")
    return ((os.environ.get(env_name) if env_name else None)
            or (section or {}).get(name) or default)


class LocalOpenAIClient(AzureOpenAIClient):
    """OpenAI 호환 서버 호출. AnthropicClient와 같은 create()와 LLMResponse를 쓴다."""

    PROVIDER = "local_openai"
    MAX_TOKENS_PARAM = "max_tokens"

    def __init__(self, config: dict | None = None, cache: ResponseCache | None = None, api: Any = None,
                 env_path: str | Path | None = None):
        """env_path: 키를 읽을 .env 경로 (키가 필요한 서버일 때만 쓴다)."""
        self.config = config or load_config(env_path=env_path)
        # 부모가 self.azure에서 읽는 모델별 옵션(models)을 local_llm 섹션에서 읽게 한다.
        # 배포 이름 대응표(azure.deployments)는 없으므로 deployment는 모델 이름 그대로가 된다.
        self.azure = self.config.get("local_llm") or {}
        self.model = self.config["model"]
        self.deployment = self.model
        self.options = (self.azure.get("models") or {}).get(self.model) or {}
        self.cache = cache if cache is not None else (ResponseCache() if self.config.get("cache") else None)
        self.base_url = local_setting(self.azure, "base_url", DEFAULT_BASE_URL)
        load_dotenv(env_path)
        self.api_key = self._api_key()
        if api is None:
            from openai import OpenAI  # 실제 호출 때만 필요 (openai는 기본 의존성)

            api = OpenAI(base_url=self.base_url, api_key=self.api_key, **retry_options(self.config))
        self.api = api

    def _api_key(self) -> str:
        """키는 환경변수(.env)에서만 읽는다. 로컬 서버는 보통 검사하지 않으므로 없으면 자리값을 쓴다."""
        names = self.azure.get("api_key_envs") or DEFAULT_KEY_ENVS
        return next((os.environ[n] for n in names if os.environ.get(n)), PLACEHOLDER_KEY)
