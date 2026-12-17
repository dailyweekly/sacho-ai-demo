"""AI 없이 만드는 문제 — 사료 데이터만으로 4지선다 생성.

무료 이용자의 퀴즈는 모두 이 모듈로 만든다 (AI 비용 0원).
박물관·관광지처럼 네트워크가 약한 곳의 '오프라인 모드'도 이 모듈을 쓴다.

- 6가지 qtype: story(설명 → 사료 고르기) / date / place / person / source / era
- 정답이 사료 제목에 그대로 보이는 조합은 내지 않는다.
- 보기 둘이 같은 대상을 가리켜 둘 다 맞을 수 있는 오답은 고르지 않는다
  (같은 낱말을 품은 장소, 같은 인물의 다른 이름, 겹치는 시대 등).
- 오답 해설에는 그 보기가 실제로 어느 사료의 것인지 알려 준다.

사용:
    from core.offline import generate_offline_question
    q = generate_offline_question(card, qtype="date", seed=42)
    # q = {"question": "...", "options": [...], "correct_idx": 2,
    #      "option_notes": [...], "explanation": "...", "qtype": "offline_date"}
"""
from __future__ import annotations

import random
import re
from functools import lru_cache
from typing import Any

from core.rag import SourceCard, load_corpus


OFFLINE_QTYPES = ("story", "date", "place", "person", "source", "era")
# 설명을 읽고 사료를 고르는 문제가 가장 배울 거리가 많아 조금 더 자주 낸다
_QTYPE_WEIGHT = {"story": 2.0}


# 다국어 질문 템플릿
_Q_TEMPLATES = {
    "ko": {
        "story":  "다음 설명에 맞는 사료는?\n\n{desc}",
        "date":   "다음 사료에 적힌 일이 있었던 해는?\n\n「{title}」",
        "place":  "다음 사료에 적힌 일이 있었던 곳은?\n\n「{title}」",
        "person": "다음 사료와 관련된 인물은?\n\n「{title}」",
        "source": "다음 사료가 실린 곳은?\n\n「{title}」",
        "era":    "다음 사료는 어느 시대의 일이오?\n\n「{title}」",
    },
    "en": {
        "story":  "Which record matches this description?\n\n{desc}",
        "date":   "In which year did this happen?\n\n「{title}」",
        "place":  "Where did this happen?\n\n「{title}」",
        "person": "Which person is connected to this record?\n\n「{title}」",
        "source": "Where is this record found?\n\n「{title}」",
        "era":    "Which era does this record belong to?\n\n「{title}」",
    },
    "ja": {
        "story":  "次の説明に合う史料は?\n\n{desc}",
        "date":   "次の史料の出来事は何年のことですか?\n\n「{title}」",
        "place":  "次の史料の出来事はどこで起きましたか?\n\n「{title}」",
        "person": "次の史料に関わる人物は?\n\n「{title}」",
        "source": "次の史料が収められているのは?\n\n「{title}」",
        "era":    "次の史料はどの時代のことですか?\n\n「{title}」",
    },
    "zh": {
        "story":  "符合下面说明的史料是?\n\n{desc}",
        "date":   "下面史料记载的事发生在哪一年?\n\n「{title}」",
        "place":  "下面史料记载的事发生在哪里?\n\n「{title}」",
        "person": "下面史料涉及的人物是?\n\n「{title}」",
        "source": "下面史料出自哪里?\n\n「{title}」",
        "era":    "下面史料属于哪个时代?\n\n「{title}」",
    },
}

# 정답·오답 코멘트 템플릿
_NOTE_CORRECT = {
    "ko": "정답이오 — {value}",
    "en": "Correct — {value}",
    "ja": "正解 — {value}",
    "zh": "正确 — {value}",
}
_NOTE_WRONG = {
    "ko": "그럴듯하지만, 이 사료가 가리키는 답은 아니오.",
    "en": "Plausible, but not what this record points to.",
    "ja": "もっともらしいが、この史料の答えではありませぬ。",
    "zh": "似是而非,但并非本史料所指。",
}
# 오답이 다른 사료에서 온 경우 — 어느 사료의 것인지 알려 준다
_NOTE_WRONG_FROM = {
    "ko": "아니오. 이 보기는 「{other}」의 것이오.",
    "en": "No — this option belongs to 「{other}」.",
    "ja": "違いまする。この選択肢は「{other}」のもの。",
    "zh": "不对。此选项属于「{other}」。",
}

