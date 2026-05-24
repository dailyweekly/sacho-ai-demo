"""요금제 / 수익화 모듈 — Freemium (Option A) 구조.

🛑 현재 상태: **비활성** (FREEMIUM_ENABLED = False)
   - 모든 helper 가 무제한·전체 잠금해제 값을 반환 → 사용자 경험은 변화 없음
   - 코드만 미리 깔아둠 → 공모전 이후 마스터 토글 1줄 변경으로 활성화

🎯 활성화 시 동작:
   - 무료: 3개 코스 (정동·북촌·경주) + 자유 채팅 5회/일 + 컬렉션 30개
   - 프리미엄: 코스 9개 전체 + 채팅 무제한 + 컬렉션 132개 + 시즌 챌린지

활성화 절차는 docs/MONETIZATION.md 참고.
"""
from __future__ import annotations

import time
from typing import Any

# ─────────────────────────────────────────────────────────────
# 마스터 토글 — 공모전 후 True 로 바꾸는 한 줄
# ─────────────────────────────────────────────────────────────
FREEMIUM_ENABLED: bool = False

# ─────────────────────────────────────────────────────────────
# 요금제 정의
# ─────────────────────────────────────────────────────────────
PLAN_TIERS: dict[str, dict[str, Any]] = {
    "free": {
        "label_ko": "🌱 무료",
        "label_en": "🌱 Free",
        "label_ja": "🌱 無料",
        "label_zh": "🌱 免费",
        "price_krw": 0,
        "course_unlock": ["jeongdong", "bukchon_kpdh", "gyeongju_5"],
        "chat_per_day": 5,
        "collection_max": 30,
        "ads_shown": True,
        "seasonal_challenges": False,
    },
    "premium": {
        "label_ko": "💎 프리미엄",
        "label_en": "💎 Premium",
        "label_ja": "💎 プレミアム",
        "label_zh": "💎 高级版",
        "price_krw": 4900,                # 월 ₩4,900
        "course_unlock": "all",           # 전체
        "chat_per_day": -1,               # 무제한
        "collection_max": -1,             # 무제한
        "ads_shown": False,
        "seasonal_challenges": True,
    },
}

# 활성화 후 사용할 결제 페이지 URL (placeholder)
UPGRADE_URL: str = "https://sacho-ai.streamlit.app/upgrade"  # TODO

# Stripe 환경변수 (활성화 시 설정 필요)
#   STRIPE_SECRET_KEY=sk_live_...
#   STRIPE_WEBHOOK_SECRET=whsec_...
#   STRIPE_PRICE_ID_PREMIUM_MONTHLY=price_...

# ─────────────────────────────────────────────────────────────
# Public API — UI 코드에서 호출하는 helper
# 모두 FREEMIUM_ENABLED=False 일 때는 "무제한·전체 잠금해제" 값 반환
# ─────────────────────────────────────────────────────────────

def get_plan(session_state: dict) -> str:
    """현재 사용자 요금제 ('free' | 'premium'). 미설정 시 'free'."""
    p = session_state.get("user_plan", "free")
    return p if p in PLAN_TIERS else "free"


def plan_label(plan: str, lang: str = "ko") -> str:
    """UI 표시용 요금제 라벨."""
    tier = PLAN_TIERS.get(plan, PLAN_TIERS["free"])
    return tier.get(f"label_{lang}", tier["label_ko"])


def is_course_unlocked(course_id: str, plan: str = "free") -> bool:
    """이 코스를 플레이할 수 있는지.
    FREEMIUM_ENABLED=False → 항상 True (전체 잠금해제)."""
    if not FREEMIUM_ENABLED:
        return True
    tier = PLAN_TIERS.get(plan, PLAN_TIERS["free"])
    unlocked = tier.get("course_unlock", [])
    if unlocked == "all":
        return True
    return course_id in unlocked


def chat_quota_today(plan: str = "free") -> int:
    """오늘 가용 자유 채팅 횟수. -1 = 무제한.
    FREEMIUM_ENABLED=False → 항상 -1."""
    if not FREEMIUM_ENABLED:
        return -1
    tier = PLAN_TIERS.get(plan, PLAN_TIERS["free"])
    return int(tier.get("chat_per_day", -1))


def chat_remaining_today(session_state: dict, plan: str | None = None) -> int:
    """오늘 남은 채팅 횟수. -1 = 무제한.
    내부적으로 session_state 의 chat_count_today + last_chat_date 사용."""
    if not FREEMIUM_ENABLED:
        return -1
    plan = plan or get_plan(session_state)
    quota = chat_quota_today(plan)
    if quota < 0:
        return -1
    used = _chat_used_today(session_state)
    return max(0, quota - used)


