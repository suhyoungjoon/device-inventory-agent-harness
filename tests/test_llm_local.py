"""로컬 LLM 제공사(local_openai): OpenAI 호환 서버(vLLM·Ollama·LM Studio 등) 호출.

형식 변환은 Azure 클라이언트와 같은 코드를 쓰므로 여기서는 설정·주소·키·요청 형태·비용만 본다
(실제 API는 호출하지 않는다).
"""

import pytest
import yaml

from core.llm.client import CONFIG_PATH, Usage, load_config, make_client
from core.llm.local_openai import LocalOpenAIClient, local_setting
from tests.test_llm_azure import ScriptedOpenAI, completion

FILE = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("LLM_PROVIDER", "LLM_MODEL", "LLM_EFFORT", "LLM_THINKING", "LLM_CACHE", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def local_config(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "local_openai")
    return {**load_config(), "cache": False}


def test_config_section_overrides_and_is_selectable(local_config):
    """local_llm 섹션이 최상위 값을 덮고, make_client가 이 클라이언트를 만든다."""
    section = FILE["local_llm"]
    assert local_config["provider"] == "local_openai"
    assert local_config["model"] == section["model"]          # 최상위 claude 모델 이름이 아니다
    assert local_config["free"] is True                       # 로컬 호출은 요금이 없다
    client = make_client(local_config, api=object())
    assert isinstance(client, LocalOpenAIClient) and client.model == section["model"]


def test_base_url_from_env_and_no_key_needed(monkeypatch, local_config):
    """주소는 설정값, 환경변수 LLM_BASE_URL이 우선. 키는 없어도 된다 (로컬 서버는 보통 검사하지 않는다)."""
    assert local_setting(local_config["local_llm"], "base_url") == FILE["local_llm"]["base_url"]
    monkeypatch.setenv("LLM_BASE_URL", "http://10.0.0.5:8000/v1")
    assert local_setting(local_config["local_llm"], "base_url") == "http://10.0.0.5:8000/v1"

    client = LocalOpenAIClient(local_config, api=object())
    assert client.api_key                                      # 자리만 채우는 값이지 비밀이 아니다
    assert client.base_url == "http://10.0.0.5:8000/v1"


def test_request_uses_max_tokens_and_no_effort(local_config):
    """로컬 서버는 max_tokens를 쓰고, 설정에 모델 옵션이 없으면 reasoning_effort를 보내지 않는다."""
    client = LocalOpenAIClient({**local_config, "effort": "high"}, api=object())
    req = client.request(system=[{"type": "text", "text": "규칙"}],
                         messages=[{"role": "user", "content": "배정해"}], tools=[])
    assert req["max_tokens"] == local_config["max_tokens"]
    assert "max_completion_tokens" not in req and "reasoning_effort" not in req
    assert req["model"] == local_config["model"]               # deployment 이름 대응표를 쓰지 않는다


def test_create_converts_response_and_caches_apart_from_azure(local_config, tmp_path):
    """응답은 Anthropic 형식으로 돌아오고, 캐시 키는 제공사가 달라 Azure와 섞이지 않는다."""
    from core.llm.client import ResponseCache

    api = ScriptedOpenAI([completion("배정 완료")])
    cache = ResponseCache(tmp_path / "c.sqlite")
    client = LocalOpenAIClient(local_config, api=api, cache=cache)
    resp = client.create(system=[], messages=[{"role": "user", "content": "해줘"}], tools=[])
    assert resp.content == [{"type": "text", "text": "배정 완료"}] and resp.stop_reason == "end_turn"

    request = client.request(system=[], messages=[{"role": "user", "content": "해줘"}], tools=[])
    assert cache.get(ResponseCache.key({"provider": "local_openai", **request, "salt": ""})) is not None
    assert cache.get(ResponseCache.key({"provider": "azure_openai", **request, "salt": ""})) is None


def test_cost_is_zero_for_free_provider(local_config):
    """단가 표에 없는 모델이라도 free면 비용 0이다 (미확인이 아니다)."""
    usage = Usage()
    usage.tokens.update(input_tokens=1000, output_tokens=500)
    assert usage.cost_usd("내가-띄운-모델", local_config) == 0.0
    assert usage.cost_usd("내가-띄운-모델", {**local_config, "free": False}) is None   # 다른 제공사는 그대로
    assert usage.to_dict("내가-띄운-모델", local_config)["cost_usd"] == 0.0
