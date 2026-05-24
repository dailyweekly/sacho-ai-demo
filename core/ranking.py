"""프로파일 간 랭킹 — 같은 브라우저의 두루마리들끼리 비교.

persistence.list_profiles() 가 반환하는 메타를 정렬해 순위표 생성.
글로벌 랭킹 (다른 브라우저·기기) 은 백엔드 필요 — 추후 확장 포인트.

정렬 기준 (sort_by):
  - "credits": 사초 (기본)
  - "collection": 수집한 사료 수
  - "completed": 완주한 코스 수
  - "best_streak": 최고 연승
  - "accuracy": 정답률 (총 시도 ≥ 5 인 경우만 신뢰)

각 프로파일 메타 필요 필드 (persistence.list_profiles 가 채워줌):
  nickname, credits, collection_n, completed_n, best_streak, last_played_at
  + accuracy 는 본 모듈에서 추가 계산 (total_attempts, total_correct 필요)
"""
from __future__ import annotations

from typing import Any, Iterable

SORT_KEYS = ("credits", "collection", "completed", "best_streak", "accuracy")


def _accuracy_pct(prof: dict) -> int:
    """정답률 % — total_attempts 최소 5 필요 (신뢰 구간)."""
    att = int(prof.get("total_attempts", 0) or 0)
    cor = int(prof.get("total_correct", 0) or 0)
    if att < 5:
        return -1  # 미신뢰 — 정렬 시 맨 아래
    return int(round(cor / att * 100))


def enrich_profiles(profiles: Iterable[dict],
                    ls=None) -> list[dict]:
    """list_profiles 결과에 추가 통계를 부여.

    persistence.list_profiles 는 기본 메타만 제공. 여기서는 정답률·시도 수 등
    상세 stat 도 함께 채워줌 (정렬·표시용).
    """
    # ls 인자는 호환용. profiles 자체에 충분한 데이터가 있으면 무시.
    out = []
    for p in profiles:
        enriched = dict(p)
        # accuracy / total_attempts 를 채우려면 raw profile data 필요.
        # list_profiles 가 이미 _last_played_at 만 갖고 있으므로,
        # 정답률은 별도 로드 함수로 채워야 함.
        out.append(enriched)
    return out


def enrich_with_raw(profiles: Iterable[dict], load_raw) -> list[dict]:
    """profile 메타에 raw localStorage 데이터를 합쳐 정답률 등 채움.

    load_raw: callable(nickname) -> dict (persistence.load_state 사용 가능).
    """
    out = []
    for p in profiles:
        enriched = dict(p)
        try:
            raw = load_raw(p["nickname"]) or {}
        except Exception:
            raw = {}
        enriched["total_attempts"] = int(raw.get("total_attempts", 0) or 0)
        enriched["total_correct"] = int(raw.get("total_correct", 0) or 0)
        enriched["accuracy_pct"] = _accuracy_pct(enriched)
        out.append(enriched)
    return out


# 정렬 키 매핑 — (값 추출 함수, 큰 값이 위인지)
_SORT_FNS = {
    "credits":     (lambda p: int(p.get("credits", 0) or 0),     True),
    "collection":  (lambda p: int(p.get("collection_n", 0) or 0), True),
    "completed":   (lambda p: int(p.get("completed_n", 0) or 0), True),
    "best_streak": (lambda p: int(p.get("best_streak", 0) or 0), True),
    "accuracy":    (lambda p: int(p.get("accuracy_pct", -1)),    True),
}


