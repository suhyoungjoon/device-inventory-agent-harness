"""임베딩 클라이언트 (M15-C). 검색 모듈(core/retrieval)의 벡터 검색에만 쓴다.

설정은 configs/llm.yaml의 embedding 섹션. 제공사가 없으면(none) make_embedder가 None을 돌려주고,
검색은 키워드(BM25)만으로 동작한다. Azure는 LLM 설정의 azure 섹션(endpoint·api_version·키)을 같이 쓴다.
"""

import importlib.util
import os
from pathlib import Path
from typing import Any, Protocol

from core.llm.client import CONFIG_PATH, load_config, load_dotenv

EMBEDDING_PROVIDERS = ("auto", "azure_openai", "local", "none")
OFFLINE_PROVIDERS = ("local",)   # 키도 네트워크도 필요 없는 제공사 (이 컴퓨터에서 돈다)
DEFAULT_LOCAL_MODEL = "BAAI/bge-m3"   # 다국어(한국어 포함), 질문·문서 접두어가 필요 없다


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def load_embedding_config(path: Path = CONFIG_PATH, env_path: str | Path | None = None) -> dict:
    """embedding 섹션 + 정해진 제공사(provider: azure_openai | local | none). LLM 설정의 azure 섹션도 같이 담는다.
    env_path: 먼저 읽을 .env (load_config가 읽는다). .env의 EMBEDDING_PROVIDER·LLM_PROVIDER도 첫 호출부터 반영된다.

    local은 모델 이름을 local_model에서 읽는다 (model은 azure_openai용이라 뜻이 다르다).
    auto: LLM 제공사가 azure_openai면 azure_openai, 아니면 sentence-transformers가 깔려 있을 때 local,
    없으면 none(키워드 검색만). 설치 여부로 갈리므로 고정하려면 provider를 직접 적는다."""
    llm = load_config(path, env_path=env_path)
    cfg = {"provider": "auto", "model": "text-embedding-3-small", "local_model": DEFAULT_LOCAL_MODEL,
           "deployment": None, "batch_size": 64, **(llm.get("embedding") or {})}
    cfg["provider"] = os.environ.get("EMBEDDING_PROVIDER") or cfg["provider"]
    cfg["model"] = os.environ.get("EMBEDDING_MODEL") or cfg["model"]
    if cfg["provider"] not in EMBEDDING_PROVIDERS:
        raise ValueError(f"알 수 없는 임베딩 제공사: {cfg['provider']} (가능: {', '.join(EMBEDDING_PROVIDERS)})")
    if cfg["provider"] == "auto":
        if llm.get("provider") == "azure_openai":
            cfg["provider"] = "azure_openai"
        else:   # 로컬 모델이 깔려 있으면 벡터 검색, 아니면 키워드 검색만
            cfg["provider"] = "local" if importlib.util.find_spec("sentence_transformers") else "none"
    if cfg["provider"] == "local" and not os.environ.get("EMBEDDING_MODEL"):
        cfg["model"] = cfg["local_model"] or DEFAULT_LOCAL_MODEL
    cfg["azure"] = llm.get("azure") or {}
    return cfg


def is_offline_provider(config: dict | None = None) -> bool:
    """임베딩이 이 컴퓨터에서만 도는가 (키·네트워크 없음).

    가짜 AI(리허설)에서도 벡터 검색을 켤지 판단하는 데 쓴다. 외부 제공사(azure_openai)는
    실제 AI일 때만 부르고, 로컬 모델은 비용도 네트워크도 없으므로 리허설에서도 그대로 쓴다.
    """
    cfg = config or load_embedding_config()
    return cfg.get("provider") in OFFLINE_PROVIDERS


class AzureEmbedder:
    """Azure OpenAI 호환 게이트웨이의 embeddings. api는 테스트에서 가짜를 넣는다 (embeddings.create)."""

    def __init__(self, config: dict, api: Any = None, env_path: str | Path | None = None):
        self.config = config
        self.model = config["model"]
        self.deployment = config.get("deployment") or self.model
        if api is None:
            from core.llm.azure_openai import azure_api_key, azure_setting

            load_dotenv(env_path)
            from openai import AzureOpenAI  # pip install -e ".[azure]"

            azure = config["azure"]
            api = AzureOpenAI(api_key=azure_api_key(azure), azure_endpoint=azure_setting(azure, "endpoint"),
                              api_version=azure_setting(azure, "api_version"))
        self.api = api

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        size = int(self.config.get("batch_size") or 64)
        for i in range(0, len(texts), size):
            resp = self.api.embeddings.create(model=self.deployment, input=texts[i:i + size])
            data = resp["data"] if isinstance(resp, dict) else resp.data
            out += [list(d["embedding"] if isinstance(d, dict) else d.embedding)
                    for d in sorted(data, key=lambda d: d["index"] if isinstance(d, dict) else d.index)]
        return out


class LocalEmbedder:
    """로컬 임베딩 모델 (sentence-transformers). API 키도 네트워크 호출도 없다.

    모델 가중치는 처음 한 번만 내려받아 ~/.cache/huggingface에 둔다. api는 테스트에서 가짜를 넣는다 (encode).
    색인은 (조각, 모델 이름)으로 저장되므로 모델을 바꿔도 기존 벡터와 섞이지 않는다.
    """

    def __init__(self, config: dict, api: Any = None, env_path: str | Path | None = None):
        self.config = config
        self.model = config["model"]
        if api is None:
            try:
                from sentence_transformers import SentenceTransformer  # 실제 호출 때만 필요 (선택 설치)
            except ImportError as exc:
                raise RuntimeError('sentence-transformers 패키지가 없음: pip install -e ".[embeddings]" '
                                   "(임베딩 없이 키워드 검색만 쓰려면 EMBEDDING_PROVIDER=none)") from exc

            api = SentenceTransformer(self.model)
        self.api = api

    def embed(self, texts: list[str]) -> list[list[float]]:
        size = int(self.config.get("batch_size") or 64)
        vectors = self.api.encode(list(texts), batch_size=size, normalize_embeddings=True)
        return [[float(x) for x in vector] for vector in vectors]


def make_embedder(config: dict | None = None, **kwargs: Any) -> Embedder | None:
    """설정의 제공사에 맞는 임베딩 클라이언트. none이면 None (키워드 검색만)."""
    config = config or load_embedding_config(env_path=kwargs.get("env_path"))
    if config["provider"] == "azure_openai":
        return AzureEmbedder(config, **kwargs)
    if config["provider"] == "local":
        return LocalEmbedder(config, **kwargs)
    return None
