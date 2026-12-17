"""답변 속 사료 번호([hist-040])를 방문자가 알아볼 수 있는 [1], [2] 로 바꾼다.

저장되는 대화 내용은 원래 사료 id 를 그대로 두고(다음 질문의 맥락으로 쓰임),
화면에 그릴 때만 바꾼다. 번호는 답변 아래 사료 카드의 순서와 같다.
"""
from __future__ import annotations

import re
from typing import Iterable

_ID = r"[a-z]+-\d+"
_MARKER_RE = re.compile(rf"\[\s*({_ID}(?:\s*[,·;]\s*{_ID})*)\s*\]")
# 모델이 괄호를 빼먹은 경우 — "(hist-040)", "세종실록 65권, hist-040"
_BARE_ID = rf"(?<![A-Za-z0-9-]){_ID}(?![0-9-])"
_PAREN_RE = re.compile(rf"\(\s*({_BARE_ID}(?:\s*[,·;]\s*{_BARE_ID})*)\s*\)")
_BARE_RE = re.compile(rf"(?:,\s*)?({_BARE_ID})")
# 스트리밍 중 아직 닫히지 않은 마커 ("[hist-0")
_PARTIAL_RE = re.compile(r"\[\s*[a-z]+(?:-\d*)?(?:\s*[,·;]\s*(?:[a-z]+(?:-\d*)?)?)*$")


def cited_ids(text: str) -> list[str]:
    """본문에 나온 사료 id 를 처음 나온 순서대로 (중복 없이)."""
    found: list[str] = []
    for cid in re.findall(_BARE_ID, text or ""):
        if cid not in found:
            found.append(cid)
    return found


def order_cards(text: str, cards: Iterable) -> list:
    """본문에 먼저 나온 사료가 앞에 오도록 카드를 정렬한다."""
    order = {cid: i for i, cid in enumerate(cited_ids(text))}
    return sorted(cards, key=lambda c: order.get(c.id, len(order)))


def number_markers(text: str, cards: Iterable, titles: dict[str, str] | None = None) -> str:
    """[hist-040] → [1]. 카드에 없는 사료는 제목으로, 자료집에도 없으면 지운다."""
    if not text:
        return text
    numbers = {c.id: i for i, c in enumerate(cards, start=1)}
    titles = titles or {}

    def _label(m: "re.Match[str]") -> str:
        ids = re.findall(_ID, m.group(1))
        nums = list(dict.fromkeys(numbers[i] for i in ids if i in numbers))
        others = [f"〈{titles[i]}〉" for i in ids if i not in numbers and i in titles]
        # 대괄호를 이스케이프해 마크다운 링크로 잘못 읽히지 않게 한다
        num = f"\\[{', '.join(map(str, nums))}\\]" if nums else ""
        return " ".join(x for x in (num, *others) if x)

    def _bare(m: "re.Match[str]") -> str:
        ids = re.findall(_ID, m.group(1))
        if not any(i in numbers or i in titles for i in ids):
            return m.group(0)  # 사료 번호가 아닌 낱말 (예: covid-19)
        return f" {_label(m)}" if m.group(0).startswith(",") else _label(m)

    out = _MARKER_RE.sub(_label, _PARTIAL_RE.sub("", text))
    out = _BARE_RE.sub(_bare, _PAREN_RE.sub(_bare, out))
    return re.sub(r"[ \t]+(?=[.,」])", "", out)