def can_chat(session_state: dict, plan: str | None = None) -> bool:
    """채팅 메시지를 보낼 수 있는지. 활성화 전엔 항상 True."""
    if not FREEMIUM_ENABLED:
        return True
    return chat_remaining_today(session_state, plan) != 0


def collection_max(plan: str = "free") -> int:
    """컬렉션 최대 보관 개수. -1 = 무제한.
    FREEMIUM_ENABLED=False → 항상 -1."""
    if not FREEMIUM_ENABLED:
        return -1
    tier = PLAN_TIERS.get(plan, PLAN_TIERS["free"])
    return int(tier.get("collection_max", -1))


def show_ads(plan: str = "free") -> bool:
    """광고/제휴 슬롯 표시 여부. 활성화 전엔 False."""
    if not FREEMIUM_ENABLED:
        return False
    tier = PLAN_TIERS.get(plan, PLAN_TIERS["free"])
    return bool(tier.get("ads_shown", False))


# ─────────────────────────────────────────────────────────────
# 사용량 기록 (활성화 전에도 데이터는 수집해 둠 — 활성화 시점에
# 평균 사용량 기반으로 무료 한도 튜닝)
# ─────────────────────────────────────────────────────────────

def _today_str() -> str:
    return time.strftime("%Y-%m-%d")


def _chat_used_today(session_state: dict) -> int:
    """오늘 자정 기준 채팅 사용 횟수."""
    last = session_state.get("_chat_last_date")
    if last != _today_str():
        return 0
    return int(session_state.get("_chat_count_today", 0) or 0)


def record_chat(session_state: dict) -> None:
    """자유 채팅 1회 사용 — 카운터만 증가 (enforce X). 활성화 전에도 호출 OK.

    카운터:
      - _chat_count_today: 오늘 횟수 (자정에 리셋)
      - _chat_last_date: 마지막 사용 날짜 (yyyy-mm-dd)
      - chat_total_calls: 누적 (요금제 분석용)
    """
    today = _today_str()
    if session_state.get("_chat_last_date") != today:
        session_state["_chat_count_today"] = 0
        session_state["_chat_last_date"] = today
    session_state["_chat_count_today"] = int(
        session_state.get("_chat_count_today", 0) or 0
    ) + 1
    session_state["chat_total_calls"] = int(
        session_state.get("chat_total_calls", 0) or 0
    ) + 1


def record_llm_call(session_state: dict, kind: str = "chat") -> None:
    """LLM 호출 1회 — chat / quiz_gen / explanation 등 종류별 누적.
    토큰 비용 분석용. 활성화 전부터 수집."""
    session_state["llm_total_calls"] = int(
        session_state.get("llm_total_calls", 0) or 0
    ) + 1
    key = f"llm_calls_{kind}"
    session_state[key] = int(session_state.get(key, 0) or 0) + 1


# ─────────────────────────────────────────────────────────────
# 활성화 후 UI 에서 쓸 잠금 표시 helper (지금은 호출처 없음)
# ─────────────────────────────────────────────────────────────

def lock_reason(course_id: str, plan: str = "free", lang: str = "ko") -> str | None:
    """잠긴 코스라면 잠금 사유 라벨. 활성화 전엔 None."""
    if not FREEMIUM_ENABLED:
        return None
    if is_course_unlocked(course_id, plan):
        return None
    msgs = {
        "ko": "🔒 프리미엄 코스 — 업그레이드 시 잠금 해제",
        "en": "🔒 Premium course — upgrade to unlock",
        "ja": "🔒 プレミアムコース — アップグレードで解除",
        "zh": "🔒 高级路线 — 升级解锁",
    }
    return msgs.get(lang, msgs["ko"])


def chat_blocked_reason(session_state: dict, plan: str | None = None,
                        lang: str = "ko") -> str | None:
    """채팅 차단 사유. 활성화 전엔 None."""
    if not FREEMIUM_ENABLED:
        return None
    if can_chat(session_state, plan):
        return None
    msgs = {
        "ko": "💡 오늘 무료 채팅 5회 소진 — 내일 다시 또는 업그레이드",
        "en": "💡 Today's 5 free chats used — try tomorrow or upgrade",
        "ja": "💡 本日無料5回終了 — 明日また、または升级",
        "zh": "💡 今日免费5次已用完 — 明日再来或升级",
    }
    return msgs.get(lang, msgs["ko"])


__all__ = [
    "FREEMIUM_ENABLED", "PLAN_TIERS", "UPGRADE_URL",
    "get_plan", "plan_label",
    "is_course_unlocked", "chat_quota_today", "chat_remaining_today",
    "can_chat", "collection_max", "show_ads",
    "record_chat", "record_llm_call",
    "lock_reason", "chat_blocked_reason",
]