# 해설 템플릿
_EXPL = {
    "ko": ("이 사료는 「{title}」에 관한 기록이오. {summary}\n\n"
           "출처: 「{source}」 [{card_id}]"),
    "en": ("This record is about 「{title}」. {summary}\n\n"
           "Source: 「{source}」 [{card_id}]"),
    "ja": ("この史料は「{title}」についての記録でござる。{summary}\n\n"
           "出典: 「{source}」 [{card_id}]"),
    "zh": ("此史料关于「{title}」。{summary}\n\n"
           "出处:「{source}」 [{card_id}]"),
}


# ─────────────────────────────────────────────────────────────
# 낱말 비교 — 정답이 제목에 보이는지, 두 보기가 같은 대상을 가리키는지
# ─────────────────────────────────────────────────────────────

_SPLIT = re.compile(
    r"[\s()（）\[\]「」『』〈〉<>,，、·・/—–\-↔→~+:;.!?'\"“”‘’]+")
# 뜻이 약해 비교에서 빼는 낱말
_STOP = {
    "오늘날", "인근", "일대", "현", "옛터", "이후", "현장", "출발지", "목적지",
    "작업", "무대", "배경", "촬영지", "부근", "으로", "에서", "양력", "음력",
    "기록", "사적", "자료", "연혁", "참고자료", "공공데이터", "부속",
}
# 같은 곳·같은 사람의 다른 이름
_ALIAS = {
    "한성": "서울", "한양": "서울", "경성": "서울",
    "개성": "개경", "경운궁": "덕수궁",
    "세종대왕": "세종", "퇴계": "이황", "이방원": "태종",
    "jinu": "진우",
}
_NUMLIKE = re.compile(r"^\d+(권|년|월|일|호)?$")


@lru_cache(maxsize=4096)
def _tokens(text: str) -> frozenset[str]:
    out = set()
    for w in _SPLIT.split(text or ""):
        if len(w) < 2 or w in _STOP or _NUMLIKE.match(w):
            continue
        out.add(_ALIAS.get(w.lower(), w))
    return frozenset(out)


def _overlaps(a: str, b: str) -> bool:
    """두 글이 같은 낱말(한쪽이 다른 쪽을 품는 경우 포함)을 공유하는지."""
    ta, tb = _tokens(a), _tokens(b)
    return any(x in y or y in x for x in ta for y in tb)


def _year(card: SourceCard) -> int | None:
    """카드의 대표 연도 (기원전·다중 연도는 첫 값)."""
    m = re.match(r"\s*(-?\d{1,4})", card.date or "")
    return int(m.group(1)) if m else None


def _exact_year(card: SourceCard) -> int | None:
    """날짜가 정확히 적힌 카드만 연도 문제를 낸다 (1월 1일은 어림값)."""
    d = (card.date or "").strip()
    if not re.fullmatch(r"\d{3,4}-\d{2}-\d{2}", d) or d.endswith("-01-01"):
        return None
    return int(d[:4])


def _is_kculture(card: SourceCard) -> bool:
    # 작품 연도와 이야기 속 연도가 달라 연도·시대 문제는 헷갈린다
    return card.id.startswith("kculture-")


_BAD_PLACE = ("전역", "전국", "보편", "다수", "+", "/", "—", "→")


def _valid_place(p: str) -> bool:
    return bool(p) and p.strip() not in ("-", "—") and len(p) <= 30 \
        and not any(k in p for k in _BAD_PLACE)


_NOT_PERSON = ("총독부", "교정소", "승정원", "규장각", "춘추관", "사관",
               "귀족", "피해자", "왕비", "류씨", "도공", "주서")


def _valid_person(p: str) -> bool:
    return bool(p) and not any(k in p for k in _NOT_PERSON)


def _pkey(p: str) -> str:
    """인물 비교 키 — 띄어쓰기·괄호·왕조 접두어·별칭을 정리."""
    k = re.sub(r"\(.*?\)", "", p or "")
    k = re.sub(r"\s+", "", k).lower()
    for pre in ("조선", "고려"):
        if k.startswith(pre) and len(k) > len(pre):
            k = k[len(pre):]
    k = {"태조이성계": "태조", "이성계": "태조",
         "데라우치총독": "데라우치마사타케"}.get(k, k)
    return _ALIAS.get(k, k)


_ERAS = ("고조선", "고구려", "백제", "신라", "통일신라", "고려", "조선",
         "대한제국", "일제강점기", "현대")
_ERA_CANON = {"조선말": "조선", "고려말": "고려"}
# 겹쳐서 둘 다 맞다고 볼 수 있는 시대 쌍
_ERA_CLASH = {"신라": {"통일신라"}, "통일신라": {"신라"},
              "조선": {"대한제국"}, "대한제국": {"조선"}}


