"""오프라인 문제 생성 엔진 — LLM 없이 사료 데이터만으로 4지선다 생성.

박물관·관광지·지하철 등 네트워크 약한 환경 시나리오:
- LLM 호출 불가 → 이 모듈이 카드 데이터에서 정답·오답 산출
- deterministic 하되 시드 회전으로 매번 다른 문제 출제 가능
- 5가지 qtype: date / place / person / source / era

각 qtype 의 오답은 다른 카드들에서 plausible 한 후보 추출 (같은 시대 우선).

사용:
    from core.offline import generate_offline_question
    q = generate_offline_question(card, qtype="date", seed=42)
    # q = {"question": "...", "options": [...], "correct_idx": 2,
    #      "option_notes": [...], "explanation": "...", "qtype": "date"}
"""
from __future__ import annotations

import random
from typing import Any

from core.rag import SourceCard, load_corpus


# 오프라인 qtype — LLM qtype 과 별개 (date 등 단순형)
OFFLINE_QTYPES = ("date", "place", "person", "source", "era")


# 다국어 질문 템플릿
_Q_TEMPLATES = {
    "ko": {
        "date":   "다음 사료의 사건이 일어난 연도는?\n\n「{title}」",
        "place":  "다음 사료의 사건이 일어난 장소는?\n\n「{title}」",
        "person": "다음 사료에 관련된 인물은?\n\n「{title}」",
        "source": "다음 제목의 사료가 실린 곳은?\n\n「{title}」",
        "era":    "다음 사료는 어느 시대에 해당하오?\n\n「{title}」",
    },
    "en": {
        "date":   "When did this event occur?\n\n「{title}」",
        "place":  "Where did this event occur?\n\n「{title}」",
        "person": "Which person is related to this record?\n\n「{title}」",
        "source": "Which record contains this title?\n\n「{title}」",
        "era":    "Which era does this record belong to?\n\n「{title}」",
    },
    "ja": {
        "date":   "次の史料の出来事はいつ起きましたか?\n\n「{title}」",
        "place":  "次の史料の場所はどこですか?\n\n「{title}」",
        "person": "次の史料に関わる人物は?\n\n「{title}」",
        "source": "次の表題が記された史料はどれですか?\n\n「{title}」",
        "era":    "次の史料はどの時代に属しますか?\n\n「{title}」",
    },
    "zh": {
        "date":   "下面史料的事件发生在什么时间?\n\n「{title}」",
        "place":  "下面史料的事件发生在哪里?\n\n「{title}」",
        "person": "下面史料涉及的人物是?\n\n「{title}」",
        "source": "下面标题出自哪部史料?\n\n「{title}」",
        "era":    "下面史料属于哪个时代?\n\n「{title}」",
    },
}

# 정답·오답 코멘트 템플릿
_NOTE_CORRECT = {
    "ko": "정답. 사료에 따르면 {value}.",
    "en": "Correct. According to the record: {value}.",
    "ja": "正解。史料によれば {value}。",
    "zh": "正确。据史料: {value}。",
}
_NOTE_WRONG = {
    "ko": "그럴듯하지만, 본 사료가 가리키는 답은 아니오.",
    "en": "Plausible, but not what this record points to.",
    "ja": "もっともらしいが、本史料の答えではありませぬ。",
    "zh": "似是而非,但并非本史料所指。",
}

# 해설 템플릿
_EXPL = {
    "ko": ("이 사료는 {title}에 관한 기록이오. {summary}\n\n"
           "출처: 「{source}」 [{card_id}]"),
    "en": ("This record is about {title}. {summary}\n\n"
           "Source: 「{source}」 [{card_id}]"),
    "ja": ("この史料は{title}についての記録でござる。{summary}\n\n"
           "出典: 「{source}」 [{card_id}]"),
    "zh": ("此史料关于{title}。{summary}\n\n"
           "出处:「{source}」 [{card_id}]"),
}


