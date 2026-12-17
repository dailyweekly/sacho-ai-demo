"""Claude API 호출 래퍼.

- 모델: 기본 claude-haiku-5-5 (비용 우선). 환경변수(또는 Streamlit Secrets) ANTHROPIC_MODEL 로 교체
- 채팅: 스트리밍 / 퀴즈: JSON 스키마로 형식을 고정한 구조화 출력
- API 키는 환경변수 ANTHROPIC_API_KEY 또는 .env에서 로드
- 일시적 네트워크/Rate Limit 오류 재시도는 SDK(max_retries)가 담당
- 응답 완료 시 usage(토큰·비용)를 콜백으로 노출
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Iterator, Optional

from anthropic import Anthropic

from core.prompts import get_system_prompt
from core.rag import SourceCard


DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_EFFORT = "low"            # 짧은 해설·출제라 낮은 단계로 충분 (속도·비용)
CHAT_MAX_TOKENS = 4000            # 모델의 사고 토큰도 이 한도에 포함된다
QUIZ_MAX_TOKENS = 6000
REQUEST_TIMEOUT_S = 90.0
MAX_RETRIES = 2

# 공식 가격 (USD / 1M 토큰): (입력, 출력, 캐시 읽기)
MODEL_PRICES: dict[str, tuple[float, float, float]] = {
    "claude-opus-5-5":   (4.0, 20.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5":  (0.10, 0.50, 0.01),
    "claude-opus-5":     (5.0, 25.0, 0.50),
    "claude-opus-4-8":   (5.0, 25.0, 0.50),
    "claude-sonnet-5":   (2.0, 10.0, 0.20),
    "claude-haiku-4-5":  (1.0, 5.0, 0.10),
}
CACHE_WRITE_MULTIPLIER = 1.25
USD_TO_KRW = 1380  # 시연용 고정 환율 (실제는 시세 적용 필요)

# 안전 분류기가 답변을 거절했을 때 서버가 다른 모델로 이어 답하게 하는 기능
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# effort 를 받지 않는 이전 모델
_NO_EFFORT_MODELS = ("claude-haiku-4-5", "claude-sonnet-4-5")


class SagwanRefusal(RuntimeError):
    """모델이 답변을 거절함 (stop_reason == "refusal")."""


class SagwanIncomplete(RuntimeError):
    """응답이 비었거나 형식이 맞지 않음."""


def current_model() -> str:
    return os.getenv("ANTHROPIC_MODEL", "").strip() or DEFAULT_MODEL


def get_client() -> Anthropic:
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY가 설정되지 않았습니다. "
            "프로젝트 루트의 .env 파일에 ANTHROPIC_API_KEY=sk-ant-... 를 추가하거나, "
            "환경변수로 설정하세요."
        )
    return Anthropic(api_key=api_key, max_retries=MAX_RETRIES,
                     timeout=REQUEST_TIMEOUT_S)


def _request_params(model: str, system_prompt: str, max_tokens: int) -> dict[str, Any]:
    """채팅·퀴즈 공통 요청 인자."""
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        # 시스템 프롬프트는 매번 같으므로 캐시해 입력 비용을 줄인다
        "system": [{
            "type": "text",
            "text": system_prompt,
            "cache_control": {"type": "ephemeral"},
        }],
    }
    if not model.startswith(_NO_EFFORT_MODELS):
        params["output_config"] = {"effort": DEFAULT_EFFORT}
    if model in _FALLBACK_MODELS:
        params["betas"] = [_FALLBACK_BETA]
        params["fallbacks"] = "default"
    return params


def _usage_info(message: Any, requested_model: str) -> dict[str, Any]:
    """응답의 토큰 수와 예상 비용. 모르는 모델이면 비용은 None."""
    u = message.usage
    fresh = u.input_tokens or 0
    written = u.cache_creation_input_tokens or 0
    read = u.cache_read_input_tokens or 0
    out = u.output_tokens or 0
    model = message.model or requested_model
    price = next((MODEL_PRICES[k] for k in sorted(MODEL_PRICES, key=len, reverse=True)
                  if model.startswith(k)), None)
    usd = None
    if price:
        p_in, p_out, p_read = price
        usd = (fresh * p_in + written * p_in * CACHE_WRITE_MULTIPLIER
               + read * p_read + out * p_out) / 1_000_000
    return {
        "input_tokens": fresh + written + read,
        "output_tokens": out,
        "cache_read_tokens": read,
        "model": model,
        "stop_reason": message.stop_reason,
        "est_cost_usd": round(usd, 6) if usd is not None else None,
        "est_cost_krw": round(usd * USD_TO_KRW, 2) if usd is not None else None,
    }


def _build_rag_context(cards: list[SourceCard], mode: str = "일반") -> str:
    """RAG 사료를 LLM에 전달 — 토큰 절약형 압축 포맷.

    가족 모드는 easy_explanation 을 1순위로 노출한다.
    """
    if not cards:
        return "[사료 없음] — 사료에 없는 질문이므로 반드시 '확인 불가'로 답하라. badge=\"추정\", source_ids=[]"
    family = bool(mode) and mode.startswith("가족")
    lines = ["[사료]"]
    for c in cards:
        primary = c.easy_explanation if family and c.easy_explanation else c.summary
        lines.append(
            f"{c.id} | {c.date} | {c.title}\n"
            f"  장소: {c.place}\n"
            f"  요약: {primary}\n"
            f"  원문: {c.original_text}"
        )
    return "\n".join(lines)


def build_user_message(
    query: str,
    cards: list[SourceCard],
    language: str = "ko",
    mode: str = "일반",
) -> str:
    """LLM 사용자 메시지 — 압축형.

    형식·금지 사항은 시스템 프롬프트에서 모두 다루므로 여기엔 최소만.
    """
    lang_map = {"ko": "한국어", "en": "English", "ja": "日本語", "zh": "中文 (简体)"}
    lang_name = lang_map.get(language, "한국어")
    return (
        f"{_build_rag_context(cards, mode)}\n\n"
        f"[질문] {query}\n"
        f"[응답 언어] {lang_name}"
    )


def stream_sagwan_response(
    query: str,
    cards: list[SourceCard],
    history: list[dict] | None = None,
    language: str = "ko",
    mode: str = "일반",
    model: str | None = None,
    max_tokens: int = CHAT_MAX_TOKENS,
    on_complete: Optional[Callable[[dict], None]] = None,
) -> Iterator[str]:
    """사관 응답을 스트리밍 형태로 반환.

    Args:
        on_complete: 스트림 종료 시 usage 정보(dict)를 받는 콜백.
            keys: input_tokens, output_tokens, cache_read_tokens, model,
                  stop_reason, est_cost_usd, est_cost_krw

    Yields:
        부분 텍스트 청크. 호출자는 이어붙여 최종 응답을 구성한다.

    Raises:
        SagwanRefusal: 모델이 답변을 거절함 (이미 받은 텍스트는 버려야 한다).
        SagwanIncomplete: 본문 없이 응답이 끝남.
    """
    model = model or current_model()
    messages = [*(history or []),
                {"role": "user",
                 "content": build_user_message(query, cards, language, mode)}]
    got_text = False
    with get_client().beta.messages.stream(
        messages=messages,
        **_request_params(model, get_system_prompt(mode), max_tokens),
    ) as stream:
        for chunk in stream.text_stream:
            got_text = got_text or bool(chunk.strip())
            yield chunk
        final = stream.get_final_message()
    if on_complete is not None:
        on_complete(_usage_info(final, model))
    if final.stop_reason == "refusal":
        raise SagwanRefusal("refusal")
    if not got_text:
        raise SagwanIncomplete(f"empty response (stop_reason={final.stop_reason})")


def complete_sagwan_response(
    query: str,
    cards: list[SourceCard],
    history: list[dict] | None = None,
    language: str = "ko",
    mode: str = "일반",
    model: str | None = None,
    max_tokens: int = CHAT_MAX_TOKENS,
) -> str:
    """비-스트리밍 1회 응답 (배치 처리·평가셋 실행용)."""
    return "".join(stream_sagwan_response(
        query=query, cards=cards, history=history, language=language,
        mode=mode, model=model, max_tokens=max_tokens,
    ))


def complete_json(
    system_prompt: str,
    user_message: str,
    schema: dict[str, Any],
    model: str | None = None,
    max_tokens: int = QUIZ_MAX_TOKENS,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """JSON 스키마에 맞춘 응답 1건을 (데이터, usage) 로 반환."""
    model = model or current_model()
    params = _request_params(model, system_prompt, max_tokens)
    params["output_config"] = {
        **params.get("output_config", {}),
        "format": {"type": "json_schema", "schema": schema},
    }
    resp = get_client().beta.messages.create(
        messages=[{"role": "user", "content": user_message}], **params)
    if resp.stop_reason == "refusal":
        raise SagwanRefusal("refusal")
    if resp.stop_reason == "max_tokens":
        raise SagwanIncomplete("response cut off at max_tokens")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return json.loads(text), _usage_info(resp, model)