def _era(card: SourceCard) -> str | None:
    e = _ERA_CANON.get(card.era, card.era)
    return e if e in _ERAS else None


def _mask_title(desc: str, title: str) -> str:
    """설명 속에 제목 첫머리가 그대로 있으면 ○ 로 가린다."""
    head = re.split(r"\s+[—↔]\s+", title)[0]
    head = re.sub(r"\s*\(.*?\)", "", head).strip()
    if len(head) >= 2 and head in desc:
        desc = desc.replace(head, "○" * len(head))
    return desc


def _choose(cands: list[tuple[str, SourceCard | None, float]], n: int,
            rng: random.Random) -> list[tuple[str, SourceCard | None]]:
    """(값, 출처 카드, 우선순위) 후보에서 값이 겹치지 않게 n 개.
    우선순위가 작을수록 먼저 (같은 값 안에서는 무작위)."""
    rng.shuffle(cands)
    cands.sort(key=lambda x: x[2])
    out: list[tuple[str, SourceCard | None]] = []
    seen: set[str] = set()
    for v, c, _ in cands:
        if v not in seen:
            seen.add(v)
            out.append((v, c))
            if len(out) >= n:
                break
    return out


# ─────────────────────────────────────────────────────────────
# 문제 유형별 정답·오답 만들기 — 못 만들면 None
# ─────────────────────────────────────────────────────────────

def _build(card: SourceCard, qtype: str, all_cards: list[SourceCard],
           rng: random.Random):
    """(정답, [(오답, 출처 카드)], 설명) 또는 None."""
    title = card.title
    others = [c for c in all_cards if c.id != card.id]
    era = _era(card)

    def near_era(c: SourceCard) -> float:
        # 같은 시대 오답이 더 그럴듯하다 — 시대가 가까울수록 먼저, 같은 순위는 무작위
        e = _era(c)
        if era is None or e is None:
            return 5 + rng.random()
        return abs(_ERAS.index(e) - _ERAS.index(era)) + rng.random()

    if qtype == "story":
        desc = (card.easy_explanation or card.summary or "").strip()
        if len(desc) < 15:
            return None
        cands = [(c.title, None, near_era(c)) for c in others
                 if not _overlaps(c.title, title)]
        wrong = _choose(cands, 3, rng)
        return (title, wrong, _mask_title(desc, title)) if len(wrong) == 3 else None

    if qtype == "date":
        y = None if _is_kculture(card) else _exact_year(card)
        if y is None or str(y) in title:
            return None
        cands = []
        for c in others:
            oy = _year(c)
            if oy is None or oy <= 0 or abs(oy - y) < 3 or str(oy) in title:
                continue
            # 150년 안쪽을 먼저 — 너무 먼 해는 쉽게 지워진다
            cands.append((str(oy), c, (0 if abs(oy - y) <= 150 else 10) + rng.random()))
        wrong = _choose(cands, 3, rng)
        for d in (10, -10, 20, -20, 30, -30, 50, -50):  # 모자라면 만든 해로 채움
            if len(wrong) >= 3:
                break
            v = str(y + d)
            if y + d > 0 and v not in {w for w, _ in wrong} and v not in title:
                wrong.append((v, None))
        return (str(y), wrong[:3], "") if len(wrong) >= 3 else None

    if qtype == "place":
        p = card.place
        if not _valid_place(p) or _overlaps(p, title):
            return None
        cands = [(c.place, c, near_era(c)) for c in others
                 if _valid_place(c.place) and not _overlaps(c.place, p)
                 and not _overlaps(c.place, title)]
        wrong = _choose(cands, 3, rng)
        return (p, wrong, "") if len(wrong) == 3 else None

    if qtype == "person":
        mine = {_pkey(p) for p in (card.related_persons or [])}
        answer = next((p for p in (card.related_persons or [])
                       if _valid_person(p) and not _overlaps(p, title)), None)
        if answer is None:
            return None
        y = _year(card)
        cands = []
        for c in others:
            oy = _year(c)
            # 40년 넘게 떨어진 사료의 인물만 — 같은 시기 인물은 함께 얽혔을 수 있다
            if y is not None and oy is not None and abs(oy - y) < 40:
                continue
            dist = abs(oy - y) if (y is not None and oy is not None) else 999
            for q in c.related_persons or []:
                if (_valid_person(q) and _pkey(q) not in mine
                        and not _overlaps(q, title)):
                    cands.append((q, c, dist + rng.random() * 60))
        # 같은 사람이 다른 이름으로 두 번 나오지 않게 키로 거른다
        picked, keys = [], set()
        for v, c in _choose(cands, 40, rng):
            if _pkey(v) not in keys:
                keys.add(_pkey(v))
                picked.append((v, c))
            if len(picked) == 3:
                break
        return (answer, picked, "") if len(picked) == 3 else None

    if qtype == "source":
        s = card.source
        if (not s or "다수" in s or len(s) > 45 or _overlaps(s, title)):
            return None
        cands = [(c.source, c, near_era(c)) for c in others
                 if c.source and "다수" not in c.source and len(c.source) <= 45
                 and not _overlaps(c.source, s)
                 and not _overlaps(c.source, title)]
        wrong = _choose(cands, 3, rng)
        return (s, wrong, "") if len(wrong) == 3 else None

    if qtype == "era":
        if era is None or _is_kculture(card) or _overlaps(era, title):
            return None
        i = _ERAS.index(era)
        cands = [(e, None, abs(_ERAS.index(e) - i) + rng.random() * 2)
                 for e in _ERAS
                 if e != era and e not in _ERA_CLASH.get(era, set())
                 and not _overlaps(e, title)]
        wrong = _choose(cands, 3, rng)
        return (era, wrong, "") if len(wrong) == 3 else None

    return None


