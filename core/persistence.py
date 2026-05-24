"""브라우저 localStorage 영속화 — Streamlit session_state 백업·복원.

Streamlit 기본 session_state 는 웹소켓 세션 단위로만 유지 (탭 닫으면 소실).
이 모듈은 streamlit-local-storage 컴포넌트를 통해 사용자별 브라우저
localStorage 에 핵심 진행 상태를 저장해, 새로고침·재방문 시 자동 복원.

저장 대상 (~5KB 미만):
  - 환경: language, mode
  - 누적 통계: credits, total_attempts, total_correct, best_streak
  - 컬렉션: collection (사료 ID 리스트만)
  - 코스: course_id, course_idx, course_score, course_finished,
          completed_courses, play_mode, quest_theme
  - 본 적 있는 Q ID (중복 출제 방지): q_seen_ids (최근 50개만)

저장 안 함 (재생성 가능 / 너무 큼):
  - current_q (LLM 생성 — 다음 진입 시 재생성)
  - messages (대화 — privacy + 용량)
  - q_user_choice, q_answered, q_start_time, eliminated_options
  - user_geo (위치는 매 세션 재요청)
"""
from __future__ import annotations

import json
from typing import Any

# 단일 키 하나에 dict 통째로 저장 — localStorage R/W 횟수 최소화
STORAGE_KEY = "sacho_ai_state_v1"

# 영속화 대상 session_state 키 — 추가/삭제 시 여기만 수정
PERSIST_KEYS = [
    # 환경
    "language", "mode",
    # 누적 통계
    "credits", "total_attempts", "total_correct",
    "current_streak", "best_streak",
    # 컬렉션 — ID 리스트로만 저장 (실 카드 객체는 load_corpus 에서 복구)
    "_collection_ids",
    # 코스 진행
    "play_mode", "quest_theme",
    "course_id", "course_idx", "course_score", "course_finished",
    "_completed_courses_list",  # set → list 변환
    # 중복 출제 방지
    "q_seen_ids",
    # 랜딩 지도 상태 (사소하지만 일관성)
    "landing_map_collapsed",
]

# 컬렉션은 카드 객체로 들어 있으므로 ID 리스트로 별도 슬롯에 저장
# (load 시 ID → SourceCard 매핑은 호출자가 수행)


def _make_local_storage():
    """LocalStorage 컴포넌트 인스턴스 — 단일 import 지점.

    streamlit-local-storage 가 없으면 None (graceful — 영속화 비활성).
    """
    try:
        from streamlit_local_storage import LocalStorage  # type: ignore
        return LocalStorage()
    except ImportError:
        return None
    except Exception:
        # 컴포넌트 init 자체가 실패 (Streamlit 환경 외 등)
        return None


def _snapshot_for_save(session_state: dict) -> dict[str, Any]:
    """session_state → 직렬화 가능 dict 변환."""
    out: dict[str, Any] = {}
    for k in PERSIST_KEYS:
        if k == "_collection_ids":
            coll = session_state.get("collection") or {}
            out[k] = list(coll.keys())[:200]  # 안전 상한
            continue
        if k == "_completed_courses_list":
            cc = session_state.get("completed_courses") or set()
            out[k] = sorted(cc)
            continue
        if k == "q_seen_ids":
            out[k] = list(session_state.get("q_seen_ids") or [])[-50:]
            continue
        v = session_state.get(k)
        if v is None:
            continue
        # set → list (JSON 직렬화 호환)
        if isinstance(v, set):
            out[k] = sorted(v)
        elif isinstance(v, (str, int, float, bool, list, dict)):
            out[k] = v
        # 그 외 (datetime, custom obj 등) 은 skip — 영속화 대상에 없어야 함
    return out


def save_state(session_state: dict, ls=None) -> None:
    """session_state 의 PERSIST_KEYS 를 localStorage 에 1회 write.

    호출 시점 권장: 답변 완료, 코스 완주, 언어/모드 변경, 컬렉션 변경 등
    의미 있는 상태 변화 직후 (매 rerun 마다 호출 X — 컴포넌트 비용).
    """
    ls = ls or _make_local_storage()
    if ls is None:
        return
    try:
        payload = _snapshot_for_save(dict(session_state))
        ls.setItem(STORAGE_KEY, json.dumps(payload, ensure_ascii=False))
    except Exception as e:
        # 영속화 실패는 silent (앱 사용성 우선) — 콘솔에만
        import sys
        print(f"[persistence] save failed: {e}", file=sys.stderr)


def load_state(session_state: dict, ls=None) -> dict[str, Any] | None:
    """localStorage 에서 1회 read → dict 반환 (없거나 실패 시 None).

    호출자가 직접 session_state 에 머지 — set 복원·collection 카드 매핑 등.
    """
    ls = ls or _make_local_storage()
    if ls is None:
        return None
    try:
        raw = ls.getItem(STORAGE_KEY)
        if not raw:
            return None
        if isinstance(raw, str):
            return json.loads(raw)
        # 일부 버전이 dict 반환 가능
        if isinstance(raw, dict):
            return raw
        return None
    except Exception as e:
        import sys
        print(f"[persistence] load failed: {e}", file=sys.stderr)
        return None


def apply_loaded(session_state: dict, loaded: dict[str, Any],
                 corpus_cards: list | None = None) -> None:
    """load_state 결과를 session_state 에 머지 — 타입 복원 포함.

    Args:
        session_state: st.session_state (dict-like)
        loaded: load_state 반환 dict
        corpus_cards: 컬렉션 카드 ID → SourceCard 매핑용 (옵션)
    """
    if not loaded:
        return

    # 단순 키 — 그대로 머지
    for k in PERSIST_KEYS:
        if k.startswith("_"):
            continue
        if k in loaded and loaded[k] is not None:
            session_state[k] = loaded[k]

    # _completed_courses_list → set 복원
    cc_list = loaded.get("_completed_courses_list")
    if cc_list:
        session_state["completed_courses"] = set(cc_list)

    # _collection_ids → 카드 객체 매핑 (corpus 필요)
    col_ids = loaded.get("_collection_ids")
    if col_ids and corpus_cards is not None:
        by_id = {c.id: c for c in corpus_cards}
        session_state["collection"] = {
            cid: by_id[cid] for cid in col_ids if cid in by_id
        }


def clear_state(ls=None) -> None:
    """localStorage 의 사초 AI 키만 삭제 (다른 사이트 데이터에 영향 없음)."""
    ls = ls or _make_local_storage()
    if ls is None:
        return
    try:
        ls.deleteItem(STORAGE_KEY)
    except Exception as e:
        import sys
        print(f"[persistence] clear failed: {e}", file=sys.stderr)


def has_resumable_course(session_state: dict) -> bool:
    """이어서 할 만한 코스 진행 상태가 있는지 — 랜딩의 '이어서 하기' 카드 조건."""
    return (
        session_state.get("play_mode") == "course"
        and (session_state.get("course_idx") or 0) > 0
        and not session_state.get("course_finished", False)
        and bool(session_state.get("course_id"))
    )


__all__ = [
    "STORAGE_KEY", "PERSIST_KEYS",
    "save_state", "load_state", "apply_loaded", "clear_state",
    "has_resumable_course",
]
