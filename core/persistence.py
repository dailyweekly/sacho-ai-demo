"""브라우저 localStorage 영속화 — 멀티 프로파일 지원.

핵심 모델: 한 브라우저에 여러 "사관 두루마리(프로파일)"가 공존.
사용자는 게이트 통과 후 닉네임을 선택해 자기 진행을 분리.

localStorage 구조:
  sacho_ai_profiles_v1      → ["희주", "민호", ...] (등록된 프로파일 목록)
  sacho_ai_current_v1       → "희주"                (현재 활성 프로파일)
  sacho_ai_profile_희주     → {...} (해당 프로파일의 진행 상태 JSON)
  sacho_ai_profile_민호     → {...}

저장 대상 (~5KB 미만):
  - 환경: language, mode
  - 누적 통계: credits, total_attempts, total_correct, best_streak
  - 컬렉션: collection (사료 ID 리스트만)
  - 코스: course_id, course_idx, course_score, course_finished,
          completed_courses, play_mode, quest_theme
  - 본 적 있는 Q ID (중복 출제 방지): q_seen_ids (최근 50개만)
  - 프로파일 메타: created_at, last_played_at, nickname

저장 안 함 (재생성 가능 / 너무 큼):
  - current_q (LLM 생성 — 다음 진입 시 재생성)
  - messages (대화 — privacy + 용량)
  - q_user_choice, q_answered, q_start_time, eliminated_options
  - user_geo (위치는 매 세션 재요청)
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

# ── localStorage 키 ──
PROFILE_LIST_KEY = "sacho_ai_profiles_v1"        # 모든 프로파일 닉네임 목록
CURRENT_PROFILE_KEY = "sacho_ai_current_v1"      # 현재 활성 프로파일
PROFILE_DATA_PREFIX = "sacho_ai_profile_"        # + sanitized_nickname
LEGACY_SINGLE_KEY = "sacho_ai_state_v1"          # 구 단일 키 (마이그레이션용)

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
    # 랜딩 지도 상태
    "landing_map_collapsed",
    # 수익화 (M3) — 활성화 전부터 데이터 수집
    "user_plan",
    "chat_total_calls",
    "llm_total_calls",
    "_chat_count_today",
    "_chat_last_date",
    # 사용자 환경 설정 (V3·O3)
    "font_size",
    "offline_mode",
]

# 닉네임 검증 규칙
NICK_RE = re.compile(r"^[가-힣a-zA-Z0-9_\- ]{1,12}$")
MAX_PROFILES = 8  # 한 브라우저당 최대 프로파일 수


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
        return None


def _profile_key(nickname: str) -> str:
    """닉네임 → localStorage 키. 영문/숫자/한글 그대로, 공백·기호는 안전 처리."""
    # 키에 안전한 문자만 (한글·영숫자·언더스코어). 그 외 모두 _.
    safe = re.sub(r"[^\w가-힣]+", "_", nickname.strip())
    return f"{PROFILE_DATA_PREFIX}{safe}"


def is_valid_nickname(name: str) -> bool:
    """닉네임 유효성 — 1~12자, 한글/영숫자/공백/_/-."""
    if not name or not isinstance(name, str):
        return False
    return bool(NICK_RE.match(name.strip()))


def _read_json(ls, key: str) -> Any:
    """ls.getItem(key) → JSON 디코드. 실패/없음 = None."""
    try:
        raw = ls.getItem(key)
        if not raw:
            return None
        if isinstance(raw, str):
            val = json.loads(raw)
            # 컴포넌트가 문자열을 한 번 더 JSON 으로 감싸 저장하므로 풀어 준다
            if isinstance(val, str) and val[:1] in ('"', "[", "{"):
                val = json.loads(val)
            return val
        if isinstance(raw, (dict, list)):
            return raw
        return None
    except Exception:
        return None


# 저장 직후 st.rerun() 이 이어지면 저장 컴포넌트가 브라우저에 뜨기 전에 사라진다.
# 그래서 쓸 내용을 session_state 에 모아 두고, 매 실행 첫머리의 flush_writes() 가
# 화면에 유지되는 컴포넌트로 실제 저장한다. 값이 None 이면 삭제.
_PENDING_KEY = "_persist_pending"


def _write_json(ls, key: str, value: Any) -> None:
    """localStorage 쓰기 예약 (같은 세션의 읽기에는 바로 반영)."""
    import streamlit as st
    payload = json.dumps(value, ensure_ascii=False)
    ls.getAll()[key] = payload
    st.session_state.setdefault(_PENDING_KEY, {})[key] = payload


def _delete_item(ls, key: str) -> None:
    """localStorage 삭제 예약."""
    import streamlit as st
    ls.getAll().pop(key, None)
    st.session_state.setdefault(_PENDING_KEY, {})[key] = None


def flush_writes() -> None:
    """예약된 쓰기·삭제를 브라우저에 반영. 매 실행에서 한 번, 화면 맨 앞에서 호출."""
    import streamlit as st
    pending = st.session_state.get(_PENDING_KEY)
    if not pending:
        return
    from streamlit_local_storage import _st_local_storage  # type: ignore
    with st.container(key="persist_sink"):
        for key, payload in pending.items():
            if payload is None:
                _st_local_storage(method="eraseItem", itemKey=key, key=f"ls_del_{key}")
            else:
                _st_local_storage(method="setItem", itemKey=key, itemValue=payload,
                                  key=f"ls_set_{key}")


# ─────────────────────────────────────────────────────────────
# 프로파일 메타 — 목록 + 현재 활성
# ─────────────────────────────────────────────────────────────

def list_profiles(ls=None) -> list[dict]:
    """등록된 프로파일 메타 리스트 반환.
    각 항목: {nickname, credits, collection_n, completed_n, last_played_at}.
    최근 사용 순 정렬.
    """
    ls = ls or _make_local_storage()
    if ls is None:
        return []
    nicks = _read_json(ls, PROFILE_LIST_KEY) or []
    if not isinstance(nicks, list):
        return []
    profiles = []
    for nick in nicks:
        data = _read_json(ls, _profile_key(nick)) or {}
        profiles.append({
            "nickname": nick,
            "credits": int(data.get("credits", 0) or 0),
            "collection_n": len(data.get("_collection_ids") or []),
            "completed_n": len(data.get("_completed_courses_list") or []),
            "best_streak": int(data.get("best_streak", 0) or 0),
            "last_played_at": float(data.get("_last_played_at", 0) or 0),
        })
    # 최근 사용 순
    profiles.sort(key=lambda p: p["last_played_at"], reverse=True)
    return profiles


def get_current_profile(ls=None) -> str | None:
    """현재 활성 프로파일 닉네임 (없으면 None)."""
    ls = ls or _make_local_storage()
    if ls is None:
        return None
    v = _read_json(ls, CURRENT_PROFILE_KEY)
    if isinstance(v, str) and v.strip():
        return v.strip()
    return None


def set_current_profile(nickname: str, ls=None) -> None:
    """현재 활성 프로파일 지정 + 프로파일 목록에 (없으면) 등록."""
    ls = ls or _make_local_storage()
    if ls is None:
        return
    nick = nickname.strip()
    if not is_valid_nickname(nick):
        return
    # 1) current
    _write_json(ls, CURRENT_PROFILE_KEY, nick)
    # 2) list 에 등록 (중복 방지, MAX_PROFILES 제한)
    nicks = _read_json(ls, PROFILE_LIST_KEY) or []
    if not isinstance(nicks, list):
        nicks = []
    if nick not in nicks:
        nicks.insert(0, nick)
        nicks = nicks[:MAX_PROFILES]
        _write_json(ls, PROFILE_LIST_KEY, nicks)


def delete_profile(nickname: str, ls=None) -> None:
    """프로파일 삭제 — 데이터 + 목록에서 제거.
    현재 활성이면 current 도 None 으로."""
    ls = ls or _make_local_storage()
    if ls is None:
        return
    nick = nickname.strip()
    # 1) 데이터 삭제
    try:
        _delete_item(ls, _profile_key(nick))
    except Exception:
        pass
    # 2) 목록에서 제거
    nicks = _read_json(ls, PROFILE_LIST_KEY) or []
    if nick in nicks:
        nicks.remove(nick)
        _write_json(ls, PROFILE_LIST_KEY, nicks)
    # 3) current 였으면 해제
    if get_current_profile(ls) == nick:
        try:
            _delete_item(ls, CURRENT_PROFILE_KEY)
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────
# 프로파일 단위 상태 R/W
# ─────────────────────────────────────────────────────────────

def _snapshot_for_save(session_state: dict) -> dict[str, Any]:
    """session_state → 직렬화 가능 dict."""
    out: dict[str, Any] = {}
    for k in PERSIST_KEYS:
        if k == "_collection_ids":
            coll = session_state.get("collection") or {}
            out[k] = list(coll.keys())[:200]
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
        if isinstance(v, set):
            out[k] = sorted(v)
        elif isinstance(v, (str, int, float, bool, list, dict)):
            out[k] = v
    # 프로파일 메타 — 마지막 플레이 시각 (목록 정렬용)
    out["_last_played_at"] = time.time()
    return out


def save_state(session_state: dict, nickname: str, ls=None) -> None:
    """프로파일 단위 저장 — 지정 닉네임 슬롯에 write."""
    ls = ls or _make_local_storage()
    if ls is None or not nickname:
        return
    nick = nickname.strip()
    if not is_valid_nickname(nick):
        return
    try:
        payload = _snapshot_for_save(dict(session_state))
        _write_json(ls, _profile_key(nick), payload)
    except Exception as e:
        import sys
        print(f"[persist] save failed: {e}", file=sys.stderr)


def load_state(nickname: str, ls=None) -> dict[str, Any] | None:
    """프로파일 단위 로드."""
    ls = ls or _make_local_storage()
    if ls is None or not nickname:
        return None
    nick = nickname.strip()
    if not is_valid_nickname(nick):
        return None
    return _read_json(ls, _profile_key(nick))


def apply_loaded(session_state: dict, loaded: dict[str, Any],
                 corpus_cards: list | None = None) -> None:
    """load 결과를 session_state 에 머지 — 타입 복원 포함."""
    if not loaded:
        return
    for k in PERSIST_KEYS:
        if k.startswith("_"):
            continue
        if k in loaded and loaded[k] is not None:
            session_state[k] = loaded[k]
    cc_list = loaded.get("_completed_courses_list")
    if cc_list:
        session_state["completed_courses"] = set(cc_list)
    col_ids = loaded.get("_collection_ids")
    if col_ids and corpus_cards is not None:
        by_id = {c.id: c for c in corpus_cards}
        session_state["collection"] = {
            cid: by_id[cid] for cid in col_ids if cid in by_id
        }


# ─────────────────────────────────────────────────────────────
# 마이그레이션 (구 단일 키 → 첫 프로파일)
# ─────────────────────────────────────────────────────────────

def has_legacy_state(ls=None) -> bool:
    """구 단일 키 (sacho_ai_state_v1) 에 데이터 있는지."""
    ls = ls or _make_local_storage()
    if ls is None:
        return False
    return _read_json(ls, LEGACY_SINGLE_KEY) is not None


def migrate_legacy_to_profile(nickname: str, ls=None) -> bool:
    """구 단일 키 데이터를 새 프로파일로 복사. 성공 시 True.
    이후 set_current_profile 호출 권장."""
    ls = ls or _make_local_storage()
    if ls is None:
        return False
    legacy = _read_json(ls, LEGACY_SINGLE_KEY)
    if not legacy:
        return False
    nick = nickname.strip()
    if not is_valid_nickname(nick):
        return False
    legacy["_last_played_at"] = time.time()
    _write_json(ls, _profile_key(nick), legacy)
    # 목록에 등록
    nicks = _read_json(ls, PROFILE_LIST_KEY) or []
    if nick not in nicks:
        nicks.insert(0, nick)
        _write_json(ls, PROFILE_LIST_KEY, nicks)
    # 구 키는 보존 (사용자가 명시적으로 비울 때까지) — 안전 우선
    return True


def clear_legacy(ls=None) -> None:
    """구 단일 키 삭제 (마이그레이션 후 정리용)."""
    ls = ls or _make_local_storage()
    if ls is None:
        return
    try:
        _delete_item(ls, LEGACY_SINGLE_KEY)
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────
# 체험(비밀번호 없이 입장) AI 사용 횟수 — 새로고침해도 이어지게 브라우저에 기록
# ─────────────────────────────────────────────────────────────
TRIAL_USED_KEY = "sacho_ai_trial_used_v2"  # v2: 퀴즈는 세지 않고 대화만 센다


def get_trial_used(ls=None) -> int:
    """이 브라우저에서 체험으로 쓴 AI 횟수 (기록이 없거나 깨졌으면 0)."""
    ls = ls or _make_local_storage()
    if ls is None:
        return 0
    data = _read_json(ls, TRIAL_USED_KEY)
    try:
        return max(0, int(data.get("n", 0)))
    except (AttributeError, TypeError, ValueError):
        return 0


def set_trial_used(n: int, ls=None) -> None:
    ls = ls or _make_local_storage()
    if ls is None:
        return
    _write_json(ls, TRIAL_USED_KEY, {"n": int(n)})
    # 채팅은 답변 뒤 재실행이 없어 예약만으로는 새로고침 때 기록이 사라진다.
    # 이 자리에서도 바로 쓴다 (횟수마다 키가 달라 예약분과 겹치지 않는다).
    import streamlit as st
    from streamlit_local_storage import _st_local_storage  # type: ignore
    with st.container(key=f"persist_sink_trial_{int(n)}"):
        _st_local_storage(method="setItem", itemKey=TRIAL_USED_KEY,
                          itemValue=ls.getAll()[TRIAL_USED_KEY],
                          key=f"ls_trial_now_{int(n)}")


# ─────────────────────────────────────────────────────────────
# 유틸
# ─────────────────────────────────────────────────────────────

def has_resumable_course(session_state: dict) -> bool:
    """이어서 할 만한 코스 진행 상태가 있는지 — 랜딩 카드 조건."""
    return (
        session_state.get("play_mode") == "course"
        and (session_state.get("course_idx") or 0) > 0
        and not session_state.get("course_finished", False)
        and bool(session_state.get("course_id"))
    )


def clear_state(nickname: str | None = None, ls=None) -> None:
    """프로파일 데이터만 삭제 (목록·current 유지) — '진행 상태 초기화' 용.
    nickname=None 이면 current 프로파일 대상."""
    ls = ls or _make_local_storage()
    if ls is None:
        return
    nick = nickname or get_current_profile(ls)
    if not nick:
        return
    try:
        _delete_item(ls, _profile_key(nick))
    except Exception:
        pass


__all__ = [
    # 키
    "PROFILE_LIST_KEY", "CURRENT_PROFILE_KEY",
    "PROFILE_DATA_PREFIX", "LEGACY_SINGLE_KEY",
    "PERSIST_KEYS", "MAX_PROFILES",
    # 검증
    "is_valid_nickname",
    # 프로파일 메타
    "list_profiles", "get_current_profile", "set_current_profile",
    "delete_profile",
    # 상태 R/W
    "save_state", "load_state", "apply_loaded", "clear_state",
    # 마이그레이션
    "has_legacy_state", "migrate_legacy_to_profile", "clear_legacy",
    # 유틸
    "has_resumable_course",
    "flush_writes",
    # 체험 횟수
    "TRIAL_USED_KEY", "get_trial_used", "set_trial_used",
]