def _weighted_order(qtypes: list[str], rng: random.Random) -> list[str]:
    """가중치를 반영해 시도 순서를 섞는다."""
    keyed = [(rng.random() ** (1.0 / _QTYPE_WEIGHT.get(q, 1.0)), q) for q in qtypes]
    return [q for _, q in sorted(keyed, reverse=True)]


# ─────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────

def can_generate_offline(card: SourceCard, qtype: str,
                         corpus_cards: list[SourceCard] | None = None) -> bool:
    """이 카드 + qtype 조합으로 문제를 만들 수 있는지."""
    all_cards = corpus_cards if corpus_cards is not None else load_corpus()
    return _build(card, qtype, all_cards, random.Random(0)) is not None


def generate_offline_question(
    card: SourceCard,
    language: str = "ko",
    qtype: str | None = None,
    avoid_qtypes: list[str] | None = None,
    seed: int | None = None,
    corpus_cards: list[SourceCard] | None = None,
) -> dict[str, Any] | None:
    """AI 없이 문제 생성. 이 카드로 만들 수 있는 유형이 없으면 None.

    avoid_qtypes: 이 카드에 최근 낸 유형 ("offline_date" 또는 "date") — 되도록 피한다.
    """
    if seed is None:
        seed = random.randint(0, 999_999)
    rng = random.Random(seed)
    all_cards = corpus_cards if corpus_cards is not None else load_corpus()
    lang = language if language in _Q_TEMPLATES else "ko"

    avoid = {str(a).removeprefix("offline_") for a in (avoid_qtypes or [])}
    fresh = [q for q in OFFLINE_QTYPES if q not in avoid and q != qtype]
    stale = [q for q in OFFLINE_QTYPES if q in avoid and q != qtype]
    order = ([qtype] if qtype in OFFLINE_QTYPES else []) \
        + _weighted_order(fresh, rng) + _weighted_order(stale, rng)

    built = None
    for qt in order:
        built = _build(card, qt, all_cards, rng)
        if built is not None:
            qtype = qt
            break
    if built is None:
        return None
    correct, wrong, desc = built

    # 선지 셔플 + 정답 위치 무작위
    options: list[tuple[str, SourceCard | None]] = [(str(correct), card)] + \
        [(str(v), c) for v, c in wrong[:3]]
    rng.shuffle(options)
    correct_idx = next(i for i, (_, c) in enumerate(options) if c is card)

    notes = []
    for i, (value, src) in enumerate(options):
        if i == correct_idx:
            notes.append(_NOTE_CORRECT[lang].format(value=value))
        elif src is not None and qtype != "story":
            notes.append(_NOTE_WRONG_FROM[lang].format(other=src.title))
        else:
            notes.append(_NOTE_WRONG[lang])

    summary = card.easy_explanation or card.summary or ""
    explanation = _EXPL[lang].format(
        title=card.title,
        summary=summary[:200] + ("…" if len(summary) > 200 else ""),
        source=card.source,
        card_id=card.id,
    )
    question = _Q_TEMPLATES[lang][qtype].format(title=card.title, desc=desc)

    return {
        "question": question,
        "options": [v for v, _ in options],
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