# ─────────────────────────────────────────────────────────────
# 오답 후보 추출 — 같은 era 우선, 부족하면 전체에서
# ─────────────────────────────────────────────────────────────

def _candidate_pool(target: SourceCard, all_cards: list[SourceCard],
                    field: str, n_wrong: int = 3, seed: int = 0) -> list[str]:
    """target 카드와 다른 카드들 중에서 'field' 값이 다른 항목 n_wrong 개 추출.
    같은 시대 우선 — 헷갈리기 쉬운 plausible 오답.
    """
    rng = random.Random(seed)
    target_val = getattr(target, field, None)
    if not target_val:
        return []

    same_era = [c for c in all_cards
                if c.id != target.id and c.era == target.era
                and getattr(c, field, None)
                and getattr(c, field, None) != target_val]
    others = [c for c in all_cards
              if c.id != target.id and c.era != target.era
              and getattr(c, field, None)
              and getattr(c, field, None) != target_val]

    # 우선순위: 같은 era → 다른 era. 중복 값 제거.
    # 정답으로 보여 줄 값 — date 는 연도만 쓰므로 연도끼리 비교해야 중복이 안 생긴다
    answer = str(target_val).strip()
    if field == "date":
        answer = answer.split("-")[0]
    seen: set[str] = {answer}
    out: list[str] = []
    for pool in (same_era, others):
        rng.shuffle(pool)
        for c in pool:
            v = getattr(c, field, None)
            # date 필드는 연도만 추출 (1896-02-11 → 1896)
            if field == "date":
                v = (v or "").split("-")[0]
                if not v.isdigit():
                    continue
            v = str(v).strip()
            if v and v not in seen:
                seen.add(v)
                out.append(v)
                if len(out) >= n_wrong:
                    return out
    return out


def _person_candidate_pool(target: SourceCard, all_cards: list[SourceCard],
                           n_wrong: int = 3, seed: int = 0) -> list[str]:
    """관련 인물 — list 필드 특수 처리."""
    rng = random.Random(seed)
    target_persons = set(target.related_persons or [])
    pool: list[str] = []
    seen: set[str] = set()
    # 같은 era 우선
    for c in all_cards:
        if c.id == target.id or c.era != target.era:
            continue
        for p in (c.related_persons or []):
            if p and p not in target_persons and p not in seen:
                seen.add(p)
                pool.append(p)
    rng.shuffle(pool)
    if len(pool) >= n_wrong:
        return pool[:n_wrong]
    # 부족하면 다른 era 에서 보충
    for c in all_cards:
        if c.id == target.id or c.era == target.era:
            continue
        for p in (c.related_persons or []):
            if p and p not in target_persons and p not in seen:
                seen.add(p)
                pool.append(p)
                if len(pool) >= n_wrong:
                    return pool[:n_wrong]
    return pool[:n_wrong]


# ─────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────

def can_generate_offline(card: SourceCard, qtype: str) -> bool:
    """이 카드 + qtype 조합으로 오프라인 문제 생성 가능한지."""
    if qtype == "date":
        return bool(card.date and card.date.split("-")[0].isdigit())
    if qtype == "place":
        return bool(card.place and card.place != "—")
    if qtype == "person":
        return bool(card.related_persons)
    if qtype == "source":
        return bool(card.source)
    if qtype == "era":
        return bool(card.era)
    return False


def _pick_supported_qtype(card: SourceCard, seed: int = 0,
                          avoid: list[str] | None = None) -> str | None:
    """이 카드로 만들 수 있는 qtype 중 하나 선택."""
    avoid_set = set(avoid or [])
    supported = [q for q in OFFLINE_QTYPES
                 if can_generate_offline(card, q) and q not in avoid_set]
    if not supported:
        # avoid 무시하고 다시
        supported = [q for q in OFFLINE_QTYPES if can_generate_offline(card, q)]
    if not supported:
        return None
    rng = random.Random(seed)
    return rng.choice(supported)