def rank_profiles(profiles: list[dict], sort_by: str = "credits") -> list[dict]:
    """프로파일 리스트에 rank 부여 (동점은 같은 순위, 다음은 건너뜀).

    Returns: 정렬된 dict 리스트. 각 dict 에 "rank" 키 추가.
    """
    if sort_by not in _SORT_FNS:
        sort_by = "credits"
    val_fn, desc = _SORT_FNS[sort_by]
    # 안정 정렬 — 동점 시 최근 사용 우선 (last_played_at desc)
    sorted_list = sorted(
        profiles,
        key=lambda p: (
            val_fn(p),
            float(p.get("last_played_at", 0) or 0),
        ),
        reverse=desc,
    )
    # 순위 부여 — 동점은 같은 순위
    out = []
    prev_val = None
    prev_rank = 0
    for i, p in enumerate(sorted_list, start=1):
        cur_val = val_fn(p)
        if cur_val == prev_val:
            rank = prev_rank
        else:
            rank = i
            prev_rank = i
            prev_val = cur_val
        # accuracy 의 -1 (미신뢰) 은 rank 표시는 하되 별표
        p2 = dict(p)
        p2["rank"] = rank
        p2["_sort_val"] = cur_val
        p2["_sort_by"] = sort_by
        out.append(p2)
    return out


def find_rank_of(profiles_ranked: list[dict], nickname: str) -> dict | None:
    """순위표에서 특정 닉네임의 위치 dict 반환."""
    for p in profiles_ranked:
        if p.get("nickname") == nickname:
            return p
    return None


def chase_message_data(profiles_ranked: list[dict], nickname: str,
                       sort_by: str = "credits") -> dict | None:
    """본인 기준 '추격' 데이터 — 바로 위 라이벌과의 격차.

    Returns:
        None — 본인 1등이거나 혼자거나 미발견
        {leader: dict, me: dict, gap: int} — 추격 가능
    """
    me = find_rank_of(profiles_ranked, nickname)
    if not me or me["rank"] == 1:
        return None
    # 바로 위 등수 (rank - 1 가 동점 그룹의 첫 번째일 수 있으니, 본인보다 위 첫 entry)
    val_fn, _ = _SORT_FNS.get(sort_by, _SORT_FNS["credits"])
    me_val = val_fn(me)
    # 본인보다 점수 높은 사람들 중 가장 가까운 (=점수 가장 낮은)
    higher = [p for p in profiles_ranked if val_fn(p) > me_val]
    if not higher:
        return None
    next_above = min(higher, key=lambda p: val_fn(p))
    return {
        "leader": next_above,
        "me": me,
        "gap": val_fn(next_above) - me_val,
        "sort_by": sort_by,
    }


def top_profile(profiles_ranked: list[dict]) -> dict | None:
    """1위 프로파일 (혼자 일 때도 본인). 빈 리스트면 None."""
    if not profiles_ranked:
        return None
    return profiles_ranked[0]


def rank_delta_after_finish(
    profiles_before: list[dict],
    profiles_after: list[dict],
    nickname: str,
    sort_by: str = "credits",
) -> dict | None:
    """완주 전후 본인 순위 변화 계산.

    Returns:
        {before_rank, after_rank, delta, became_first} 또는 None (혼자).
    """
    before_n = len(profiles_before)
    after_n = len(profiles_after)
    if max(before_n, after_n) < 2:
        # 혼자면 비교 무의미
        return None
    ranked_b = rank_profiles(profiles_before, sort_by)
    ranked_a = rank_profiles(profiles_after, sort_by)
    me_b = find_rank_of(ranked_b, nickname)
    me_a = find_rank_of(ranked_a, nickname)
    if not me_a:
        return None
    rank_a = me_a["rank"]
    rank_b = me_b["rank"] if me_b else after_n  # 신규면 맨 뒤로 가정
    return {
        "before_rank": rank_b,
        "after_rank": rank_a,
        "delta": rank_b - rank_a,  # 양수 = 올라감
        "became_first": rank_a == 1 and rank_b > 1,
        "total": after_n,
    }


__all__ = [
    "SORT_KEYS",
    "enrich_profiles", "enrich_with_raw",
    "rank_profiles", "find_rank_of",
    "chase_message_data", "top_profile",
    "rank_delta_after_finish",
]