def generate_offline_question(
    card: SourceCard,
    language: str = "ko",
    qtype: str | None = None,
    avoid_qtypes: list[str] | None = None,
    seed: int | None = None,
    corpus_cards: list[SourceCard] | None = None,
) -> dict[str, Any] | None:
    """오프라인 문제 생성. 실패 시 None.

    LLM 호출 X — card 데이터만으로 4지선다 생성.
    매번 다른 문제: seed 값에 따라 qtype·오답 순서·셔플 변동.
    """
    if seed is None:
        seed = abs(hash(card.id)) % 100000
    rng = random.Random(seed)

    if qtype is None or qtype not in OFFLINE_QTYPES:
        qtype = _pick_supported_qtype(card, seed, avoid_qtypes)
        if qtype is None:
            return None

    if not can_generate_offline(card, qtype):
        # fallback — 다른 qtype 시도
        qtype = _pick_supported_qtype(card, seed, avoid_qtypes)
        if qtype is None:
            return None

    all_cards = corpus_cards if corpus_cards is not None else load_corpus()
    lang = language if language in _Q_TEMPLATES else "ko"

    # 정답 값 + 오답 후보
    if qtype == "date":
        correct = (card.date or "").split("-")[0]
        if not correct.isdigit():
            return None
        wrong = _candidate_pool(card, all_cards, "date", 3, seed)
        if len(wrong) < 3:
            # 연도 시뮬레이션 — ±10년 범위 fake
            cy = int(correct)
            extra = [str(cy + d) for d in (-5, -3, 3, 5, -10, 10, -20, 20)
                     if str(cy + d) != correct]
            wrong = (wrong + extra)[:3]
    elif qtype == "place":
        correct = card.place
        wrong = _candidate_pool(card, all_cards, "place", 3, seed)
        if len(wrong) < 3:
            return None
    elif qtype == "person":
        if not card.related_persons:
            return None
        correct = card.related_persons[0]
        wrong = _person_candidate_pool(card, all_cards, 3, seed)
        if len(wrong) < 3:
            return None
    elif qtype == "source":
        correct = card.source
        wrong = _candidate_pool(card, all_cards, "source", 3, seed)
        if len(wrong) < 3:
            return None
    elif qtype == "era":
        correct = card.era
        wrong = _candidate_pool(card, all_cards, "era", 3, seed)
        if len(wrong) < 3:
            return None
    else:
        return None

    # 선지 셔플 + 정답 위치 무작위
    options = [str(correct)] + [str(w) for w in wrong[:3]]
    indices = list(range(4))
    rng.shuffle(indices)
    shuffled = [options[i] for i in indices]
    correct_idx = indices.index(0)

    # 코멘트
    note_correct_tmpl = _NOTE_CORRECT.get(lang, _NOTE_CORRECT["ko"])
    note_wrong_tmpl = _NOTE_WRONG.get(lang, _NOTE_WRONG["ko"])
    notes = []
    for i, opt in enumerate(shuffled):
        if i == correct_idx:
            notes.append(note_correct_tmpl.format(value=opt))
        else:
            notes.append(note_wrong_tmpl)

    # 해설
    expl_tmpl = _EXPL.get(lang, _EXPL["ko"])
    summary = card.easy_explanation or card.summary or ""
    explanation = expl_tmpl.format(
        title=card.title,
        summary=summary[:200] + ("…" if len(summary) > 200 else ""),
        source=card.source,
        card_id=card.id,
    )

    # 질문
    q_tmpl = _Q_TEMPLATES.get(lang, _Q_TEMPLATES["ko"])[qtype]
    question = q_tmpl.format(title=card.title)

    return {
        "question": question,
        "options": shuffled,
        "correct_idx": correct_idx,
        "option_notes": notes,
        "explanation": explanation,
        "qtype": f"offline_{qtype}",
        "card_id": card.id,
    }


__all__ = [
    "OFFLINE_QTYPES",
    "can_generate_offline",
    "generate_offline_question",
]
