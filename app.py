"""사초(史草) AI — Streamlit 시범 데모.

- 가로형 톱바 (사이드바 제거)
- 요시타케 신스케 풍 둥글둥글 사관 캐릭터 다수 배치
- 사관 대화 + 사료 두루마리 + 사실 확인 스티커 + 다국어

실행:
    python -m streamlit run app.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st


def _safe_load_env(path: Path) -> None:
    """python-dotenv가 UTF-16 BOM 파일을 못 읽는 문제 회피.
    UTF-8 → UTF-8-SIG → UTF-16 (LE/BE/auto) → latin-1 순서로 시도.
    """
    if not path.exists():
        return
    for enc in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "latin-1"):
        try:
            text = path.read_text(encoding=enc)
        except (UnicodeDecodeError, UnicodeError, OSError):
            continue
        for raw in text.splitlines():
            line = raw.strip().lstrip("﻿")
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
        return  # 첫 성공한 인코딩에서 종료


_safe_load_env(Path(__file__).resolve().parent / ".env")

# Streamlit Community Cloud 등 클라우드 환경에서 secrets.toml 의 키를
# 환경변수로 노출 — 코어 모듈은 그대로 os.getenv 만 본다.
try:
    for _key in ("ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"):
        if _key in st.secrets:
            os.environ[_key] = str(st.secrets[_key])
except Exception:
    pass

from core.llm import stream_sagwan_response
from core.rag import search_corpus, SourceCard, load_corpus
from core.badge import (
    fix_bold, parse_response, render_badge_html, sanitize_streaming_text,
)
from core.citations import cited_ids, number_markers, order_cards
from core.geo_button import geo_button
from core.prompts import GREETING_BY_LANG, SUGGESTED_QUESTIONS_BY_LANG, UI_TEXT
from core.character import (
    LOGO_SVG, LOCK_SVG, char_img, course_thumb, asset_b64,
)
# 영속화 + 랭킹 — 어떤 이유로 import 실패해도 앱은 동작해야 함
# (streamlit-local-storage 미설치, peer dep 충돌 등 cloud-only 이슈 방어)
try:
    from core.persistence import (
        save_state as _persist_save,
        load_state as _persist_load,
        apply_loaded as _persist_apply,
        clear_state as _persist_clear,
        has_resumable_course as _has_resumable,
        # 멀티 프로파일
        list_profiles as _list_profiles,
        get_current_profile as _get_current_profile,
        set_current_profile as _set_current_profile,
        delete_profile as _delete_profile,
        is_valid_nickname as _is_valid_nickname,
        has_legacy_state as _has_legacy_state,
        migrate_legacy_to_profile as _migrate_legacy,
        clear_legacy as _clear_legacy,
        MAX_PROFILES as _MAX_PROFILES,
        flush_writes as _persist_flush,
        get_trial_used as _get_trial_used,
        set_trial_used as _set_trial_used,
    )
    _PERSIST_OK = True
except Exception as _persist_err:
    import sys as _sys_p
    print(f"[init] persistence module failed — disabled: {_persist_err}",
          file=_sys_p.stderr)
    _PERSIST_OK = False
    # No-op stubs (시그니처만 맞춤) — 앱 정상 동작 보장
    def _persist_save(*a, **kw): pass
    def _persist_load(*a, **kw): return None
    def _persist_apply(*a, **kw): pass
    def _persist_clear(*a, **kw): pass
    def _persist_flush(*a, **kw): pass
    def _get_trial_used(*a, **kw): return 0
    def _set_trial_used(*a, **kw): pass
    def _has_resumable(state): return False
    def _list_profiles(*a, **kw): return []
    def _get_current_profile(*a, **kw): return None
    def _set_current_profile(*a, **kw): pass
    def _delete_profile(*a, **kw): pass
    def _is_valid_nickname(name):
        import re as _re
        return bool(name) and bool(_re.match(r"^[가-힣a-zA-Z0-9_\- ]{1,12}$",
                                              str(name).strip()))
    def _has_legacy_state(*a, **kw): return False
    def _migrate_legacy(*a, **kw): return False
    def _clear_legacy(*a, **kw): pass
    _MAX_PROFILES = 8

try:
    from core.ranking import (
        enrich_with_raw as _enrich_with_raw,
        rank_profiles as _rank_profiles,
        chase_message_data as _chase_data,
        top_profile as _top_profile,
        rank_delta_after_finish as _rank_delta,
        SORT_KEYS as _SORT_KEYS,
    )
    _RANKING_OK = True
except Exception as _rank_err:
    import sys as _sys_r
    print(f"[init] ranking module failed — disabled: {_rank_err}",
          file=_sys_r.stderr)
    _RANKING_OK = False
    def _enrich_with_raw(profs, _load=None): return list(profs)
    def _rank_profiles(profs, sort_by="credits"):
        return [{**p, "rank": i+1, "_sort_val": p.get("credits", 0)}
                for i, p in enumerate(profs)]
    def _chase_data(*a, **kw): return None
    def _top_profile(profs): return profs[0] if profs else None
    def _rank_delta(*a, **kw): return None
    _SORT_KEYS = ("credits", "collection", "completed", "best_streak", "accuracy")
from core.quest import (
    generate_question, pick_card, QUEST_THEME_KEYWORDS,
    COURSES, course_card_count, pick_course_card, ending_tier,
    course_meta, difficulty_label,
    next_course_for, next_course_hook,
    pick_nearest_card, pick_nearby_cards, pick_random_nearby,
)
import random as _random


st.set_page_config(
    page_title="사초 AI — 졸린 사관과 함께",
    page_icon="📜",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# 직전 실행에서 예약된 저장을 브라우저에 반영 (화면에는 보이지 않음)
st.markdown(
    "<style>[class*='st-key-persist_sink']{position:absolute;width:0;height:0;"
    "overflow:hidden;}</style>",
    unsafe_allow_html=True,
)
try:
    _persist_flush()
except Exception as _flush_err:
    print(f"[persist] flush failed: {_flush_err}", file=sys.stderr)


# ─────────────────────────────────────────────────────────────
# OG 메타 + PWA Apple touch <head> 주입 — JS 런타임 인젝션
# Streamlit Cloud 의 <head> 직접 편집 불가 → JS 가 head 에 meta/link 삽입
# 이미지는 GitHub raw 직접 호스팅 (static serving 불필요)
# 대상: Twitter/Discord/Slack/LinkedIn (JS 실행 크롤러) + iOS Safari (홈 화면)
# 한계: KakaoTalk 등 JS 미실행 크롤러는 미적용
# ─────────────────────────────────────────────────────────────
_OG_TITLE = "사초(史草) AI — 한국사 사료 검증형 퀴즈 게임"
_OG_DESC = "한국사 1차 사료 퀴즈 무료 · AI 사관 대화 · 한·영·일·중 동시 지원 · 문체부 AI 공모전"
_OG_URL = "https://sacho-ai.streamlit.app"
_GH_RAW = "https://raw.githubusercontent.com/dailyweekly/sacho-ai-demo/main"
_OG_IMAGE = f"{_GH_RAW}/assets/og_share.png"
_APPLE_TOUCH = f"{_GH_RAW}/assets/icon_apple_180.png"
_THEME_COLOR = "#C97064"

st.markdown(
    f"""
    <script>
    (function() {{
        if (window._sacho_head_v2) return;
        window._sacho_head_v2 = true;
        const head = document.head;
        function setMeta(attr, name, content) {{
            let m = head.querySelector(`meta[${{attr}}="${{name}}"]`);
            if (!m) {{
                m = document.createElement('meta');
                m.setAttribute(attr, name);
                head.appendChild(m);
            }}
            m.setAttribute('content', content);
        }}
        function setLink(rel, href) {{
            let l = head.querySelector(`link[rel="${{rel}}"]`);
            if (!l) {{
                l = document.createElement('link');
                l.setAttribute('rel', rel);
                head.appendChild(l);
            }}
            l.setAttribute('href', href);
        }}
        // Open Graph
        setMeta('property', 'og:type', 'website');
        setMeta('property', 'og:title', '{_OG_TITLE}');
        setMeta('property', 'og:description', '{_OG_DESC}');
        setMeta('property', 'og:image', '{_OG_IMAGE}');
        setMeta('property', 'og:url', '{_OG_URL}');
        setMeta('property', 'og:locale', 'ko_KR');
        setMeta('property', 'og:site_name', '사초 AI');
        // Twitter card
        setMeta('name', 'twitter:card', 'summary_large_image');
        setMeta('name', 'twitter:title', '{_OG_TITLE}');
        setMeta('name', 'twitter:description', '{_OG_DESC}');
        setMeta('name', 'twitter:image', '{_OG_IMAGE}');
        // 검색엔진
        setMeta('name', 'description', '{_OG_DESC}');
        // iOS Add-to-Home-Screen + notch 대응
        setLink('apple-touch-icon', '{_APPLE_TOUCH}');
        setMeta('name', 'theme-color', '{_THEME_COLOR}');
        setMeta('name', 'apple-mobile-web-app-capable', 'yes');
        setMeta('name', 'apple-mobile-web-app-status-bar-style', 'default');
        setMeta('name', 'apple-mobile-web-app-title', '사초 AI');
        // M1 — viewport-fit=cover 강제 (iPhone notch · safe area 대응)
        var vp = document.querySelector('meta[name="viewport"]');
        if (vp) {{
            var c = vp.getAttribute('content') || '';
            if (c.indexOf('viewport-fit') === -1) {{
                vp.setAttribute('content',
                    c + ', viewport-fit=cover');
            }}
        }}
    }})();
    </script>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────
# 스타일 — 모던 큐트 / 요시타케 풍
# ─────────────────────────────────────────────────────────────
# 폰트 preconnect — Google Fonts 로딩 단축 (모바일에서 FOIT 감소)
st.markdown(
    """
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    """,
    unsafe_allow_html=True,
)
st.markdown(
    """
    <style>
    /* R2·D9 — 폰트 통일 (손글씨 3종 모두 제거됨, 143곳 일괄 치환)
     * 한지 인쇄 톤의 Noto Serif KR + 본문 Noto Sans KR 2종만 로드.
     * legacy import (Gowun Batang/Yeon Sung/Nanum Pen) 제거 — 페이지 로드 ↓
     */
    @import url('https://fonts.googleapis.com/css2?family=Noto+Serif+KR:wght@400;500;700;900&family=Noto+Sans+KR:wght@300;400;500;700;900&display=swap');

    /* ── R1 디자인 시스템 토큰 ── */
    :root {
        /* 폰트 — Serif (heading, 묵직한 한지 인쇄 톤) + Sans (body, 깔끔) */
        --font-serif: "Noto Serif KR", "Apple SD Gothic Neo",
                      "Malgun Gothic", "맑은 고딕", serif;
        --font-sans:  "Noto Sans KR", "Apple SD Gothic Neo",
                      "Malgun Gothic", "맑은 고딕", sans-serif;
        /* legacy alias */
        --ko-sans:  var(--font-sans);
        --ko-serif: var(--font-serif);

        /* shadow — 도장 offset 대신 soft elevation (3-단계) */
        --shadow-sm: 0 1px 2px rgba(58,42,31,0.04),
                     0 1px 3px rgba(58,42,31,0.06);
        --shadow-md: 0 2px 6px rgba(58,42,31,0.06),
                     0 4px 12px rgba(58,42,31,0.08);
        --shadow-lg: 0 4px 12px rgba(58,42,31,0.08),
                     0 12px 28px rgba(58,42,31,0.10);

        /* border — 검은 굵은 외곽선 대신 미묘한 ink 라인 */
        --border-1: 1px solid rgba(58,42,31,0.12);
        --border-2: 1px solid rgba(58,42,31,0.20);
        --border-strong: 1.5px solid rgba(58,42,31,0.45);
        --border-accent: 2px solid var(--red-deep);

        /* radius — 22px (cartoonish) → 8~12px (세련) */
        --r-sm: 8px;
        --r-md: 10px;
        --r-lg: 14px;

        /* spacing 표준 */
        --gap-1: 6px;
        --gap-2: 12px;
        --gap-3: 20px;
        --gap-4: 32px;
    }
    /* ── 전역 fallback 보장 — body/main 어디서든 한국어 렌더 안전 ── */
    html, body, .stApp, [data-testid="stAppViewContainer"] {
        font-family: "Noto Sans KR", "Apple SD Gothic Neo", "Malgun Gothic",
                     "맑은 고딕", sans-serif;
        -webkit-font-smoothing: antialiased;
        -moz-osx-font-smoothing: grayscale;
        text-rendering: optimizeLegibility;
        word-break: keep-all;       /* 한국어 단어 중간 절단 방지 (전역) */
        overflow-wrap: break-word;  /* 영문 긴 단어만 break */
    }
    /* ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
     * M2~M5 — 모바일 정교 픽스 (주 사용 환경)
     * ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ */

    /* M5 — safe-area (iPhone notch + 홈 인디케이터 대응) */
    body {
        padding-left: env(safe-area-inset-left, 0);
        padding-right: env(safe-area-inset-right, 0);
    }

    /* M2 — chat_input 모바일 sticky 복원
     * 키보드 표시 시 input 이 화면 밖으로 밀려 사라지던 치명 버그 픽스
     */
    @media (max-width: 720px) {
        [data-testid="stBottomBlockContainer"],
        [data-testid="stBottom"] {
            position: sticky !important;
            bottom: 0 !important;
            background: var(--beige) !important;
            padding-bottom: env(safe-area-inset-bottom, 8px) !important;
            border-top: var(--border-1);
            z-index: 100 !important;
        }
        [data-testid="stChatInput"] {
            min-height: 56px !important;
        }
    }

    /* M3 — 터치 영역 iOS HIG 44px 준수
     * 톱바·게이트·답안 등 모든 인터랙티브 요소 최소 44px 강제
     */
    @media (max-width: 720px) {
        .topbar-tools [data-testid="stButton"] button,
        .topbar-tools [data-testid="stPopover"] button,
        .topbar-tools [data-baseweb="select"] > div,
        .gate-card [data-testid="stButton"] button,
        .gate-lang-row [data-testid="stButton"] button {
            min-height: 44px !important;
            max-height: none !important;
        }
        /* 답안 4지선다 — 모바일에서 더 큰 터치 + 충분 간격 */
        .quest-opts-zone ~ [data-testid="stButton"] button,
        [data-testid="stMarkdown"]:has(.quest-opts-zone) ~
            [data-testid="stElementContainer"] [data-testid="stButton"] button {
            min-height: 60px !important;
            margin-bottom: 10px !important;
            padding: 14px 16px !important;
            font-size: 15px !important;
        }
    }

    /* M4 — hero scene 이미지 모바일 높이 캡 (first-fold 회복) */
    @media (max-width: 720px) {
        .hero-banner img,
        .quest-hero-banner img,
        .hero-scene-mode img {
            max-height: 30vh !important;
            object-fit: cover !important;
            object-position: center !important;
        }
    }

    /* M5b — 통계바 (.credit-bar) 모바일 폰트·padding 압축 */
    @media (max-width: 720px) {
        .credit-bar {
            padding: 10px 14px !important;
            gap: 10px !important;
            font-size: 13px !important;
        }
        .credit-bar b {
            font-size: 11.5px !important;
            margin-right: 2px;
        }
        .credit-bar .credit-num {
            font-size: 16px !important;
            margin-left: 3px;
        }
        .credit-bar .credit-best {
            font-size: 11px !important;
        }
        .credit-bar .credit-sep {
            font-size: 12px !important;
        }
    }

    /* M5c — 모바일에서 hover 효과 비활성 (sticky hover state 버그 방지) */
    @media (hover: none) {
        .stButton > button:hover,
        [data-testid="stSelectbox"] [data-baseweb="select"]:hover > div {
            transform: none !important;
        }
    }

    /* ── Streamlit 위젯 내부 텍스트 (cascade 안 닿는 곳) ── */
    [data-testid="stButton"] button,
    [data-testid="stMarkdownContainer"] p,
    [data-testid="stMarkdownContainer"] li,
    [data-testid="stChatMessage"] p,
    [data-testid="stChatMessage"] li,
    [data-testid="stCaption"],
    [data-testid="stAlert"] p {
        word-break: keep-all;
        overflow-wrap: anywhere;
    }
    /* 버튼 label — 너무 긴 한글이면 두 줄까지 허용 + 줄높이 보호 */
    [data-testid="stButton"] button p,
    [data-testid="stButton"] button {
        white-space: normal !important;
        line-height: 1.35 !important;
    }
    /* 모바일 안전망 — 화면 가로 overflow 방지 (가로 스크롤바 차단) */
    .stApp { overflow-x: hidden; }
    .main .block-container { max-width: 100%; overflow-x: hidden; }
    /* iframe·embed (지도 등) 도 부모 폭 넘지 않게 */
    iframe { max-width: 100%; }

    /* V4 — 모바일 톱바 8열 정리
     * Streamlit columns 는 768px 미만에서 자동 stack 하지만 8개 stack 은
     * 톱바 높이가 화면의 40% 차지 → 시각적 답답. 모바일에선:
     * - 로고 (col 0) 풀-너비 단독 1줄
     * - view/lang/mode (col 1,2,3) 3분할 1줄
     * - collection/rank/⚙/🔄 (col 4,5,6,7) 4분할 1줄
     * 총 3줄 — 한 화면 한눈에 다 보임 */
    @media (max-width: 640px) {
        .topbar-tools [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap !important;
            gap: 4px !important;
        }
        /* 로고 칸 100% */
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(1) {
            flex: 0 0 100% !important;
            width: 100% !important;
            min-width: 100% !important;
            margin-bottom: 4px;
        }
        /* view/lang/mode 33% 씩 */
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(2),
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(3),
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(4) {
            flex: 0 0 calc(33.33% - 4px) !important;
            width: calc(33.33% - 4px) !important;
            min-width: 0 !important;
        }
        /* collection/rank/⚙/🔄 25% 씩 */
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(5),
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(6),
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(7),
        .topbar-tools [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:nth-child(8) {
            flex: 0 0 calc(25% - 4px) !important;
            width: calc(25% - 4px) !important;
            min-width: 0 !important;
        }
        /* 톱바 내 버튼 폰트·padding 축소 */
        .topbar-tools [data-testid="stButton"] button {
            font-size: 11.5px !important;
            padding: 4px 6px !important;
            min-height: 36px !important;
        }
        .topbar-tools [data-baseweb="select"] > div {
            min-height: 36px !important;
            font-size: 11.5px !important;
            padding: 0 6px !important;
        }
    }
    /* 매우 좁은 화면 (≤360px) — 추가 폰트 축소 */
    @media (max-width: 360px) {
        .topbar-tools [data-testid="stButton"] button,
        .topbar-tools [data-baseweb="select"] > div {
            font-size: 10.5px !important;
        }
    }
    /* 좁은 화면 — 메인 컨테이너 padding 축소 (시각적 답답함 완화) */
    @media (max-width: 420px) {
        .main .block-container {
            padding-left: 0.85rem !important;
            padding-right: 0.85rem !important;
        }
        /* Streamlit primary 버튼 폰트 살짝 축소 (모바일에서 줄 깨짐 방지) */
        [data-testid="stButton"] button {
            font-size: 13.5px !important;
        }
    }

    :root {
        --beige:     #FBF7F2;       /* 캐릭터 배경과 동일한 베이스 베이지 */
        --beige-dk:  #F2EBD9;
        --cream:     #FBF7F2;
        --oat:       #F2EBD9;
        --paper:     #F8F0DC;
        --ink:       #3A2A1F;       /* 따뜻한 다크 브라운 (캐릭터 외곽선과 통일) */
        --ink-soft:  #6B5440;
        --red:       #C97064;
        --red-deep:  #A8554A;
        --navy:      #4A5B73;
        --mustard:   #DBB871;
        --pink:      #F2B5B5;
        --sage:      #B5C5A8;
        --sky:       #B8D4DE;
    }

    /* ── 사이드바 완전 숨김 ───────────────────────────────── */
    [data-testid="stSidebar"] { display: none !important; }
    [data-testid="stSidebarNav"] { display: none !important; }
    [data-testid="collapsedControl"] { display: none !important; }
    [data-testid="stSidebarCollapseButton"] { display: none !important; }
    section[data-testid="stSidebar"] { display: none !important; }

    /* 기본 헤더/푸터 숨김 (stHeader 자체 처리는 아래 'Streamlit 기본 브랜딩 완전 정리' 블록에서) */
    #MainMenu, footer { visibility: hidden; }

    /* ── Streamlit 기본 브랜딩 완전 정리 ──────────────────────
     * 시연용 앱 — Streamlit Cloud 의 모든 자체 브랜딩 요소 숨김.
     * Deploy 버튼·상태 위젯·상단 색띠·"Hosted with Streamlit" 배지·
     * 우측 햄버거 메뉴 안의 redundant 항목 등 모두 제거. */
    [data-testid="stDeployButton"] { display: none !important; }
    [data-testid="stAppDeployButton"] { display: none !important; }
    [data-testid="stStatusWidget"] { display: none !important; }
    [data-testid="stDecoration"] { display: none !important; }
    [data-testid="stAppViewBlockContainer"] [data-testid="stStatusWidget"] {
        display: none !important;
    }
    /* "Hosted with Streamlit" 배지 (viewerBadge_container__*) */
    .viewerBadge_container__1QSob,
    .viewerBadge_link__qRIco,
    .styles_viewerBadge__CvC9N,
    [class*="viewerBadge"],
    a[href*="streamlit.io/cloud"] {
        display: none !important;
    }
    /* footer 의 "Made with Streamlit" 마크 — visibility 만으로는 공간이 남아
     * display:none 까지 추가 */
    footer { display: none !important; }
    /* 우측 상단 햄버거 메뉴 — 기본 항목 그대로 노출되나 시연 시 불필요.
     * "About Streamlit" / "Get help" 등은 시연 흐름에 방해돼 메뉴 자체 숨김 */
    button[kind="header"],
    button[data-testid="baseButton-header"] {
        display: none !important;
    }
    /* 단, stToolbar 안의 fork/share 등 사용자 actions 는 위에서 별도 처리.
     * 햄버거(=stMainMenu) 만 콕 집어 숨김 */
    [data-testid="stMainMenu"] { display: none !important; }

    /* ── 모든 캐릭터 SVG의 기본 표시 보장 ─────────────────── */
    .hero-char svg, .hero-peek svg,
    .greeting-char svg, .suggest-char svg,
    .thinking-char svg, .footer-char svg,
    .collection-char svg, .collection-char-side svg,
    .collection-empty-char svg,
    .deco-left svg, .deco-right svg,
    .gate-chars .char-main svg, .gate-chars .char-lock svg {
        display: block;
        max-width: none;
        height: auto;
    }

    /* ── 전체 배경 — 캐릭터 PNG 배경과 완전 동일한 평면 베이지 ── */
    .stApp { background: #FBF7F2; }

    /* Streamlit 기본 위젯 (selectbox·dropdown·input·toast·alert) 의
     * 폰트 스택을 Korean-safe 로. 우리 커스텀 컴포넌트 (.evidence-card,
     * .gate-bubble 등) 는 이미 자체 font-family + Korean fallback 명시.
     * 위 범용 위젯 selector 만 좁게 잡아 커스텀 우선순위 보호. */
    [data-baseweb="select"] *,
    [data-baseweb="menu"] *,
    [data-baseweb="popover"] *,
    [data-testid="stTextInput"] input,
    [data-testid="stTextArea"] textarea,
    [data-testid="stToast"] *,
    [data-testid="stTooltip"] *,
    [data-testid="stAlert"] *,
    [data-testid="stChatInput"] *,
    [data-testid="stSpinner"] * {
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo',
                     'Malgun Gothic', '맑은 고딕', sans-serif !important;
    }
    /* Streamlit button label 기본 폰트 (커스텀 stamp/hint 룰이 더 specific
     * 으로 override 함 — 답안 stamp / 힌트 버튼 / 시작 버튼 등은 안전) */
    [data-testid="stButton"] button:not(.has-custom-font) {
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo',
                     'Malgun Gothic', sans-serif;
    }

    /* Streamlit 기본 상단 헤더 (Share/star/pencil/github 툴바)
     * → 우리 앱의 자체 톱바와 중복돼 시각적 공간 낭비.
     * 투명·높이 0·overlay 위치로 본문이 페이지 최상단부터 시작하게 */
    /* D1 — 상단 여백 완전 제거 (Streamlit 기본 header 약 56px + main top
     * padding 약 6rem 모두 nuclear)
     * 1) header 완전 숨김 (display:none — absolute 보다 확실)
     * 2) main wrapper 모든 padding-top 0
     * 3) block-container 시작 위치 = 페이지 최상단
     */
    header[data-testid="stHeader"],
    [data-testid="stHeader"],
    header.stAppHeader,
    .stAppHeader {
        display: none !important;
        height: 0 !important;
        min-height: 0 !important;
        visibility: hidden !important;
    }
    [data-testid="stAppViewContainer"],
    [data-testid="stMain"],
    [data-testid="stAppViewContainer"] > section,
    [data-testid="stAppViewContainer"] > .main,
    section.main, .main, .stMain {
        padding-top: 0 !important;
        margin-top: 0 !important;
    }
    .main .block-container,
    [data-testid="stMain"] .block-container,
    .stMainBlockContainer,
    [class*="block-container"] {
        max-width: 1180px;
        padding-top: 0.6rem !important;
        padding-left: 1.75rem;
        padding-right: 1.75rem;
        padding-bottom: 1.5rem;
        font-family: 'Noto Sans KR', sans-serif;
        color: var(--ink);
    }
    /* R2 — Heading 위계 (Serif h2/h3, Sans h5) */
    h1, h2, h3, h4 {
        font-family: var(--font-serif) !important;
        font-weight: 700 !important;
        letter-spacing: -0.3px;
        color: var(--ink) !important;
    }
    h5 {
        font-family: var(--font-sans) !important;
        font-size: 13px !important;
        color: var(--ink-soft) !important;
        letter-spacing: 0.4px;
        text-transform: uppercase;
        margin: 24px 0 10px 0 !important;
        padding-bottom: 8px;
        border-bottom: var(--border-1);
        font-weight: 600 !important;
    }
    /* ── 폼 위젯 라벨 — 미니멀 sans ── */
    [data-testid="stWidgetLabel"] p,
    [data-testid="stRadio"] > label,
    [data-testid="stSelectbox"] > label,
    [data-testid="stTextInput"] > label {
        font-family: var(--font-sans) !important;
        font-size: 12.5px !important;
        font-weight: 500 !important;
        color: var(--ink-soft) !important;
        letter-spacing: 0.2px;
        font-weight: 600 !important;
        letter-spacing: 0.2px;
    }

    /* ── 라디오 = 도장 토글 카드 (큰 머스타드 카드형) ── */
    [data-testid="stRadio"] [role="radiogroup"] {
        gap: 12px !important;
        display: flex !important;
        flex-wrap: wrap !important;
    }
    /* 각 라디오 옵션 = 카드 */
    [data-testid="stRadio"] [role="radiogroup"] > label {
        flex: 1 1 0;
        min-width: 170px;
        display: flex !important;
        align-items: center;
        justify-content: center;
        gap: 8px;
        background: #FFFCF5 !important;
        border: 2.5px dashed var(--ink-soft) !important;
        border-radius: 16px !important;
        padding: 12px 14px !important;
        cursor: pointer;
        transition: transform 0.1s, box-shadow 0.1s, background 0.15s,
                    border-color 0.15s, border-style 0.15s !important;
        font-family: var(--font-serif) !important;
        font-size: 14.5px !important;
        font-weight: 600 !important;
        color: var(--ink) !important;
        text-align: center;
        line-height: 1.3;
        box-shadow: 0 0 0 transparent;
        /* 한국어가 단어 중간에서 끊기지 않도록 */
        word-break: keep-all !important;
        overflow-wrap: normal !important;
    }
    /* 라디오 옵션 내부 텍스트 박스도 폰트 + 줄바꿈 강제 */
    [data-testid="stRadio"] [role="radiogroup"] > label > div {
        font-family: var(--font-serif) !important;
        font-size: 14.5px !important;
        color: var(--ink) !important;
        word-break: keep-all !important;
        overflow-wrap: normal !important;
    }
    /* 좁은 컨테이너에서 한 행에 3 카드가 안 맞으면 자동 2단/1단으로 */
    @media (max-width: 720px) {
        [data-testid="stRadio"] [role="radiogroup"] > label {
            min-width: 140px;
            padding: 10px 12px !important;
            font-size: 13.5px !important;
        }
    }
    /* hover — 살짝 떠오름 + 노란 tint */
    [data-testid="stRadio"] [role="radiogroup"] > label:hover {
        background: #FFF7DA !important;
        border-color: var(--ink) !important;
        transform: translate(-1px, -1px);
        box-shadow: 2px 2px 0 var(--ink);
    }
    /* selected (input checked) — 머스타드 도장 카드 */
    [data-testid="stRadio"] [role="radiogroup"] > label:has(input:checked) {
        background: linear-gradient(135deg, #FFE7A0 0%, #FFD55A 100%) !important;
        border: 2.5px solid var(--ink) !important;
        border-style: solid !important;
        box-shadow: 3px 3px 0 var(--ink) !important;
        color: var(--ink) !important;
        font-weight: 700 !important;
        transform: translate(-1px, -1px);
    }
    [data-testid="stRadio"] [role="radiogroup"] > label:has(input:checked) > div {
        font-weight: 700 !important;
    }
    /* 기본 라디오 동그라미 마커 숨김 — 카드 전체가 토글 역할 */
    [data-testid="stRadio"] [role="radiogroup"] > label > div:first-child {
        display: none !important;
    }
    /* selected 카드에 작은 ✓ 표시 (가상 요소) */
    [data-testid="stRadio"] [role="radiogroup"] > label:has(input:checked)::after {
        content: '✓';
        position: absolute;
        top: -8px; right: -8px;
        width: 22px; height: 22px;
        background: var(--ink);
        color: #FFF;
        border-radius: 50%;
        display: flex; align-items: center; justify-content: center;
        font-size: 13px; font-weight: 700;
        box-shadow: 1px 1px 0 var(--mustard);
    }
    [data-testid="stRadio"] [role="radiogroup"] > label {
        position: relative;
    }

    /* R3·D4 — 셀렉트박스 (따뜻한 베이지로 톤 통일) */
    [data-testid="stSelectbox"] [data-baseweb="select"] > div {
        background: var(--paper) !important;
        border: var(--border-2) !important;
        border-radius: var(--r-md) !important;
        box-shadow: var(--shadow-sm) !important;
        font-family: var(--font-sans) !important;
        font-size: 14px !important;
        font-weight: 500 !important;
        color: var(--ink) !important;
        min-height: 40px !important;
        transition: border-color 0.15s, box-shadow 0.15s !important;
    }
    [data-testid="stSelectbox"] [data-baseweb="select"]:hover > div {
        border-color: rgba(58,42,31,0.40) !important;
        box-shadow: var(--shadow-md) !important;
        background: #EBE2CC !important;
        transform: none !important;
    }
    /* D5 — 닉네임 chip (인장 미학으로 강조)
     * 마커 div + sibling 셀렉터로 톱바 닉네임만 별도 스타일.
     * 적색 인장 BG + cream 텍스트 — "내 사관 두루마리" 정체성 강조.
     */
    .topbar-profile-marker { display: none; }
    [data-testid="stMarkdownContainer"]:has(.topbar-profile-marker)
        + [data-testid="stElementContainer"] [data-testid="stButton"] button,
    .topbar-profile-marker + [data-testid="stElementContainer"]
        [data-testid="stButton"] button {
        background: var(--red-deep) !important;  /* 인장 적색 */
        color: var(--cream) !important;
        border: 1.5px solid var(--red-deep) !important;
        font-weight: 600 !important;
        letter-spacing: 0px !important;
        position: relative;
    }
    [data-testid="stMarkdownContainer"]:has(.topbar-profile-marker)
        + [data-testid="stElementContainer"] [data-testid="stButton"] button:hover,
    .topbar-profile-marker + [data-testid="stElementContainer"]
        [data-testid="stButton"] button:hover {
        background: #8C2A18 !important;  /* 더 진한 적색 */
        border-color: #8C2A18 !important;
        box-shadow: var(--shadow-md) !important;
    }
    [data-testid="stMarkdownContainer"]:has(.topbar-profile-marker)
        + [data-testid="stElementContainer"] [data-testid="stButton"] button p,
    .topbar-profile-marker + [data-testid="stElementContainer"]
        [data-testid="stButton"] button p {
        color: var(--cream) !important;
        font-weight: 600 !important;
    }

    /* D12 — 톱바 ⚙ popover 버튼 (단색 아이콘만, 텍스트 없음) */
    .topbar-tools [data-testid="stPopover"] button {
        font-family: var(--font-sans) !important;
        font-size: 22px !important;
        font-weight: 400 !important;
        line-height: 1 !important;
        padding: 4px !important;
        text-align: center !important;
        /* 이모지 컬러 강제 단색화 (텍스트로 렌더) */
        font-variant-emoji: text;
        color: var(--ink) !important;
    }
    /* popover 안 chevron(▼) 화살표 숨김 — 아이콘만 단독 표시 */
    .topbar-tools [data-testid="stPopover"] button svg,
    .topbar-tools [data-testid="stPopover"] button [data-testid="stIconMaterial"] {
        display: none !important;
    }

    /* R3·D4 — 톱바 내부 위젯 — 따뜻한 베이지 통일 */
    .topbar-tools [data-testid="stSelectbox"] [data-baseweb="select"] > div,
    .topbar-tools [data-testid="stButton"] button,
    .topbar-tools [data-testid="stPopover"] button {
        background: var(--paper) !important;
        border: var(--border-2) !important;
        border-radius: var(--r-md) !important;
        box-shadow: var(--shadow-sm) !important;
        font-family: var(--font-sans) !important;
        font-size: 13.5px !important;
        font-weight: 500 !important;
        color: var(--ink) !important;
        min-height: 40px !important;
        max-height: 40px !important;
        line-height: 1.2 !important;
        padding: 4px 14px !important;
        margin: 0 !important;
        transition: border-color 0.15s, box-shadow 0.15s, background 0.15s !important;
        text-align: center !important;
        letter-spacing: -0.1px !important;
    }
    .topbar-tools [data-testid="stButton"] button:hover,
    .topbar-tools [data-testid="stPopover"] button:hover {
        border-color: rgba(58,42,31,0.40) !important;
        box-shadow: var(--shadow-md) !important;
        background: #EBE2CC !important;
        transform: none !important;
    }
    .topbar-tools [data-testid="stButton"] button p {
        font-size: 13.5px !important;
        font-weight: 500 !important;
        margin: 0 !important;
        line-height: 1.2 !important;
        color: var(--ink) !important;
        letter-spacing: -0.1px !important;
    }
    .topbar-tools [data-baseweb="select"] > div > div {
        padding: 0 !important;
        align-items: center !important;
    }
    [data-testid="stSelectbox"] [data-baseweb="select"]:hover > div {
        transform: translate(-1px, -1px);
        box-shadow: 3px 3px 0 var(--ink) !important;
        background: #FFFCF0 !important;
    }
    /* 셀렉트 드롭다운 메뉴 옵션 */
    [data-baseweb="popover"] [role="listbox"] li {
        font-family: var(--font-serif) !important;
        font-size: 14px !important;
        /* 한글 긴 코스명 — 단어 단위로 끊기 + 줄바꿈 허용 (모바일 잘림 방지) */
        white-space: normal !important;
        word-break: keep-all !important;
        overflow-wrap: anywhere !important;
        line-height: 1.4 !important;
        padding-top: 6px !important;
        padding-bottom: 6px !important;
    }
    [data-baseweb="popover"] [role="listbox"] li:hover {
        background: rgba(219,184,113,0.20) !important;
    }
    /* 선택된 값 표시 영역도 — 너무 길면 ... 대신 줄바꿈 (모바일 가독성) */
    [data-testid="stSelectbox"] [data-baseweb="select"] [data-baseweb="tag"],
    [data-testid="stSelectbox"] [data-baseweb="select"] > div > div > div {
        white-space: normal !important;
        word-break: keep-all !important;
        line-height: 1.35 !important;
    }
    /* 모바일 — selectbox 자체 폰트 살짝 축소 + 줄높이 충분히 */
    @media (max-width: 420px) {
        [data-testid="stSelectbox"] [data-baseweb="select"] > div {
            font-size: 13px !important;
            min-height: 44px !important;  /* 두 줄 들어가도 안 답답하게 */
        }
        [data-baseweb="popover"] [role="listbox"] li {
            font-size: 13px !important;
        }
    }

    /* expander — 점선 카드 + 손글씨 헤더 */
    [data-testid="stExpander"] {
        border: 2px dashed var(--ink-soft) !important;
        border-radius: 14px !important;
        background: #FFFCF5 !important;
        margin: 10px 0 !important;
        box-shadow: none !important;
    }
    [data-testid="stExpander"] summary,
    [data-testid="stExpander"] details > summary {
        font-family: var(--font-serif) !important;
        font-size: 14px !important;
        color: var(--ink) !important;
        font-weight: 600 !important;
        padding: 10px 14px !important;
    }
    [data-testid="stExpander"] summary:hover {
        background: rgba(219,184,113,0.10) !important;
    }
    [data-testid="stExpander"] [data-testid="stMarkdownContainer"] {
        font-family: var(--font-serif) !important;
        font-size: 13.5px !important;
    }

    /* st.caption — 손글씨 + 자그마한 흙색 */
    [data-testid="stCaptionContainer"],
    .stCaption,
    [data-testid="stMarkdownContainer"] small {
        font-family: var(--font-sans) !important;
        font-size: 16px !important;
        color: var(--ink-soft) !important;
        opacity: 0.9 !important;
    }

    /* 시작 버튼 ("새 문제 받기" 등 primary action) — 강조 */
    .stButton > button:has(span:has-text("새 문제")),
    .stButton > button:has(span:has-text("시작")) {
        background: var(--mustard) !important;
    }
    /* 모든 버튼에 적용된 기본 — 만약 새 문제 버튼이 식별 안 되면 일반적으로 강조 */
    .stButton > button p {
        font-family: var(--font-serif) !important;
        font-weight: 700 !important;
    }
    h1, h2, h3, h4 {
        font-family: var(--font-serif);
        color: var(--ink);
        letter-spacing: -0.3px;
    }

    /* ── 가로형 톱바 (컴팩트·세련) ─────────────────────────── */
    .topbar {
        display: flex; align-items: center; gap: 12px;
        padding: 10px 16px;
        background: #FBF7F2;
        border: 2px solid var(--ink);
        border-radius: 18px;
        box-shadow: 3px 3px 0 var(--ink);
        margin: 2px 0 18px 0;
        position: relative;
        backdrop-filter: blur(6px);
    }
    /* 밑줄 완전 제거 — 모든 자식 요소에 강제 적용 */
    .topbar-logo-link,
    .topbar-logo-link:link,
    .topbar-logo-link:visited,
    .topbar-logo-link:hover,
    .topbar-logo-link:active,
    .topbar-logo-link *,
    .topbar-logo-link *:hover {
        text-decoration: none !important;
        border-bottom: none !important;
        color: var(--ink) !important;
    }
    .topbar-logo-link {
        display: inline-block;
        border-radius: 14px;
        padding: 4px 8px;
        transition: transform 0.12s, background 0.15s;
        cursor: pointer;
    }
    .topbar-logo-link:hover {
        background: rgba(255, 231, 160, 0.45);
        transform: translateY(-1px);
    }
    .topbar-logo-link:active { transform: translateY(1px); }
    .topbar-logo {
        display: flex; align-items: center; gap: 14px;
        flex: 1; min-width: 0;
        position: relative;
    }
    /* D8 — .logo-svg 제거됨 (수채화 캐릭터와 톤 불일치) */
    .topbar-logo .topbar-text-wrap {
        display: flex; flex-direction: column;
        flex: 1; min-width: 0;
    }
    /* 실제 캐릭터 PNG (peeking) — 텍스트 좌측
     * 원본 이미지 가로 비율 1.74:1 (305x175) — height 강제 안 함, 비율 유지.
     */
    .topbar-logo .topbar-peek {
        flex: 0 0 110px;
        opacity: 1;
        pointer-events: none;
        display: flex; align-items: center;
    }
    .topbar-logo .topbar-peek img,
    .topbar-logo .topbar-peek svg {
        width: 110px !important; height: auto !important;
        display: block;
    }
    @media (max-width: 720px) {
        .topbar-logo .topbar-peek { flex: 0 0 90px; }
        .topbar-logo .topbar-peek img,
        .topbar-logo .topbar-peek svg { width: 90px !important; height: auto !important; }
    }
    @keyframes bob { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-3px); } }
    /* R2 — 브랜드 로고 (한지 인쇄 톤의 묵직한 서체)
     * D11 — 한 줄 강제 (좁은 컬럼에서도 안 깨지게) */
    .topbar-logo .brand {
        font-family: var(--font-serif);
        font-weight: 900;
        font-size: 22px;
        line-height: 1.1;
        color: var(--ink) !important;
        letter-spacing: -0.5px;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    .topbar-logo .brand-sub {
        font-family: var(--font-sans);
        font-size: 11.5px;
        font-weight: 400;
        color: var(--ink-soft) !important;
        opacity: 0.75;
        margin-top: 4px;
        letter-spacing: 0.2px;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }

    /* 톱바 안 selectbox·버튼 컴팩트화 */
    .topbar-tools [data-baseweb="select"] > div {
        border-radius: 12px !important;
        border: 2px solid var(--ink) !important;
        background: var(--cream) !important;
        box-shadow: 2px 2px 0 var(--ink);
        min-height: 38px;
        font-family: var(--font-serif);
    }
    .topbar-tools [data-testid="stPopover"] button,
    .topbar-tools .stButton button,
    .topbar-tools .stDownloadButton button {
        border-radius: 12px !important;
        border: 2px solid var(--ink) !important;
        background: var(--cream) !important;
        color: var(--ink) !important;
        font-family: var(--font-serif) !important;
        box-shadow: 2px 2px 0 var(--ink) !important;
        height: 38px !important;
        min-height: 38px !important;
        padding: 0 12px !important;
        font-size: 14px !important;
    }
    .topbar-tools .stButton button:hover,
    .topbar-tools .stDownloadButton button:hover {
        background: #FFF3CF !important;
        transform: translate(-1px, -1px) !important;
        box-shadow: 3px 3px 0 var(--ink) !important;
    }
    .topbar-tools .stButton button:active,
    .topbar-tools .stDownloadButton button:active {
        transform: translate(1px, 1px) !important;
        box-shadow: 0 0 0 var(--ink) !important;
    }

    /* ── 헤더 + 메인 캐릭터 큰 컷 ─────────────────────────── */
    .hero {
        display: flex; align-items: center; gap: 24px;
        background: #FBF7F2;          /* 캐릭터 PNG 배경과 동일 */
        border: 2.5px solid var(--ink);
        border-radius: 28px;
        padding: 22px 28px;
        margin-bottom: 22px;
        box-shadow: 5px 5px 0 var(--ink);
        position: relative;
        overflow: hidden;
    }
    .hero::after {
        content: ''; position: absolute; inset: 8px;
        border: 1.5px dashed rgba(42, 31, 24, 0.22);
        border-radius: 22px; pointer-events: none;
    }
    .hero-char { flex: 0 0 150px; animation: float-y 5s ease-in-out infinite; }
    @keyframes float-y { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-6px); } }
    .hero-text { flex: 1; }
    .hero-text h1 {
        margin: 0; font-size: 30px; font-weight: 700;
    }
    .hero-text p {
        margin: 8px 0 0 0;
        font-family: var(--font-sans);
        font-size: 20px; line-height: 1.45; color: var(--ink-soft);
    }
    /* ── 퀘스트 랜딩 hero banner (문제 시작 전만)
     * 이미지가 wide ratio (~3:1) 라 max-height 제한 시 잘림.
     * 너비 100% 기반으로만 스케일 → 자연 비율로 풀 노출.
     * 모바일에선 max-width 로 살짝 조여 너무 커지지 않게.
     */
    .quest-hero-banner {
        width: 100%;
        overflow: hidden;
        border-radius: 16px;
        border: 2px solid var(--ink);
        box-shadow: 3px 3px 0 var(--ink);
        margin: 0 0 14px 0;
        animation: hero-banner-in 0.7s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    .quest-hero-banner img {
        display: block;
        width: 100%; height: auto;
    }
    @media (max-width: 720px) {
        .quest-hero-banner { border-radius: 12px; }
    }

    /* ── Hero scene mode (사용자 제공 wide banner 일러스트) ── */
    .hero.hero-scene-mode {
        flex-direction: column;
        align-items: stretch;
        padding: 14px;
        gap: 14px;
        background: linear-gradient(180deg, #FBF7F2 0%, #FFF1D6 100%);
    }
    .hero.hero-scene-mode::after {
        inset: 6px;
        border-radius: 22px;
    }
    /* wide hero banner — max-height 제한 시 잘림. 너비 기반 자연 비율 */
    .hero-banner {
        width: 100%;
        overflow: hidden;
        border-radius: 18px;
        border: 2px solid var(--ink);
        box-shadow: 3px 3px 0 var(--ink);
        position: relative;
        animation: hero-banner-in 0.7s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    .hero-banner img {
        display: block;
        width: 100%; height: auto;
    }
    @keyframes hero-banner-in {
        0% { opacity: 0; transform: translateY(-8px) scale(0.99); }
        100% { opacity: 1; transform: translateY(0) scale(1); }
    }
    .hero.hero-scene-mode .hero-text {
        text-align: center;
        padding: 4px 14px 8px 14px;
    }
    .hero.hero-scene-mode .hero-text h1 {
        font-family: var(--font-serif);
        font-size: 28px;
        color: var(--ink);
        letter-spacing: 0.5px;
    }
    .hero.hero-scene-mode .hero-text p {
        max-width: 720px;
        margin: 8px auto 0 auto;
    }
    /* scene mode 에선 hero-peek 사용 안 함 */
    .hero.hero-scene-mode .hero-peek { display: none; }
    @media (max-width: 720px) {
        .hero.hero-scene-mode { padding: 10px; gap: 10px; }
        .hero-banner { border-radius: 14px; }
        .hero.hero-scene-mode .hero-text h1 { font-size: 22px; }
        .hero.hero-scene-mode .hero-text p { font-size: 17px; }
    }

    /* hero 우측 빼꼼 캐릭터 */
    .hero-peek {
        position: absolute; right: -10px; bottom: -2px;
        transform: rotate(-6deg); opacity: 0.85;
        pointer-events: none;
        animation: peek-wobble 6s ease-in-out infinite;
    }
    @keyframes peek-wobble {
        0%, 100% { transform: rotate(-6deg) translateY(0); }
        50% { transform: rotate(-2deg) translateY(-4px); }
    }

    /* ── 빈 화면 인사 카드 ───────────────────────────────── */
    .greeting-card {
        display: flex; gap: 18px; align-items: flex-start;
        background: var(--cream);
        border: 2.5px solid var(--ink);
        border-radius: 24px;
        padding: 18px 22px;
        box-shadow: 4px 4px 0 var(--ink);
        margin: 12px 0 22px 0;
        position: relative;
    }
    .greeting-char { flex: 0 0 110px; animation: wobble 6s ease-in-out infinite; }
    @keyframes wobble {
        0%, 100% { transform: rotate(-2.5deg); }
        50% { transform: rotate(2.5deg); }
    }
    .greeting-bubble {
        background: #FFF;
        border: 2px solid var(--ink);
        border-radius: 18px;
        padding: 14px 18px;
        font-family: var(--font-serif);
        font-size: 16px; line-height: 1.7;
        flex: 1; position: relative;
    }
    .greeting-bubble::before {
        content: ''; position: absolute;
        left: -10px; top: 30px;
        width: 0; height: 0;
        border-top: 9px solid transparent;
        border-bottom: 9px solid transparent;
        border-right: 12px solid var(--ink);
    }
    .greeting-bubble::after {
        content: ''; position: absolute;
        left: -7px; top: 31px;
        width: 0; height: 0;
        border-top: 8px solid transparent;
        border-bottom: 8px solid transparent;
        border-right: 11px solid #FFF;
    }

    /* ── 🎮 퀘스트 게임 페이지 ───────────────────────────── */
    /* 사초·연승·정답률 띠 */
    /* R3 — 통계바 (사초·연승·정답률) — 한지 인장 톤으로 */
    .credit-bar {
        display: flex; flex-wrap: wrap; gap: 16px; align-items: center;
        background: linear-gradient(180deg, #FBF7F2 0%, #F5F0E5 100%);
        border: var(--border-2);
        border-left: var(--border-accent);
        border-radius: var(--r-md);
        padding: 14px 22px;
        margin-bottom: 20px;
        font-family: var(--font-sans);
        font-size: 14px;
        box-shadow: var(--shadow-sm);
    }
    .credit-bar b {
        color: var(--ink-soft);
        font-weight: 500;
        font-size: 13px;
        letter-spacing: 0.3px;
        margin-right: 4px;
    }
    .credit-bar .credit-sep {
        color: rgba(58,42,31,0.18);
        font-size: 14px;
        font-weight: 300;
    }
    .credit-bar .credit-num {
        font-family: var(--font-serif);
        font-size: 19px;
        font-weight: 700;
        color: var(--ink);
        margin-left: 6px;
        display: inline-block;
        letter-spacing: -0.2px;
        animation: credit-pop 0.5s cubic-bezier(0.34, 1.20, 0.64, 1);
    }
    @keyframes credit-pop {
        0% { transform: scale(1.25); color: var(--red-deep); }
        100% { transform: scale(1); color: var(--ink); }
    }
    .credit-bar .credit-best {
        font-family: var(--font-sans);
        color: var(--ink-soft); font-size: 12.5px;
        font-weight: 400;
    }

    /* 퀘스트 인트로 (문제 없을 때) */
    .quest-intro {
        display: flex; gap: 18px; align-items: center;
        background: #FBF7F2;
        border: 2.5px solid var(--ink);
        border-radius: 22px;
        padding: 18px 22px;
        margin-bottom: 14px;
        box-shadow: 4px 4px 0 var(--ink);
    }
    .quest-intro-char { flex: 0 0 110px; animation: float-y 5s ease-in-out infinite; }
    .quest-intro-text h3 {
        margin: 0; font-family: var(--font-serif); font-size: 22px;
    }
    .quest-intro-text p {
        margin: 4px 0 0 0; font-family: var(--font-serif);
        font-size: 14.5px; color: var(--ink); line-height: 1.6;
    }

    /* 문제 카드 — 등장 시 slide-down 애니메이션 */
    .quest-q {
        display: flex; gap: 14px; align-items: flex-start;
        background: #FFFCF0;
        border: 2.5px solid var(--ink);
        border-radius: 18px;
        padding: 18px 20px;
        margin-bottom: 14px;
        box-shadow: 4px 4px 0 var(--ink);
        animation: quest-slide-in 0.5s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    @keyframes quest-slide-in {
        0% { opacity: 0; transform: translateY(-12px) scale(0.98); }
        100% { opacity: 1; transform: translateY(0) scale(1); }
    }
    .quest-q-tag {
        flex: 0 0 38px; height: 38px; line-height: 36px;
        text-align: center;
        background: var(--mustard);
        border: 2px solid var(--ink);
        border-radius: 10px;
        font-family: var(--font-serif);
        font-size: 22px;
        box-shadow: 2px 2px 0 var(--ink);
        /* Q. 태그 — 새 문제 시 살짝 흔들리며 시선 끌기 */
        animation: q-tag-pop 0.7s ease-out;
    }
    @keyframes q-tag-pop {
        0% { transform: scale(0) rotate(-180deg); }
        60% { transform: scale(1.2) rotate(10deg); }
        100% { transform: scale(1) rotate(0deg); }
    }
    .quest-q-body {
        flex: 1;
        font-family: var(--font-serif);
        font-size: 17px;
        line-height: 1.7;
        color: var(--ink);
    }

    /* 결과 띠 (구) */
    .quest-result {
        padding: 12px 16px;
        border-radius: 12px;
        font-family: var(--font-serif);
        font-weight: 700;
        font-size: 15.5px;
        margin: 12px 0;
        border: 2px solid var(--ink);
        box-shadow: 2px 2px 0 var(--ink);
    }
    .quest-result.correct {
        background: #DDF0CB;
        color: #2E6418;
    }
    .quest-result.wrong {
        background: #FFE0D6;
        color: #8C2A18;
    }
    /* 결과 패널 (NEW) — 캐릭터 + 멘트 + 시간 */
    .quest-result-panel {
        display: flex; gap: 16px; align-items: center;
        border: 2.5px solid var(--ink);
        border-radius: 16px;
        padding: 14px 18px;
        margin: 14px 0;
        box-shadow: 3px 3px 0 var(--ink);
    }
    .quest-result-panel.correct {
        background: linear-gradient(135deg, #E8F4D8 0%, #C8E0AC 100%);
    }
    .quest-result-panel.wrong {
        background: linear-gradient(135deg, #FFE8DC 0%, #FFCFB6 100%);
    }
    .quest-result-panel .qr-char {
        flex: 0 0 100px;
        animation: result-bob 1.2s ease-in-out infinite;
    }
    .quest-result-panel.correct .qr-char { animation-name: result-jump; }
    @keyframes result-bob {
        0%, 100% { transform: rotate(-3deg); }
        50% { transform: rotate(3deg); }
    }
    @keyframes result-jump {
        0%, 100% { transform: translateY(0); }
        30% { transform: translateY(-8px); }
        60% { transform: translateY(0); }
    }
    .quest-result-panel .qr-body { flex: 1; }
    .quest-result-panel .qr-label {
        font-family: var(--font-serif);
        font-size: 19px;
        margin-bottom: 6px;
    }
    .quest-result-panel.correct .qr-label { color: #1E4D0F; }
    .quest-result-panel.wrong   .qr-label { color: #7A1F0F; }
    .quest-result-panel .qr-taunt {
        font-family: var(--font-serif);
        font-size: 14.5px;
        font-style: italic;
        color: var(--ink);
        margin-bottom: 6px;
    }
    .quest-result-panel .qr-time {
        font-family: var(--font-sans);
        font-size: 17px;
        color: var(--ink-soft);
    }
    /* 정답 시 결과 패널 주변에 ✨ 파티클 폭발 (귀여움 + 장난) */
    .quest-result-panel.correct {
        position: relative;
    }
    .quest-result-panel.correct::before,
    .quest-result-panel.correct::after {
        content: '✨ ✦ ✨ ✦ ✨ ✦ ✨';
        position: absolute;
        left: 0; right: 0;
        text-align: center;
        font-size: 18px;
        letter-spacing: 14px;
        color: #DBB871;
        pointer-events: none;
        animation: sparkle-burst 1.8s ease-out;
    }
    .quest-result-panel.correct::before {
        top: -22px;
        animation-delay: 0s;
    }
    .quest-result-panel.correct::after {
        bottom: -22px;
        animation-delay: 0.3s;
        font-size: 14px;
        color: #C97064;
    }
    @keyframes sparkle-burst {
        0% { opacity: 0; transform: scale(0.4); letter-spacing: 4px; }
        50% { opacity: 1; transform: scale(1.1); letter-spacing: 16px; }
        100% { opacity: 0.5; transform: scale(1); letter-spacing: 14px; }
    }
    /* 오답도 살짝 — 비 내리듯 ☔ 작게 */
    .quest-result-panel.wrong::before {
        content: '☔ · ☔ · ☔';
        position: absolute;
        top: -18px; left: 0; right: 0;
        text-align: center;
        font-size: 13px;
        letter-spacing: 24px;
        color: rgba(122, 31, 15, 0.4);
        pointer-events: none;
        animation: drizzle 1.5s ease-out;
    }
    @keyframes drizzle {
        0% { opacity: 0; transform: translateY(-6px); }
        100% { opacity: 0.6; transform: translateY(0); }
    }
    /* 모바일: 결과 패널 세로 + 캐릭터 축소 */
    @media (max-width: 720px) {
        .quest-result-panel {
            flex-direction: column; align-items: center;
            text-align: center;
            padding: 12px 14px;
            gap: 8px;
        }
        .quest-result-panel .qr-char { flex: 0 0 70px; }
        .quest-result-panel .qr-char svg { width: 70px !important; height: 70px !important; }
        .quest-result-panel .qr-label { font-size: 17px; }
        .quest-result-panel .qr-taunt { font-size: 13.5px; }
        .quest-result-panel .qr-time { font-size: 15px; }
    }

    /* 답변 후 선지 회고 */
    .opt-recap {
        background: #FBF7F2;
        border: 1.5px dashed rgba(58,42,31,0.22);
        border-radius: 12px;
        padding: 10px 14px;
        margin-bottom: 14px;
        font-family: var(--font-serif);
    }
    .opt-recap .opt-row {
        padding: 4px 6px;
        font-size: 14px;
        color: var(--ink-soft);
    }
    .opt-recap .opt-row.opt-correct {
        color: #2E6418; font-weight: 700;
        background: rgba(181,197,168,0.30);
        border-left: 3px solid #2E6418;
        padding-left: 10px;
    }
    .opt-recap .opt-row.opt-wrong {
        color: #8C2A18;
        background: rgba(201,112,100,0.20);
        border-left: 3px solid #8C2A18;
        padding-left: 10px;
        text-decoration: line-through;
    }

    /* 랜딩 지도 헤더 + 범례 */
    .landing-map-head {
        display: flex; align-items: center; justify-content: space-between;
        gap: 12px; flex-wrap: wrap;
        margin: 0 0 8px 0;
        padding-bottom: 6px;
        border-bottom: 1px solid rgba(58,42,31,0.10);
    }
    .landing-map-sub {
        font-family: var(--font-sans);
        font-size: 15px;
        color: var(--ink-soft);
        opacity: 0.85;
    }
    .landing-map-geo {
        display: inline-flex; align-items: center;
        background: #FFF7DA;
        border: 1.5px dashed #C97064;
        border-radius: 999px;
        padding: 4px 12px;
        font-family: var(--font-serif);
        font-size: 12px;
        color: var(--ink);
    }
    .landing-map-geo .geo-status b { color: #2E6418; }
    /* D15 — display:flex 제거 (모바일에서 텍스트가 flex item 으로
     * 분할돼 단어 단위로 column 깨지던 버그 픽스) */
    .geo-hint {
        font-family: var(--font-sans);
        font-size: 13px;
        line-height: 1.55;
        color: var(--ink-soft);
        background: var(--beige);
        border: var(--border-1);
        border-radius: var(--r-md);
        padding: 10px 14px;
        margin: 4px 0 12px 0;
        word-break: keep-all;
    }
    .geo-hint b { color: var(--ink); font-weight: 600; }
    /* ── 키보드 단축키 힌트 (질문 중) ── */
    .kbd-hint-row {
        text-align: center;
        margin: 4px 0 10px 0;
        font-family: var(--font-serif);
        font-size: 11.5px;
        color: var(--ink-soft);
        opacity: 0.85;
    }
    .kbd-hint-row .kbd-key {
        display: inline-block;
        min-width: 20px;
        padding: 1px 6px;
        margin: 0 2px;
        background: #FFFCEF;
        border: 1.5px solid var(--ink-soft);
        border-bottom-width: 2.5px;
        border-radius: 5px;
        font-family: "SF Mono", "Consolas", "Monaco", "Courier New", monospace;
        font-size: 11.5px;
        font-weight: 700;
        color: var(--ink);
        line-height: 1.2;
        text-align: center;
    }
    @media (max-width: 720px) {
        .kbd-hint-row { display: none; }  /* 모바일 키보드 없으니 숨김 */
    }

    /* ── K-콘텐츠 모드 페르소나 인트로 ── */
    .kculture-intro {
        display: flex; gap: 12px; align-items: center;
        background: linear-gradient(135deg, #FFF0F5 0%, #FFE0E8 100%);
        border: 2px dashed #C97064;
        border-radius: 14px;
        padding: 12px 16px;
        margin: 8px 0 12px 0;
        box-shadow: 2px 2px 0 rgba(201, 112, 100, 0.30);
    }
    .kculture-intro .kculture-intro-char {
        flex: 0 0 72px;
        animation: float-y 4s ease-in-out infinite;
    }
    /* 전용 일러스트 모드 — hmm 폴백보다 큼 (120px) + 입체 그림자 */
    .kculture-intro .kculture-intro-char.kc-illust {
        flex: 0 0 120px;
    }
    .kculture-intro .kculture-intro-char.kc-illust img {
        max-width: 100%; height: auto;
        border-radius: 12px;
        filter: drop-shadow(0 2px 4px rgba(58, 42, 31, 0.12));
    }
    .kculture-intro .kculture-intro-text {
        flex: 1;
        font-family: var(--font-serif);
        font-size: 13.5px;
        line-height: 1.6;
        color: var(--ink);
    }
    .kculture-intro .kc-tag {
        display: inline-block;
        background: #C97064;
        color: #FFF;
        padding: 2px 10px;
        border-radius: 999px;
        font-family: var(--font-serif);
        font-size: 12px;
        letter-spacing: 1px;
        margin-bottom: 4px;
    }
    .kculture-intro b { color: #6A1F18; }
    .kculture-intro small { color: var(--ink-soft); opacity: 0.85; }
    @media (max-width: 720px) {
        .kculture-intro { flex-direction: column; text-align: center; }
        /* hmm 폴백 — 작게 */
        .kculture-intro .kculture-intro-char svg,
        .kculture-intro .kculture-intro-char:not(.kc-illust) img {
            width: 56px !important; height: 56px !important;
        }
        /* kc-illust 전용 일러스트 — hero 처럼 풀너비 60% */
        .kculture-intro .kculture-intro-char.kc-illust {
            flex: 0 0 auto;
            width: 60%; max-width: 200px;
            align-self: center;
        }
        .kculture-intro .kculture-intro-char.kc-illust img {
            width: 100% !important; height: auto !important;
        }
    }

    /* ── 시간 보너스 인라인 힌트 (질문 중 시간 압박감) ── */
    .time-hint-row {
        display: flex; flex-wrap: wrap; gap: 6px;
        justify-content: center;
        margin: -2px 0 10px 0;
    }
    .time-hint-pill {
        display: inline-flex; align-items: center; gap: 4px;
        font-family: var(--font-serif);
        font-size: 11.5px;
        padding: 3px 10px;
        border-radius: 999px;
        border: 1px dashed;
        color: var(--ink);
        background: #FFFCEF;
    }
    .time-hint-pill b { font-weight: 800; }
    .time-hint-pill.bonus   { border-color: #2E6418; color: #2E6418; background: #EAF5DF; }
    .time-hint-pill.neutral { border-color: #6B5A40; }
    .time-hint-pill.penalty { border-color: #C97064; color: #8C2A18; background: #FFEDE3; }
    .time-hint-pill.bad     { border-color: #6A1F18; color: #6A1F18; background: #FFE3D6; }
    @media (max-width: 720px) {
        .time-hint-pill { font-size: 10.5px; padding: 2px 8px; }
    }

    /* (이전 "빠른 다음" 버튼 CSS 제거 — U5 에서 위젯 자체를 정리함) */

    /* 랜딩 지도 접힘 안내 바 */
    .landing-map-collapsed-hint {
        background: #FFFCEF;
        border: 1.5px dashed rgba(58,42,31,0.30);
        border-radius: 10px;
        padding: 10px 16px;
        margin: 4px 0 10px 0;
        font-family: var(--font-serif);
        font-size: 13px;
        color: var(--ink-soft);
        text-align: center;
    }
    /* Folium iframe 모바일 압축 */
    @media (max-width: 720px) {
        .landing-map-folium iframe { height: 260px !important; }
        .landing-map-folium.expanded iframe { height: 480px !important; }
    }
    /* 크게 보기 모드 — 강조 테두리 + 약한 그림자로 "전체 화면 느낌" */
    .landing-map-folium.expanded {
        border: 2.5px solid var(--ink);
        border-radius: 14px;
        box-shadow: 4px 4px 0 var(--ink), 0 8px 18px rgba(58,42,31,0.10);
        overflow: hidden;
        margin: 4px 0 14px 0;
    }
    .landing-map-folium.expanded iframe {
        border-radius: 12px;
    }
    /* ── API 키 누락 경고 (랜딩 최상단) ── */
    .api-key-warn {
        background: linear-gradient(135deg, #FFE3D6, #FFD0BB);
        border: 2px solid #C97064;
        border-radius: 12px;
        padding: 10px 16px;
        margin: 0 0 12px 0;
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: #6A1F18;
        box-shadow: 2px 2px 0 rgba(58,42,31,0.15);
    }
    .api-key-warn small { opacity: 0.7; }

    /* ── D13 onboarding 카드 (미니멀 + 한지 톤) ── */
    .onboarding-card {
        background: var(--beige);
        border: var(--border-2);
        border-left: var(--border-accent);
        border-radius: var(--r-md);
        padding: 20px 22px;
        margin: 0 0 16px 0;
        box-shadow: var(--shadow-sm);
    }
    .onboarding-card .onb-head {
        margin-bottom: 14px;
    }
    /* "처음이오?" 배지 → 작은 sans 라벨로 (둥근 노란 배지 제거) */
    .onboarding-card .onb-badge {
        display: inline-block;
        font-family: var(--font-sans);
        font-size: 11px;
        font-weight: 600;
        color: var(--red-deep);
        letter-spacing: 1.2px;
        text-transform: uppercase;
        margin-bottom: 4px;
    }
    .onboarding-card .onb-head h4 {
        margin: 0; border: none;
        font-family: var(--font-serif);
        font-size: 18px; font-weight: 700;
        color: var(--ink);
        letter-spacing: -0.3px;
    }
    .onboarding-card .onb-grid {
        display: grid; grid-template-columns: repeat(3, 1fr);
        gap: 14px; margin-bottom: 14px;
    }
    .onboarding-card .onb-cell {
        background: transparent;
        border: none;
        border-top: var(--border-1);
        border-radius: 0;
        padding: 12px 0 0 0;
    }
    .onboarding-card .onb-cell .onb-icon {
        display: none;  /* 이모지 픽토 제거 — 미니멀 */
    }
    /* D14 — direct child b 만 block (셀 헤더), p 안 b 는 inline 유지 */
    .onboarding-card .onb-cell > b {
        font-family: var(--font-serif);
        font-size: 14px;
        font-weight: 700;
        color: var(--ink);
        display: block;
        margin-bottom: 4px;
    }
    .onboarding-card .onb-cell p {
        margin: 0;
        font-family: var(--font-sans);
        font-size: 12.5px; line-height: 1.55;
        color: var(--ink-soft);
    }
    .onboarding-card .onb-cell p b {
        font-weight: 700;
        color: var(--red-deep);
        display: inline;
    }
    .onboarding-card .onb-rec {
        background: transparent;
        border-left: 2px solid var(--red-deep);
        border-radius: 0;
        padding: 6px 0 6px 14px;
        font-family: var(--font-sans);
        font-size: 13px;
        font-weight: 500;
        color: var(--ink);
    }
    @media (max-width: 720px) {
        .onboarding-card { padding: 16px 18px; }
        .onboarding-card .onb-grid { grid-template-columns: 1fr; gap: 0; }
        .landing-map-head { flex-direction: column; align-items: flex-start; }
    }
    .map-legend {
        display: flex; flex-wrap: wrap; gap: 10px 18px;
        background: #FBF7F2;
        border: 1.5px dashed var(--ink-soft);
        border-radius: 10px;
        padding: 8px 14px;
        margin: 8px 0 14px 0;
        font-family: var(--font-serif);
        font-size: 13px;
        color: var(--ink);
    }
    .map-legend span b {
        font-size: 15px; margin-right: 4px;
    }

    /* 권역 라벨 (코스 선택 직후) — 손글씨 + 핀 */
    .area-tag {
        display: inline-block;
        margin-top: 6px;
        padding: 4px 14px;
        background: #FFF7DA;
        border: 1.5px dashed var(--mustard);
        border-radius: 999px;
        font-family: var(--font-sans);
        font-size: 16.5px;
        color: var(--ink-soft);
    }

    /* '새 문제 받기' primary 시작 버튼 강조 */
    .start-btn-wrap button {
        background: linear-gradient(135deg, #FFE7A0 0%, #FFD55A 100%) !important;
        border: 2.5px solid var(--ink) !important;
        box-shadow: 4px 4px 0 var(--ink) !important;
        font-size: 16px !important;
        padding: 14px 18px !important;
        min-height: 64px !important;
        font-family: var(--font-serif) !important;
        letter-spacing: 0.5px;
    }
    .start-btn-wrap button:hover {
        background: linear-gradient(135deg, #FFD55A 0%, #FFC640 100%) !important;
        transform: translate(-2px, -2px) !important;
        box-shadow: 6px 6px 0 var(--ink) !important;
    }
    .start-btn-wrap button:active {
        transform: translate(2px, 2px) !important;
        box-shadow: 1px 1px 0 var(--ink) !important;
    }

    /* nearby 모드 안내 박스 */
    .nearby-hint {
        background: #FFF7DA;
        border: 1.5px dashed var(--ink-soft);
        border-radius: 12px;
        padding: 10px 14px;
        margin: 8px 0 12px 0;
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: var(--ink);
    }
    /* 3단계 트리거 알림 (현장·도보·당일) */
    .nearby-tier {
        background: linear-gradient(135deg, #FFFCF5 0%, #FFF6E0 100%);
        border: 2px solid var(--ink);
        border-left: 6px solid var(--mustard);
        border-radius: 10px;
        padding: 12px 16px;
        margin: 10px 0;
        font-family: var(--font-serif);
        font-size: 14.5px;
        color: var(--ink);
        box-shadow: 2px 2px 0 var(--ink);
    }
    .nearby-tier b { color: var(--red-deep); }
    /* 직접 골라서 — 리스트 헤더 */
    .nearby-list-head {
        margin: 14px 0 8px 0;
        font-family: var(--font-serif);
        font-size: 14px; font-weight: 600;
        color: var(--ink);
    }
    .nearby-list-head small {
        font-family: var(--font-sans);
        font-size: 14px;
        color: var(--ink-soft);
    }
    /* 근처 사료 한 줄 — 카드 */
    .nearby-row {
        background: #FBF7F2;
        border: 1.5px solid rgba(58,42,31,0.18);
        border-radius: 12px;
        padding: 10px 14px;
        margin: 6px 0;
        font-family: var(--font-serif);
        transition: transform 0.1s, border-color 0.1s;
    }
    .nearby-row:hover {
        transform: translate(-1px, -1px);
        border-color: var(--ink);
    }
    .nearby-row-title {
        font-size: 14.5px;
        color: var(--ink);
        margin-bottom: 4px;
    }
    .nearby-row-meta {
        font-size: 12.5px;
        color: var(--ink-soft);
    }
    .cat-pill {
        display: inline-block;
        padding: 1px 8px;
        border-radius: 999px;
        font-size: 11.5px;
        font-weight: 600;
        margin-left: 4px;
    }

    /* 코스 진행 표시 — 미니 썸네일 + 텍스트 + 시각 진행 바 */
    .course-progress {
        display: flex; gap: 12px; align-items: center;
        background: #FFF7DA;
        border: 1.5px dashed var(--ink);
        border-radius: 12px;
        padding: 10px 14px;
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: var(--ink);
        margin-bottom: 12px;
    }
    .course-progress-mini {
        flex: 0 0 52px;
        border-radius: 8px;
        overflow: hidden;
        border: 1.5px solid rgba(58,42,31,0.30);
        box-shadow: 1.5px 1.5px 0 rgba(58,42,31,0.10);
    }
    .course-progress-mini img { display: block; width: 100%; height: auto; }
    .course-progress-main { flex: 1; min-width: 0; }

    /* ── 코스 picker 후 preview 카드 (랜딩) — 일러스트 + 메타 ── */
    /* D7 — 코스 preview 카드 (이미지 BG와 톤 통일, 중앙 정렬) */
    .course-preview {
        display: flex; gap: 18px; align-items: center;
        background: var(--beige);  /* 이미지 BG (베이지)와 정확히 동일 톤 */
        border: var(--border-2);
        border-radius: var(--r-md);
        padding: 18px 22px;
        margin: 12px 0;
        box-shadow: var(--shadow-sm);
        animation: course-preview-in 0.4s ease-out;
    }
    @keyframes course-preview-in {
        0% { opacity: 0; transform: translateY(-4px); }
        100% { opacity: 1; transform: translateY(0); }
    }
    .course-preview-thumb {
        flex: 0 0 160px;
        border-radius: var(--r-sm);
        overflow: hidden;
        border: var(--border-2);
        box-shadow: var(--shadow-sm);
        background: var(--beige);  /* 이미지 투명 영역도 톤 통일 */
    }
    .course-preview-thumb img {
        display: block;
        width: 100%;
        height: auto;
    }
    .course-preview-text {
        flex: 1;
        min-width: 0;
        display: flex;
        flex-direction: column;
        gap: 8px;
    }
    .course-preview-name {
        font-family: var(--font-serif);
        font-size: 17px;
        font-weight: 700;
        color: var(--ink);
        margin: 0;
        line-height: 1.3;
        letter-spacing: -0.3px;
    }
    .course-preview-meta {
        font-family: var(--font-sans);
        font-size: 13px;
        color: var(--ink-soft);
        margin: 0;
        font-weight: 400;
    }
    .course-preview-intro {
        font-family: var(--font-sans);
        font-size: 13px;
        line-height: 1.55;
        color: var(--ink);
        background: rgba(168,85,74,0.06);
        border-left: 2px solid var(--red-deep);
        border-radius: 0 6px 6px 0;
        padding: 8px 12px;
        margin: 6px 0 8px 0;
    }
    .course-preview-cards {
        font-family: var(--font-serif);
        font-size: 12.5px;
        color: var(--ink);
    }
    .course-preview-cards b { color: var(--red-deep); }
    /* ── 코스 메타 배지 row (난이도·시간·거리·단서) — P1-2 ── */
    .course-badges {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        margin: 6px 0 4px 0;
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo',
                     'Malgun Gothic', sans-serif;
    }
    .course-badge {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        padding: 3px 9px;
        font-size: 11.5px;
        font-weight: 600;
        color: var(--ink);
        background: #FFF8E5;
        border: 1.5px solid var(--ink);
        border-radius: 999px;
        box-shadow: 1.5px 1.5px 0 var(--ink);
        white-space: nowrap;
        line-height: 1.3;
    }
    /* 난이도 별 색조 — 쉬움(sage) / 보통(mustard) / 도전(red) */
    .course-badge--diff-1 { background: #E8F0DC; }
    .course-badge--diff-2 { background: #FFE9A6; }
    .course-badge--diff-3 { background: #FBD2C5; }
    .course-badge .star-on  { color: var(--red-deep); letter-spacing: -1px; }
    .course-badge .star-off { color: rgba(58,42,31,0.25); letter-spacing: -1px; }
    .area-intro {
        font-family: var(--font-serif);
        font-size: 12.5px;
        color: var(--ink-soft);
        margin: 4px 0 8px 0;
        padding-left: 4px;
        font-style: italic;
    }
    @media (max-width: 720px) {
        .course-preview {
            flex-direction: column;
            text-align: center;
            align-items: center;  /* D7 — 명시적 중앙 정렬 (좌측 쏠림 픽스) */
        }
        .course-preview-thumb {
            flex: 0 0 auto;
            width: 80%;
            max-width: 260px;
            margin: 0 auto;       /* 박스 중앙 */
        }
        .course-preview-text {
            align-items: center;
            width: 100%;
        }
        .course-progress-mini { flex: 0 0 44px; }
        .course-badges { justify-content: center; }
    }
    /* 좁은 화면 — badge 가로 nowrap 깨고 폰트 살짝 축소 */
    @media (max-width: 420px) {
        .course-badge {
            white-space: normal;
            font-size: 11px;
            padding: 3px 8px;
            line-height: 1.25;
        }
        .course-preview-name { font-size: 14px !important; }
        .course-preview-meta { font-size: 11.5px !important; }
    }
    .course-progress b { color: var(--red-deep); }
    /* 진행 단계 점(dot) 시리즈 — ●●●○○○○ 식 시각화 */
    .course-progress-bar {
        display: flex; gap: 6px; align-items: center;
        margin-top: 8px;
        flex-wrap: wrap;
    }
    .course-progress-step {
        flex: 1 1 12px; min-width: 12px;
        height: 10px;
        border-radius: 6px;
        border: 1.5px solid var(--ink);
        background: #FFFCEF;
        transition: all 0.2s;
    }
    .course-progress-step.done {
        background: #2E6418;
        box-shadow: inset 0 0 0 1.5px rgba(255,255,255,0.25);
    }
    .course-progress-step.current {
        background: var(--mustard);
        animation: step-pulse 1.4s ease-in-out infinite;
        box-shadow: 0 0 0 2px rgba(219, 184, 113, 0.35);
    }
    @keyframes step-pulse {
        0%, 100% { transform: scale(1); }
        50% { transform: scale(1.15); }
    }
    .course-progress-meter {
        display: inline-flex; gap: 6px; align-items: baseline;
        margin-left: 6px;
        font-family: var(--font-serif);
        font-size: 15px;
        color: var(--red-deep);
    }

    /* ── 힌트 버튼 — 답안 stamp 보다 BEFORE 정의 (cascade 순서 중요)
     * answer-stamp 가 hint-reset 보다 뒤(아래)에 와야 답안 버튼이 stamp 유지
     */
    [data-testid="stMarkdown"]:has(.quest-hint-zone) ~ [data-testid="stButton"] button {
        width: 100% !important;
        background: linear-gradient(135deg, #FFFBE6 0%, #FFF1B0 100%) !important;
        border: 2px dashed #C97064 !important;
        border-radius: 14px !important;
        padding: 11px 16px !important;
        margin: 4px 0 8px 0 !important;
        color: #6A1F18 !important;
        font-family: var(--font-serif) !important;
        font-size: 13.5px !important;
        font-weight: 700 !important;
        box-shadow: 2px 2px 0 #C97064 !important;
        transition: all 0.12s ease-out !important;
        white-space: normal !important;
        min-height: 44px !important;
    }
    [data-testid="stMarkdown"]:has(.quest-hint-zone) ~ [data-testid="stButton"] button:hover {
        background: linear-gradient(135deg, #FFE9A6 0%, #FFD55A 100%) !important;
        border-style: solid !important;
        transform: translate(-1px, -1px) !important;
        box-shadow: 3px 3px 0 #6A1F18 !important;
    }
    [data-testid="stMarkdown"]:has(.quest-hint-zone) ~ [data-testid="stButton"] button:active {
        transform: translate(2px, 2px) !important;
        box-shadow: 0 0 0 #C97064 !important;
    }
    /* hint-end 이후 stButton: hint 스타일 reset (답안 stamp 가 곧 덮어쓸 것) */
    [data-testid="stMarkdown"]:has(.quest-hint-end) ~ [data-testid="stButton"] button {
        background: revert !important;
        border: revert !important;
        border-radius: revert !important;
        padding: revert !important;
        color: revert !important;
        font-size: revert !important;
        font-weight: revert !important;
        box-shadow: revert !important;
        min-height: revert !important;
    }

    /* ── 4지선다 답안 — Streamlit 기본 버튼을 도장(스탬프) 카드로 ──
     * Streamlit DOM:
     *   stVerticalBlock > stMarkdown(quest-opts-zone 안) > div > div.quest-opts-zone
     *   stVerticalBlock > stButton  ← SIBLING of stMarkdown, NOT quest-opts-zone
     * 따라서 .quest-opts-zone ~ [stButton] 은 형제 매칭 실패. 대신 `:has()` 로
     * quest-opts-zone 을 가진 stMarkdown 자체를 잡고, 그 형제 stButton 들을 타깃.
     * (Chrome 105+/Safari 15.4+/Firefox 121+ 지원)
     */
    [data-testid="stMarkdown"]:has(.quest-opts-zone) ~ [data-testid="stButton"] button {
        width: 100% !important;
        text-align: left !important;
        padding: 14px 18px !important;
        margin-bottom: 6px !important;
        background: linear-gradient(135deg, #FFFDF6 0%, #FFF7E2 100%) !important;
        border: 2.5px solid var(--ink) !important;
        border-radius: 14px !important;
        box-shadow: 3px 3px 0 var(--ink) !important;
        color: var(--ink) !important;
        font-family: var(--font-serif) !important;
        font-size: 15.5px !important;
        font-weight: 500 !important;
        line-height: 1.55 !important;
        transition: transform 0.12s, box-shadow 0.12s, background 0.12s !important;
        white-space: normal !important;
        min-height: 50px;
        word-break: keep-all !important;
        animation: opt-fade-up 0.4s ease-out backwards;
    }
    [data-testid="stMarkdown"]:has(.quest-opts-zone) ~ [data-testid="stButton"] button:hover {
        transform: translate(-2px, -2px) rotate(-0.4deg);
        box-shadow: 5px 5px 0 var(--ink) !important;
        background: linear-gradient(135deg, #FFF7DA 0%, #FFE9A6 100%) !important;
        border-color: var(--red-deep) !important;
        animation: opt-wiggle 0.5s ease-in-out;
    }
    @keyframes opt-wiggle {
        0%, 100% { transform: translate(-2px, -2px) rotate(-0.4deg); }
        25% { transform: translate(-3px, -2px) rotate(0.6deg); }
        75% { transform: translate(-1px, -3px) rotate(-0.8deg); }
    }
    [data-testid="stMarkdown"]:has(.quest-opts-zone) ~ [data-testid="stButton"] button:active {
        transform: translate(3px, 3px) !important;
        box-shadow: 0 0 0 var(--ink) !important;
        background: linear-gradient(135deg, #FFE7A0 0%, #FFD55A 100%) !important;
        transition: all 0.05s ease-out !important;
    }
    @keyframes opt-fade-up {
        0% { opacity: 0; transform: translateY(8px); }
        100% { opacity: 1; transform: translateY(0); }
    }
    /* zone-end 마커가 있는 stMarkdown 형제 이후 stButton 은 stamp 리셋 */
    [data-testid="stMarkdown"]:has(.quest-opts-end) ~ [data-testid="stButton"] button {
        text-align: center !important;
        padding: revert !important;
        background: revert !important;
        border: revert !important;
        border-radius: revert !important;
        box-shadow: revert !important;
        font-size: revert !important;
        font-weight: revert !important;
        min-height: revert !important;
        animation: none !important;
    }

    /* ── 정답 시 컨페티 (master/companion 칭호 화면용) ── */
    .quest-ending.celebration {
        position: relative;
        overflow: visible;
    }
    .quest-ending.celebration::before,
    .quest-ending.celebration::after {
        content: '🎉 ✨ 🎊 🌟 ✦ 🎉 ✨ 🎊 🌟 ✦';
        position: absolute;
        left: 0; right: 0;
        text-align: center;
        font-size: 22px;
        letter-spacing: 18px;
        animation: confetti-drift 4s ease-in-out infinite;
        pointer-events: none;
    }
    .quest-ending.celebration::before {
        top: -28px;
        animation-delay: 0s;
    }
    .quest-ending.celebration::after {
        bottom: -28px;
        animation-delay: 1.5s;
        font-size: 18px;
    }
    @keyframes confetti-drift {
        0%, 100% { opacity: 0.5; transform: translateY(0); }
        50% { opacity: 0.9; transform: translateY(-4px); }
    }

    /* 힌트 영역 — 태그(사용함/잠금) */
    .hint-tag {
        font-family: var(--font-serif);
        font-size: 13.5px;
        padding: 11px 16px;
        border-radius: 14px;
        border: 2px dashed var(--ink-soft);
        text-align: center;
        margin: 4px 0 8px 0;
        font-weight: 600;
    }
    .hint-used-tag {
        background: #DDF0CB;
        color: #2E6418;
        border-color: #2E6418;
        border-style: solid;
    }
    .hint-locked-tag {
        background: #F0EDE6;
        color: var(--ink-soft);
        opacity: 0.85;
    }
    /* (힌트 버튼 :has() 스타일은 cascade 순서상 답안 stamp 보다 위에 정의 —
     * 본 파일에서는 .quest-opts-zone 답안 stamp 규칙 BEFORE 에 위치) */

    /* 힌트로 제외된 선지 */
    .opt-eliminated {
        padding: 12px 16px;
        margin: 4px 0;
        border-radius: 14px;
        border: 2px dashed #BFBAB1;
        background: #F4F2EE;
        color: #9A958C;
        font-family: var(--font-serif);
        font-size: 14px;
        text-decoration: line-through;
    }
    .opt-eliminated small {
        text-decoration: none;
        font-size: 11.5px;
        opacity: 0.7;
        margin-left: 6px;
    }

    /* 선지별 코멘트 (오답 비교형) */
    .opt-notes-block {
        background: #FBF7F2;
        border: 2px solid var(--ink);
        border-radius: 14px;
        padding: 12px 14px;
        margin-bottom: 14px;
        font-family: var(--font-serif);
    }
    .opt-note-row {
        display: flex; gap: 10px; align-items: flex-start;
        padding: 8px 0;
        border-bottom: 1px dashed rgba(58,42,31,0.18);
    }
    .opt-note-row:last-child { border-bottom: none; }
    .opt-note-mark {
        flex: 0 0 22px; height: 22px; line-height: 20px;
        text-align: center;
        background: #FFFCF0;
        border: 1.5px solid var(--ink);
        border-radius: 5px;
        font-size: 13px;
    }
    .opt-note-row b { color: var(--ink); font-size: 13.5px; }
    .opt-note-row small {
        font-size: 12.5px; line-height: 1.5; color: var(--ink-soft);
    }
    .opt-note-row.note-correct .opt-note-mark {
        background: #DDF0CB; border-color: #2E6418;
    }
    .opt-note-row.note-correct b { color: #2E6418; }

    /* 엔딩 화면 */
    .quest-ending {
        display: flex; gap: 22px; align-items: center;
        background: #FFF7DA;
        border: 3px solid var(--ink);
        border-radius: 22px;
        padding: 24px 28px;
        margin: 12px 0 18px 0;
        box-shadow: 5px 5px 0 var(--ink);
    }
    .quest-ending .ending-char {
        flex: 0 0 150px;
        animation: float-y 4s ease-in-out infinite;
    }
    /* tier 전용 일러스트는 부드러운 그림자로 강조 */
    .quest-ending .ending-char img {
        max-width: 100%; height: auto;
        filter: drop-shadow(0 4px 6px rgba(58, 42, 31, 0.15));
    }
    .quest-ending .ending-text { flex: 1; min-width: 0; }
    .quest-ending .ending-text h3 {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 24px; color: var(--ink);
        word-break: keep-all;
    }
    .quest-ending .ending-score {
        margin: 8px 0 4px 0;
        font-family: var(--font-serif);
        font-size: 16px; color: var(--ink);
    }
    .quest-ending .ending-tier {
        margin: 6px 0 0 0;
        font-family: var(--font-serif);
        font-size: 22px; color: var(--red-deep);
    }
    .quest-ending .ending-meta {
        display: flex; flex-wrap: wrap; gap: 6px;
        margin-top: 10px;
    }
    .quest-ending .end-pill {
        display: inline-flex; align-items: center;
        background: #FFF7DA;
        border: 1.5px dashed var(--ink);
        border-radius: 999px;
        padding: 3px 12px;
        font-family: var(--font-serif);
        font-size: 12.5px;
        color: var(--ink);
        max-width: 100%;             /* 코스명 긴 pill 도 부모 폭 안에서 */
        word-break: keep-all;
        line-height: 1.3;
    }
    @media (max-width: 720px) {
        .quest-ending { flex-direction: column; text-align: center;
                        padding: 22px 18px; gap: 14px; }
        .quest-ending .ending-meta { justify-content: center; }
        .quest-ending .ending-text h3 { font-size: 20px; }
        .quest-ending .ending-tier { font-size: 18px; }
    }
    @media (max-width: 420px) {
        .quest-ending .end-pill { font-size: 11.5px; padding: 3px 10px; }
        .quest-ending .ending-text h3 { font-size: 18px; }
        .quest-ending .ending-score { font-size: 14px; }
    }
    /* share text st.code 블록 — 모바일에서도 가로 스크롤·줄바꿈 안전 */
    [data-testid="stCodeBlock"] pre {
        white-space: pre-wrap !important;
        word-break: break-word !important;
        overflow-wrap: anywhere !important;
        font-size: 12px !important;
    }

    /* ── 다음 추천 코스 카드 — 완주 후 engagement loop (P1-3) ── */
    .next-course-rec {
        margin: 20px 0 8px 0;
        padding: 16px 18px;
        background:
          linear-gradient(135deg, #FFF8E5 0%, #FFE9A6 100%);
        border: 2.5px solid var(--ink);
        border-radius: 18px;
        box-shadow: 4px 4px 0 var(--ink);
        animation: next-rec-slide-in 0.6s 0.3s both cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    @keyframes next-rec-slide-in {
        from { opacity: 0; transform: translateY(12px); }
        to   { opacity: 1; transform: translateY(0); }
    }
    .next-course-rec-hook {
        font-family: var(--font-serif);
        font-size: 16px;
        color: var(--red-deep);
        margin: 0 0 10px 0;
        letter-spacing: 0.3px;
    }
    .next-course-rec-body {
        display: flex;
        gap: 14px;
        align-items: center;
        min-width: 0;     /* flex children overflow 방지 */
    }
    .next-course-rec-thumb {
        flex: 0 0 110px;
        border: 2px solid var(--ink);
        border-radius: 12px;
        box-shadow: 2px 2px 0 var(--ink);
        overflow: hidden;
        background: #FFFCEF;
    }
    .next-course-rec-thumb img {
        display: block; width: 100%; height: auto;
    }
    .next-course-rec-info { flex: 1; min-width: 0; }
    .next-course-rec-name {
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo',
                     'Malgun Gothic', sans-serif;
        font-size: 15px;
        font-weight: 700;
        color: var(--ink);
        margin: 0 0 4px 0;
        line-height: 1.35;
        word-break: keep-all;
        overflow-wrap: anywhere;
    }
    .next-course-rec-area {
        font-family: var(--font-serif);
        font-size: 12.5px;
        color: var(--ink-soft);
        margin: 0 0 6px 0;
        word-break: keep-all;
    }
    @media (max-width: 560px) {
        .next-course-rec-body { flex-direction: column; align-items: stretch; }
        .next-course-rec-thumb { flex: 0 0 auto; max-width: 240px;
                                 margin: 0 auto; }
        .next-course-rec-info { text-align: center; }
        .next-course-rec-info .course-badges { justify-content: center; }
    }
    @media (max-width: 420px) {
        .next-course-rec { padding: 14px 14px; }
        .next-course-rec-hook { font-size: 14.5px; }
        .next-course-rec-name { font-size: 14px; }
    }

    /* ── 검색 0건 / 사료 못 찾음 — 따뜻한 empty 카드 (A4) ── */
    .empty-result-card {
        display: flex; gap: 18px; align-items: center;
        margin: 14px 0;
        padding: 22px 24px;
        background: #FBF7F2;
        border: 2.5px dashed var(--ink-soft);
        border-radius: 18px;
        text-align: left;
    }
    .empty-result-char {
        flex: 0 0 140px;
        animation: float-y 4s ease-in-out infinite;
    }
    .empty-result-char img { max-width: 100%; height: auto; }
    .empty-result-text { flex: 1; min-width: 0; }
    .empty-result-text p {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 15px;
        color: var(--ink);
        line-height: 1.55;
        word-break: keep-all;
    }
    @media (max-width: 560px) {
        .empty-result-card { flex-direction: column; text-align: center; padding: 18px; }
        .empty-result-char { flex: 0 0 auto; max-width: 140px; }
    }
    @media (max-width: 420px) {
        .empty-result-text p { font-size: 14px; }
    }

    /* ── 마일스톤 축하 카드 — 50/100/132 사료 도달 (A3) ── */
    .milestone-card {
        display: flex; gap: 18px; align-items: center;
        margin: 18px 0;
        padding: 18px 22px;
        background:
          linear-gradient(135deg, #FFE9A6 0%, #FFD55A 100%);
        border: 3px solid var(--ink);
        border-radius: 20px;
        box-shadow: 5px 5px 0 var(--ink);
        position: relative;
        overflow: hidden;
        animation: milestone-pop 0.7s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    @keyframes milestone-pop {
        0%   { opacity: 0; transform: scale(0.85) translateY(8px); }
        60%  { opacity: 1; transform: scale(1.04); }
        100% { transform: scale(1); }
    }
    /* 컨페티 점 — 카드 안에서 흩날림 */
    .milestone-card::before,
    .milestone-card::after {
        content: "✨";
        position: absolute;
        font-size: 22px;
        opacity: 0.55;
        animation: ms-twinkle 2.2s ease-in-out infinite;
    }
    .milestone-card::before { top: 8px; left: 12px; }
    .milestone-card::after  { bottom: 8px; right: 14px; animation-delay: 1.1s; }
    @keyframes ms-twinkle {
        0%, 100% { opacity: 0.3; transform: scale(0.85) rotate(0deg); }
        50%      { opacity: 0.8; transform: scale(1.15) rotate(15deg); }
    }
    .milestone-char {
        flex: 0 0 130px;
        position: relative;
        z-index: 1;
    }
    .milestone-char img {
        max-width: 100%; height: auto;
        filter: drop-shadow(0 4px 6px rgba(58,42,31,0.18));
    }
    .ms-bounce { animation: ms-bounce 1.4s ease-in-out infinite; display: block; }
    @keyframes ms-bounce {
        0%, 100% { transform: translateY(0); }
        50%      { transform: translateY(-5px); }
    }
    .milestone-body { flex: 1; min-width: 0; z-index: 1; }
    .milestone-title {
        margin: 0 0 6px 0;
        font-family: var(--font-serif);
        font-size: 22px;
        color: var(--red-deep);
        letter-spacing: 0.3px;
        word-break: keep-all;
    }
    .milestone-desc {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 14.5px;
        color: var(--ink);
        line-height: 1.5;
        word-break: keep-all;
    }
    @media (max-width: 560px) {
        .milestone-card { flex-direction: column; text-align: center; padding: 16px; }
        .milestone-char { flex: 0 0 auto; }
    }
    @media (max-width: 420px) {
        .milestone-title { font-size: 18px; }
        .milestone-desc { font-size: 13px; }
    }

    /* ── 📚 사료 인덱스 (S1) ────────────────────────────── */
    .sources-header {
        display: flex; gap: 18px; align-items: center;
        margin: 12px 0 18px 0;
        padding: 18px 22px;
        background: linear-gradient(135deg, #FBF7F2 0%, #F2EBD9 100%);
        border: 3px solid var(--ink);
        border-radius: 22px;
        box-shadow: 5px 5px 0 var(--ink);
    }
    .sources-char {
        flex: 0 0 110px;
        animation: float-y 4s ease-in-out infinite;
    }
    .sources-char img { max-width: 100%; height: auto; }
    .sources-head-text { flex: 1; min-width: 0; }
    .sources-head-text h3 {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 22px;
        color: var(--red-deep);
        letter-spacing: 0.4px;
        word-break: keep-all;
    }
    .sources-head-text p {
        margin: 6px 0 0 0;
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: var(--ink);
    }
    .sources-head-text b { color: var(--red-deep); font-weight: 700; }
    .sources-group-h {
        margin: 22px 0 10px 0 !important;
        padding-bottom: 6px;
        border-bottom: 2px solid var(--ink);
        font-family: var(--font-serif) !important;
        font-size: 18px !important;
        color: var(--ink) !important;
        letter-spacing: 0.4px;
    }
    .sources-group-h small {
        font-family: 'Noto Sans KR', sans-serif !important;
        font-size: 12px !important;
        color: var(--ink-soft) !important;
        font-weight: 400;
        margin-left: 4px;
    }
    .src-idx-card {
        background: #FFFCEF;
        border: 2px solid var(--ink);
        border-radius: 12px;
        padding: 12px 14px;
        margin-bottom: 10px;
        box-shadow: 2px 2px 0 var(--ink);
    }
    .src-idx-id {
        font-family: 'Courier New', monospace;
        font-size: 10px;
        color: var(--ink-soft);
        background: rgba(58,42,31,0.06);
        display: inline-block;
        padding: 1px 6px;
        border-radius: 3px;
        margin-bottom: 6px;
    }
    .src-idx-title {
        margin: 0 0 6px 0 !important;
        font-family: var(--font-serif) !important;
        font-size: 15px !important;
        color: var(--ink) !important;
        line-height: 1.35 !important;
        font-weight: 700;
        word-break: keep-all;
    }
    .src-idx-meta {
        font-family: var(--font-serif);
        font-size: 12px;
        color: var(--ink-soft);
        margin-bottom: 4px;
    }
    .src-idx-source {
        font-family: var(--font-serif);
        font-size: 11.5px;
        color: var(--ink-soft);
        margin-bottom: 8px;
        word-break: keep-all;
    }
    .src-idx-details summary {
        font-family: var(--font-serif);
        font-size: 12.5px;
        color: var(--ink);
        cursor: pointer;
        list-style: none;
        padding: 4px 0;
    }
    .src-idx-details summary::before { content: "📖 "; }
    .src-idx-details[open] summary::before { content: "📂 "; }
    .src-idx-details a {
        color: var(--red-deep);
        text-decoration: none;
        font-weight: 600;
    }
    .src-idx-details a:hover { text-decoration: underline; }
    @media (max-width: 560px) {
        .sources-header { flex-direction: column; text-align: center; padding: 16px; }
        .sources-char { flex: 0 0 auto; }
    }

    /* ── 🏆 리더보드 (R2) ──────────────────────────────── */
    .leaderboard-header {
        display: flex; gap: 18px; align-items: center;
        margin: 12px 0 18px 0;
        padding: 18px 22px;
        background:
          linear-gradient(135deg, #FFE9A6 0%, #FFD55A 100%);
        border: 3px solid var(--ink);
        border-radius: 22px;
        box-shadow: 5px 5px 0 var(--ink);
    }
    .lb-char {
        flex: 0 0 110px;
        animation: float-y 4s ease-in-out infinite;
    }
    .lb-char img { max-width: 100%; height: auto; }
    .lb-head-text { flex: 1; min-width: 0; }
    .lb-head-text h3 {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 22px;
        color: var(--red-deep);
        letter-spacing: 0.4px;
        word-break: keep-all;
    }
    .lb-head-text p {
        margin: 6px 0 0 0;
        font-family: var(--font-serif);
        font-size: 13px;
        color: var(--ink);
    }
    .leaderboard-list {
        margin: 12px 0 14px 0;
        display: flex; flex-direction: column; gap: 6px;
    }
    .lb-row {
        display: grid;
        grid-template-columns: 48px 1fr auto auto;
        gap: 12px;
        align-items: center;
        padding: 10px 14px;
        background: #FFFCEF;
        border: 2px solid var(--ink);
        border-radius: 14px;
        box-shadow: 2px 2px 0 var(--ink);
        font-family: var(--font-serif);
        color: var(--ink);
        transition: transform 0.1s;
    }
    .lb-row:hover { transform: translate(-1px, -1px); box-shadow: 3px 3px 0 var(--ink); }
    .lb-row-me {
        background: linear-gradient(135deg, #FFF8E5 0%, #FFE9A6 100%);
        border-color: var(--red-deep);
        box-shadow: 3px 3px 0 var(--red-deep);
    }
    .lb-rank {
        font-size: 22px;
        text-align: center;
        line-height: 1;
        font-weight: 700;
        color: var(--ink-soft);
        font-family: var(--font-serif);
    }
    .lb-rank-top { font-size: 26px; color: var(--red-deep); }
    .lb-name {
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif;
        font-size: 15px;
        font-weight: 700;
        color: var(--ink);
        word-break: keep-all;
        overflow-wrap: anywhere;
    }
    .lb-you {
        font-family: var(--font-sans);
        font-size: 13px;
        color: var(--red-deep);
        margin-left: 4px;
        font-weight: 500;
    }
    .lb-value {
        font-family: var(--font-serif);
        font-size: 22px;
        color: var(--red-deep);
        line-height: 1;
        white-space: nowrap;
    }
    .lb-extra {
        font-size: 11.5px;
        color: var(--ink-soft);
        white-space: nowrap;
    }
    .lb-chase-msg {
        margin: 16px 0 8px 0;
        padding: 14px 18px;
        background: #FFF7DA;
        border: 2.5px dashed var(--red-deep);
        border-radius: 14px;
        font-family: var(--font-serif);
        font-size: 14.5px;
        color: var(--ink);
        text-align: center;
        line-height: 1.5;
        animation: chase-glow 2s ease-in-out infinite alternate;
    }
    .lb-chase-msg b { color: var(--red-deep); font-weight: 700; }
    .lb-chase-first {
        background: linear-gradient(135deg, #FFE9A6 0%, #FFD55A 100%);
        border-color: var(--ink);
    }
    @keyframes chase-glow {
        from { box-shadow: 0 0 0 rgba(168,85,74,0); }
        to   { box-shadow: 0 0 16px rgba(168,85,74,0.18); }
    }
    @media (max-width: 560px) {
        .leaderboard-header { flex-direction: column; text-align: center; padding: 16px; }
        .lb-row { grid-template-columns: 40px 1fr auto; gap: 8px; padding: 10px 12px; }
        .lb-extra { display: none; }  /* 모바일은 보조 지표 숨김 */
        .lb-value { font-size: 18px; }
        .lb-rank { font-size: 18px; }
        .lb-rank-top { font-size: 22px; }
    }
    @media (max-width: 420px) {
        .lb-name { font-size: 13.5px; }
        .lb-chase-msg { font-size: 13px; padding: 12px 14px; }
    }

    /* ── 닉네임 입장 화면 (N2) ─────────────────────────── */
    .profile-picker {
        max-width: 560px;
        margin: 24px auto 8px auto;
        text-align: center;
    }
    .profile-picker-card {
        padding: 28px 24px 20px 24px;
        background:
          linear-gradient(135deg, #FFF8E5 0%, #F2EBD9 100%);
        border: 3px solid var(--ink);
        border-radius: 22px;
        box-shadow: 5px 5px 0 var(--ink);
        animation: profile-card-in 0.55s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    @keyframes profile-card-in {
        from { opacity: 0; transform: translateY(-10px) scale(0.97); }
        to   { opacity: 1; transform: translateY(0) scale(1); }
    }
    .profile-picker-char {
        margin-bottom: 12px;
        animation: float-y 4s ease-in-out infinite;
    }
    .profile-picker-card h2 {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 26px;
        color: var(--red-deep);
        letter-spacing: 0.5px;
    }
    .profile-picker-sub {
        margin: 8px 0 0 0;
        font-family: var(--font-serif);
        font-size: 14.5px;
        color: var(--ink);
    }
    /* R3 — 1위 chip (닉네임 화면 상단) */
    .profile-leader-chip {
        max-width: 560px;
        margin: 14px auto 4px auto;
        padding: 10px 18px;
        background: linear-gradient(135deg, #FFE9A6 0%, #FFD55A 100%);
        border: 2px solid var(--ink);
        border-radius: 999px;
        box-shadow: 2px 2px 0 var(--ink);
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: var(--ink);
        text-align: center;
        line-height: 1.4;
    }
    .profile-leader-chip b { color: var(--red-deep); font-weight: 700; }
    @media (max-width: 420px) {
        .profile-leader-chip { font-size: 12.5px; padding: 8px 12px; }
    }
    .profile-existing-h {
        max-width: 560px;
        margin: 22px auto 8px auto !important;
        padding-bottom: 6px;
        border-bottom: 1.5px dashed var(--ink-soft);
        font-family: var(--font-serif) !important;
        font-size: 15px !important;
        color: var(--ink) !important;
    }
    /* 마이그레이션 안내 카드 */
    .profile-migrate-card {
        max-width: 560px;
        margin: 14px auto 6px auto;
        padding: 12px 16px;
        background: #FFF7DA;
        border: 1.5px dashed var(--ink-soft);
        border-radius: 12px;
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: var(--ink);
        text-align: center;
        line-height: 1.5;
    }
    /* 톱바 프로파일 chip (N3) */
    .profile-chip {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 10px;
        background: #FFF8E5;
        border: 1.5px solid var(--ink);
        border-radius: 999px;
        box-shadow: 1.5px 1.5px 0 var(--ink);
        font-family: var(--font-serif);
        font-size: 12.5px;
        font-weight: 600;
        color: var(--ink);
        max-width: 100%;
        line-height: 1.3;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    @media (max-width: 420px) {
        .profile-picker-card h2 { font-size: 20px; }
        .profile-picker-sub { font-size: 13px; }
        .profile-existing-h { font-size: 13.5px !important; }
    }

    /* ── 이어서 하기 카드 — 미완료 코스 복구 (P4) ── */
    .resume-card {
        margin: 14px 0 8px 0;
        padding: 16px 18px;
        background:
          linear-gradient(135deg, #E8F4F0 0%, #C5DDD0 100%);
        border: 2.5px solid var(--ink);
        border-radius: 18px;
        box-shadow: 4px 4px 0 var(--ink);
        animation: resume-slide-in 0.5s cubic-bezier(0.34, 1.56, 0.64, 1);
    }
    @keyframes resume-slide-in {
        from { opacity: 0; transform: translateY(-10px); }
        to   { opacity: 1; transform: translateY(0); }
    }
    .resume-hook {
        font-family: var(--font-serif);
        font-size: 16px;
        color: #2E6418;
        margin: 0 0 10px 0;
        letter-spacing: 0.3px;
    }
    .resume-body {
        display: flex; gap: 14px; align-items: center; min-width: 0;
    }
    .resume-thumb {
        flex: 0 0 110px;
        border: 2px solid var(--ink);
        border-radius: 12px;
        box-shadow: 2px 2px 0 var(--ink);
        overflow: hidden;
        background: #FFFCEF;
    }
    .resume-thumb img { display: block; width: 100%; height: auto; }
    .resume-info { flex: 1; min-width: 0; }
    .resume-progress {
        font-family: var(--font-serif);
        font-size: 14px;
        color: var(--ink);
        margin: 0;
        line-height: 1.45;
        word-break: keep-all;
    }
    .resume-progress b { color: var(--red-deep); font-weight: 700; }
    @media (max-width: 560px) {
        .resume-body { flex-direction: column; align-items: stretch; }
        .resume-thumb { flex: 0 0 auto; max-width: 220px; margin: 0 auto; }
        .resume-info { text-align: center; }
    }
    @media (max-width: 420px) {
        .resume-card { padding: 14px 14px; }
        .resume-hook { font-size: 14.5px; }
        .resume-progress { font-size: 13px; }
    }

    /* ── 왜 사초 AI? 차별 가치 카드 ────────────────────────── */
    .why-card {
        background: #FBF7F2;
        border: 2.5px solid var(--ink);
        border-radius: 22px;
        padding: 18px 22px;
        margin: 18px 0 22px 0;
        box-shadow: 4px 4px 0 var(--ink);
    }
    .why-card .why-head {
        display: flex; align-items: baseline; gap: 12px;
        margin-bottom: 14px; flex-wrap: wrap;
        border-bottom: 1.5px dashed rgba(58,42,31,0.20);
        padding-bottom: 10px;
    }
    .why-card .why-title {
        font-family: var(--font-serif);
        font-size: 24px; color: var(--ink); letter-spacing: 0.5px;
    }
    .why-card .why-sub {
        font-family: var(--font-sans);
        font-size: 17px; color: var(--ink-soft);
    }
    .why-card .why-grid {
        display: grid;
        grid-template-columns: repeat(2, 1fr);
        gap: 12px;
    }
    .why-card .why-cell {
        display: flex; gap: 12px; align-items: flex-start;
        background: #FFFCF5;
        border: 1.5px dashed rgba(58,42,31,0.22);
        border-radius: 14px;
        padding: 12px 14px;
    }
    .why-card .why-num {
        flex: 0 0 28px; height: 28px; line-height: 26px;
        text-align: center;
        background: var(--mustard);
        border: 2px solid var(--ink);
        border-radius: 50%;
        font-family: var(--font-serif);
        font-weight: 700;
        box-shadow: 1.5px 1.5px 0 var(--ink);
    }
    .why-card .why-cell b {
        font-family: var(--font-serif);
        font-size: 14.5px;
        color: var(--red-deep);
    }
    .why-card .why-cell p {
        margin: 4px 0 0 0;
        font-size: 13.5px;
        line-height: 1.55;
        color: var(--ink);
    }
    @media (max-width: 720px) {
        .why-card .why-grid { grid-template-columns: 1fr; }
    }

    /* ── 추천 질문 카드 그리드 (캐릭터 + 버튼 묶음) ────────── */
    /* 모바일에서 추천 질문 column 강제 세로 스택 */
    @media (max-width: 720px) {
        .suggest-section ~ [data-testid="stHorizontalBlock"] {
            flex-direction: column !important;
            gap: 8px !important;
        }
        .suggest-section ~ [data-testid="stHorizontalBlock"] > div {
            width: 100% !important;
            flex: 1 1 100% !important;
            min-width: 100% !important;
        }
        /* 모바일에선 캐릭터 작게 */
        .suggest-section ~ [data-testid="stHorizontalBlock"] .suggest-char svg {
            width: 60px !important; height: 60px !important;
        }
    }
    .suggest-section h5 {
        font-family: var(--font-serif);
        font-size: 17px; margin: 8px 0 6px 0;
    }
    .suggest-char {
        text-align: center;
        margin-bottom: -6px;
        pointer-events: none;
        height: 70px; display: flex; align-items: flex-end; justify-content: center;
    }
    .suggest-char:nth-child(1) { animation: tilt-a 5s ease-in-out infinite; }
    .suggest-char:nth-child(2) { animation: tilt-b 5.5s ease-in-out infinite; }
    @keyframes tilt-a {
        0%, 100% { transform: rotate(-3deg); }
        50% { transform: rotate(3deg); }
    }
    @keyframes tilt-b {
        0%, 100% { transform: rotate(2deg) translateY(0); }
        50% { transform: rotate(-2deg) translateY(-3px); }
    }

    /* R3·D4 — stButton: 따뜻한 베이지 (베이지 BG 와 톤 통일, 흰색 느낌 제거) */
    .stButton > button {
        border-radius: var(--r-md) !important;
        border: var(--border-2) !important;
        background: var(--paper) !important;  /* #F2EBD9 따뜻한 베이지 */
        color: var(--ink) !important;
        font-family: var(--font-sans) !important;
        font-weight: 500 !important;
        font-size: 14px !important;
        box-shadow: var(--shadow-sm) !important;
        transition: border-color 0.15s, box-shadow 0.15s, background 0.15s !important;
        padding: 12px 18px !important;
        min-height: 48px !important;
        line-height: 1.4 !important;
        white-space: normal !important;
        letter-spacing: -0.1px !important;
    }
    .stButton > button:hover {
        border-color: rgba(58,42,31,0.40) !important;
        box-shadow: var(--shadow-md) !important;
        background: #EBE2CC !important;  /* 살짝 더 진한 호버 */
        transform: none !important;
    }
    .stButton > button:active {
        background: #DDD0B0 !important;
        box-shadow: var(--shadow-sm) !important;
    }
    /* Primary 버튼 — 단색 강조 (먹 검정) */
    .stButton > button[kind="primary"],
    .stButton > button[data-baseweb="button"][kind="primary"] {
        background: var(--ink) !important;
        color: var(--cream) !important;
        border: var(--border-strong) !important;
    }
    .stButton > button[kind="primary"]:hover {
        background: #2D2117 !important;
        box-shadow: var(--shadow-lg) !important;
    }
    .stDownloadButton > button {
        background: var(--ink) !important;
        color: var(--cream) !important;
        border: var(--border-strong) !important;
    }
    .stDownloadButton > button:hover {
        background: #2D2117 !important;
    }

    /* ── 채팅 메시지 풍선화 ──────────────────────────────── */
    [data-testid="stChatMessage"] {
        background: var(--cream);
        border: 2.5px solid var(--ink);
        border-radius: 22px;
        box-shadow: 3px 3px 0 var(--ink);
        padding: 14px 18px !important;
        margin: 0 0 18px 0 !important;
        font-family: var(--font-serif);
        font-size: 15.5px; line-height: 1.75;
    }
    /* 사용자 메시지 — 살짝 따뜻한 톤 */
    [data-testid="stChatMessage"]:has([data-testid="chatAvatarIcon-user"]) {
        background: #FFECDD;
    }
    [data-testid="stChatMessage"] img,
    [data-testid="stChatMessage"] [data-testid^="chatAvatarIcon"] {
        border: 2px solid var(--ink) !important;
        border-radius: 50% !important;
        background: var(--cream) !important;
        box-shadow: 2px 2px 0 var(--ink) !important;
    }

    /* ── 사실 확인 스티커 배지 ────────────────────────── */
    .badge-sticker {
        display: inline-flex; align-items: center; gap: 6px;
        padding: 4px 12px 4px 6px;
        border: 2px solid var(--ink);
        border-radius: 999px;
        font-family: var(--font-serif);
        font-weight: 700; font-size: 13.5px;
        box-shadow: 2px 2px 0 var(--ink);
        margin: 2px 0 8px 0;
        animation: pop-in 0.45s cubic-bezier(0.34, 1.56, 0.64, 1);
        transform-origin: left center;
    }
    .badge-sticker .badge-icon {
        display: inline-flex; align-items: center; justify-content: center;
        width: 22px; height: 22px;
        background: #FFF;
        border: 1.5px solid var(--ink);
        border-radius: 50%;
    }
    .badge-sticker .badge-icon svg { width: 16px; height: 16px; }
    @keyframes pop-in {
        0%   { transform: scale(0.3) rotate(-20deg); opacity: 0; }
        70%  { transform: scale(1.1) rotate(3deg); opacity: 1; }
        100% { transform: scale(1) rotate(0); opacity: 1; }
    }

    /* ── 사료 두루마리 카드 ──────────────────────────── */
    .evidence-card {
        background:
            repeating-linear-gradient(0deg,
                transparent 0, transparent 26px,
                rgba(201, 112, 100, 0.05) 26px, rgba(201, 112, 100, 0.05) 27px),
            linear-gradient(180deg, #FBF1D8 0%, #F0DDB0 100%);
        border: 2.5px solid var(--ink);
        border-radius: 14px;
        padding: 14px 18px;
        margin: 12px 0;
        box-shadow: 3px 3px 0 var(--mustard);
        position: relative;
        font-family: var(--font-serif);
        /* 등장 시 부드럽게 fade + 살짝 위에서 떨어짐 */
        animation: card-drop-in 0.5s ease-out backwards;
        transition: transform 0.18s ease-out, box-shadow 0.18s ease-out;
    }
    @keyframes card-drop-in {
        0% { opacity: 0; transform: translateY(-8px) scale(0.985); }
        100% { opacity: 1; transform: translateY(0) scale(1); }
    }
    /* hover lift — 두루마리가 책상에서 살짝 떠오르듯 */
    .evidence-card:hover {
        transform: translate(-2px, -3px);
        box-shadow: 5px 6px 0 var(--mustard),
                    0 8px 16px rgba(58,42,31,0.10);
    }
    .evidence-card::before, .evidence-card::after {
        content: '';
        position: absolute; top: -1px; bottom: -1px; width: 6px;
        background: repeating-linear-gradient(180deg,
            #5C4A38 0 8px, #2A1F18 8px 16px);
        border: 1px solid var(--ink);
    }
    .evidence-card::before { left: -8px; border-radius: 3px 0 0 3px; }
    .evidence-card::after  { right: -8px; border-radius: 0 3px 3px 0; }
    .evidence-card h4 {
        color: var(--red-deep);
        margin: 0 0 6px 0; font-size: 15.5px; font-weight: 700;
    }
    .evidence-card .meta {
        color: var(--ink-soft); font-size: 12.5px; margin-bottom: 8px;
        font-family: 'Noto Sans KR', sans-serif;
    }
    .evidence-card .body { font-size: 14.5px; line-height: 1.7; }
    .evidence-card a {
        color: var(--red-deep); text-decoration: none; font-weight: 700;
        border-bottom: 1.5px dotted var(--red-deep);
    }
    .evidence-card h4 code {
        background: rgba(58,42,31,0.08);
        padding: 1px 6px;
        border-radius: 5px;
        font-size: 12.5px;
        font-family: 'JetBrains Mono', 'Consolas', monospace;
        color: var(--ink-soft);
        margin-right: 4px;
    }
    /* 출처 검증 영역 — 본 솔루션의 핵심 차별점 */
    .evidence-card .verify-row {
        display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
        margin-top: 12px; padding-top: 10px;
        border-top: 1.5px dashed rgba(58,42,31,0.18);
    }
    .evidence-card .verify-btn {
        display: inline-flex; align-items: center;
        padding: 7px 14px;
        background: var(--mustard);
        color: var(--ink) !important;
        border: 2px solid var(--ink);
        border-radius: 10px;
        box-shadow: 2px 2px 0 var(--ink);
        font-family: var(--font-serif);
        font-weight: 700;
        font-size: 13.5px;
        text-decoration: none !important;
        transition: transform 0.08s;
    }
    .evidence-card .verify-btn:hover {
        background: #FFD55A;
        transform: translate(-1px, -1px);
        box-shadow: 3px 3px 0 var(--ink);
        border-bottom: 2px solid var(--ink) !important;
    }
    .evidence-card .verify-btn:active {
        transform: translate(1px, 1px);
        box-shadow: 1px 1px 0 var(--ink);
    }
    .evidence-card .source-authority {
        font-size: 12px;
        color: var(--ink-soft);
        font-family: 'Noto Sans KR', sans-serif;
    }
    /* 지도·사진 검색 링크 */
    .evidence-card .place-row {
        display: flex; gap: 8px; flex-wrap: wrap;
        margin-top: 10px;
    }
    .evidence-card .place-link {
        display: inline-block;
        padding: 5px 11px;
        background: #FFFCF0;
        color: var(--ink) !important;
        border: 1.5px solid var(--ink-soft);
        border-radius: 999px;
        font-family: var(--font-serif);
        font-size: 12.5px;
        font-weight: 600;
        text-decoration: none !important;
        border-bottom: 1.5px solid var(--ink-soft) !important;
        transition: background 0.12s;
    }
    .evidence-card .place-link:hover {
        background: #FFE7A0;
        border-color: var(--ink) !important;
    }
    /* 카카오맵 / 로드뷰 — 노란 강조 (Kakao 브랜드 컬러 톤) */
    .evidence-card .place-link.kakao-link {
        background: #FFE500;
        border-color: #3C2A1E !important;
        color: #3C2A1E !important;
    }
    .evidence-card .place-link.kakao-link:hover {
        background: #FFD200;
    }
    .evidence-card .place-link.roadview-link {
        background: #E8F0FE;
        border-color: #3A6FB8 !important;
        color: #1E3A6F !important;
    }
    .evidence-card .place-link.roadview-link:hover {
        background: #C4D8F5;
    }
    .evidence-card .license-tag {
        margin-top: 6px;
        font-size: 11.5px;
        color: #8a7560;
        font-family: 'Noto Sans KR', sans-serif;
    }
    /* 원문·라이선스 접기 — 정보 과부하 감소 */
    .evidence-card .evidence-details {
        margin: 8px 0 4px 0;
        background: #FBF7EC;
        border: 1px dashed rgba(58,42,31,0.20);
        border-radius: 8px;
        padding: 4px 12px;
        font-family: var(--font-serif);
    }
    .evidence-card .evidence-details summary {
        cursor: pointer;
        font-size: 12.5px;
        color: var(--ink-soft);
        padding: 4px 0;
        outline: none;
        list-style: none;
    }
    .evidence-card .evidence-details summary::-webkit-details-marker {
        display: none;
    }
    .evidence-card .evidence-details summary::before {
        content: '▸ ';
        display: inline-block;
        transition: transform 0.15s;
        color: var(--mustard);
        font-weight: 700;
    }
    .evidence-card .evidence-details[open] summary::before {
        transform: rotate(90deg);
    }
    .evidence-card .evidence-details summary:hover {
        color: var(--ink);
    }
    .evidence-card .evidence-details[open] {
        padding-bottom: 10px;
    }
    /* 공모전 특별제공 데이터셋 칩 (한복·국악·문양) */
    .evidence-card .dataset-chips {
        display: flex; flex-wrap: wrap; gap: 6px;
        margin: 6px 0 8px 0;
    }
    .evidence-card .dataset-chip {
        display: inline-block;
        padding: 3px 10px;
        font-family: var(--font-serif);
        font-size: 11.5px;
        font-weight: 700;
        color: #5C3A1F;
        background: linear-gradient(135deg, #FFE8C6, #FFD9A6);
        border: 1px solid #C78A4E;
        border-radius: 999px;
        letter-spacing: 0.2px;
        box-shadow: 0 1px 0 rgba(58,42,31,0.06);
    }
    .evidence-card .dataset-chip.nearby-chip {
        background: linear-gradient(135deg, #D4E8C9, #A8D894);
        border-color: #5A7A3B;
        color: #2E4A1A;
    }

    /* ── 응답 메타 (품삯 띠) ──────────────────────────── */
    .meta-row {
        display: inline-flex; gap: 14px; flex-wrap: wrap;
        font-family: var(--font-sans);
        font-size: 16px; color: var(--ink);
        background: #FFF7DA;
        border: 1.5px dashed var(--ink);
        border-radius: 999px;
        padding: 4px 14px; margin: 8px 0 0 0;
    }
    .meta-row b { color: var(--red-deep); font-weight: 700; }

    /* ── thinking ─────────────────────────────────── */
    .thinking {
        display: inline-flex; align-items: center; gap: 10px;
        font-family: var(--font-sans);
        font-size: 19px; color: var(--ink); opacity: 0.85;
        margin: 4px 0;
    }
    .thinking-char {
        animation: bounce-walk 0.6s ease-in-out infinite;
    }
    @keyframes bounce-walk {
        0%, 100% { transform: translateY(0) rotate(-2deg); }
        50% { transform: translateY(-3px) rotate(2deg); }
    }
    .thinking-dots::after {
        content: '…'; display: inline-block;
        animation: dot-pulse 1.4s infinite steps(4);
    }
    @keyframes dot-pulse {
        0%   { content: '.'; }
        25%  { content: '..'; }
        50%  { content: '…'; }
        75%  { content: '…—'; }
        100% { content: '.'; }
    }

    /* ── 푸터 — 부드러운 한 줄 ───────────────────────── */
    .footer-strip {
        display: inline-flex; align-items: center; gap: 12px;
        background: transparent;
        padding: 18px 6px 6px 6px;
        margin: 28px auto 0 auto;
        font-family: var(--font-sans);
    }
    .footer-strip .footer-char {
        flex: 0 0 44px;
        animation: bounce-walk 0.7s ease-in-out infinite;
        opacity: 0.85;
    }
    .footer-strip .footer-text {
        font-size: 19px; line-height: 1.4; color: var(--ink-soft);
        letter-spacing: 0.2px;
    }
    .footer-attrib {
        max-width: 880px;
        margin: 6px auto 18px auto;
        padding: 10px 14px;
        font-family: var(--font-serif);
        font-size: 11.5px;
        line-height: 1.7;
        color: rgba(58,42,31,0.75);
        background: rgba(255, 244, 222, 0.55);
        border: 1px dashed rgba(58,42,31,0.18);
        border-radius: 8px;
        text-align: left;
        /* details-style 접기 — 모바일에선 길어서 답답 */
        display: block;
    }
    .footer-attrib::before { display: none; }
    /* footer attribution 접기 wrapper — 모바일 부담 감소 */
    .footer-attrib-wrap {
        max-width: 880px;
        margin: 6px auto 18px auto;
        text-align: center;
    }
    .footer-attrib-summary {
        cursor: pointer;
        font-family: var(--font-sans);
        font-size: 13px;
        color: rgba(58,42,31,0.65);
        padding: 4px 10px;
        list-style: none;
        outline: none;
        display: inline-block;
    }
    .footer-attrib-summary::-webkit-details-marker { display: none; }
    .footer-attrib-summary::before {
        content: '▸ ';
        color: var(--mustard);
        font-weight: 700;
        transition: transform 0.15s;
        display: inline-block;
    }
    .footer-attrib-wrap[open] .footer-attrib-summary::before {
        transform: rotate(90deg);
    }
    .footer-attrib-summary:hover { color: var(--ink); }
    .footer-attrib-wrap[open] .footer-attrib {
        animation: fade-in-attrib 0.3s ease-out;
    }
    @keyframes fade-in-attrib {
        0% { opacity: 0; transform: translateY(-4px); }
        100% { opacity: 1; transform: translateY(0); }
    }

    /* ── 여백 데코 캐릭터 (좌·우) ───────────────────── */
    .deco-left, .deco-right {
        position: fixed;
        pointer-events: none;
        z-index: 1;
        opacity: 0.65;
    }
    .deco-left { left: 12px; bottom: 20px; }
    .deco-right { right: 12px; bottom: 80px; transform: scaleX(-1); }
    @media (max-width: 980px) {
        .deco-left, .deco-right { display: none; }
    }

    /* ── 채팅 input — 인라인 카드 스타일 (sticky 바닥 해제) ── */
    /* Streamlit이 기본으로 입력칸을 화면 하단에 고정시켜 푸터를 가립니다.
       static 으로 풀어 자연스럽게 흐름 안에 위치시킵니다. */
    [data-testid="stBottomBlockContainer"],
    [data-testid="stBottomBlock"] {
        position: static !important;
        background: transparent !important;
        padding: 0 !important;
        max-width: none !important;
    }
    [data-testid="stChatInput"] {
        margin: 18px 0 12px 0 !important;
        padding: 0 !important;
    }
    /* 입력 박스 외형 — 중립 회색 (베이지 카드와 시각적으로 구분) */
    [data-testid="stChatInput"] > div,
    [data-testid="stChatInputContainer"] {
        background: #ECEAE5 !important;
        border: 2px solid #BFBAB1 !important;
        border-radius: 18px !important;
        box-shadow: none !important;
        overflow: hidden;
    }
    /* 텍스트 영역 자체 */
    [data-testid="stChatInput"] textarea {
        background: transparent !important;
        border: none !important;
        outline: none !important;
        box-shadow: none !important;
        font-family: var(--font-serif) !important;
        font-size: 16px !important;
        color: var(--ink) !important;
        padding: 16px 20px !important;
        min-height: 56px !important;
        line-height: 1.6 !important;
    }
    [data-testid="stChatInput"] textarea::placeholder {
        color: var(--ink-soft) !important;
        opacity: 0.7;
        font-style: italic;
    }
    /* 보내기 버튼 (화살표) */
    [data-testid="stChatInput"] button {
        background: var(--mustard) !important;
        border: 2px solid var(--ink) !important;
        border-radius: 50% !important;
        box-shadow: 2px 2px 0 var(--ink) !important;
        color: var(--ink) !important;
        margin: 8px 8px 8px 0 !important;
        transition: transform 0.08s !important;
    }
    [data-testid="stChatInput"] button:hover {
        background: #FFD55A !important;
        transform: translate(-1px, -1px);
        box-shadow: 3px 3px 0 var(--ink) !important;
    }
    [data-testid="stChatInput"] button:active {
        transform: translate(1px, 1px);
        box-shadow: 1px 1px 0 var(--ink) !important;
    }
    [data-testid="stChatInput"] button svg {
        fill: var(--ink) !important;
        color: var(--ink) !important;
    }

    /* ─── 📜 사료 보관함 페이지 ─── */
    .collection-header {
        display: flex; align-items: center; gap: 16px;
        background: #FBF7F2;          /* 캐릭터 배경과 동일 */
        border: 2.5px solid var(--ink);
        border-radius: 22px;
        padding: 18px 22px;
        box-shadow: 4px 4px 0 var(--ink);
        margin: 6px 0 18px 0;
        position: relative;
    }
    .collection-char { flex: 0 0 70px; animation: wobble 5s ease-in-out infinite; }
    .collection-char-side {
        flex: 0 0 60px; opacity: 0.85;
        animation: peek-wobble 6s ease-in-out infinite;
    }
    .collection-head-text { flex: 1; }
    .collection-head-text h3 {
        margin: 0; font-size: 22px; font-weight: 700;
        font-family: var(--font-serif);
    }
    .collection-head-text p {
        margin: 4px 0 0 0;
        font-family: var(--font-sans);
        font-size: 19px; color: var(--ink-soft);
    }
    .collection-head-text b { color: var(--red-deep); font-weight: 700; }

    .collection-empty {
        position: relative;
        display: flex; gap: 18px; align-items: center;
        background:
          radial-gradient(circle at 20% 18%, rgba(217,180,116,0.10) 0%, transparent 38%),
          radial-gradient(circle at 82% 82%, rgba(201,112,100,0.08) 0%, transparent 42%),
          var(--cream);
        border: 2.5px dashed var(--ink);
        border-radius: 22px;
        padding: 32px 28px;
        margin: 12px 0 18px 0;
        text-align: left;
        overflow: hidden;
    }
    /* 빈 두루마리 3개 — 보관함이 '비어있음'을 시각화 (decorative ghost) */
    .collection-empty::before {
        content: '📜  📜  📜';
        position: absolute;
        top: 50%; right: -10px;
        transform: translateY(-50%) rotate(-8deg);
        font-size: 56px;
        letter-spacing: 8px;
        opacity: 0.10;
        pointer-events: none;
        line-height: 1;
    }
    .collection-empty-char {
        flex: 0 0 130px;
        animation: float-y 5s ease-in-out infinite;
        z-index: 1;
    }
    .collection-empty-text { flex: 1; z-index: 1; }
    .collection-empty-text h3 {
        margin: 0; font-family: var(--font-serif);
        font-size: 20px; color: var(--ink);
        letter-spacing: 0.3px;
    }
    .collection-empty-text p {
        margin: 6px 0 12px 0;
        font-family: var(--font-sans);
        font-size: 18px; color: var(--ink-soft);
    }
    /* 빈 보관함 — '어떻게 채우나' 3단계 미니 가이드 */
    .collection-empty-steps {
        display: flex; flex-wrap: wrap; gap: 6px;
        margin-top: 8px;
    }
    .collection-empty-step {
        display: inline-flex; align-items: center; gap: 4px;
        padding: 4px 11px;
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo',
                     'Malgun Gothic', sans-serif;
        font-size: 12px; font-weight: 600;
        color: var(--ink);
        background: #FFFCEF;
        border: 1.5px solid var(--ink);
        border-radius: 999px;
        box-shadow: 1.5px 1.5px 0 var(--ink);
        white-space: nowrap;
    }
    .collection-empty-step .step-n {
        display: inline-flex; align-items: center; justify-content: center;
        width: 17px; height: 17px;
        background: var(--red-deep); color: #FFFCEF;
        border-radius: 50%;
        font-size: 11px; font-weight: 700;
        margin-right: 2px;
    }

    @media (max-width: 720px) {
        .collection-header { flex-wrap: wrap; }
        .collection-char-side { display: none; }
        .collection-empty { flex-direction: column; text-align: center; padding: 24px 18px; }
        .collection-empty-steps { justify-content: center; }
        .collection-empty::before { display: none; }  /* 모바일은 답답 — 숨김 */
    }
    /* 좁은 화면 — empty step pill nowrap 풀기 + h3/p 폰트 살짝 축소 */
    @media (max-width: 420px) {
        .collection-empty-text h3 { font-size: 17px; }
        .collection-empty-text p { font-size: 15.5px; }
        .collection-empty-step {
            white-space: normal;
            font-size: 11px;
            padding: 4px 9px;
            line-height: 1.25;
        }
        .collection-empty-char { flex: 0 0 110px; }
    }

    /* ─── 🔐 비밀번호 게이트 (세련·귀엽게) ─── */
    /* 상단 브랜드 스트립 */
    .gate-brand {
        display: flex; justify-content: center; align-items: center;
        gap: 14px;
        padding: 8px 0 14px 0;
        margin-bottom: 12px;
    }
    .gate-brand-mark {
        animation: brand-bob 4s ease-in-out infinite;
    }
    @keyframes brand-bob {
        0%, 100% { transform: translateY(0) rotate(-2deg); }
        50% { transform: translateY(-3px) rotate(2deg); }
    }
    .gate-brand-text h1 {
        margin: 0;
        font-family: var(--font-serif);
        font-size: 32px;
        color: var(--ink);
        letter-spacing: 1px;
        line-height: 1.1;
    }
    .gate-brand-text p {
        margin: 4px 0 0 0;
        font-family: var(--font-sans);
        font-size: 17px;
        color: var(--ink-soft);
        opacity: 0.85;
    }

    /* 캐릭터 카드 반짝임 (sparkles) */
    .gate-sparkle {
        position: absolute;
        color: var(--mustard);
        text-shadow: 0 0 6px rgba(219, 184, 113, 0.6);
        pointer-events: none;
        opacity: 0;
        animation: gate-sparkle 3.5s ease-in-out infinite;
    }
    .gate-sparkle.s1 { top: 20%; left: 8%;  font-size: 18px; animation-delay: 0s; }
    .gate-sparkle.s2 { top: 60%; right: 10%; font-size: 14px; animation-delay: 1.2s; }
    .gate-sparkle.s3 { top: 80%; left: 18%; font-size: 16px; animation-delay: 2.4s; }
    @keyframes gate-sparkle {
        0%, 100% { opacity: 0; transform: scale(0.4) rotate(0deg); }
        50%      { opacity: 0.85; transform: scale(1) rotate(25deg); }
    }

    /* 대문 처마 (지붕) */
    .door-card .door-eaves {
        position: absolute;
        top: -16px; left: -10px; right: -10px;
        height: 12px;
        background: linear-gradient(180deg, #2A1F18 0%, #1A130E 100%);
        border-radius: 8px 8px 4px 4px;
        box-shadow: 0 3px 0 rgba(58,42,31,0.3);
    }

    /* 가치 카드 — icon 분리 셀, 그라데이션 */
    .gate-why-cell {
        display: flex; gap: 12px; align-items: flex-start;
        background: linear-gradient(135deg, #FFFCF5 0%, #FFF6E0 100%) !important;
        border: 1.5px dashed rgba(58,42,31,0.20) !important;
        border-radius: 14px;
        padding: 12px 14px !important;
        transition: transform 0.15s, box-shadow 0.15s;
    }
    .gate-why-cell:hover {
        transform: translateY(-2px);
        box-shadow: 0 4px 8px rgba(58,42,31,0.08);
        border-color: var(--mustard) !important;
    }
    .gate-why-cell .why-icon {
        flex: 0 0 36px; height: 36px;
        display: flex; align-items: center; justify-content: center;
        background: var(--mustard);
        border: 2px solid var(--ink);
        border-radius: 50%;
        font-size: 18px;
        box-shadow: 1.5px 1.5px 0 var(--ink);
    }
    .gate-why-cell .why-body { flex: 1; }
    .gate-why-cell .why-body b {
        font-family: var(--font-serif);
        font-size: 14.5px;
        color: var(--red-deep) !important;
    }
    .gate-why-cell .why-body p {
        margin: 4px 0 0 0;
        font-family: var(--font-serif);
        font-size: 12.5px;
        line-height: 1.55;
        color: var(--ink);
    }

    /* 오늘의 한 줄 인용 */
    .gate-quote {
        max-width: 720px;
        margin: 22px auto 8px auto;
        padding: 20px 28px 18px 28px;
        background: linear-gradient(135deg, #FFFCF5 0%, #F7F0E0 100%);
        border-left: 4px solid var(--mustard);
        border-radius: 4px 14px 14px 4px;
        box-shadow: 0 2px 6px rgba(58,42,31,0.05);
        position: relative;
    }
    .gate-quote-mark {
        position: absolute;
        top: -10px; left: 14px;
        font-family: var(--font-serif);
        font-size: 42px;
        color: var(--mustard);
        line-height: 1;
        text-shadow: 0 1px 0 #FFF, 0 2px 0 var(--ink);
    }
    .gate-quote-text {
        font-family: var(--font-serif);
        font-size: 16px;
        line-height: 1.6;
        color: var(--ink);
        font-style: italic;
    }
    .gate-quote-who {
        margin-top: 8px;
        font-family: var(--font-sans);
        font-size: 16px;
        color: var(--ink-soft);
        text-align: right;
    }
    /* 외국어 모드: 한국어 인용 아래 영문 한 줄 부제 */
    .gate-quote-gloss {
        margin-top: 6px;
        padding-top: 6px;
        border-top: 1px dashed rgba(140,106,60,0.30);
        font-family: var(--font-serif);
        font-size: 13px;
        line-height: 1.5;
        color: var(--ink-soft);
        font-style: italic;
    }

    .gate-wrap {
        padding: 12px 4px 40px 4px;
    }
    .gate-card {
        width: 100%;
        background: #FBF7F2;     /* 캐릭터 PNG 배경과 동일한 베이지 */
        border: 3px solid var(--ink);
        border-radius: 24px;
        padding: 22px 24px 20px 24px;
        box-shadow: 5px 5px 0 var(--ink);
        position: relative;
        overflow: visible;
        height: 100%;
    }
    /* ── 우측 대문 (한옥 솟을대문 풍) ── */
    .door-card {
        position: relative;
        background:
            repeating-linear-gradient(180deg,
                rgba(0,0,0,0.04) 0 22px,
                rgba(0,0,0,0.10) 22px 24px),
            linear-gradient(180deg, #C97064 0%, #A8554A 100%);
        border: 3px solid var(--ink);
        border-radius: 14px 14px 8px 8px;
        padding: 26px 22px 18px 22px;
        box-shadow: 5px 5px 0 var(--ink);
        height: 100%;
        min-height: 240px;
    }
    /* 대문 윗부분 처마 같은 띠 */
    .door-card::before {
        content: '';
        position: absolute; top: -8px; left: -3px; right: -3px;
        height: 10px;
        background: var(--ink);
        border-radius: 6px 6px 0 0;
    }
    /* 가운데 세로선 (양 문짝 경계) */
    .door-card::after {
        content: '';
        position: absolute; top: 18px; bottom: 12px;
        left: 50%; width: 2px;
        background: rgba(42,31,24,0.45);
        transform: translateX(-50%);
        pointer-events: none;
    }
    .door-card .door-knob {
        position: absolute; right: 16px; top: 56%;
        width: 14px; height: 14px; border-radius: 50%;
        background: var(--mustard);
        border: 2px solid var(--ink);
        box-shadow: 1px 1px 0 var(--ink);
    }
    .door-card .door-hinges {
        position: absolute; left: 8px; top: 22px; bottom: 22px;
        display: flex; flex-direction: column; justify-content: space-between;
    }
    .door-card .door-hinges span {
        display: block; width: 6px; height: 18px;
        background: var(--ink); border-radius: 2px;
    }
    .door-card .door-title {
        text-align: center;
        font-family: var(--font-serif);
        font-size: 22px; color: #FFF8E5;
        text-shadow: 1.5px 1.5px 0 var(--ink);
        margin-bottom: 4px;
    }
    .door-card .door-sub {
        text-align: center;
        font-family: var(--font-sans);
        font-size: 16px; color: #FFE9DD;
        margin-bottom: 14px;
    }
    .door-card .door-err {
        margin-top: 10px;
        background: rgba(255,255,255,0.92);
        border: 1.5px dashed var(--ink);
        border-radius: 10px;
        padding: 8px 12px;
        text-align: center;
        font-family: var(--font-serif);
        font-size: 13px;
        color: #8C2A18;
    }
    /* 대문 안 입력칸 — 종이 색으로 도드라지게 */
    .door-card [data-testid="stTextInput"] input {
        background: #FFFDF6 !important;
        border: 2px solid var(--ink) !important;
        border-radius: 10px !important;
        text-align: center !important;
        font-family: var(--font-serif) !important;
        letter-spacing: 3px;
        font-size: 16px !important;
        padding: 11px 14px !important;
        box-shadow: inset 0 2px 4px rgba(0,0,0,0.08) !important;
    }
    /* 대문 안 제출 버튼 */
    .door-card [data-testid="stFormSubmitButton"] button {
        width: 100%;
        margin-top: 6px;
        background: var(--mustard) !important;
        color: var(--ink) !important;
        border: 2px solid var(--ink) !important;
        border-radius: 10px !important;
        box-shadow: 2px 2px 0 var(--ink) !important;
        font-family: var(--font-serif) !important;
        font-weight: 700 !important;
    }
    .door-card [data-testid="stFormSubmitButton"] button:hover {
        background: #FFD55A !important;
        transform: translate(-1px, -1px);
        box-shadow: 3px 3px 0 var(--ink) !important;
    }
    .gate-card::after {
        content: ''; position: absolute; inset: 8px;
        border: 1.5px dashed rgba(42, 31, 24, 0.22);
        border-radius: 22px; pointer-events: none;
    }
    .gate-chars {
        display: flex; align-items: flex-end; justify-content: center;
        gap: 14px; margin-bottom: 10px;
    }
    .gate-chars .char-main {
        animation: float-y 4s ease-in-out infinite;
    }
    .gate-chars .char-lock {
        animation: lock-wiggle 3.5s ease-in-out infinite;
        margin-bottom: 22px;  /* 살짝 띄워서 사관 키와 맞춤 */
        transform-origin: center;
    }
    @keyframes lock-wiggle {
        0%, 100% { transform: rotate(-4deg) translateY(0); }
        50%      { transform: rotate(6deg) translateY(-3px); }
    }
    .gate-bubble {
        background: #FFF;
        border: 2.5px solid var(--ink);
        border-radius: 18px;
        padding: 14px 18px;
        font-family: var(--font-serif);
        font-size: 15.5px; line-height: 1.7;
        text-align: center; color: var(--ink);
        margin: 4px 4px 14px 4px;
        box-shadow: 2px 2px 0 var(--ink);
        position: relative;
    }
    .gate-bubble::before {
        content: '';
        position: absolute; left: 50%; top: -10px;
        transform: translateX(-50%);
        width: 0; height: 0;
        border-left: 10px solid transparent;
        border-right: 10px solid transparent;
        border-bottom: 12px solid var(--ink);
    }
    .gate-bubble::after {
        content: '';
        position: absolute; left: 50%; top: -7px;
        transform: translateX(-50%);
        width: 0; height: 0;
        border-left: 9px solid transparent;
        border-right: 9px solid transparent;
        border-bottom: 11px solid #FFF;
    }
    .gate-bubble small {
        display: block; margin-top: 6px;
        font-family: var(--font-sans);
        font-size: 16px; color: var(--ink-soft); opacity: 0.85;
    }
    /* 입력칸 — 동글동글 */
    .gate-card [data-testid="stTextInput"] input {
        border-radius: 14px !important;
        border: 2.5px solid var(--ink) !important;
        background: #FFFDF6 !important;
        font-family: var(--font-serif) !important;
        font-size: 16px !important;
        padding: 12px 16px !important;
        box-shadow: 2px 2px 0 var(--ink) !important;
        text-align: center !important;
        letter-spacing: 2px;
    }
    .gate-card [data-testid="stTextInput"] input:focus {
        outline: none !important;
        border-color: var(--red-deep) !important;
        background: #FFF7E0 !important;
    }
    /* 제출 버튼 */
    .gate-card [data-testid="stFormSubmitButton"] button {
        width: 100%;
        border-radius: 14px !important;
        border: 2.5px solid var(--ink) !important;
        background: #FFE7A0 !important;
        color: var(--ink) !important;
        font-family: var(--font-serif) !important;
        font-weight: 700 !important;
        font-size: 16px !important;
        box-shadow: 3px 3px 0 var(--ink) !important;
        padding: 12px 18px !important;
        margin-top: 8px;
        transition: all 0.1s !important;
    }
    .gate-card [data-testid="stFormSubmitButton"] button:hover {
        background: #FFD55A !important;
        transform: translate(-1px, -1px);
        box-shadow: 4px 4px 0 var(--ink) !important;
    }
    .gate-card [data-testid="stFormSubmitButton"] button:active {
        transform: translate(2px, 2px);
        box-shadow: 1px 1px 0 var(--ink) !important;
    }
    /* 틀렸을 때 흔들리기 */
    .gate-shake { animation: shake 0.55s cubic-bezier(.36,.07,.19,.97); }
    @keyframes shake {
        10%, 90% { transform: translateX(-2px); }
        20%, 80% { transform: translateX(3px); }
        30%, 50%, 70% { transform: translateX(-6px); }
        40%, 60% { transform: translateX(6px); }
    }

    /* ───────── 게이트 v2 — 한옥 지붕·풍경·꽃잎·두루마리·도장 ───────── */
    /* 브랜드 라인 + 오늘 날짜 태그 */
    .gate-brand-wrap {
        display: flex; flex-direction: column; align-items: center;
        gap: 4px;
        margin: 4px 0 16px 0;
        position: relative; z-index: 2;
    }
    .gate-brand-tag {
        display: inline-flex; gap: 8px; align-items: center;
        padding: 4px 14px;
        background: #FFF7DA;
        border: 1.5px dashed rgba(58,42,31,0.35);
        border-radius: 999px;
        font-family: var(--font-sans);
        font-size: 14.5px;
        color: var(--ink);
        opacity: 0.85;
    }
    .brand-tag-dot { color: var(--mustard); font-weight: 700; }

    /* 떨어지는 꽃잎·종이조각 — 절제된 무드 (z-index 0, 매우 약함) */
    .gate-petals {
        position: fixed; inset: 0; pointer-events: none;
        z-index: 0; overflow: hidden;
    }
    .gate-petals .petal {
        position: absolute;
        top: -32px;
        font-size: 15px;
        opacity: 0;
        animation: petal-fall 18s linear infinite;
        filter: drop-shadow(0 1px 1px rgba(0,0,0,0.05));
    }
    .gate-petals .p1 { left: 6%;  font-size: 14px; animation-delay: 0s;  }
    .gate-petals .p2 { left: 18%; font-size: 17px; animation-delay: 2.5s; animation-duration: 21s; }
    .gate-petals .p3 { left: 31%; font-size: 13px; animation-delay: 5s;  animation-duration: 16s; }
    .gate-petals .p4 { left: 44%; font-size: 12px; animation-delay: 1s;  animation-duration: 22s; }
    .gate-petals .p5 { left: 58%; font-size: 16px; animation-delay: 7s;  animation-duration: 19s; }
    .gate-petals .p6 { left: 71%; font-size: 14px; animation-delay: 3s;  animation-duration: 23s; }
    .gate-petals .p7 { left: 83%; font-size: 11px; animation-delay: 9s;  animation-duration: 17s; }
    .gate-petals .p8 { left: 92%; font-size: 15px; animation-delay: 5.5s; animation-duration: 20s; }
    @keyframes petal-fall {
        0%   { transform: translateY(-32px) rotate(0deg);    opacity: 0; }
        8%   { opacity: 0.55; }
        92%  { opacity: 0.55; }
        100% { transform: translateY(110vh) rotate(420deg);  opacity: 0; }
    }

    /* 본 게이트 콘텐츠는 꽃잎 위로 */
    .gate-brand-wrap, .gate-card, .door-wrap,
    .gate-why, .gate-quote, .gate-foot,
    [data-testid="stExpander"] { position: relative; z-index: 2; }

    /* ── 한옥 대문 — 지붕·풍경·단청 메달 ── */
    .door-wrap {
        position: relative;
        padding-top: 36px;     /* 지붕 공간 */
        height: 100%;
    }
    .door-roof {
        position: absolute;
        top: 0; left: -12px; right: -12px;
        height: 36px;
        pointer-events: none;
    }
    /* 기와 곡선 — clip-path 로 솟을대문 처마 곡선 흉내 */
    .door-roof .roof-tile {
        position: absolute; inset: 6px 0 0 0;
        background:
            repeating-linear-gradient(90deg,
                rgba(255,255,255,0.10) 0 6px,
                rgba(0,0,0,0.18) 6px 7px),
            linear-gradient(180deg, #5A3F28 0%, #3A2A1F 100%);
        border: 2px solid #1A130E;
        border-radius: 4px 4px 0 0;
        clip-path: polygon(0% 100%, 6% 30%, 24% 14%, 50% 0%, 76% 14%, 94% 30%, 100% 100%);
        box-shadow: inset 0 -3px 0 rgba(0,0,0,0.25);
    }
    /* 용마루 가운데 단청 캡 */
    .door-roof .roof-cap {
        position: absolute; top: -2px; left: 50%;
        width: 18px; height: 14px;
        background: linear-gradient(180deg, #C97064 0%, #8C1D18 100%);
        border: 2px solid #1A130E;
        border-radius: 50% 50% 4px 4px;
        transform: translateX(-50%);
        box-shadow: 0 1px 0 rgba(0,0,0,0.3);
    }
    /* 추녀 끝에 매달린 풍경(風磬) */
    .door-roof .roof-chime {
        position: absolute; right: 6px; top: 26px;
        font-size: 18px;
        transform-origin: top center;
        animation: chime-swing 3.2s ease-in-out infinite;
        filter: drop-shadow(0 1px 2px rgba(0,0,0,0.25));
    }
    @keyframes chime-swing {
        0%, 100% { transform: rotate(-14deg); }
        50%      { transform: rotate(16deg); }
    }

    /* 대문 카드 자체 — 기존 .door-card 와 함께 동작 */
    .door-wrap .door-card { height: calc(100% - 36px); }

    /* F4 — 모바일에서 게이트 컬럼이 찌그러지는 문제 해결
     * 좁은 화면(≤640px)에서 게이트의 [캐릭터+말풍선][한옥 대문] 2-col 을
     * 강제로 세로 stack 으로 (대문이 풀-너비 → 비밀번호 입력칸 가독성 회복) */
    @media (max-width: 640px) {
        /* 게이트 카드 안의 horizontal block 을 column 으로 */
        .gate-card [data-testid="stHorizontalBlock"] {
            flex-direction: column !important;
        }
        .gate-card [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            width: 100% !important;
            min-width: 0 !important;
            flex: 1 1 100% !important;
        }
        /* 대문 카드를 캐릭터 아래로 (자연스러운 순서 — Streamlit DOM 그대로) */
        .door-wrap { margin: 16px auto 0 auto; max-width: 360px; }
        /* 좌·우 컬럼 padding 축소 */
        .gate-card { padding: 18px 16px !important; }
    }

    /* 두 짝 문 — 양쪽 둥근 문고리 (배치 수정) */
    .door-card .door-knob {
        position: absolute; top: 56%;
        width: 14px; height: 14px; border-radius: 50%;
        background: radial-gradient(circle at 30% 30%, #F2D58A, var(--mustard));
        border: 2px solid var(--ink);
        box-shadow: 1px 1px 0 var(--ink),
                    inset 0 0 0 1px rgba(255,255,255,0.4);
    }
    .door-card .door-knob.left  { left:  calc(50% - 22px); right: auto; }
    .door-card .door-knob.right { right: calc(50% - 22px); left:  auto; }

    /* 두 짝 문 — 양쪽 경첩(좌·우 모두) */
    .door-card .door-hinges {
        position: absolute; top: 22px; bottom: 22px;
        display: flex; flex-direction: column; justify-content: space-between;
    }
    .door-card .door-hinges.left  { left: 6px; }
    .door-card .door-hinges.right { right: 6px; }
    .door-card .door-hinges span {
        background:
            linear-gradient(180deg, #2A1F18 0%, #6A4A28 50%, #2A1F18 100%);
    }

    /* 가운데 단청 꽃 메달 — 문 양쪽이 만나는 지점 장식 */
    .door-card .door-medallion {
        position: absolute;
        top: 50%; left: 50%;
        width: 46px; height: 46px;
        transform: translate(-50%, -50%);
        pointer-events: none;
        opacity: 0.85;
    }
    .door-card .door-medallion .med-petal {
        position: absolute;
        top: 50%; left: 50%;
        width: 18px; height: 18px;
        background: linear-gradient(135deg, #FFE7A0, #C97064);
        border: 1.5px solid #1A130E;
        border-radius: 60% 0 60% 0;
        transform-origin: center;
    }
    .door-card .door-medallion .med-petal:nth-child(1) {
        transform: translate(-50%, -50%) rotate(0deg) translate(0, -10px);
    }
    .door-card .door-medallion .med-petal:nth-child(2) {
        transform: translate(-50%, -50%) rotate(90deg) translate(0, -10px);
    }
    .door-card .door-medallion .med-petal:nth-child(3) {
        transform: translate(-50%, -50%) rotate(180deg) translate(0, -10px);
    }
    .door-card .door-medallion .med-petal:nth-child(4) {
        transform: translate(-50%, -50%) rotate(270deg) translate(0, -10px);
    }
    .door-card .door-medallion .med-core {
        position: absolute;
        top: 50%; left: 50%;
        width: 14px; height: 14px;
        background: radial-gradient(circle at 35% 35%, #FFE9A6, var(--mustard));
        border: 2px solid var(--ink);
        border-radius: 50%;
        transform: translate(-50%, -50%);
        box-shadow: 0 1px 0 rgba(0,0,0,0.3),
                    inset 0 0 0 1.5px rgba(255,255,255,0.4);
    }

    /* 도장형 에러 — 빨간 직인 분위기 */
    .door-card .door-err {
        position: relative;
        display: flex; align-items: center; gap: 8px;
        justify-content: center;
    }
    .door-card .door-err-stamp {
        background: #B0322A; color: #FFF;
        padding: 1px 8px;
        font-family: var(--font-serif);
        font-size: 12px;
        border-radius: 4px;
        letter-spacing: 1px;
        transform: rotate(-3deg);
        box-shadow: 1px 1px 0 rgba(0,0,0,0.3);
    }
    .door-card .door-err-tag {
        background: #FFF7DA; color: #8C2A18;
        padding: 1px 8px;
        font-family: var(--font-sans);
        font-size: 13px;
        border: 1px dashed #B0322A;
        border-radius: 4px;
        transform: rotate(2deg);
    }
    /* 3회 실패 후 — 데모 신청 안내 카드 (외부 평가자 이탈 방지) */
    .gate-demo-help {
        margin: 14px auto 0 auto;
        max-width: 480px;
        padding: 12px 16px;
        background: linear-gradient(135deg, #FFF8E5 0%, #FFE9A6 60%);
        border: 2px dashed #8C5A28;
        border-radius: 12px;
        font-family: var(--font-serif);
        font-size: 13.5px;
        color: #3A2A1F;
        text-align: center;
        line-height: 1.55;
        animation: gate-help-fade-in 0.6s 0.1s both;
    }
    .gate-demo-help b { color: #8C2A18; font-weight: 700; }
    .gate-demo-help small {
        font-family: 'Noto Sans KR', 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif;
        font-size: 12.5px;
        color: #6B5A40;
    }
    @keyframes gate-help-fade-in {
        from { opacity: 0; transform: translateY(6px); }
        to   { opacity: 1; transform: translateY(0); }
    }

    /* ── 두루마리 인용 — 위·아래 막대 + 직인 ── */
    .gate-scroll-wrap {
        max-width: 720px;
        margin: 24px auto 8px auto;
        position: relative;
    }
    .gate-scroll-wrap .scroll-rod {
        height: 14px;
        background: linear-gradient(180deg, #6A4A28 0%, #3A2A18 100%);
        border: 2px solid #1A130E;
        border-radius: 8px;
        box-shadow: inset 0 1px 0 rgba(255,255,255,0.15),
                    0 1px 2px rgba(0,0,0,0.2);
        position: relative;
    }
    .gate-scroll-wrap .scroll-rod::before,
    .gate-scroll-wrap .scroll-rod::after {
        content: '';
        position: absolute;
        top: -3px; bottom: -3px;
        width: 8px;
        background: linear-gradient(180deg, #8C6A3C 0%, #6A4A28 50%, #3A2A18 100%);
        border: 2px solid #1A130E;
        border-radius: 50%;
    }
    .gate-scroll-wrap .scroll-rod::before { left: -10px; }
    .gate-scroll-wrap .scroll-rod::after  { right: -10px; }
    .gate-scroll-wrap .scroll-rod-top    { margin-bottom: -1px; }
    .gate-scroll-wrap .scroll-rod-bottom { margin-top: -1px; }

    /* 기존 .gate-quote 위에 두루마리 종이 느낌 덧입힘 */
    .gate-scroll-wrap .gate-quote {
        max-width: none;
        margin: 0 8px;
        padding: 26px 36px 22px 36px;
        background:
            radial-gradient(ellipse at top, rgba(140,106,60,0.10), transparent 60%),
            radial-gradient(ellipse at bottom, rgba(140,106,60,0.10), transparent 60%),
            linear-gradient(180deg, #FBF1D8 0%, #F2E2BC 100%);
        border: 2px solid #8C6A3C;
        border-left: 4px solid #8C6A3C;
        border-right: 4px solid #8C6A3C;
        border-radius: 2px;
        box-shadow: inset 0 0 0 1px rgba(140,106,60,0.20),
                    inset 0 -10px 14px rgba(140,106,60,0.06),
                    2px 2px 0 rgba(140,106,60,0.25);
    }
    /* 직인 도장 */
    .gate-quote .gate-quote-seal {
        position: absolute;
        top: 10px; right: 18px;
        width: 42px; height: 42px;
        background: #B0322A;
        border: 2.5px solid #6A1F18;
        border-radius: 6px;
        color: #FFE9A6;
        font-family: var(--font-serif);
        font-size: 13px;
        display: flex; align-items: center; justify-content: center;
        transform: rotate(-9deg);
        letter-spacing: 1.5px;
        box-shadow: 0 0 0 1.5px #B0322A inset,
                    0 2px 0 rgba(0,0,0,0.25);
        text-shadow: 0 0 1px rgba(0,0,0,0.4);
        opacity: 0.92;
    }

    /* ── 사관실 도장 푸터 ── */
    .gate-foot {
        display: flex; align-items: center; justify-content: center;
        gap: 12px; flex-wrap: wrap;
        margin: 28px auto 4px auto;
        opacity: 0.85;
        position: relative; z-index: 2;
    }
    .gate-foot .foot-stamp {
        background: #B0322A;
        color: #FFE9A6;
        padding: 3px 12px;
        font-family: var(--font-serif);
        font-size: 13px;
        letter-spacing: 3px;
        border-radius: 4px;
        transform: rotate(-3deg);
        box-shadow: 1.5px 1.5px 0 rgba(0,0,0,0.3),
                    inset 0 0 0 1px rgba(255,255,255,0.15);
        text-shadow: 0 0 1px rgba(0,0,0,0.4);
    }
    .gate-foot .foot-stamp-jade {
        background: #2E6418;
        color: #FFF8E0;
        transform: rotate(4deg);
        font-size: 11.5px;
        letter-spacing: 1.5px;
        padding: 3px 10px;
    }
    .gate-foot .foot-tag {
        font-family: var(--font-sans);
        font-size: 14px;
        color: var(--ink-soft);
    }
    @media (max-width: 720px) {
        .gate-petals { display: none; }   /* 모바일은 거슬리니 끔 */
        .door-roof .roof-chime { right: 0; }
        .gate-foot { gap: 8px; }
        .gate-foot .foot-tag { display: none; }
    }
    .gate-err {
        background: #FFE3D6;
        border: 2px dashed #C97064;
        border-radius: 14px;
        padding: 10px 14px;
        font-family: var(--font-serif);
        text-align: center;
        margin-top: 10px;
        color: #7A3A2A;
        font-size: 14.5px;
    }
    .gate-foot {
        margin-top: 14px; text-align: center;
        font-family: var(--font-sans);
        font-size: 16px; color: var(--ink-soft); opacity: 0.7;
    }
    /* 게이트 안쪽 Why + How-to-play */
    .gate-why {
        margin-top: 18px;
        padding-top: 16px;
        border-top: 2px dashed rgba(58,42,31,0.20);
    }
    .gate-why-head {
        display: flex; align-items: baseline; gap: 12px;
        margin-bottom: 12px; flex-wrap: wrap;
    }
    .gate-why-title {
        font-family: var(--font-serif);
        font-size: 22px; color: var(--ink); letter-spacing: 0.4px;
    }
    .gate-why-sub {
        font-family: var(--font-sans);
        font-size: 17px; color: var(--ink-soft);
    }
    .gate-why-grid {
        display: grid;
        grid-template-columns: repeat(2, 1fr);
        gap: 10px;
        margin-bottom: 14px;
    }
    .gate-why-cell {
        background: #FFFCF5;
        border: 1.5px dashed rgba(58,42,31,0.22);
        border-radius: 12px;
        padding: 10px 12px;
        font-family: var(--font-serif);
    }
    .gate-why-cell b {
        font-size: 13.5px; color: var(--red-deep);
    }
    .gate-why-cell p {
        margin: 4px 0 0 0;
        font-size: 12.5px; line-height: 1.5; color: var(--ink);
    }
    .gate-howto {
        background: #FFF7DA;
        border: 1.5px solid var(--ink);
        border-radius: 12px;
        padding: 12px 16px;
        font-family: var(--font-serif);
    }
    .gate-howto b {
        display: block; margin-bottom: 6px;
        font-size: 14px; color: var(--ink);
    }
    .gate-howto ol {
        margin: 4px 0 0 18px; padding: 0;
        font-size: 13px; line-height: 1.7; color: var(--ink);
    }
    @media (max-width: 720px) {
        .gate-why-grid { grid-template-columns: 1fr; }
    }

    /* ── 게이트 언어 토글 (국기) — 우측 상단 ── */
    .gate-lang-row {
        display: flex; justify-content: flex-end;
        margin: -4px 0 6px 0;
        position: relative; z-index: 3;
    }
    /* 모바일: 토글이 좁아져도 깨지지 않게 — 컬럼 간격·패딩 0 */
    @media (max-width: 720px) {
        .gate-lang-row { margin: 0 0 8px 0; }
        .gate-lang-row [data-testid="stHorizontalBlock"] {
            gap: 2px !important;
        }
        .gate-lang-row [data-testid="stHorizontalBlock"] > div {
            padding: 0 1px !important;
        }
        .gate-lang-row [data-testid="stButton"] button {
            font-size: 14px !important;
            padding: 2px 4px !important;
            min-height: 28px !important;
        }
    }
    /* Streamlit 기본 button 위에 토글 스타일 덧입힘 (게이트 내부만) */
    [data-testid="stHorizontalBlock"] > div [data-testid="stButton"] button[kind="secondary"][data-testid*="gate_lang"],
    button[kind="secondary"]:has(> div:contains("🇰🇷")),
    button[kind="secondary"]:has(> div:contains("🇺🇸")),
    button[kind="secondary"]:has(> div:contains("🇯🇵")),
    button[kind="secondary"]:has(> div:contains("🇨🇳")) {
        /* :has 미지원 브라우저용 폴백 — 아래 일반 .gate-lang-row 규칙이 덮음 */
    }
    .gate-lang-row [data-testid="stButton"] button {
        font-size: 16px !important;
        padding: 4px 6px !important;
        min-height: 30px !important;
        background: #FBF7F2 !important;
        border: 1.5px solid var(--ink-soft) !important;
        border-radius: 8px !important;
        box-shadow: 1.5px 1.5px 0 rgba(58,42,31,0.15) !important;
        color: var(--ink) !important;
        font-weight: 600;
    }
    .gate-lang-row [data-testid="stButton"] button:hover {
        background: #FFF7DA !important;
        border-color: var(--mustard) !important;
    }

    /* ── Streamlit 기본 스피너 — 사관 스타일로 ── */
    [data-testid="stSpinner"] {
        text-align: center;
        padding: 10px 14px;
        background: linear-gradient(135deg, #FFFCEF 0%, #FFF7DA 100%);
        border: 2px dashed var(--ink);
        border-radius: 14px;
        margin: 12px 0;
        box-shadow: 2px 2px 0 rgba(58,42,31,0.15);
    }
    [data-testid="stSpinner"] > div {
        display: inline-flex !important; align-items: center; gap: 12px;
        font-family: var(--font-serif) !important;
        font-size: 14.5px !important;
        color: var(--ink) !important;
    }
    /* 스피너 회전 아이콘 — 두루마리 느낌 */
    [data-testid="stSpinner"] svg, [data-testid="stSpinner"] i {
        color: var(--red-deep) !important;
        animation: scroll-spin 1.4s linear infinite;
    }
    @keyframes scroll-spin {
        0% { transform: rotate(0deg); }
        100% { transform: rotate(360deg); }
    }

    /* ── 게이트 1줄 티저 (접힘 상태에서도 가치 노출) ── */
    .gate-teaser {
        display: flex; flex-wrap: wrap; gap: 6px;
        justify-content: center;
        margin: 16px auto 8px auto;
        max-width: 720px;
        position: relative; z-index: 2;
    }
    .gate-teaser .teaser-pill {
        background: #FFF7DA;
        border: 1.5px dashed var(--ink-soft);
        border-radius: 999px;
        padding: 4px 12px;
        font-family: var(--font-serif);
        font-size: 12.5px;
        color: var(--ink);
        white-space: nowrap;
    }
    /* expander 내부 섹션 헤더 */
    .gate-section-h {
        margin: 4px 0 8px 0 !important;
        border: none !important;
        font-family: var(--font-serif) !important;
        font-size: 16px !important;
        color: var(--red-deep) !important;
    }

    /* ── 데이터 출처 · 차별성 매트릭스 (게이트/popover 공용) ── */
    .data-sources {
        font-family: var(--font-serif);
        color: var(--ink);
    }
    .sources-tbl {
        width: 100%;
        border-collapse: collapse;
        font-size: 12.5px;
        line-height: 1.55;
        background: #FFFCEF;
        border: 1.5px solid var(--ink);
        border-radius: 10px;
        overflow: hidden;
    }
    .sources-tbl th {
        background: #FFE9A6;
        color: var(--ink);
        font-weight: 800;
        text-align: left;
        padding: 8px 10px;
        border-bottom: 1.5px solid var(--ink);
        font-family: 'Gaegu', var(--font-serif);
        font-size: 13px;
    }
    .sources-tbl td {
        padding: 8px 10px;
        border-bottom: 1px dashed rgba(58,42,31,0.25);
        vertical-align: top;
    }
    .sources-tbl tbody tr:last-child td { border-bottom: none; }
    .sources-tbl tbody tr:nth-child(odd) { background: rgba(255, 247, 218, 0.45); }
    .sources-tbl b { color: #6B4226; }
    .sources-note {
        margin-top: 10px;
        padding: 8px 12px;
        background: #FFF3D0;
        border-left: 4px solid #C97064;
        border-radius: 6px;
        font-size: 12px;
        color: var(--ink);
    }

    /* 모바일 폴백 */
    @media (max-width: 720px) {
        .hero { flex-direction: column; align-items: flex-start; }
        .hero-char { align-self: center; flex: 0 0 110px; }
        .hero-peek { display: none; }
        .greeting-card { flex-direction: column; align-items: stretch; }
        .greeting-bubble::before, .greeting-bubble::after { display: none; }
        .topbar { flex-wrap: wrap; gap: 8px; }
        /* 톱바 7컬럼 모바일 잘림 방지 — 폰트·패딩 축소 */
        .topbar-tools .topbar-logo .brand { font-size: 18px !important; }
        .topbar-tools .topbar-logo .brand-sub { display: none; }
        .topbar-tools [data-baseweb="select"] > div { min-height: 32px !important; font-size: 12.5px !important; }
        .topbar-tools button { padding: 6px 8px !important; font-size: 13px !important; min-height: 32px !important; }
        /* 컬럼 간격 좁힘 */
        .topbar-tools [data-testid="stHorizontalBlock"] { gap: 4px !important; }
        .topbar-tools [data-testid="stHorizontalBlock"] > div { padding: 0 2px !important; }
    }
    /* 더 좁은 폰 (≤420px) — 브랜드 텍스트만 숨김, 로고는 유지 */
    @media (max-width: 420px) {
        .topbar-tools .topbar-logo .brand { font-size: 16px !important; letter-spacing: 0 !important; }
        .topbar-tools [data-baseweb="select"] > div { min-height: 28px !important; font-size: 11.5px !important; padding: 0 6px !important; }
    }

    /* ── 화면 정리 — Streamlit 실제 구조(st-key-*)에 맞춘 배치 ──────────
     * .topbar-tools 처럼 st.markdown 으로 연 div 는 위젯을 감싸지 못한다.
     * 배치가 필요한 곳은 st.container(key=...) 로 묶고 여기서 조정한다. */

    /* 스타일·링크만 담긴 빈 칸이 세로 간격(16px)을 차지하지 않게 */
    [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > :is(style, script, link)):not(:has([data-testid="stMarkdownContainer"] > :not(style, script, link))),
    [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > .topbar-profile-marker) {
        display: none !important;
    }
    [data-testid="stLayoutWrapper"]:has(> [class*="st-key-persist_sink"]) {
        position: absolute !important;
        width: 0 !important; height: 0 !important;
    }

    /* 톱바 — 닉네임은 글자 폭만큼만, 로고와 한 덩어리로 */
    .st-key-topbar { margin-top: 10px; }
    .st-key-topbar [data-testid="stColumn"]:first-child [data-testid="stVerticalBlock"] {
        gap: 6px !important;
    }
    .st-key-topbar_profile_chip,
    .st-key-topbar_profile_chip [data-testid="stButton"] {
        width: fit-content !important;
        max-width: 100%;
    }
    .st-key-topbar_profile_chip {
        align-self: flex-start;
        margin-left: 132px;      /* 로고 그림 폭 — 브랜드 글자와 왼쪽 맞춤 */
    }
    .st-key-topbar_profile_chip button {
        width: auto !important;
        max-width: 100%;
        min-height: 32px !important;
        padding: 3px 14px !important;
        border-radius: 999px !important;
        background: var(--red-deep) !important;
        border-color: var(--red-deep) !important;
    }
    .st-key-topbar_profile_chip button p {
        color: #FFFFFF !important;
        font-size: 12.5px !important;
        font-weight: 600 !important;
    }
    .st-key-topbar_profile_chip button:hover {
        background: #8C2A18 !important;
        border-color: #8C2A18 !important;
    }

    /* 채팅 입력칸 — 화면 아래에 붙어 있되, 화면을 맨 아래로 끌어내리지 않게
       본문 안에 두고 sticky 로 띄운다 */
    [data-testid="stLayoutWrapper"]:has(> .st-key-chat_bar) {
        position: sticky;
        bottom: 0;
        z-index: 90;
        background: linear-gradient(to bottom, rgba(251,247,242,0), var(--beige) 14px);
        /* 카드의 테두리·그림자가 입력칸 양옆으로 비치지 않게 */
        box-shadow: 6px 14px 0 var(--beige), -6px 14px 0 var(--beige);
        padding-bottom: env(safe-area-inset-bottom, 0);
    }
    .st-key-live_question { scroll-margin-top: 14px; }
    /* 답변이 짧게 시작해도 질문을 화면 맨 위까지 올릴 수 있게 높이를 확보 */
    .st-key-live_area:has(.st-key-live_question) { min-height: calc(100vh - 90px); }

    /* 안내 상자 — 기본 파랑 대신 한지 톤 (오류·경고 색은 그대로) */
    [data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {
        background: #F2EBD9 !important;
        border: 1px solid rgba(58,42,31,0.18) !important;
    }
    [data-testid="stAlertContentInfo"], [data-testid="stAlertContentInfo"] * {
        color: var(--ink) !important;
    }

    /* 채팅 입력칸 — 회색 대신 흰 바탕 */
    [data-testid="stChatInput"] > div { background: #FFFFFF !important; }
    [data-testid="stBottomBlockContainer"] {
        max-width: 1180px !important;
        margin: 0 auto !important;
        padding: 0 1.75rem !important;
    }
    /* 체험 중 남은 AI 횟수 안내 */
    .trial-note {
        background: #FFF7DA;
        border: 1px solid rgba(58,42,31,0.18);
        border-radius: 10px;
        padding: 8px 14px;
        margin-bottom: 12px;
        font-family: var(--font-sans);
        font-size: 13.5px; line-height: 1.5;
        color: var(--ink);
        word-break: keep-all;
    }
    /* 입장 화면 — 무료 시작 버튼 아래 한 줄 안내 */
    .gate-free-note {
        text-align: center;
        font-family: var(--font-sans);
        font-size: 12.5px; line-height: 1.5;
        color: #6B5440;
        margin: 4px 0 14px;
        word-break: keep-all;
    }
    /* 무료 시작 버튼 — 입장 화면의 주 버튼이라 눈에 띄게 */
    div.st-key-gate_trial_btn button[kind="primary"] {
        background: linear-gradient(135deg, #FFE9A6 0%, #FFD55A 100%) !important;
        color: #3A2A1F !important;
        border: 2.5px solid #3A2A1F !important;
        box-shadow: 3px 3px 0 #3A2A1F !important;
        min-height: 52px;
    }
    div.st-key-gate_trial_btn button[kind="primary"] p { font-size: 17px !important; font-weight: 800 !important; }
    div.st-key-gate_trial_btn button[kind="primary"]:hover {
        transform: translate(-1px, -1px);
        box-shadow: 4px 4px 0 #3A2A1F !important;
    }
    /* 응답 비용 표시 — 카드 아래 테두리에 닿지 않게 */
    .meta-row { margin-bottom: 20px; }

    /* 코스 그림 — 액자 폭에 맞춤 (오른쪽 빈칸 제거) */
    .course-preview-thumb img { width: 100% !important; height: auto !important; }

    .landing-map-head h5 { margin: 0 !important; padding: 0 !important; border: none !important; }

    .quest-intro-text { min-width: 0; }
    .quest-intro-text h3, .quest-intro-text p,
    .onboarding-card h4, .onboarding-card p {
        word-break: keep-all !important;
        overflow-wrap: break-word;
    }

    @media (max-width: 640px) {
        /* 톱바 3줄: 로고+닉네임 / 선택 3칸 / 버튼 4칸 */
        .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"],
        .st-key-topbar > [data-testid="stHorizontalBlock"] {
            flex-direction: row !important;
            flex-wrap: wrap !important;
            gap: 8px !important;
        }
        .st-key-topbar [data-testid="stColumn"] {
            flex: 1 1 calc(25% - 8px) !important;
            width: auto !important;
            min-width: 0 !important;
        }
        .st-key-topbar [data-testid="stColumn"]:nth-child(1) {
            flex: 0 0 100% !important;
        }
        .st-key-topbar [data-testid="stColumn"]:nth-child(2),
        .st-key-topbar [data-testid="stColumn"]:nth-child(3),
        .st-key-topbar [data-testid="stColumn"]:nth-child(4) {
            flex: 1 1 calc(33.33% - 8px) !important;
        }
        .st-key-topbar [data-testid="stColumn"]:first-child [data-testid="stVerticalBlock"] {
            flex-direction: row !important;
            align-items: center !important;
            justify-content: space-between !important;
        }
        .st-key-topbar [data-testid="stColumn"]:first-child [data-testid="stElementContainer"] {
            width: auto !important;
            min-width: 0;
        }
        .st-key-topbar .topbar-logo { gap: 8px; }
        .st-key-topbar .topbar-logo-link { padding: 4px 0; }
        .st-key-topbar .topbar-peek { flex: 0 0 52px; }
        .st-key-topbar .topbar-peek img { width: 52px !important; }
        .st-key-topbar .brand { font-size: 19px !important; }
        .st-key-topbar button,
        .st-key-topbar [data-baseweb="select"] > div { min-height: 44px !important; }
        .st-key-topbar button { padding-left: 6px !important; padding-right: 6px !important; }
        .st-key-topbar .st-key-topbar_profile_chip {
            margin: 0 !important;
            align-self: center !important;
            flex: 0 1 auto !important;
        }
        .st-key-topbar .st-key-topbar_profile_chip button {
            min-height: 36px !important;
            padding: 3px 10px !important;
        }
        .st-key-topbar .st-key-topbar_profile_chip { min-width: 0; overflow: hidden; }
        .st-key-topbar .st-key-topbar_profile_chip button p {
            font-size: 12px !important;
            white-space: nowrap !important;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .st-key-topbar [data-testid="stElementContainer"]:has(.topbar-logo) { flex: 0 0 auto !important; }
        .st-key-topbar [data-testid="stColumn"]:first-child [data-testid="stMarkdownContainer"] {
            margin-bottom: 0 !important;
        }
        .landing-map-head { gap: 6px !important; margin-bottom: 14px !important; border-bottom: none !important; }

        /* 지도 머리글 — 설명 아래에 버튼 2칸 나란히 */
        .st-key-landing_map_bar [data-testid="stHorizontalBlock"] {
            flex-direction: row !important;
            flex-wrap: wrap !important;
            gap: 8px !important;
        }
        .st-key-landing_map_bar [data-testid="stColumn"] {
            flex: 1 1 calc(50% - 8px) !important;
            width: auto !important;
            min-width: 0 !important;
        }
        .st-key-landing_map_bar [data-testid="stColumn"]:nth-child(1) {
            flex: 0 0 100% !important;
        }

        /* 비밀번호 화면 언어 버튼 — 4칸 한 줄 (첫 칸은 PC용 빈칸) */
        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [class*="st-key-gate_lang_"]) {
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            gap: 8px !important;
        }
        [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:has([class*="st-key-gate_lang_"]) {
            flex: 1 1 0 !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [class*="st-key-gate_lang_"])
            > [data-testid="stColumn"]:not(:has([class*="st-key-gate_lang_"])) {
            display: none !important;
        }

        .meta-row { border-radius: 14px !important; flex-wrap: wrap; gap: 2px 14px !important; padding: 8px 14px !important; }
        .meta-row span { white-space: nowrap; }

        /* 채팅 입력칸 — 화면 양끝에 붙지 않고 낮게 */
        [data-testid="stBottomBlockContainer"] { padding: 0 12px !important; }
        [data-testid="stChatInput"] { margin: 8px 0 !important; }
        [data-testid="stChatInput"] > div { padding: 4px 8px !important; }
        [data-testid="stChatInput"] textarea { padding: 10px 12px !important; }
        [data-testid="stChatInput"] textarea::placeholder {
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }

        .quest-intro { gap: 12px; padding: 14px 16px; }
        .quest-intro-char { flex: 0 0 76px; }
        .quest-intro-char img { width: 76px !important; height: auto !important; }
        .quest-intro-text h3 { font-size: 19px !important; padding: 0 !important; }
        .onboarding-card .onb-cell { padding-bottom: 12px; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ─────────────────────────────────────────────────────────────
# 세션 상태
# ─────────────────────────────────────────────────────────────
def init_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "language" not in st.session_state:
        st.session_state.language = "ko"
    if "mode" not in st.session_state:
        st.session_state.mode = "일반"
    if "show_rag_debug" not in st.session_state:
        st.session_state.show_rag_debug = False
    if "show_map" not in st.session_state:
        st.session_state.show_map = True
    if "view" not in st.session_state:
        st.session_state.view = "quest"         # "quest" | "chat" | "collection"
    if "collection" not in st.session_state:
        st.session_state.collection = {}
    # ─── 퀘스트 게임 상태 ───
    if "credits" not in st.session_state:
        st.session_state.credits = 0
    if "streak" not in st.session_state:
        st.session_state.streak = 0
    if "best_streak" not in st.session_state:
        st.session_state.best_streak = 0
    if "total_attempts" not in st.session_state:
        st.session_state.total_attempts = 0
    if "total_correct" not in st.session_state:
        st.session_state.total_correct = 0
    if "current_q" not in st.session_state:
        st.session_state.current_q = None
    if "q_answered" not in st.session_state:
        st.session_state.q_answered = False
    if "q_user_choice" not in st.session_state:
        st.session_state.q_user_choice = None
    if "q_seen_ids" not in st.session_state:
        st.session_state.q_seen_ids = []
    if "quest_theme" not in st.session_state:
        st.session_state.quest_theme = "all"
    # ─── 힌트 / 코스 모드 ───
    if "eliminated_options" not in st.session_state:
        st.session_state.eliminated_options = []
    if "play_mode" not in st.session_state:
        # D6 — 첫 진입 디폴트: "내 근처 사적" (GPS 자동 매칭)
        # 사용자가 직접 골라야 하는 마찰 줄임. 위치 권한 거부 시 자연스럽게
        # 다른 모드로 이동 가능.
        st.session_state.play_mode = "nearby"   # "theme" | "course" | "nearby"
    if "course_id" not in st.session_state:
        st.session_state.course_id = "jeongdong"
    if "course_idx" not in st.session_state:
        st.session_state.course_idx = 0
    if "course_score" not in st.session_state:
        st.session_state.course_score = 0
    if "course_finished" not in st.session_state:
        st.session_state.course_finished = False
    # 이번 세션에서 완주한 코스 ID 집합 — 다음 추천 시 미완주 우선 (U10)
    if "completed_courses" not in st.session_state:
        st.session_state.completed_courses = set()
    # ─── 수익화 — 요금제 + 사용량 (M3) ───
    # 현재 모두 비활성 (FREEMIUM_ENABLED=False) — 카운트만 수집
    if "user_plan" not in st.session_state:
        st.session_state.user_plan = "free"
    if "chat_total_calls" not in st.session_state:
        st.session_state.chat_total_calls = 0
    if "llm_total_calls" not in st.session_state:
        st.session_state.llm_total_calls = 0
    if "_chat_count_today" not in st.session_state:
        st.session_state._chat_count_today = 0
    if "_chat_last_date" not in st.session_state:
        st.session_state._chat_last_date = ""
    # 글자 크기 (V3) — small / normal / large
    if "font_size" not in st.session_state:
        st.session_state.font_size = "normal"
    # 오프라인 모드 (O3) — 박물관·관광지 등 네트워크 약한 곳에서 LLM 없이 작동
    if "offline_mode" not in st.session_state:
        st.session_state.offline_mode = False
    # ─── 시간 추적 ───
    if "q_start_time" not in st.session_state:
        st.session_state.q_start_time = None
    if "last_elapsed" not in st.session_state:
        st.session_state.last_elapsed = 0.0
    if "last_bonus" not in st.session_state:
        st.session_state.last_bonus = 0
    if "user_geo" not in st.session_state:
        st.session_state.user_geo = None  # (lat, lon) or None
    # ─── 랜딩 지도 표시 상태 ───
    if "landing_map_collapsed" not in st.session_state:
        # 첫 진입 시 default = collapsed (지도가 fold 점유 줄임 — F2 마찰 픽스)
        # 사용자가 직접 펼치면 그 선택이 persistence 로 다음 방문까지 유지
        _is_brand_new = (
            st.session_state.get("total_attempts", 0) == 0
            and not st.session_state.get("q_seen_ids")
            and not st.session_state.get("collection")
        )
        st.session_state.landing_map_collapsed = _is_brand_new
    if "landing_map_expanded" not in st.session_state:
        st.session_state.landing_map_expanded = False


init_state()


def _persist_save_now() -> None:
    """현재 프로파일 슬롯에 session_state 스냅샷을 1회 저장.

    매 rerun 호출은 컴포넌트 비용이 크므로, '의미 있는 변경' 직후에만 호출:
      - 답변 완료 / 코스 완주
      - 언어·모드 변경
      - 컬렉션 변경 (정답으로 사료 추가될 때)
      - 프로파일 변경 직후 (1회 강제)

    current_profile 미설정 시 no-op. (무료 이용자도 저장한다)
    """
    nick = st.session_state.get("current_profile")
    if not nick:
        return
    try:
        _snap = dict(st.session_state)
        # 답한 뒤 '다음'을 누르기 전에 새로고침하면 같은 단서가 다시 나와
        # 점수가 두 번 쌓인다 → 이미 답한 단서는 지나온 것으로 저장한다.
        if (_snap.get("play_mode") == "course" and _snap.get("q_answered")
                and _snap.get("current_q")
                and not _snap.get("course_finished")):
            _cid = _snap["course_id"]
            _snap["course_idx"] += 1
            if _snap["course_idx"] >= course_card_count(_cid):
                _snap["course_finished"] = True
                _snap["completed_courses"] = _snap["completed_courses"] | {_cid}
        _persist_save(_snap, nick)
    except Exception as _e:
        import sys as _sys
        print(f"[persist] save skipped: {_e}", file=_sys.stderr)


T = UI_TEXT[st.session_state.language]


# ─────────────────────────────────────────────────────────────
# 무료 이용(비밀번호 없이 입장)
# 퀴즈는 언제나 AI 없이 사료 데이터로 만든다 (비용 0).
# AI 사관 대화만 1인당(브라우저 기준) TRIAL_AI_LIMIT 회 — 다 쓰면 질문과
# 가까운 사료를 찾아 보여 준다 (AI 호출 없음).
# 사이트 전체로도 하루 SITE_AI_DAILY_LIMIT 회를 넘지 않는다 (요금 안전장치).
# 비밀번호로 들어온 사용자(운영자·심사)에게는 적용하지 않는다.
# ─────────────────────────────────────────────────────────────
TRIAL_AI_LIMIT = 5
# 운영자가 Secrets(환경변수) SITE_AI_DAILY_LIMIT 로 바꿀 수 있다
try:
    SITE_AI_DAILY_LIMIT = int(os.getenv("SITE_AI_DAILY_LIMIT", "1000"))
except ValueError:
    SITE_AI_DAILY_LIMIT = 1000
_trial_slot = None  # 남은 횟수 안내 자리 — 톱바 아래에서 만든다


def _is_trial() -> bool:
    return bool(st.session_state.get("_trial_mode", False))


def _trial_sync() -> None:
    """브라우저에 남은 사용 횟수를 이번 세션과 맞춘다 (둘 중 큰 값)."""
    if not _is_trial():
        return
    try:
        with st.container(key="persist_sink_trial"):
            stored = _get_trial_used()
    except Exception as _e:
        print(f"[trial] read failed: {_e}", file=sys.stderr)
        stored = 0
    st.session_state._trial_used = max(
        stored, st.session_state.get("_trial_used", 0))


def _trial_left() -> int:
    return max(0, TRIAL_AI_LIMIT - st.session_state.get("_trial_used", 0))


def _trial_blocked() -> bool:
    return _is_trial() and _trial_left() == 0


def _trial_count() -> None:
    """AI 호출 직전에 1회 차감. 실패한 호출도 요금이 들 수 있어 함께 센다."""
    if not _is_trial():
        return
    st.session_state._trial_used = st.session_state.get("_trial_used", 0) + 1
    try:
        _set_trial_used(st.session_state._trial_used)
    except Exception as _e:
        print(f"[trial] write failed: {_e}", file=sys.stderr)


def _kst_now() -> datetime:
    """한국 시각 — 서버(Streamlit Cloud)는 한국 시간대가 아니다."""
    from datetime import timedelta as _td, timezone as _tz
    return datetime.now(_tz(_td(hours=9)))


@st.cache_resource
def _site_ai_counter() -> dict:
    """모든 접속자가 함께 쓰는 하루 AI 대화 수 (서버가 다시 시작하면 0부터)."""
    import threading
    return {"day": "", "n": 0, "lock": threading.Lock()}


def _site_ai_take() -> bool:
    """사이트 하루 상한 안이면 1회 차감하고 True."""
    c = _site_ai_counter()
    today = _kst_now().strftime("%Y-%m-%d")  # 한국 날짜
    with c["lock"]:
        if c["day"] != today:
            c["day"], c["n"] = today, 0
        if c["n"] >= SITE_AI_DAILY_LIMIT:
            return False
        c["n"] += 1
        return True


def _trial_note() -> None:
    if _trial_slot is None:
        return
    key = "trial_used_up" if _trial_blocked() else "trial_left"
    _trial_slot.markdown(
        f'<div class="trial-note">'
        f'{T[key].format(left=_trial_left(), limit=TRIAL_AI_LIMIT)}</div>',
        unsafe_allow_html=True,
    )


# V3 — 글자 크기 동적 CSS (small 14 / normal 16 / large 19)
# ⚙ popover 에서 변경, localStorage 영속화. 본문(markdown/chat) 폰트만 조정.
# 캐릭터·이미지·헤더(이미 큰 폰트) 는 그대로 두어 레이아웃 흐트러짐 최소화.
_fs_base = {"small": "14px", "normal": "16px", "large": "19px"}.get(
    st.session_state.get("font_size", "normal"), "16px"
)
if _fs_base != "16px":
    st.markdown(
        f"""<style>
        /* 본문 텍스트 위젯 — Streamlit 기본 16px 를 사용자 선택 값으로 */
        [data-testid="stMarkdownContainer"] p,
        [data-testid="stMarkdownContainer"] li,
        [data-testid="stChatMessage"] p,
        [data-testid="stChatMessage"] li,
        [data-testid="stCaption"],
        [data-testid="stAlert"] p {{
            font-size: {_fs_base} !important;
            line-height: 1.6 !important;
        }}
        /* 버튼·셀렉트 라벨 — 본문보다 살짝 작게 (90% 비율 유지) */
        [data-testid="stButton"] button p,
        [data-testid="stButton"] button {{
            font-size: calc({_fs_base} * 0.95) !important;
        }}
        </style>""",
        unsafe_allow_html=True,
    )
api_key_present = bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


# ─────────────────────────────────────────────────────────────
# 로고 클릭 → 첫 화면(인사 화면) 복귀 (auth/언어/모드는 유지)
# ─────────────────────────────────────────────────────────────
if st.query_params.get("home") == "1":
    st.session_state.messages = []
    st.session_state.view = "chat"
    st.query_params.clear()


# ─────────────────────────────────────────────────────────────
# 🔐 비밀번호 게이트 — APP_PASSWORD 가 설정돼 있을 때만 발동
# ─────────────────────────────────────────────────────────────
def _expected_password() -> str:
    try:
        v = st.secrets.get("APP_PASSWORD", None)
        if v:
            return str(v).strip()
    except Exception:
        pass
    return os.getenv("APP_PASSWORD", "").strip()


def _data_sources_html() -> str:
    """공공데이터 9종 출처 표 — 게이트·⚙ popover 공용."""
    return (
        '<div class="data-sources">'
        '<table class="sources-tbl">'
        '<thead><tr>'
        '<th>출처</th><th>제공기관</th><th>활용 방식</th><th>라이선스</th>'
        '</tr></thead>'
        '<tbody>'
        '<tr><td><b>조선왕조실록 정보</b></td>'
        '<td>국사편찬위원회</td>'
        '<td>1차 사료 원문·번역 인용 (sillok-/hist-)</td>'
        '<td>공공데이터포털 — 제한 없음</td></tr>'
        '<tr><td><b>승정원일기</b></td>'
        '<td>국사편찬위원회</td>'
        '<td>국왕 일과·정사 보조 사료</td>'
        '<td>공공데이터포털 — 제한 없음</td></tr>'
        '<tr><td><b>한국사데이터베이스</b></td>'
        '<td>국사편찬위원회</td>'
        '<td>고려사·근대사 보조 사료 (hist-/mod-)</td>'
        '<td>db.history.go.kr · 학술 인용</td></tr>'
        '<tr><td><b>한국고전종합DB</b></td>'
        '<td>한국고전번역원</td>'
        '<td>문집·일성록 등 인용 보강</td>'
        '<td>itkc.or.kr · 학술 인용</td></tr>'
        '<tr><td><b>문화재 공간정보</b></td>'
        '<td>문화재청·궁능유적본부</td>'
        '<td>장소 좌표·경복궁/덕수궁 내부 7방 (gbg-/dsg-)</td>'
        '<td>공공데이터포털 — 제한 없음</td></tr>'
        '<tr><td><b>관광정보 TourAPI 4.0</b> '
        '<span style="background:#5A7A3B;color:#fff;font-size:10px;'
        'padding:1px 6px;border-radius:6px;margin-left:4px;">실시간 호출</span></td>'
        '<td>한국관광공사 (KorService2)</td>'
        '<td>좌표 반경 500m 등재 명소 자동 enrichment + 다국어 안내</td>'
        '<td>data.go.kr · 출처 표기</td></tr>'
        '<tr><td><b>국립국악원 자료</b></td>'
        '<td>국립국악원</td>'
        '<td>K-콘텐츠 카드 음악/장단 배경 (kculture-)</td>'
        '<td>공공누리 1유형</td></tr>'
        '<tr><td><b>한복·전통문양</b></td>'
        '<td>한국공예·디자인문화진흥원</td>'
        '<td>캐릭터·UI 모티프 + K-콘텐츠 설명</td>'
        '<td>공공누리 1·2유형</td></tr>'
        '<tr><td><b>지자체 향토 사료</b></td>'
        '<td>경주시·단양군·안동시 등</td>'
        '<td>도보 코스 단서 (경주 5릉·단양 8경)</td>'
        '<td>지자체 개방 자료</td></tr>'
        '</tbody></table>'
        '<div class="sources-note">'
        '  모든 사료 카드 하단에 <b>출처</b>와 <b>라이선스</b>를 명시합니다. '
        '  주요 사료는 <b>원문</b>으로, 나머지는 제공 기관 홈페이지로 연결됩니다. '
        '  학설이 갈리는 사안은 <b>양측 견해를 함께</b> 노출합니다.'
        '</div>'
        '</div>'
    )


def _diff_matrix_html(corpus_n: int) -> str:
    """범용 AI vs 사초 AI 차별성 매트릭스 — 게이트·⚙ popover 공용."""
    return (
        '<div class="data-sources">'
        '<table class="sources-tbl">'
        '<thead><tr>'
        '<th>축</th><th>범용 AI<br>(ChatGPT·Gemini·Perplexity)</th>'
        '<th>오디오가이드<br>(KTO Odii)</th>'
        '<th>위치게임<br>(Questo·Adventure Lab)</th>'
        '<th><b>사초 AI</b></th>'
        '</tr></thead>'
        '<tbody>'
        '<tr><td><b>1차 사료 인용</b></td>'
        '<td>불확실·환각 위험</td><td>해설형</td><td>없음</td>'
        '<td><b>출처 표시 + 주요 사료 원문 링크</b></td></tr>'
        '<tr><td><b>학설 다양성</b></td>'
        '<td>단일 답변 강요</td><td>공식 견해만</td><td>—</td>'
        '<td><b>갈리는 사안 양측 견해</b></td></tr>'
        '<tr><td><b>현장 위치 게임</b></td>'
        '<td>없음</td><td>수동 청취</td><td>있음</td>'
        f'<td><b>GPS + 도보 권역 코스 {len(COURSES)}종</b></td></tr>'
        '<tr><td><b>한국사 사전 큐레이션</b></td>'
        '<td>일반 웹</td><td>관광지 중심</td><td>없음</td>'
        f'<td><b>{corpus_n}건 사료·콘텐츠 카드</b></td></tr>'
        '<tr><td><b>다국어 동시 검증</b></td>'
        '<td>언어별 품질 편차</td><td>4~8개</td><td>29개(영문 중심)</td>'
        '<td><b>한·영·일·중 동시 + 학설 라벨 번역</b></td></tr>'
        '</tbody></table>'
        '<div class="sources-note">'
        '  <b>핵심</b>: 검증된 도시 탐험 게임 모델 × 한국사 사료 검증 × AI 사관 대화. '
        '  한국형 위치기반 학습 게임 시장의 첫 사료 검증형 솔루션.'
        '</div>'
        '</div>'
    )


# ── 게이트 다국어 — 사관 대사·도장·티저 (한·영·일·중) ──
_GATE_I18N: dict[str, dict] = {
    "ko": {
        "tagline": "한국사 사료 검증형 퀴즈 게임 · Korean-history Quest",
        "brand_place": "🏯 사관실 · 종로",
        "date_fmt": "%Y년 %m월 %d일",
        "greetings": [
            ("어어… <b>손님이시오?</b>",
             "어서 오시구려. 대문의 <b>무료로 시작하기</b>를 누르시면 되오."),
            ("음… <b>낯이 익은 듯도 한데…</b>",
             "다시 오셨소? 같은 닉네임으로 들어오시면 하던 데서 이어 가오."),
            ("어허, <b>드디어 깨우셨소.</b>",
             "곤히 자던 사관이외다… 대문은 열려 있으니 들어오시오."),
            ("실은 말이오, <b>이 두루마리…</b>",
             "한국사 사료가 그득하오. 퀴즈는 얼마든지 무료이외다."),
            ("어어, <b>처음 오셨소?</b>",
             "닉네임만 정하면 시작이오. AI 사관과의 대화도 다섯 번은 무료이외다."),
        ],
        "error_lines": [
            None,
            ("어어… <b>그 암호가 아니오.</b>",
             "혹시 한·영 자판이 잘못된 건 아닌지… 한 번만 더."),
            ("정말이오…? <b>두 번째 틀리셨소.</b>",
             "비밀번호는 한 자 한 자… 천천히 적으시오. 사관도 놀라오."),
            ("…음. <b>이쯤 되면 사관도 의심하오.</b>",
             "관계자분이면 아실 텐데… 진짜 마지막으로 한 번만 더?"),
            ("허허… <b>이거 참 곤란하오.</b>",
             "사초는 함부로 보일 수 없소. 관계자께 한 번 더 여쭤 보오."),
            ("…<b>외인이시구려.</b>",
             "사관실 문은 닫겠소이다. 진정한 관계자께만 열리는 문이외다."),
        ],
        "door_title": "🏯 사관실 대문",
        "door_sub": "닉네임만 정하면 바로 시작",
        "submit_first": "🗝 운영자 입장",
        "pw_ph": "운영자·심사용 비밀번호",
        "submit_retry": "🗝 다시 한 번",
        "trial_btn":   "🎁 무료로 시작하기",
        "trial_hint":  "퀴즈 무제한 무료 · AI 대화 5회 무료 · 진행은 이 브라우저에 저장",
        "door_err_text": "어어… 그 암호가 아닌 듯하오…",
        "stamp_words": ["한 번 더", "위험", "출입 금지"],
        "bubble_hint": "(Free to play — press “Start for free”)",
        "teaser": [
            "🎁 퀴즈 무료",
            "🗺 도보 코스 {course_n}종",
            "🔍 사료 {corpus_n}건 검증",
            "⚖ 학설 양면",
        ],
        "info_expander": "✨ 사초 AI는 무엇이오? — 가치·노는 법·데이터·차별성 한꺼번에",
        "foot_jade": "누구나 환영",
        "foot_tag": "Office of the Records · 사초 AI · v2",
    },
    "en": {
        "tagline": "Korean-history quest with verified primary sources",
        "brand_place": "🏯 Sagwan Office · Jongno, Seoul",
        "date_fmt": "%b %d, %Y",
        "greetings": [
            ("Oh… <b>a visitor?</b>",
             "Welcome! Press <b>Start for free</b> at the gate."),
            ("Hmm… <b>have we met before?</b>",
             "Welcome back. Use the same nickname to pick up where you left off."),
            ("Ah, you've <b>finally woken me up.</b>",
             "This Sagwan was deep asleep… the gate is open, come on in."),
            ("Truth is, <b>this scroll…</b>",
             "It holds a trove of Korean historical records. Quizzes are free, as many as you like."),
            ("Oh, <b>first time here?</b>",
             "Just pick a nickname to start. Your first five chats with the AI Sagwan are free too."),
        ],
        "error_lines": [
            None,
            ("Hmm… <b>that's not the password.</b>",
             "Could it be a typo? One more try."),
            ("Really…? <b>Wrong twice now.</b>",
             "Take it slowly — letter by letter."),
            ("…<b>even this Sagwan grows suspicious.</b>",
             "If you're really staff, you'd know it. Once more?"),
            ("Heh… <b>this is getting awkward.</b>",
             "The chronicles aren't for everyone. Maybe check with staff."),
            ("…<b>you are clearly an outsider.</b>",
             "This Sagwan's door is closing. Only true members may pass."),
        ],
        "door_title": "🏯 The Sagwan Gate",
        "door_sub": "Just pick a nickname",
        "submit_first": "🗝 Staff sign-in",
        "pw_ph": "Staff / reviewer password",
        "submit_retry": "🗝 Try again",
        "trial_btn":   "🎁 Start for free",
        "trial_hint":  "Unlimited free quizzes · 5 free AI chats · progress saved in this browser",
        "door_err_text": "Hm… that doesn't seem to be the password…",
        "stamp_words": ["one more", "warning", "denied"],
        "bubble_hint": "(사관 speaks in Korean — you're welcome →)",
        "teaser": [
            "🎁 Free quizzes",
            "🗺 {course_n} walking courses",
            "🔍 {corpus_n} verified records",
            "⚖ Multiple scholarly views",
        ],
        "info_expander": "✨ What is Sacho AI? — value · how to play · data · differentiators",
        "foot_jade": "All welcome",
        "foot_tag": "Office of the Records · Sacho AI · v2",
    },
    "ja": {
        "tagline": "韓国史·原典検証クイズゲーム · Korean-history Quest",
        "brand_place": "🏯 史官室 · 鍾路",
        "date_fmt": "%Y年 %m月 %d日",
        "greetings": [
            ("おや… <b>お客人かな?</b>",
             "ようこそ。大門の<b>無料で始める</b>を押してくだされ。"),
            ("はて… <b>見覚えがあるような…</b>",
             "またお越しか。同じニックネームで入れば続きから遊べまする。"),
            ("おお、<b>ようやく起こされたか。</b>",
             "ぐっすり寝ていた史官でござる… 門は開いておる、どうぞ。"),
            ("実はな、<b>この巻物…</b>",
             "韓国史の史料がぎっしり。クイズは何問でも無料でござる。"),
            ("もしや、<b>初めてかな?</b>",
             "ニックネームを決めればすぐ始まる。AI史官との対話も5回までは無料じゃ。"),
        ],
        "error_lines": [
            None,
            ("おや… <b>合言葉が違うようで。</b>",
             "もしや入力ミス? もう一度だけ。"),
            ("本当に…? <b>二回目もはずれだ。</b>",
             "一文字ずつ慎重に。史官も驚いておるよ。"),
            ("ふむ… <b>史官も怪しんでおる。</b>",
             "関係者ならご存じのはず。最後にもう一度?"),
            ("ほっほ… <b>これは困った。</b>",
             "史草はみだりには見せられぬ。関係者にお尋ねを。"),
            ("…<b>外の方でござったか。</b>",
             "史官室の門は閉じまする。真の関係者のみに開く門。"),
        ],
        "door_title": "🏯 史官室の大門",
        "door_sub": "ニックネームを決めるだけ",
        "submit_first": "🗝 運営者として入る",
        "pw_ph": "運営者・審査用パスワード",
        "submit_retry": "🗝 もう一度",
        "trial_btn":   "🎁 無料で始める",
        "trial_hint":  "クイズ無制限・AI対話5回無料・進行はこのブラウザに保存",
        "door_err_text": "おや… 合言葉が違うようで…",
        "stamp_words": ["もう一度", "注意", "立入禁止"],
        "bubble_hint": "(史官は韓国語で話します — どうぞ →)",
        "teaser": [
            "🎁 クイズ無料",
            "🗺 徒歩コース{course_n}種",
            "🔍 史料{corpus_n}件検証",
            "⚖ 両論併記",
        ],
        "info_expander": "✨ 史草AIとは? — 価値·遊び方·データ·差別化",
        "foot_jade": "どなたでも歓迎",
        "foot_tag": "Office of the Records · 史草AI · v2",
    },
    "zh": {
        "tagline": "韩国史·原典验证问答游戏 · Korean-history Quest",
        "brand_place": "🏯 史官室 · 钟路",
        "date_fmt": "%Y年%m月%d日",
        "greetings": [
            ("咦… <b>来客了?</b>",
             "欢迎! 请点大门的<b>免费开始</b>。"),
            ("嗯… <b>看着有些眼熟…</b>",
             "又来了? 用同一个昵称进入,可以接着上次玩。"),
            ("啊,<b>终于把我吵醒了。</b>",
             "睡得正香的史官在下… 大门开着,请进。"),
            ("其实呢,<b>这卷轴…</b>",
             "里面满是韩国史料。测验不限次数,全部免费。"),
            ("莫非,<b>是第一次来?</b>",
             "定个昵称就能开始。与 AI 史官对话前 5 次也免费。"),
        ],
        "error_lines": [
            None,
            ("咦… <b>口令不对呢。</b>",
             "莫非输错? 再来一次。"),
            ("当真…? <b>第二次也错了。</b>",
             "请一字一字慢慢来。史官也吃了一惊。"),
            ("唔… <b>史官也起疑了。</b>",
             "若真是同僚定该知晓。最后一次?"),
            ("呵呵… <b>这下尴尬了。</b>",
             "史草不便轻示。请向同僚再确认。"),
            ("…<b>原来是外人。</b>",
             "史官室之门要关了。唯有同僚方可入内。"),
        ],
        "door_title": "🏯 史官室大门",
        "door_sub": "定个昵称即可开始",
        "submit_first": "🗝 运营方入口",
        "pw_ph": "运营方·评审密码",
        "submit_retry": "🗝 再来一次",
        "trial_btn":   "🎁 免费开始",
        "trial_hint":  "测验不限次数 · AI 对话 5 次免费 · 进度保存在此浏览器",
        "door_err_text": "咦… 口令不对呢…",
        "stamp_words": ["再来", "警告", "禁止入内"],
        "bubble_hint": "(史官说韩语 — 欢迎您 →)",
        "teaser": [
            "🎁 测验免费",
            "🗺 步行路线{course_n}种",
            "🔍 史料{corpus_n}件验证",
            "⚖ 学说双面",
        ],
        "info_expander": "✨ 何为史草AI? — 价值·玩法·数据·差异化",
        "foot_jade": "欢迎光临",
        "foot_tag": "Office of the Records · 史草AI · v2",
    },
}
_GATE_LANG_OPTIONS = [
    ("ko", "🇰🇷", "한국어"),
    ("en", "🇺🇸", "English"),
    ("ja", "🇯🇵", "日本語"),
    ("zh", "🇨🇳", "中文"),
]


def render_password_gate(expected: str) -> None:
    """세련된 게이트 — 브랜드 + 한옥 대문 + 회전 그리팅 + 두루마리 인용.

    한·영·일·중 4개 언어 지원 — 우측 상단 국기 토글로 전환.
    성공 시 선택 언어를 메인 앱 ``st.session_state.language`` 로 승계.
    """
    import random as _r

    # 게이트 언어 (메인 앱 언어와 별도로 게이트만 적용)
    if "_gate_lang" not in st.session_state:
        # 메인 앱 언어 따라가도록 초기화 (선택해 둔 게 있으면 유지)
        st.session_state._gate_lang = st.session_state.get("language", "ko")
    glang = st.session_state._gate_lang
    if glang not in _GATE_I18N:
        glang = "ko"
    GI = _GATE_I18N[glang]

    attempts = st.session_state.get("auth_attempts", 0)
    shake_class = " gate-shake" if st.session_state.pop("_just_failed", False) else ""

    # 시도 횟수가 있으면 에스컬레이션 라인, 아니면 회전 그리팅
    if attempts > 0:
        idx = min(attempts, len(GI["error_lines"]) - 1)
        line_top, line_sub = GI["error_lines"][idx]
    else:
        if "_gate_line_idx" not in st.session_state:
            st.session_state._gate_line_idx = _r.randrange(len(GI["greetings"]))
        line_top, line_sub = GI["greetings"][
            st.session_state._gate_line_idx % len(GI["greetings"])
        ]

    # 게이트 페이지: 흰 배경 + 미세한 점 패턴 (한지 결 느낌)
    st.markdown(
        '<style>'
        '.stApp { '
        '  background: '
        '    radial-gradient(rgba(58,42,31,0.035) 1px, transparent 1px),'
        '    #FFFFFF !important;'
        '  background-size: 26px 26px !important;'
        '}'
        '.stApp::before, .stApp::after { display: none; }'
        '.main .block-container { padding-top: 0.2rem !important; max-width: 980px !important; }'
        '</style>',
        unsafe_allow_html=True,
    )

    # ── 떨어지는 꽃잎·종이조각 (배경 무드) ──
    st.markdown(
        '<div class="gate-petals" aria-hidden="true">'
        '  <span class="petal p1">🌸</span>'
        '  <span class="petal p2">📜</span>'
        '  <span class="petal p3">🍂</span>'
        '  <span class="petal p4">✦</span>'
        '  <span class="petal p5">🌸</span>'
        '  <span class="petal p6">📜</span>'
        '  <span class="petal p7">✧</span>'
        '  <span class="petal p8">🍂</span>'
        '</div>',
        unsafe_allow_html=True,
    )

    # ── 언어 토글 (우측 상단 국기 4개) — 모바일 wide 비율로 ──
    _lang_col_l, _lang_col_r = st.columns([3, 3])
    with _lang_col_r:
        st.markdown('<div class="gate-lang-row">', unsafe_allow_html=True)
        flag_cols = st.columns(len(_GATE_LANG_OPTIONS))
        for i, (code, flag, _name) in enumerate(_GATE_LANG_OPTIONS):
            with flag_cols[i]:
                is_active = (code == glang)
                btn_label = f"{flag}" + (" ✓" if is_active else "")
                if st.button(btn_label, key=f"gate_lang_{code}",
                             use_container_width=True,
                             help=_name):
                    st.session_state._gate_lang = code
                    # 토글하면 라인도 새로 뽑음
                    st.session_state.pop("_gate_line_idx", None)
                    st.rerun()
        st.markdown('</div>', unsafe_allow_html=True)

    # ── 상단 브랜드 스트립 (현판 느낌 + 오늘 날짜) ──
    today_str = _kst_now().strftime(GI["date_fmt"])  # 서버 시간대와 무관하게 한국 날짜
    st.markdown(
        f'<div class="gate-brand-wrap">'
        f'  <div class="gate-brand">'
        f'    <div class="gate-brand-mark">{LOGO_SVG}</div>'
        f'    <div class="gate-brand-text">'
        f'      <h1>사초(史草) AI</h1>'
        f'      <p>{GI["tagline"]}</p>'
        f'    </div>'
        f'  </div>'
        f'  <div class="gate-brand-tag">'
        f'    <span class="brand-tag-date">📅 {today_str}</span>'
        f'    <span class="brand-tag-dot">·</span>'
        f'    <span class="brand-tag-place">{GI["brand_place"]}</span>'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # ── 가로 두 칸: [캐릭터+말풍선] [대문(비밀번호)] ──
    gate_left, gate_right = st.columns([2.3, 1.3])

    with gate_left:
        st.markdown(
            f'<div class="gate-card{shake_class}">'
            f'  <div class="gate-sparkle s1">✦</div>'
            f'  <div class="gate-sparkle s2">✧</div>'
            f'  <div class="gate-sparkle s3">✦</div>'
            f'  <div class="gate-chars">'
            f'    <div class="char-main">{char_img("whodat", width=148)}</div>'
            f'  </div>'
            f'  <div class="gate-bubble">'
            f'    {line_top}<br>'
            f'    {line_sub}'
            f'    <small>{GI["bubble_hint"]}</small>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with gate_right:
        # 한옥 대문 — 기와 지붕 + 풍경 + 단청 메달 + 두 개의 둥근 문고리
        st.markdown(
            f'<div class="door-wrap">'
            f'  <div class="door-roof">'
            f'    <div class="roof-tile"></div>'
            f'    <div class="roof-cap"></div>'
            f'    <div class="roof-chime">🎐</div>'
            f'  </div>'
            f'  <div class="door-card">'
            f'    <div class="door-eaves"></div>'
            f'    <div class="door-medallion" aria-hidden="true">'
            f'      <div class="med-petal"></div>'
            f'      <div class="med-petal"></div>'
            f'      <div class="med-petal"></div>'
            f'      <div class="med-petal"></div>'
            f'      <div class="med-core"></div>'
            f'    </div>'
            f'    <div class="door-knob left"></div>'
            f'    <div class="door-knob right"></div>'
            f'    <div class="door-hinges left"><span></span><span></span><span></span></div>'
            f'    <div class="door-hinges right"><span></span><span></span><span></span></div>'
            f'    <div class="door-title">{GI["door_title"]}</div>'
            f'    <div class="door-sub">{GI["door_sub"]}</div>',
            unsafe_allow_html=True,
        )
        # 무료 입장 — 비밀번호 없이, 다음 화면에서 닉네임만 정하면 시작
        # (진행은 그 닉네임으로 이 브라우저에 저장된다)
        if st.button(
            GI.get("trial_btn", "🎁 무료로 시작하기"),
            key="gate_trial_btn",
            use_container_width=True,
            type="primary",
        ):
            st.session_state.auth_ok = True
            st.session_state.auth_attempts = 0
            st.session_state.language = glang
            st.session_state._trial_mode = True
            st.session_state.pop("_gate_line_idx", None)
            st.session_state.pop("_gate_quote_idx", None)
            st.rerun()
        st.markdown(f'<div class="gate-free-note">{GI.get("trial_hint", "")}</div>',
                    unsafe_allow_html=True)
        # 운영자·심사용 비밀번호 — AI 사용 횟수 제한이 없다
        with st.form("pw_form", clear_on_submit=True):
            pw = st.text_input(
                "password",
                type="password",
                label_visibility="collapsed",
                placeholder=GI.get("pw_ph", "• • • • • •"),
                key="pw_input",
            )
            submitted = st.form_submit_button(
                GI["submit_first"] if attempts == 0 else GI["submit_retry"]
            )
        if attempts > 0:
            sw = GI["stamp_words"]
            stamp_word = (
                sw[0] if attempts < 3 else (sw[1] if attempts < 5 else sw[2])
            )
            st.markdown(
                f'<div class="door-err">'
                f'  <span class="door-err-stamp">×{attempts}</span>'
                f'  {GI["door_err_text"]}'
                f'  <span class="door-err-tag">{stamp_word}</span>'
                f'</div>',
                unsafe_allow_html=True,
            )
            # 3회 이상 실패 시 — 데모 신청 안내 (외부 평가자 이탈 방지)
            if attempts >= 3:
                _gate_help = {
                    "ko": ("🔑 비밀번호는 운영자용이오",
                           "그냥 위의 「무료로 시작하기」를 누르시면 되오."),
                    "en": ("🔑 The password is for staff only",
                           "Just press “Start for free” above."),
                    "ja": ("🔑 パスワードは運営者用でござる",
                           "上の「無料で始める」を押せば遊べまする。"),
                    "zh": ("🔑 密码仅供运营方使用",
                           "直接点上方的「免费开始」即可。"),
                }
                _gl = glang
                _h_t, _h_d = _gate_help.get(_gl, _gate_help["ko"])
                st.markdown(
                    f'<div class="gate-demo-help">'
                    f'  <b>{_h_t}</b><br/>'
                    f'  <small>{_h_d}</small>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        st.markdown('  </div></div>', unsafe_allow_html=True)

    # ── Why + How-to-play (refined: icon 분리 셀, 그라데이션) ──
    try:
        _corpus_n = len(load_corpus())
    except Exception:
        _corpus_n = 120
    try:
        from core.quest import COURSES as _COURSES
        _course_n = len(_COURSES)
    except Exception:
        _course_n = 8
    # ── 1줄 티저 (접힘 상태에서도 가치 노출) — 다국어 ──
    _teaser_html = ''.join(
        f'<span class="teaser-pill">'
        f'{t.format(course_n=_course_n, corpus_n=_corpus_n)}'
        f'</span>'
        for t in GI["teaser"]
    )
    st.markdown(
        f'<div class="gate-teaser">{_teaser_html}</div>',
        unsafe_allow_html=True,
    )

    # ── 정보 구역 단일 expander (4개 섹션 한꺼번에 접고 펴기) ──
    with st.expander(GI["info_expander"], expanded=False):
        # ① 왜 사초 AI?
        st.markdown(
            f'<div class="gate-why">'
            f'  <div class="gate-why-head">'
            f'    <span class="gate-why-title">✨ 왜 사초 AI?</span>'
            f'    <span class="gate-why-sub">범용 AI와 무엇이 다른가</span>'
            f'  </div>'
            f'  <div class="gate-why-grid">'
            f'    <div class="gate-why-cell">'
            f'      <div class="why-icon">🎮</div>'
            f'      <div class="why-body">'
            f'        <b>퀴즈는 무료</b>'
            f'        <p><b>{_corpus_n}건</b> 사료로 만든 문제를 얼마든지. AI 사관과의 대화도 5회 무료.</p>'
            f'      </div>'
            f'    </div>'
            f'    <div class="gate-why-cell">'
            f'      <div class="why-icon">🗺</div>'
            f'      <div class="why-body">'
            f'        <b>관광지·촬영지까지</b>'
            f'        <p>경복궁 안 7방·경주 첨성대·정동 손탁호텔. 도보 코스 <b>{_course_n}종</b>.</p>'
            f'      </div>'
            f'    </div>'
            f'    <div class="gate-why-cell">'
            f'      <div class="why-icon">🔍</div>'
            f'      <div class="why-body">'
            f'        <b>출처를 눌러 확인</b>'
            f'        <p>조선왕조실록 등 주요 사료를 원문과 연결. 사료에 없으면 "확인 불가"로 표시.</p>'
            f'      </div>'
            f'    </div>'
            f'    <div class="gate-why-cell">'
            f'      <div class="why-icon">⚖</div>'
            f'      <div class="why-body">'
            f'        <b>학설은 양면</b>'
            f'        <p>갈리는 사안은 양측 견해를 함께. 한·영·일·중 동시.</p>'
            f'      </div>'
            f'    </div>'
            f'  </div>'
            f'  <div class="gate-howto">'
            f'    <b>🎯 노는 법</b>'
            f'    <ol>'
            f'      <li>무료로 시작 → 닉네임 정하기 → 지도에서 가까운 사적 확인</li>'
            f'      <li>코스(정동·경복궁·북촌 등 {_course_n}종) 또는 자유 테마 선택</li>'
            f'      <li>4지선다 + 힌트(-3 사초) → 정답 시 +10~15 사초 (15초 이내 보너스)</li>'
            f'      <li>완주 → 칭호(사관의 으뜸·동무·견습) 획득</li>'
            f'    </ol>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        # ② 공공데이터 9종 출처
        st.markdown('<div style="height:14px;"></div>', unsafe_allow_html=True)
        st.markdown(
            '<h5 class="gate-section-h">📚 어떤 공공데이터로? — 출처 9종 · 라이선스</h5>',
            unsafe_allow_html=True,
        )
        st.markdown(_data_sources_html(), unsafe_allow_html=True)
        # ③ 차별성 매트릭스
        st.markdown('<div style="height:14px;"></div>', unsafe_allow_html=True)
        st.markdown(
            '<h5 class="gate-section-h">⚔ 범용 AI와 무엇이 다른가 — 4축 비교</h5>',
            unsafe_allow_html=True,
        )
        st.markdown(_diff_matrix_html(_corpus_n), unsafe_allow_html=True)

    # ── 오늘의 한 줄 (랜덤 명언) — 한국어 원문 + 영문 부제 ──
    # 형식: (원문, 출처, 영문 한 줄 부제 — 외국인이 의미 파악)
    quotes = [
        ("이 몸이 죽고 죽어 일백번 고쳐 죽어 …", "정몽주, 단심가",
         "Though this body die and die a hundred times… — Jeong Mong-ju, Song of a Loyal Heart"),
        ("나라가 있으면 무엇이든 할 수 있다", "안중근, 1909 옥중 단상",
         "With a nation, anything is possible. — An Jung-geun, prison reflection, 1909"),
        ("역사가 살아 있으면 나라는 다시 일어난다", "박은식, 한국통사",
         "Where history lives, a nation rises again. — Park Eun-sik, A Painful History of Korea"),
        ("오등은 자에 아 조선의 독립국임을 선언하노라", "기미독립선언서, 1919",
         "We hereby declare Korea an independent nation. — Declaration of Independence, 1919"),
        ("光被四表 化及萬方 — 빛이 사방을 덮고 교화가 만방에 미친다",
         "경복궁 광화문 명문",
         "Light covers the four directions, virtue reaches all lands. "
         "— Inscription, Gwanghwamun Gate, Gyeongbokgung"),
        ("人乃天 — 사람이 곧 하늘이다", "동학, 최제우",
         "Humans are heaven itself. — Donghak, Choe Je-u"),
        ("香遠益淸 — 향기는 멀수록 더 맑다", "경복궁 향원정 명문",
         "The farther the scent, the purer it grows. "
         "— Inscription, Hyangwonjeong Pavilion, Gyeongbokgung"),
        ("나는 이름 없는 사관이외다…", "(소관)",
         "I am but a nameless Sagwan… — The Lesser Recorder"),
        ("勤政 — 부지런히 정사를 돌본다", "경복궁 근정전 명문",
         "Diligence in governance. — Inscription, Geunjeongjeon Throne Hall, Gyeongbokgung"),
    ]
    # 동일 세션 동안 같은 인용 유지 (rerun 시 깜박임 방지)
    if "_gate_quote_idx" not in st.session_state:
        st.session_state._gate_quote_idx = _r.randrange(len(quotes))
    q = quotes[st.session_state._gate_quote_idx % len(quotes)]
    # 영문 부제 — 한국어 모드 사용자에겐 노출 안 함 (이미 원문 이해 가능)
    subtitle_html = (
        f'<div class="gate-quote-gloss">{q[2]}</div>' if glang != "ko" else ''
    )
    st.markdown(
        f'<div class="gate-scroll-wrap">'
        f'  <div class="scroll-rod scroll-rod-top"></div>'
        f'  <div class="gate-quote">'
        f'    <div class="gate-quote-seal">史草</div>'
        f'    <div class="gate-quote-mark">❝</div>'
        f'    <div class="gate-quote-text">{q[0]}</div>'
        f'    {subtitle_html}'
        f'    <div class="gate-quote-who">— {q[1]}</div>'
        f'  </div>'
        f'  <div class="scroll-rod scroll-rod-bottom"></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # ── 사관실 도장 푸터 (한자 史官室은 한·중·일 공통, jade·tag는 i18n) ──
    st.markdown(
        f'<div class="gate-foot">'
        f'  <span class="foot-stamp">史官室</span>'
        f'  <span class="foot-tag">{GI["foot_tag"]}</span>'
        f'  <span class="foot-stamp foot-stamp-jade">{GI["foot_jade"]}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if submitted:
        if pw == expected:
            st.session_state.auth_ok = True
            st.session_state.auth_attempts = 0
            # 게이트에서 선택한 언어를 메인 앱으로 승계 (한 번만 — 사용자가
            # 메인에서 다시 바꿀 수 있음)
            st.session_state.language = glang
            # 다음 게이트 진입 시 새 라인·새 인용 — 갱신
            st.session_state.pop("_gate_line_idx", None)
            st.session_state.pop("_gate_quote_idx", None)
            st.rerun()
        else:
            st.session_state.auth_attempts = attempts + 1
            st.session_state._just_failed = True
            st.rerun()


# V1 — 평가자 URL 토큰 자동 우회 (?reviewer=<token>)
# 심사위원·문체부 평가자가 30초 시연용으로 사용. 토큰은 Streamlit Secrets 의
# REVIEWER_TOKEN 또는 환경변수에 설정. 미설정 시 비활성 (안전).
def _expected_reviewer_token() -> str:
    try:
        v = st.secrets.get("REVIEWER_TOKEN", None)
        if v:
            return str(v).strip()
    except Exception:
        pass
    return os.getenv("REVIEWER_TOKEN", "").strip()


_rev_token = st.query_params.get("reviewer", "")
_expected_rev = _expected_reviewer_token()
if (_expected_rev and _rev_token and _rev_token == _expected_rev
        and not st.session_state.get("auth_ok")):
    st.session_state.auth_ok = True
    st.session_state.auth_attempts = 0
    st.session_state._reviewer_mode = True  # 추후 UI 표시용
    # 토큰을 URL 에서 제거 (보안 — 공유/스크린샷 노출 방지)
    try:
        st.query_params.clear()
    except Exception:
        pass

_pw = _expected_password()
if _pw and not st.session_state.get("auth_ok"):
    render_password_gate(_pw)
    st.stop()


# ─────────────────────────────────────────────────────────────
# 멀티 프로파일 게이트 — 사용자별 진행 분리
# (같은 브라우저를 여러 사용자가 쓸 때 데이터 섞임 방지)
# ─────────────────────────────────────────────────────────────

def _load_profile_into_session(nickname: str) -> None:
    """선택한 프로파일의 localStorage 데이터를 session_state 에 머지."""
    try:
        _data = _persist_load(nickname)
        if _data:
            from core.rag import load_corpus as _lc
            _persist_apply(st.session_state, _data, corpus_cards=_lc())
            # 예전에 중복으로 쌓여 저장된 점수 보정 — 지나온 단서 수를 넘을 수 없다
            st.session_state.course_score = min(
                st.session_state.course_score, st.session_state.course_idx
            )
        st.session_state.current_profile = nickname
        _set_current_profile(nickname)
        st.session_state._profile_loaded = True
        # 프로파일 전환 직후 한 번 강제 저장 (last_played_at 갱신)
        _persist_save_now()
    except Exception as _e:
        import sys as _sys
        print(f"[profile] load failed: {_e}", file=_sys.stderr)
        st.session_state.current_profile = nickname
        st.session_state._profile_loaded = True


def render_profile_picker() -> None:
    """닉네임 입장 화면 — 신규 닉네임 입력 또는 기존 프로파일 선택."""
    _ = UI_TEXT[st.session_state.language]  # 게이트에서 언어 승계됨
    st.markdown(
        f'<div class="profile-picker">'
        f'  <div class="profile-picker-card">'
        f'    <div class="profile-picker-char">{char_img("happy", width=120)}</div>'
        f'    <h2>{_["profile_welcome"]}</h2>'
        f'    <p class="profile-picker-sub">{_["profile_subtitle"]}</p>'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # 기존 프로파일 리스트
    _existing = _list_profiles()

    # R3 — 1위 chip (프로파일 2개 이상일 때만 노출, 경쟁 자극)
    if len(_existing) >= 2:
        _ranked = _rank_profiles(_existing, "credits")
        _leader = _top_profile(_ranked)
        if _leader and int(_leader.get("credits", 0)) > 0:
            st.markdown(
                f'<div class="profile-leader-chip">'
                f'{_["rank_top_chip"].format(name=_leader["nickname"], credits=int(_leader["credits"]))}'
                f'</div>',
                unsafe_allow_html=True,
            )

    # 마이그레이션 안내 — 구 단일 키 데이터 있고, 프로파일 0개일 때
    _show_migrate = (not _existing) and _has_legacy_state()

    # ── 닉네임 입력 ──
    with st.form("profile_form", clear_on_submit=False):
        new_nick = st.text_input(
            _["profile_input_label"],
            value="",
            max_chars=12,
            placeholder=_["profile_input_ph"],
            key="profile_new_nick",
        )
        submitted = st.form_submit_button(
            _["profile_start_btn"],
            use_container_width=True,
            type="primary",
        )
    if submitted:
        nick = (new_nick or "").strip()
        if not _is_valid_nickname(nick):
            st.error(_["profile_invalid"])
        elif len(_existing) >= _MAX_PROFILES and nick not in [
            p["nickname"] for p in _existing
        ]:
            st.warning(_["profile_max_reached"].format(n=_MAX_PROFILES))
        else:
            # 마이그레이션 — 구 단일 키 데이터 흡수 옵션
            _do_migrate = st.session_state.pop("_migrate_legacy", False)
            if _do_migrate:
                _migrate_legacy(nick)
                _clear_legacy()
            _load_profile_into_session(nick)
            st.rerun()

    # ── 마이그레이션 안내 (옵션) ──
    if _show_migrate:
        st.markdown(
            f'<div class="profile-migrate-card">'
            f'  <p>{_["profile_migrate_q"]}</p>'
            f'</div>',
            unsafe_allow_html=True,
        )
        _mc1, _mc2 = st.columns(2)
        with _mc1:
            if st.checkbox(_["profile_migrate_yes"],
                           value=st.session_state.get("_migrate_legacy", False),
                           key="_migrate_legacy_chk"):
                st.session_state._migrate_legacy = True
            else:
                st.session_state._migrate_legacy = False
        with _mc2:
            st.caption(_["profile_migrate_no"])

    # ── 기존 프로파일 리스트 ──
    if _existing:
        st.markdown(
            f'<h4 class="profile-existing-h">{_["profile_existing_h"]}</h4>',
            unsafe_allow_html=True,
        )
        for prof in _existing:
            pcol_a, pcol_b = st.columns([5, 1])
            with pcol_a:
                _meta = _["profile_meta_summary"].format(
                    credits=prof["credits"],
                    coll=prof["collection_n"],
                    done=prof["completed_n"],
                )
                if st.button(
                    f"👤  **{prof['nickname']}**  · {_meta}",
                    key=f"prof_pick_{prof['nickname']}",
                    use_container_width=True,
                ):
                    _load_profile_into_session(prof["nickname"])
                    st.rerun()
            with pcol_b:
                if st.button(
                    "🗑",
                    key=f"prof_del_{prof['nickname']}",
                    help=_["profile_delete_btn"],
                    use_container_width=True,
                ):
                    # 1-step 삭제 (확인은 toast로) — UX 단순화
                    _delete_profile(prof["nickname"])
                    try:
                        st.toast(_["profile_delete_done"], icon="🗑")
                    except Exception:
                        pass
                    st.rerun()


def _seed_demo_profile() -> None:
    """S2 — 데모 시드 프로파일 자동 채우기.
    심사위원이 ?demo=showcase URL 로 진입 시 한 번에 모든 기능 둘러볼 수 있게
    사초 80·컬렉션 18·완주 코스 2·연승 5 등 미리 채워둠."""
    nick = T.get("demo_seed_nickname", "심사위원")
    st.session_state.current_profile = nick
    _set_current_profile(nick)
    # 누적 통계
    st.session_state.credits = 80
    st.session_state.total_attempts = 12
    st.session_state.total_correct = 10
    st.session_state.current_streak = 3
    st.session_state.best_streak = 5
    # 완주 코스 2개 (정동 + 북촌)
    st.session_state.completed_courses = {"jeongdong", "bukchon_kpdh"}
    # 컬렉션 18개 — 다양한 시대·카테고리 샘플 (corpus 에서 ID 매핑)
    try:
        from core.rag import load_corpus as _lc_seed
        _seed_ids = [
            "sillok-001", "sillok-002", "sillok-007", "sillok-009", "sillok-010",  # 정동 코스
            "kculture-006", "kculture-015", "kculture-016", "kculture-017",  # 케데헌·북촌
            "place-003",  # 종묘
            "hist-003", "hist-004",  # 신라
            "gbg-001", "gbg-002", "gbg-003",  # 경복궁
            "place-001", "place-006",  # 경복궁·첨성대
            "mod-001",  # 근대
        ]
        _by_id = {c.id: c for c in _lc_seed()}
        st.session_state.collection = {
            cid: _by_id[cid] for cid in _seed_ids if cid in _by_id
        }
    except Exception:
        st.session_state.collection = {}
    # 코스는 중간 진행 X (시연자가 직접 시작)
    st.session_state.course_id = "gbg_inside"  # 경복궁 안 — premium tier 시연
    st.session_state.course_idx = 0
    st.session_state.course_score = 0
    st.session_state.course_finished = False
    st.session_state.play_mode = "course"
    st.session_state._profile_loaded = True
    st.session_state._is_demo_seed = True
    # 영속화 — 이후 새로고침에도 시드 상태 유지
    _persist_save_now()


# S2 — 데모 시드 URL 감지 (?demo=showcase) — 게이트 통과 + 현재 프로파일 X
#       조건일 때만 발동. 한 번 발동 후 URL 정리.
_demo_param = st.query_params.get("demo", "")
if (_demo_param == "showcase"
        and st.session_state.get("auth_ok")
        and not st.session_state.get("current_profile")
        and not st.session_state.get("_demo_seed_applied")):
    st.session_state._demo_seed_applied = True
    _seed_demo_profile()
    try:
        st.query_params.clear()
    except Exception:
        pass
    try:
        st.toast(T["demo_seed_toast"], icon="✨")
    except Exception:
        pass
    st.rerun()


# 프로파일 게이트 — 현재 프로파일 미설정 시 picker 노출
if not st.session_state.get("current_profile"):
    # localStorage 에 저장된 current 가 있으면 자동 복원
    _saved_current = _get_current_profile()
    if _saved_current and _is_valid_nickname(_saved_current):
        _load_profile_into_session(_saved_current)
        st.rerun()  # 로드 후 자연스러운 첫 render
    else:
        render_profile_picker()
        st.stop()


# 여백 데코 캐릭터는 답변 중에도 거슬려서 제거


# ─────────────────────────────────────────────────────────────
# 가로형 톱바
# ─────────────────────────────────────────────────────────────
_trial_sync()
bar_cols = st.container(key="topbar").columns([3.2, 1.0, 0.9, 0.9, 1.0, 0.85, 0.7, 0.65])

with bar_cols[0]:
    # D8 — 좌측 SVG 로고 제거 (수채화 캐릭터와 톤 불일치)
    # 실제 캐릭터 PNG (peeking 포즈) 만 텍스트 좌측에 배치
    st.markdown(
        f'<a href="?home=1" target="_self" class="topbar-logo-link" '
        f'title="첫 화면으로 돌아가기">'
        f'<div class="topbar-logo">'
        f'<div class="topbar-peek">{char_img("peeking", width=110)}</div>'
        f'<div class="topbar-text-wrap">'
        f'  <div class="brand">사초(史草) AI</div>'
        f'  <div class="brand-sub">{T["brand_sub"]}</div>'
        f'</div>'
        f'</div>'
        f'</a>',
        unsafe_allow_html=True,
    )
    # 프로파일 chip — 클릭 시 프로파일 선택 화면으로 (N3)
    # 오프라인 모드 ON 이면 배지 prefix (O5)
    # D5 — 인장(印) 미학으로 강조: 적색 BG + cream 텍스트 (다른 버튼과 차별)
    _cur_nick = st.session_state.get("current_profile", "")
    if _cur_nick:
        _chip_label = T["profile_chip_label"].format(name=_cur_nick)
        if st.session_state.get("offline_mode", False):
            _chip_label = f"{T['offline_badge']} · {_chip_label}"
        # 마커 div — sibling CSS 셀렉터 매칭용
        st.markdown(
            '<div class="topbar-profile-marker"></div>',
            unsafe_allow_html=True,
        )
        if st.button(
            _chip_label,
            key="topbar_profile_chip",
            help=T["profile_change_btn"],
            use_container_width=True,
        ):
            # 현재 진행은 이미 _persist_save_now 로 저장돼 있으므로 안전
            # 프로파일만 비워서 picker 로 돌아감
            st.session_state.current_profile = None
            st.session_state.pop("_profile_loaded", None)
            # picker 가 자동 복원하지 않도록 current 키도 비움
            try:
                from core.persistence import (
                    CURRENT_PROFILE_KEY as _CK,
                    _make_local_storage as _mls,
                )
                _ls = _mls()
                if _ls is not None:
                    try:
                        _ls.deleteItem(_CK)
                    except Exception:
                        pass
            except Exception:
                pass
            st.rerun()

with bar_cols[1]:
    # 게임 모드 토글 (퀘스트 ↔ 자유 대화)
    view_options = {
        T["mode_quest"]: "quest",
        T["mode_chat"]:  "chat",
    }
    inv_v = {v: k for k, v in view_options.items()}
    current_view = "chat" if st.session_state.view == "chat" else "quest"
    new_view_label = st.selectbox(
        "view",
        list(view_options.keys()),
        index=list(view_options.keys()).index(inv_v.get(current_view, T["mode_quest"])),
        label_visibility="collapsed",
        key="view_select",
    )
    new_view = view_options[new_view_label]
    # collection view 에서 토글하면 → 선택한 view 로 이동 (이전 버전은 무반응 버그)
    if new_view != current_view:
        st.session_state.view = new_view
        st.rerun()

with bar_cols[2]:
    lang_options = {"한국어": "ko", "English": "en", "日本語": "ja", "中文 (简体)": "zh"}
    inv = {v: k for k, v in lang_options.items()}
    lang_label = st.selectbox(
        "language",
        list(lang_options.keys()),
        index=list(lang_options.keys()).index(inv[st.session_state.language]),
        label_visibility="collapsed",
        key="lang_select",
    )
    if lang_options[lang_label] != st.session_state.language:
        # 언어만 바뀜 — 대화·퀘스트 진행 자체는 보존. 진행 중 문제·답변은
        # 이전 언어 그대로 표시되므로, 사용자에게 안내 toast 한 번.
        _prev = st.session_state.language
        st.session_state.language = lang_options[lang_label]
        _toast_lang_notice = {
            "ko": ("📜 다음 문제·답변부터 한국어로 표기되오", "🌐"),
            "en": ("📜 New language applies from the next question/answer", "🌐"),
            "ja": ("📜 次の問題・回答から日本語で表示されます", "🌐"),
            "zh": ("📜 下一道题/回答起以新语言显示", "🌐"),
        }
        # 현재 진행 중 카드/대화가 있을 때만 안내 (그렇지 않으면 불필요)
        _has_progress = (
            st.session_state.get("current_q") is not None
            or len(st.session_state.get("messages", [])) > 1
        )
        if _has_progress:
            _m, _i = _toast_lang_notice.get(
                lang_options[lang_label],
                _toast_lang_notice["ko"],
            )
            # 즉시 + 다음 quest 진입 시 한 번 더 (view 무관 노출 보장)
            try:
                st.toast(_m, icon=_i)
            except Exception:
                pass
            st.session_state._pending_toast = (_m, _i)
        _persist_save_now()  # 언어 변경 — 영속화 (다음 방문 시 자동 적용)
        st.rerun()

with bar_cols[3]:
    # 모드 라벨 — 4언어. 내부 키 "일반" / "가족 (만 8세+)" 는 호환 보존하되
    # 표시 라벨만 현재 언어로 (state 저장은 한글 키 그대로 — RAG·LLM prompt 호환)
    _MODE_LABELS = {
        "일반": T["mode_normal"],
        "가족 (만 8세+)": T["mode_family"],
    }
    _mode_keys = list(_MODE_LABELS.keys())
    _mode_display = [_MODE_LABELS[k] for k in _mode_keys]
    cur = _mode_keys.index(st.session_state.mode) if st.session_state.mode in _mode_keys else 0
    picked_label = st.selectbox(
        "mode",
        _mode_display,
        index=cur,
        label_visibility="collapsed",
        key="mode_select",
    )
    _new_mode = _mode_keys[_mode_display.index(picked_label)]
    if _new_mode != st.session_state.mode:
        st.session_state.mode = _new_mode
        _persist_save_now()  # 모드 변경 — 영속화

with bar_cols[4]:
    n_seen = len(st.session_state.collection)
    label = f"{T['collection_btn']} ({n_seen})" if n_seen else T["collection_btn"]
    is_in_collection = st.session_state.view == "collection"
    if st.button(label, key="btn_collection", use_container_width=True,
                 help="내가 마주한 사료 모음"):
        st.session_state.view = "quest" if is_in_collection else "collection"
        st.rerun()

with bar_cols[5]:
    # 🏆 랭킹 — 같은 브라우저 프로파일 비교
    _is_lb = st.session_state.view == "leaderboard"
    if st.button(T["rank_btn"], key="btn_leaderboard",
                 use_container_width=True,
                 help=T["rank_title"]):
        st.session_state.view = "quest" if _is_lb else "leaderboard"
        st.rerun()

with bar_cols[6]:
    with st.popover("⚙", use_container_width=True):
        # S1 — 사료 인덱스 페이지 진입 (학자·심사용 데이터 신뢰성)
        _is_src = st.session_state.view == "sources"
        if st.button(T["sources_btn"], key="popover_sources_btn",
                     use_container_width=True,
                     help=T["sources_title"]):
            st.session_state.view = "quest" if _is_src else "sources"
            st.rerun()
        st.markdown("---")
        st.markdown(f"**{T['settings_section']}**")
        st.session_state.show_rag_debug = st.toggle(
            T["toggle_rag_debug"],
            value=st.session_state.show_rag_debug,
        )
        st.session_state.show_map = st.toggle(
            T["toggle_show_map"],
            value=st.session_state.show_map,
        )
        # O3 — 오프라인 모드 토글 (박물관·관광지·지하철 등)
        # key="offline_mode" 로 widget ↔ session_state 자동 sync.
        # (이전 패턴: value=+key= 동시 사용 + 별도 state 수정 → Streamlit 충돌
        #  으로 토글 효과가 적용 안 되던 문제 해결)
        st.session_state.setdefault("offline_mode", False)
        _last_persisted = st.session_state.get(
            "_offline_persisted", st.session_state.offline_mode
        )
        st.toggle(
            T["offline_mode_label"],
            key="offline_mode",
            help=T["offline_mode_help"],
        )
        # 토글 변경 감지 → 영속화 (on_change callback 안 쓰는 안전 패턴)
        if st.session_state.offline_mode != _last_persisted:
            try:
                _persist_save_now()
                st.session_state._offline_persisted = st.session_state.offline_mode
            except Exception:
                pass
        # V3 — 글자크기 토글 (시니어 가독성 + 시연 시 큰 화면 잘 보이게)
        st.markdown("---")
        _fs_options = {
            T["font_size_small"]:  "small",
            T["font_size_normal"]: "normal",
            T["font_size_large"]:  "large",
        }
        _fs_keys = list(_fs_options.values())
        _cur_fs = st.session_state.get("font_size", "normal")
        if _cur_fs not in _fs_keys:
            _cur_fs = "normal"
        _picked_fs = st.radio(
            T["font_size_label"],
            list(_fs_options.keys()),
            index=_fs_keys.index(_cur_fs),
            key="font_size_picker",
            horizontal=True,
        )
        _new_fs = _fs_options[_picked_fs]
        if _new_fs != _cur_fs:
            st.session_state.font_size = _new_fs
            st.rerun()
        st.markdown("---")
        # ── 데이터·차별성 패널 (로그인 후에도 검토 가능) ──
        try:
            _corpus_n_pop = len(load_corpus())
        except Exception:
            _corpus_n_pop = 0
        with st.expander(T["popover_sources_h"], expanded=False):
            st.markdown(_data_sources_html(), unsafe_allow_html=True)
        with st.expander(T["popover_diff_h"], expanded=False):
            st.markdown(_diff_matrix_html(_corpus_n_pop),
                        unsafe_allow_html=True)
        st.markdown("---")
        st.markdown(
            f"**API 키**: {'✨ 깨어 있음' if api_key_present else '💤 잠들어 있음'}"
        )
        if st.session_state.messages:
            export_payload = {
                "exported_at": datetime.utcnow().isoformat() + "Z",
                "language": st.session_state.language,
                "mode": st.session_state.mode,
                "messages": [
                    {
                        "role": m["role"],
                        "content": m["content"],
                        "badge": m.get("badge"),
                        "source_ids": m.get("source_ids", []),
                        "usage": m.get("usage"),
                    }
                    for m in st.session_state.messages
                ],
            }
            st.download_button(
                label=T["export_label"],
                data=json.dumps(export_payload, ensure_ascii=False, indent=2),
                file_name=f"sagwan_chat_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json",
                mime="application/json",
                use_container_width=True,
            )

        # ── P5: 진행 상태 초기화 (위험) — 2단계 확인 ──
        st.markdown("---")
        with st.expander(T["reset_state_label"], expanded=False):
            st.caption(T["reset_state_help"])
            _reset_confirm = st.checkbox(
                "✓ 위 사실을 확인했소이다" if st.session_state.language == "ko"
                else ("✓ Confirmed" if st.session_state.language == "en"
                      else ("✓ 確認しました" if st.session_state.language == "ja"
                            else "✓ 已确认")),
                key="reset_state_confirm",
            )
            if _reset_confirm and st.button(
                T["reset_state_btn"],
                key="reset_state_action",
                use_container_width=True,
            ):
                # 1) 현재 프로파일의 localStorage 데이터만 비움
                #    (다른 프로파일 + 프로파일 목록은 보존)
                try:
                    _persist_clear()  # nickname=None → current 프로파일 대상
                except Exception:
                    pass
                # 2) session_state 의 영속화 대상 키 모두 기본값으로
                #    current_profile 은 유지 (사용자 자기 두루마리에 머무름)
                _wipe_keys = (
                    "credits", "streak", "current_streak", "best_streak",
                    "total_attempts", "total_correct",
                    "collection", "completed_courses",
                    "course_idx", "course_score", "course_finished",
                    "q_seen_ids", "messages", "current_q",
                    "eliminated_options", "qtypes_per_card",
                    "_resume_dismissed",
                )
                for _wk in _wipe_keys:
                    st.session_state.pop(_wk, None)
                st.success(T["reset_state_done"])
                # 다음 rerun 에 init_state 가 기본값 채워줌
                st.rerun()

with bar_cols[7]:
    if st.button("리셋", help=T["reset_label"], use_container_width=True):
        st.session_state.messages = []
        st.session_state.collection = {}
        st.session_state.view = "quest"
        st.session_state.current_q = None
        st.session_state.q_answered = False
        st.session_state.credits = 0
        st.session_state.streak = 0
        st.session_state.total_attempts = 0
        st.session_state.total_correct = 0
        st.session_state.q_seen_ids = []
        # 코스 진행 + 부수 상태 초기화 (이전엔 누락돼 중간에 🔄 누르면 어색)
        st.session_state.course_idx = 0
        st.session_state.course_score = 0
        st.session_state.course_finished = False
        st.session_state.completed_courses = set()
        st.session_state.eliminated_options = []
        st.session_state.qtypes_per_card = {}
        # 랜딩 지도 표시 모드도 기본값 복귀 (크게 보기로 둔 채 리셋하면 어색)
        st.session_state.landing_map_collapsed = False
        st.session_state.landing_map_expanded = False
        st.session_state._resume_dismissed = False
        # 영속화 — localStorage 도 함께 비움 (안 그러면 새로고침 시 복귀)
        try:
            _persist_clear()
        except Exception:
            pass
        st.rerun()

if _is_trial():
    _trial_slot = st.empty()
    _trial_note()


# ─────────────────────────────────────────────────────────────
# 헤더 (큰 사관 + 말풍선 타이틀 + 빼꼼 캐릭터)
# ─────────────────────────────────────────────────────────────
HEADER_TEXT = {
    "ko": ("사관(史官)과 두런두런",
           "고조선부터 광복까지 — 주요 사료를 원문과 연결. 학설이 갈리면 양측 견해를 함께."),
    "en": ("Chatting with the Sleepy Sagwan",
           "Gojoseon to the 1945 Liberation — key records link to the original text, with multiple scholarly views where they exist."),
    "ja": ("ねむたい史官とぽつぽつ",
           "古朝鮮から光復まで — 主な史料は原典にリンク。学説が分かれる事案は両論併記。"),
    "zh": ("和犯困的史官闲谈",
           "从古朝鲜到光复 — 主要史料附原典链接,学界争议则并列双方观点。"),
}
# Hero 헤더 — 자유 대화(chat) 뷰에서만 노출.
# hero_scene.png 있으면 wide banner mode / 없으면 char-row hero 폴백
if st.session_state.view == "chat":
    title, subtitle = HEADER_TEXT[st.session_state.language]
    _hero_b64 = asset_b64("hero_scene.png")
    if _hero_b64:
        # 전용 wide banner — 사관 책상 일러스트 (캐싱된 base64)
        st.markdown(
            f'<div class="hero hero-scene-mode">'
            f'  <div class="hero-banner">'
            f'    <img src="data:image/png;base64,{_hero_b64}" '
            f'         alt="사관의 책상" />'
            f'  </div>'
            f'  <div class="hero-text">'
            f'    <h1>📜 {title}</h1>'
            f'    <p>{subtitle}</p>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
    else:
        # Fallback — 기존 캐릭터-row hero
        st.markdown(
            f'<div class="hero">'
            f'  <div class="hero-char">{char_img("cheek", width=170)}</div>'
            f'  <div class="hero-text">'
            f'    <h1>📜 {title}</h1>'
            f'    <p>{subtitle}</p>'
            f'  </div>'
            f'  <div class="hero-peek">{char_img("hmm", width=110)}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )


# ─────────────────────────────────────────────────────────────
# 뷰 분기 — 사료 보관함이면 본 페이지에서 종료 (헤더는 위에서 이미 그려졌음)
# ─────────────────────────────────────────────────────────────
def _source_authority(url: str) -> str:
    """URL에서 출처 기관을 식별해 사용자에게 신뢰도 라벨로 노출."""
    if not url:
        return "참고 자료"
    if "sillok.history.go.kr" in url:
        return "🏛 조선왕조실록 (국사편찬위원회)"
    if "sjw.history.go.kr" in url:
        return "🏛 승정원일기 (국사편찬위원회)"
    if "db.history.go.kr" in url:
        return "🏛 한국사데이터베이스 (국사편찬위원회)"
    if "itkc.or.kr" in url:
        return "🏛 한국고전번역원"
    if "royalpalace.go.kr" in url or "cha.go.kr" in url or "cdg.go.kr" in url:
        return "🏛 문화재청·궁능유적본부"
    if "go.kr" in url:
        return "🏛 정부·공공기관"
    if "or.kr" in url:
        return "📚 비영리·학술기관"
    return "📚 참고 자료"


def _place_links(c: SourceCard) -> str:
    """장소 좌표 + 제목으로 지도·사진·카카오·관광공사(다국어) 링크 생성."""
    import urllib.parse as up
    bits = []
    title_raw = c.title.split("—")[0].strip()
    place_raw = c.place.split("(")[0].strip()
    title_q = up.quote(title_raw)
    place_q = up.quote(place_raw)
    has_coords = bool(c.place_coords) and len(c.place_coords) == 2

    # 1) 카카오맵 — 한국 관광지엔 가장 정확 (좌표 + 제목 deep link)
    if has_coords:
        lon, lat = c.place_coords
        # KakaoMap Link API: /link/map/{name},{lat},{lng}
        kakao_url = f"https://map.kakao.com/link/map/{title_q},{lat},{lon}"
        bits.append(
            f'<a class="place-link kakao-link" href="{kakao_url}" target="_blank" '
            f'rel="noopener" title="카카오맵에서 위치 확인">'
            f'{T["kakao_map"]}</a>'
        )
        # 2) 거리뷰(로드뷰) — 네이버 파노라마 (Kakao 의 urlX/urlY 는 KATEC
        # 좌표계라 WGS84 위경도가 자동 변환되지 않음. 네이버는 c={lng},{lat}
        # 에 ,dh suffix 로 거리뷰 패널을 안정적으로 띄움)
        naver_pano = (
            f"https://map.naver.com/v5/?c={lon},{lat},17,0,0,0,dh"
        )
        bits.append(
            f'<a class="place-link roadview-link" href="{naver_pano}" target="_blank" '
            f'rel="noopener" '
            f'title="네이버 거리뷰로 현장 360° 파노라마 진입 — 카카오맵 화면에서도 「로드뷰」 버튼으로 가능">'
            f'{T["kakao_roadview"]}</a>'
        )

    # 3) Google Maps — 다국어 사용자 / 좌표 없으면 검색
    if has_coords:
        lon, lat = c.place_coords
        gmap = f"https://www.google.com/maps?q={lat},{lon}({title_q})"
    else:
        gmap = f"https://www.google.com/maps/search/{title_q}"
    bits.append(
        f'<a class="place-link" href="{gmap}" target="_blank" rel="noopener">'
        f'{T["map_open"]}</a>'
    )

    # 4) 사진 검색 — 한국어는 네이버, 외국어는 Google 이미지
    lang = st.session_state.language
    if lang == "ko":
        img = f"https://search.naver.com/search.naver?where=image&query={place_q}"
    else:
        img = f"https://www.google.com/search?tbm=isch&q={place_q}"
    bits.append(
        f'<a class="place-link" href="{img}" target="_blank" rel="noopener">'
        f'{T["photo_search"]}</a>'
    )

    # 3) 한국관광공사 Visit Korea — 다국어 (TourAPI 4.0 데이터 기반 공식 안내)
    visit_domain = {
        "ko": "korean.visitkorea.or.kr",
        "en": "english.visitkorea.or.kr",
        "ja": "japanese.visitkorea.or.kr",
        "zh": "chinese.visitkorea.or.kr",
    }.get(lang, "english.visitkorea.or.kr")
    visit_url = (
        f"https://{visit_domain}/search/search_list.do?keyword={place_q}"
    )
    bits.append(
        f'<a class="place-link" href="{visit_url}" target="_blank" rel="noopener" '
        f'title="한국관광공사 — TourAPI 4.0 기반 공식 안내">'
        f'{T["tour_info"]}</a>'
    )

    # 4) KTO Odii 오디오가이드 — 다국어 (관광 명소 한정, 추상 entry는 제외)
    abstract = any(s in (c.place or "").lower()
                   for s in ["전국", "한국 무속", "전통 사후세계", "조선 전체"])
    if not abstract:
        odii_url = f"https://www.odii.or.kr/search/main?keyword={place_q}"
        bits.append(
            f'<a class="place-link" href="{odii_url}" target="_blank" rel="noopener" '
            f'title="문화체육관광부·한국관광공사 무료 다국어 오디오가이드">'
            f'{T["audio_guide"]}</a>'
        )

    return " ".join(bits)


def _special_dataset_chip(c: SourceCard) -> str:
    """공모전 특별제공 데이터셋(한복·국악·문양) 활용 카드 칩.

    우선순위: ``c.dataset_tags`` 명시 → 본문 키워드 폴백.
    """
    explicit = set(getattr(c, "dataset_tags", []) or [])
    chips: list[str] = []

    if explicit:
        if "hanbok" in explicit:
            chips.append(
                '<span class="dataset-chip" '
                'title="공모전 특별제공: 한국공예·디자인문화진흥원 한복 데이터셋">'
                '👘 한복 데이터셋</span>'
            )
        if "gugak" in explicit:
            chips.append(
                '<span class="dataset-chip" '
                'title="공모전 특별제공: 국립국악원 자료">'
                '🎶 국악 데이터셋</span>'
            )
        if "pattern" in explicit:
            chips.append(
                '<span class="dataset-chip" '
                'title="공모전 특별제공: 전통문양 데이터셋">'
                '🌀 전통문양 데이터셋</span>'
            )
        return ' '.join(chips)

    # 폴백 — 키워드 기반 추측 (정확도 낮음)
    text = " ".join([c.title or "", c.summary or "",
                     " ".join(c.tags or []), c.id or ""])
    if c.id.startswith("kculture-") or any(
        k in text for k in ["한복", "곤룡포", "단령", "철릭", "장신구",
                              "갓", "비녀", "당의"]
    ):
        chips.append(
            '<span class="dataset-chip" '
            'title="공모전 특별제공: 한국공예·디자인문화진흥원 한복·전통문양 (추정)">'
            '👘 한복·문양 데이터셋</span>'
        )
    if any(k in text for k in ["국악", "판소리", "민요", "장단", "굿거리",
                                 "사물놀이", "아악", "정악", "종묘제례악"]):
        chips.append(
            '<span class="dataset-chip" '
            'title="공모전 특별제공: 국립국악원 자료 (추정)">'
            '🎶 국악 데이터셋</span>'
        )
    if any(k in text for k in ["문양", "단청", "기와", "전통 문양", "오방색"]):
        chips.append(
            '<span class="dataset-chip" '
            'title="공모전 특별제공: 전통문양 데이터셋 (추정)">'
            '🌀 전통문양</span>'
        )
    return ' '.join(chips)


def _nearby_tour_chip(c: SourceCard) -> str:
    """TourAPI 4.0 enrichment 결과 — 주변 KTO 등재 명소 N곳 칩."""
    side = getattr(c, "tour_nearby", None)
    if not side:
        return ''
    spots = side.get("spots") or []
    if not spots:
        return ''
    radius = side.get("radius_m", 500)
    top = spots[:3]
    names = " · ".join(s["title"] for s in top)
    tip = (
        f"한국관광공사 TourAPI 4.0 · 반경 {radius}m: {names}"
        + (f" 외 {len(spots) - 3}곳" if len(spots) > 3 else "")
    )
    return (
        f'<span class="dataset-chip nearby-chip" title="{tip}">'
        f'🏞 주변 명소 {len(spots)}곳 · TourAPI</span>'
    )


def _display_text(text: str, cards: list[SourceCard]) -> str:
    """AI 글을 화면용으로 — 사료 id 는 카드 번호로, 굵은 글씨는 깨지지 않게."""
    titles = {c.id: c.title for c in load_corpus()}
    return fix_bold(number_markers(text, cards, titles))


def render_evidence_cards(cards: list[SourceCard]) -> None:
    if not cards:
        return
    st.markdown(f"##### {T['evidence_header']}")
    for n, c in enumerate(cards, start=1):
        authority = _source_authority(c.source_url)
        chip_html = " ".join(
            x for x in [_special_dataset_chip(c), _nearby_tour_chip(c)] if x
        )
        special_html = (
            f'<div class="dataset-chips">{chip_html}</div>' if chip_html else ''
        )
        # 원문 발췌 + 라이선스는 기본 접힘 (정보 과부하 감소).
        # HTML <details> 사용 — Streamlit rerun 없이 클라이언트 토글.
        st.markdown(
            f'<div class="evidence-card">'
            f'<h4>📜 {T["evidence_id"]} {n} · {c.title}</h4>'
            f'<div class="meta">📅 {c.date} &nbsp;|&nbsp; 📍 {c.place} '
            f'&nbsp;|&nbsp; 📖 {c.source}</div>'
            f'{special_html}'
            f'<div class="body">{c.summary}</div>'
            f'<details class="evidence-details">'
            f'  <summary>📖 원문 발췌 · 라이선스 보기</summary>'
            f'  <div class="body" style="margin-top:8px;color:#5C4A33;font-size:13px;">'
            f'    <b>{T["original_excerpt"]}</b>: <em>{c.original_text}</em>'
            f'  </div>'
            f'  <div class="license-tag">📄 {c.license}</div>'
            f'</details>'
            f'<div class="place-row">{_place_links(c)}</div>'
            f'<div class="verify-row">'
            f'<a class="verify-btn" href="{c.source_url}" target="_blank" '
            f'rel="noopener">🔍 {T["view_source"]}</a>'
            f'<span class="source-authority">{authority}</span>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True,
        )


def render_evidence_map(cards: list[SourceCard]) -> None:
    if not st.session_state.show_map or not cards:
        return
    rows = [
        {"lat": c.place_coords[1], "lon": c.place_coords[0]}
        for c in cards if c.place_coords and len(c.place_coords) == 2
    ]
    if not rows:
        return
    st.markdown(f"##### {T['map_title']}")
    st.map(pd.DataFrame(rows), size=40, zoom=14)


def _site_category(card: SourceCard) -> tuple[str, str, str]:
    """카테고리 식별 — (이모지 아이콘, 색, 라벨). 마커 색상으로도 구분."""
    text = " ".join([card.title, card.place, " ".join(card.tags), card.id])

    if card.id.startswith("kculture-"):
        return "🎬", "#C97064", "K-콘텐츠"
    if card.id.startswith("gbg-"):
        return "🏯", "#8C5A2E", "경복궁 내"
    if card.id.startswith("dsg-"):
        return "🏛", "#B8763C", "덕수궁 내"
    if any(k in text for k in ["임진왜란", "한산", "명량", "병자호란", "삼전도",
                                 "진주성", "남한산성", "위화도"]):
        return "⚔", "#5B4438", "전적지"
    if any(k in text for k in ["불국사", "석굴암", "첨성대", "안압지", "월지",
                                 "정림사", "무령왕릉", "종묘", "도담삼봉", "사인암"]):
        return "🗿", "#7A6240", "유적·유물"
    if any(k in text for k in ["3.1운동", "안중근", "윤봉길", "유관순", "임시정부",
                                 "광복", "독립", "의병", "광주학생", "광복군",
                                 "신간회", "의열단", "이회영", "한일강제병합", "한국전쟁",
                                 "을사늑약", "을미사변", "아관파천"]):
        return "🇰🇷", "#A04030", "독립·근대"
    if any(k in text for k in ["경복궁", "창덕궁", "창경궁", "덕수궁", "경운궁",
                                 "수원화성", "경기전", "오죽헌", "도산서원", "하회"]):
        return "🏯", "#8C1D18", "궁궐·서원"
    if any(k in text for k in ["단양", "강릉", "안동", "전주", "공주", "부여", "경주",
                                 "정동", "관광지"]):
        return "🏞", "#5A7A3B", "자연·관광"
    return "📜", "#A8554A", "사료"


_LANDING_LEGEND = [
    ("🏯", "궁궐·서원"),
    ("🏛", "궁궐 내부"),
    ("🗿", "유적·유물"),
    ("⚔",  "전적지"),
    ("🇰🇷", "독립·근대"),
    ("🏞", "자연·관광"),
    ("🎬", "K-콘텐츠"),
    ("📜", "사료"),
    ("👤", "내 위치"),
]


def render_landing_map() -> None:
    """게임 진입 화면 상단 — 모든 게임 장소를 카테고리별 아이콘으로 표시.
    사용자 위치가 있으면 함께 표시. 클릭 시 popup 으로 장소 안내.
    """
    if not st.session_state.show_map:
        return

    corpus = load_corpus()
    # 좌표가 있는 entry만 (K-콘텐츠 추상 entry 일부는 제외)
    valid = []
    for c in corpus:
        if not c.place_coords or len(c.place_coords) != 2:
            continue
        # 의미 없는 일반/전국 위치는 스킵
        place_lower = c.place.lower()
        if any(s in place_lower for s in ["전국", "한국 무속", "전통 사후세계"]):
            continue
        valid.append(c)

    user_loc = st.session_state.user_geo
    # landing_map_collapsed / landing_map_expanded 는 init_state 에서 초기화됨

    # D13 — 헤더 깔끔하게 (이모지 제거, 미니멀 타이포)
    user_loc_status = (
        f'{user_loc[0]:.4f}, {user_loc[1]:.4f}' if user_loc else '미설정'
    )
    head_col_l, head_col_m, head_col_r = st.container(
        key="landing_map_bar").columns([5, 1, 1])
    with head_col_l:
        st.markdown(
            '<div class="landing-map-head">'
            '  <div>'
            '    <h5 style="margin:0;border:none;text-transform:none;">'
            f'      장소 둘러보기 · <span style="color:var(--red-deep);font-weight:700;">{len(valid)}곳</span>'
            '    </h5>'
            '    <span class="landing-map-sub">'
            '      핀을 누르면 장소 안내, 모드를 골라 시작하세요'
            '    </span>'
            '  </div>'
            '  <div class="landing-map-geo">'
            f'    <span class="geo-status">내 위치 · <b>{user_loc_status}</b></span>'
            '  </div>'
            '</div>',
            unsafe_allow_html=True,
        )
    with head_col_m:
        expand_label = (
            "보통" if st.session_state.landing_map_expanded else "크게"
        )
        if st.button(expand_label, key="landing_map_expand_toggle",
                     use_container_width=True,
                     help="지도를 크게 펼쳐 자유롭게 줌·이동"):
            st.session_state.landing_map_expanded = \
                not st.session_state.landing_map_expanded
            if st.session_state.landing_map_expanded:
                st.session_state.landing_map_collapsed = False
            st.rerun()
    with head_col_r:
        toggle_label = (
            "펼치기" if st.session_state.landing_map_collapsed else "접기"
        )
        if st.button(toggle_label, key="landing_map_toggle",
                     use_container_width=True,
                     help="지도를 접으면 모드 선택까지 빠르게 이동"):
            st.session_state.landing_map_collapsed = \
                not st.session_state.landing_map_collapsed
            st.rerun()

    if st.session_state.landing_map_collapsed:
        st.markdown(
            '<div class="landing-map-collapsed-hint">'
            '  지도 접힘 — 위의 "펼치기"로 다시 보기'
            '</div>',
            unsafe_allow_html=True,
        )
        return
    # 위치 권한 버튼 — expander 안에 숨기지 않고 헤더 옆에 노출 (한 번이면 끝)
    if not user_loc:
        geo_l, geo_r = st.columns([1, 3])
        with geo_l:
            _loc = geo_button("loc_map", st.session_state.language)
        with geo_r:
            st.markdown(
                '<div class="geo-hint">버튼을 누르면 '
                '<b>내 위치를 지도에 표시</b>하고, 가까운 사적부터 '
                '문제를 받을 수 있소이다 (브라우저 권한 허용).</div>',
                unsafe_allow_html=True,
            )
        if _loc:
            st.session_state.user_geo = _loc
            st.rerun()

    try:
        import folium
        from streamlit_folium import st_folium

        # 중심: 사용자 위치 우선, 없으면 광화문 (초기 마운트 1회만)
        # NOTE: 이전엔 returned_objects=[center,zoom] 으로 매 pan/zoom rerun → Map
        # 객체가 새 location 으로 재생성되며 사용자 줌·팬을 덮어쓰는 버그가 있었다.
        # key + returned_objects=[] 조합으로 컴포넌트 내부가 줌·팬 보존하도록 변경.
        if user_loc:
            center = list(user_loc)
            zoom = 14
        else:
            center = [37.5759, 126.9769]  # 광화문
            zoom = 11

        m = folium.Map(
            location=center, zoom_start=zoom,
            tiles="OpenStreetMap",
        )

        for c in valid:
            icon, color, label = _site_category(c)
            popup_html = (
                f'<div style="font-family:\'Apple SD Gothic Neo\',\'Malgun Gothic\',serif;font-size:13px;width:240px;">'
                f'<div style="font-weight:700;color:{color};margin-bottom:4px;">'
                f'{icon} {c.title}</div>'
                f'<div style="color:#666;font-size:11.5px;margin-bottom:3px;">'
                f'📍 {c.place}</div>'
                f'<div style="color:#888;font-size:11px;font-style:italic;">'
                f'{label} · {c.era}</div>'
                f'</div>'
            )
            folium.Marker(
                [c.place_coords[1], c.place_coords[0]],
                tooltip=f"{icon} {c.title}",
                popup=folium.Popup(popup_html, max_width=280),
                icon=folium.DivIcon(
                    html=(
                        f'<div style="font-size:22px;'
                        f'text-shadow:0 0 3px white, 0 0 5px white;">'
                        f'{icon}</div>'
                    ),
                    icon_size=(30, 30),
                    icon_anchor=(15, 15),
                ),
            ).add_to(m)

        if user_loc:
            folium.Marker(
                list(user_loc),
                tooltip="📍 내 위치",
                icon=folium.DivIcon(
                    html=(
                        '<div style="font-size:32px;'
                        'text-shadow:0 0 4px white, 0 0 8px white;">👤</div>'
                    ),
                    icon_size=(40, 40),
                    icon_anchor=(20, 32),
                ),
            ).add_to(m)
            # 반경 5km 원 (가까운 사적 시각화)
            folium.Circle(
                list(user_loc),
                radius=5000,
                color="#2E6418",
                weight=2,
                opacity=0.45,
                fill=True,
                fill_opacity=0.06,
            ).add_to(m)

        # 크게 보기 시 720 / 보통 340 / 모바일 CSS 추가 압축
        # key 만 사용 — 컴포넌트 내부가 줌·팬 보존, rerun 미트리거
        _map_h = 720 if st.session_state.get("landing_map_expanded") else 340
        _map_cls = (
            "landing-map-folium expanded"
            if st.session_state.get("landing_map_expanded")
            else "landing-map-folium"
        )
        # key 에 expanded 상태 포함 → 모드 전환 시 컴포넌트 새로 마운트되며 height 적용
        _map_key = (
            "landing_map_v2_big"
            if st.session_state.get("landing_map_expanded")
            else "landing_map_v2"
        )
        st.markdown(f'<div class="{_map_cls}">', unsafe_allow_html=True)
        st_folium(
            m, width=None, height=_map_h,
            key=_map_key,
            returned_objects=[],
        )
        st.markdown('</div>', unsafe_allow_html=True)

        # 범례 (legend)
        legend_html = '<div class="map-legend">'
        for icon, label in _LANDING_LEGEND:
            legend_html += f'<span><b>{icon}</b> {label}</span>'
        legend_html += '</div>'
        st.markdown(legend_html, unsafe_allow_html=True)

        # (위치 권한 버튼은 헤더로 승격됨 — 중복 노출 제거)
        return
    except ImportError:
        # 폴백: st.map (아이콘은 안 됨, 색상으로만)
        rows = []
        for c in valid:
            _, color, _ = _site_category(c)
            rows.append({
                "lat": c.place_coords[1],
                "lon": c.place_coords[0],
                "color": color,
                "size": 60,
            })
        if user_loc:
            rows.append({
                "lat": user_loc[0], "lon": user_loc[1],
                "color": "#2E6418", "size": 150,
            })
        if rows:
            st.map(pd.DataFrame(rows), size="size", color="color")


def render_course_map(course_id: str, current_idx: int,
                       user_loc: tuple[float, float] | None = None) -> None:
    """코스 모드 — Folium 지도에 모든 단서 마커 + 사용자 위치 표시.

    각 단서는 사관·두루마리 아이콘으로 표시 (📜 = 다음·🏛 = 지나온·👤 = 본인)
    """
    if not st.session_state.show_map:
        return
    from core.quest import COURSES
    course = COURSES.get(course_id)
    if not course:
        return

    corpus = load_corpus()
    cards = []
    for i, cid in enumerate(course["card_ids"]):
        card = next((c for c in corpus if c.id == cid), None)
        if card and card.place_coords and len(card.place_coords) == 2:
            cards.append((i, card))
    if not cards:
        return

    # Folium 사용 가능하면 풀 기능, 아니면 st.map 폴백
    try:
        import folium
        from streamlit_folium import st_folium

        # 중심 좌표 — 모든 단서의 평균.
        # 단서 인덱스가 바뀌면 컴포넌트 key 도 바뀌어 자동 재중앙화.
        avg_lat = sum(c.place_coords[1] for _, c in cards) / len(cards)
        avg_lon = sum(c.place_coords[0] for _, c in cards) / len(cards)
        course_zoom = 17

        st.markdown(
            "##### 🗺 코스 지도 — "
            "<span style='color:#C97064'>📜 현재</span> · "
            "<span style='color:#5C4A38'>🏛 지나온 곳</span> · "
            "<span style='color:#9A958C'>두루마리 다음</span>"
            + (" · <span style='color:#2E6418'>👤 내 위치</span>" if user_loc else ""),
            unsafe_allow_html=True,
        )

        m = folium.Map(
            location=[avg_lat, avg_lon], zoom_start=course_zoom,
            tiles="OpenStreetMap",
        )

        # 단서 마커
        for i, card in cards:
            is_current = (i == current_idx)
            is_done = (i < current_idx)
            if is_current:
                icon_html = '<div style="font-size:28px;">📜</div>'
                color = "#C97064"
            elif is_done:
                icon_html = '<div style="font-size:22px;opacity:0.7;">🏛</div>'
                color = "#5C4A38"
            else:
                icon_html = '<div style="font-size:22px;opacity:0.5;">📜</div>'
                color = "#9A958C"
            popup_html = (
                f'<div style="font-family:\'Apple SD Gothic Neo\',\'Malgun Gothic\',serif;font-size:13px;width:200px;">'
                f'<b>{i+1}. {card.title}</b><br>'
                f'<span style="color:#666;font-size:11.5px;">📍 {card.place}</span>'
                f'</div>'
            )
            folium.Marker(
                [card.place_coords[1], card.place_coords[0]],
                tooltip=f"{i+1}. {card.title}",
                popup=folium.Popup(popup_html, max_width=240),
                icon=folium.DivIcon(html=icon_html, icon_size=(36, 36),
                                    icon_anchor=(18, 18)),
            ).add_to(m)

        # 사용자 위치 (있으면)
        if user_loc:
            folium.Marker(
                list(user_loc),
                tooltip="내 위치",
                icon=folium.DivIcon(
                    html='<div style="font-size:30px;">👤</div>',
                    icon_size=(36, 36), icon_anchor=(18, 30),
                ),
            ).add_to(m)
            # 사용자 → 현재 단서 연결선
            cur_card = next((c for i, c in cards if i == current_idx), None)
            if cur_card:
                folium.PolyLine(
                    locations=[
                        list(user_loc),
                        [cur_card.place_coords[1], cur_card.place_coords[0]],
                    ],
                    color="#2E6418", weight=3, opacity=0.6, dash_array="6",
                ).add_to(m)

        # key 에 단서 인덱스 포함 → 단서 바뀌면 자동 재중앙화, 같은 단서 안에서는
        # 사용자 줌·팬 보존. returned_objects=[] 로 rerun 미트리거.
        st_folium(
            m, width=None, height=360,
            key=f"course_map_v2_{course_id}_{current_idx}",
            returned_objects=[],
        )
        return
    except ImportError:
        pass

    # 폴백: st.map
    rows = []
    for i, card in cards:
        rows.append({
            "lat": card.place_coords[1],
            "lon": card.place_coords[0],
            "size": 220 if i == current_idx else (90 if i < current_idx else 70),
            "color": "#C97064" if i == current_idx else ("#5C4A38" if i < current_idx else "#BFBAB1"),
        })
    if user_loc:
        rows.append({"lat": user_loc[0], "lon": user_loc[1],
                     "size": 180, "color": "#2E6418"})
    st.markdown("##### 🗺 코스 지도")
    st.map(pd.DataFrame(rows), size="size", color="color")


# ─────────────────────────────────────────────────────────────
# 📚 사료 인덱스 페이지 (S1) — 데이터 신뢰성·투명성 어필
# ─────────────────────────────────────────────────────────────

# 시대 그룹 — 22개 era 값을 학술적 시대로 묶음 (학자 관점 정렬)
_ERA_GROUPS = [
    ("고대",       ["고조선", "고구려", "백제", "신라", "통일신라"]),
    ("고려",       ["고려", "고려말", "고려·조선"]),
    ("조선",       ["조선", "조선 전기간", "조선 전기~현대", "조선~현대"]),
    ("조선말·대한제국",
                   ["조선말", "조선말~일제강점기", "조선말~현대", "대한제국",
                    "대한제국 → 일제강점기"]),
    ("일제강점기·광복", ["일제강점기", "광복"]),
    ("현대",       ["현대", "현대 (콘텐츠)", "현대 (발굴)"]),
]


def _era_group_of(era: str) -> str:
    """era 값 → 학술 그룹명. 매핑 없으면 era 그대로."""
    for group, eras in _ERA_GROUPS:
        if era in eras:
            return group
    return era or "기타"


def render_sources_index_page() -> None:
    """132건 1차 사료 인덱스 — 시대 그룹 + 검색 + 통계 + 출처 링크."""
    corpus = load_corpus()
    n_total = len(corpus)
    n_eras = len({_era_group_of(c.era or "") for c in corpus})
    n_places = len({c.place for c in corpus if c.place})

    # 헤더 + 통계
    st.markdown(
        f'<div class="sources-header">'
        f'  <div class="sources-char">{char_img("reviewing", width=110)}</div>'
        f'  <div class="sources-head-text">'
        f'    <h3>{T["sources_title"]}</h3>'
        f'    <p>{T["sources_subtitle"].format(n=n_total)}</p>'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    # 통계 3-col
    _sc1, _sc2, _sc3 = st.columns(3)
    with _sc1:
        st.metric(T["sources_stats_total"], n_total)
    with _sc2:
        st.metric(T["sources_stats_eras"], n_eras)
    with _sc3:
        st.metric(T["sources_stats_places"], n_places)

    # 필터
    f_col1, f_col2 = st.columns([2, 3])
    with f_col1:
        # 시대 옵션 — 카운트 포함
        from collections import Counter as _Counter
        _grp_counts = _Counter(_era_group_of(c.era or "") for c in corpus)
        era_options = {f"📅 {T['sources_filter_era_all']} ({n_total})": "전체"}
        for grp, eras in _ERA_GROUPS:
            cnt = _grp_counts.get(grp, 0)
            if cnt > 0:
                era_options[f"📅 {grp} ({cnt})"] = grp
        era_pick_label = st.selectbox(
            T["sources_filter_era"],
            list(era_options.keys()),
            index=0,
            key="src_era_sel",
        )
        era_pick = era_options[era_pick_label]
    with f_col2:
        q_search = st.text_input(
            T["sources_search_ph"],
            value="",
            placeholder=T["sources_search_ph"],
            key="src_search_q",
            label_visibility="collapsed",
        )

    # 필터링
    filtered = list(corpus)
    if era_pick != "전체":
        filtered = [c for c in filtered if _era_group_of(c.era or "") == era_pick]
    if q_search.strip():
        qlow = q_search.strip().lower()
        filtered = [
            c for c in filtered
            if qlow in (c.title or "").lower()
            or qlow in (c.place or "").lower()
            or qlow in (c.source or "").lower()
            or qlow in (c.summary or "").lower()
            or any(qlow in (p or "").lower() for p in (c.related_persons or []))
        ]

    if not filtered:
        st.markdown(
            f'<div class="empty-result-card">'
            f'  <div class="empty-result-char">{char_img("no_results", width=140)}</div>'
            f'  <div class="empty-result-text"><p>{T["sources_no_results"]}</p></div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    st.caption(f"📋 {len(filtered)} / {n_total}")

    # 시대 그룹별 묶어 렌더
    # 그룹 순서를 _ERA_GROUPS 정의 순으로
    group_order = [g for g, _ in _ERA_GROUPS]
    grouped: dict[str, list] = {g: [] for g in group_order}
    grouped["기타"] = []
    for c in filtered:
        g = _era_group_of(c.era or "")
        grouped.setdefault(g, []).append(c)

    for grp in list(group_order) + ["기타"]:
        cards = grouped.get(grp, [])
        if not cards:
            continue
        # 시대 그룹 헤더
        st.markdown(
            f'<h4 class="sources-group-h">{grp} <small>({len(cards)})</small></h4>',
            unsafe_allow_html=True,
        )
        # 카드를 시간순(date) 정렬 — 없는 건 뒤로
        cards.sort(key=lambda x: x.date or "9999")
        # 2-col 그리드
        cols = st.columns(2)
        for i, c in enumerate(cards):
            with cols[i % 2]:
                _date = c.date or "—"
                _place = c.place or "—"
                _source = c.source or "—"
                # 카드 (간소 — 클릭 시 details 펼침)
                st.markdown(
                    f'<div class="src-idx-card">'
                    f'  <div class="src-idx-id">{c.id}</div>'
                    f'  <h5 class="src-idx-title">{c.title}</h5>'
                    f'  <div class="src-idx-meta">'
                    f'    {T["sources_card_meta"].format(date=_date, place=_place)}'
                    f'  </div>'
                    f'  <div class="src-idx-source">'
                    f'    {T["sources_card_source"].format(source=_source)}'
                    f'  </div>'
                    f'  <details class="src-idx-details">'
                    f'    <summary>{c.summary[:80]}...</summary>'
                    f'    <p style="margin-top:6px;font-size:13px;'
                    f'color:#5C4A33;line-height:1.5;">{c.summary}</p>'
                    f'    <div style="margin-top:8px;font-size:12.5px;">'
                    f'      <a href="{c.source_url}" target="_blank">'
                    f'        {T["sources_card_link"]}'
                    f'      </a>'
                    f'    </div>'
                    f'  </details>'
                    f'</div>',
                    unsafe_allow_html=True,
                )


def _ranked_profiles_with_raw(sort_by: str = "credits") -> list[dict]:
    """랭킹용 — 모든 프로파일을 raw 데이터까지 enrich 해서 순위 부여.

    매번 localStorage 접근이 있어 성능 비용 있음 — 호출 시점 신중하게.
    """
    profs = _list_profiles()
    if not profs:
        return []
    enriched = _enrich_with_raw(profs, _persist_load)
    return _rank_profiles(enriched, sort_by)


def render_leaderboard_page() -> None:
    """🏆 두루마리 랭킹 페이지 — 같은 브라우저 프로파일 비교."""
    cur_nick = st.session_state.get("current_profile", "")
    sort_by = st.session_state.get("_rank_sort_by", "credits")
    if sort_by not in _SORT_KEYS:
        sort_by = "credits"

    # 헤더
    st.markdown(
        f'<div class="leaderboard-header">'
        f'  <div class="lb-char">{char_img("celebrate", width=110)}</div>'
        f'  <div class="lb-head-text">'
        f'    <h3>{T["rank_title"]}</h3>'
        f'    <p>{T["rank_subtitle"]}</p>'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # 정렬 selectbox
    _sort_labels = {
        "credits":     T["rank_sort_credits"],
        "collection":  T["rank_sort_collection"],
        "completed":   T["rank_sort_completed"],
        "best_streak": T["rank_sort_streak"],
        "accuracy":    T["rank_sort_accuracy"],
    }
    _sort_options = list(_sort_labels.values())
    _cur_idx = list(_sort_labels.keys()).index(sort_by)
    picked = st.selectbox(
        T["rank_sort_label"],
        _sort_options,
        index=_cur_idx,
        key="lb_sort_select",
    )
    new_sort = list(_sort_labels.keys())[_sort_options.index(picked)]
    if new_sort != sort_by:
        st.session_state._rank_sort_by = new_sort
        st.rerun()

    # 데이터 로드 + 순위
    ranked = _ranked_profiles_with_raw(sort_by)
    if not ranked:
        st.markdown(
            f'<div class="empty-result-card">'
            f'  <div class="empty-result-char">{char_img("no_results", width=140)}</div>'
            f'  <div class="empty-result-text"><p>{T["rank_empty"]}</p></div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    # 본인 단일 (혼자)인 경우 짧은 안내
    if len(ranked) == 1:
        st.info(T["rank_solo"])

    # 표시 값 + 보조 지표 매핑
    def _value_for(p: dict) -> str:
        v = p.get("_sort_val", 0)
        if sort_by == "accuracy":
            return "—" if v < 0 else f"{v}%"
        return str(v)

    def _extra_for(p: dict) -> str:
        """주 지표 외 보조 — 한눈에 다양한 면 보이게."""
        bits = []
        if sort_by != "credits":
            bits.append(f"📜 {int(p.get('credits', 0) or 0)}")
        if sort_by != "collection":
            bits.append(f"📚 {int(p.get('collection_n', 0) or 0)}")
        if sort_by != "completed":
            bits.append(f"🗺 {int(p.get('completed_n', 0) or 0)}")
        if sort_by != "best_streak":
            bits.append(f"🔥 {int(p.get('best_streak', 0) or 0)}")
        return " · ".join(bits[:3])

    medal = {1: "🥇", 2: "🥈", 3: "🥉"}

    rows_html = []
    for p in ranked:
        is_me = (p["nickname"] == cur_nick)
        m = medal.get(p["rank"], f"#{p['rank']}")
        row_cls = "lb-row" + (" lb-row-me" if is_me else "")
        rank_cls = "lb-rank lb-rank-top" if p["rank"] <= 3 else "lb-rank"
        you_tag = (
            f' <span class="lb-you">({T["rank_you_marker"]})</span>'
            if is_me else ''
        )
        rows_html.append(
            f'<div class="{row_cls}">'
            f'  <div class="{rank_cls}">{m}</div>'
            f'  <div class="lb-name">{p["nickname"]}{you_tag}</div>'
            f'  <div class="lb-value">{_value_for(p)}</div>'
            f'  <div class="lb-extra">{_extra_for(p)}</div>'
            f'</div>'
        )
    st.markdown(
        '<div class="leaderboard-list">' + ''.join(rows_html) + '</div>',
        unsafe_allow_html=True,
    )

    if sort_by == "accuracy":
        st.caption(T["rank_accuracy_note"])

    # 챌린지 메시지
    if cur_nick:
        chase = _chase_data(ranked, cur_nick, sort_by)
        if chase:
            _unit = {
                "credits":     " 사초" if st.session_state.language == "ko" else (
                    " Sacho" if st.session_state.language == "en" else
                    (" 史草" if st.session_state.language == "ja" else " 史草")),
                "collection":  "",
                "completed":   "",
                "best_streak": "",
                "accuracy":    "%",
            }.get(sort_by, "")
            st.markdown(
                f'<div class="lb-chase-msg">'
                f'{T["rank_chase_msg"].format(leader=chase["leader"]["nickname"], gap=chase["gap"], unit=_unit)}'
                f'</div>',
                unsafe_allow_html=True,
            )
        else:
            # 본인 1등 (또는 혼자) → 격려 멘트
            me = next((p for p in ranked if p["nickname"] == cur_nick), None)
            if me and me["rank"] == 1 and len(ranked) > 1:
                st.markdown(
                    f'<div class="lb-chase-msg lb-chase-first">{T["rank_im_first"]}</div>',
                    unsafe_allow_html=True,
                )


def render_collection_page() -> None:
    """사관과 함께 본 사료 보관함."""
    cards = list(st.session_state.collection.values())
    n = len(cards)

    if n == 0:
        # 언어별 3단계 미니 가이드 — '어떻게 사료를 모으나' 시각화 (P2-4)
        _empty_steps = {
            "ko": [("1", "🗺 코스 고르기"),
                   ("2", "🎯 문제 풀기"),
                   ("3", "📜 정답 시 자동 보관")],
            "en": [("1", "🗺 Pick a course"),
                   ("2", "🎯 Solve a quiz"),
                   ("3", "📜 Auto-saved on correct")],
            "ja": [("1", "🗺 コース選択"),
                   ("2", "🎯 問題に挑戦"),
                   ("3", "📜 正解で自動保管")],
            "zh": [("1", "🗺 选择路线"),
                   ("2", "🎯 答题"),
                   ("3", "📜 答对自动收藏")],
        }
        _steps = _empty_steps.get(
            st.session_state.language, _empty_steps["ko"]
        )
        _steps_html = ''.join(
            f'<span class="collection-empty-step">'
            f'<span class="step-n">{n_}</span>{label}'
            f'</span>'
            for n_, label in _steps
        )
        st.markdown(
            f'<div class="collection-empty">'
            f'  <div class="collection-empty-char">{char_img("facedown", width=160)}</div>'
            f'  <div class="collection-empty-text">'
            f'    <h3>{T["collection_empty"]}</h3>'
            f'    <p>{T["collection_empty_hint"]}</p>'
            f'    <div class="collection-empty-steps">{_steps_html}</div>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        # primary CTA — 바로 첫 코스 도전으로 유도
        _cta_l, _cta_r = st.columns([3, 2])
        with _cta_l:
            if st.button(
                f"🎯 {T.get('start_first_course', '첫 코스 바로 시작')}",
                key="empty_first_quest",
                use_container_width=True,
                type="primary",
            ):
                # 가장 가벼운 첫 코스 — 정동 (★ 쉬움). 첫 카드까지 자동 생성.
                st.session_state.course_id = "jeongdong"
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
                st.session_state.course_finished = False
                st.session_state.view = "quest"
                _reset_question_state()
                _first_card = pick_course_card("jeongdong", 0)
                if _first_card is not None:
                    _generate_with_card(_first_card)
                st.rerun()
        with _cta_r:
            if st.button(
                T["back_to_chat"],
                key="back_chat_empty",
                use_container_width=True,
            ):
                st.session_state.view = "chat"
                st.rerun()
        return

    st.markdown(
        f'<div class="collection-header">'
        f'  <div class="collection-char">{char_img("reading", width=110)}</div>'
        f'  <div class="collection-head-text">'
        f'    <h3>📜 {T["collection_title"]}</h3>'
        f'    <p>{T["collection_sub"]} <b>{n}</b>{T["collection_count"]}.</p>'
        f'  </div>'
        f'  <div class="collection-char-side">{char_img("books", width=90)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # ── 필터 + 정렬 (수집한 카드가 늘어도 잘 찾도록) ──
    # 카테고리 = _site_category 의 (icon, color, label) — UI 라벨에 icon + count 포함
    def _era_label(card: SourceCard) -> str:
        _, _, lab = _site_category(card)
        return lab
    def _era_icon(label: str) -> str:
        # _site_category 매핑을 역으로 — 첫 카드 기준
        for c in cards:
            ic, _, lb = _site_category(c)
            if lb == label:
                return ic
        return "📂"

    # 동적 era 옵션 — 카운트 포함, 카운트 많은 순 정렬
    from collections import Counter as _Counter
    _era_counts = _Counter(_era_label(c) for c in cards)
    era_keys_sorted = [lab for lab, _ in _era_counts.most_common()]
    # display label → 실제 매칭 label 매핑 (외부 n=총 카드 수와 셰도잉 방지)
    _all_lbl = T["col_filter_all"]
    era_display: dict[str, str] = {f"📂 {_all_lbl} ({n})": "전체"}
    for lab in era_keys_sorted:
        _cnt = _era_counts[lab]
        era_display[f"{_era_icon(lab)} {lab} ({_cnt})"] = lab

    f_cols = st.columns([2, 2, 3])
    with f_cols[0]:
        era_display_key = st.selectbox(
            T["col_filter_era"],
            list(era_display.keys()),
            index=0,
            key="col_filter_era_sel",
        )
        era_pick = era_display[era_display_key]
    with f_cols[1]:
        sort_options = {
            T["col_sort_date_asc"]:  "date_asc",
            T["col_sort_date_desc"]: "date_desc",
            T["col_sort_title"]:     "title",
            T["col_sort_place"]:     "place",
        }
        sort_pick_label = st.selectbox(
            T["col_filter_sort"],
            list(sort_options.keys()),
            index=0,
            key="col_filter_sort_sel",
        )
        sort_key = sort_options[sort_pick_label]
    with f_cols[2]:
        q_search = st.text_input(
            T["col_search_label"],
            value="",
            placeholder=T["col_search_ph"],
            key="col_filter_q",
            label_visibility="visible",
        )

    # 필터 적용
    filtered = list(cards)
    if era_pick != "전체":
        filtered = [c for c in filtered if _era_label(c) == era_pick]
    if q_search.strip():
        qlow = q_search.strip().lower()
        filtered = [
            c for c in filtered
            if qlow in c.title.lower()
            or qlow in c.place.lower()
            or any(qlow in p.lower() for p in (c.related_persons or []))
            or any(qlow in t.lower() for t in (c.tags or []))
        ]
    # 견고한 시대순 정렬 — 카드별 date 포맷이 혼합 (YYYY-MM-DD / "1410 (정종)"
    # / "1395 / 1865" / "-2333-10-03" BC)이라 문자열 정렬은 어긋남.
    # 선행 (음수 가능) 정수만 추출해 1차 키로 사용, 동률은 원문으로 2차.
    import re as _re_sort
    def _date_key(card: SourceCard) -> tuple[int, str]:
        m = _re_sort.match(r'-?\d+', card.date or "")
        return (int(m.group()) if m else 99999, card.date or "")
    if sort_key == "date_asc":
        filtered.sort(key=_date_key)
    elif sort_key == "date_desc":
        filtered.sort(key=_date_key, reverse=True)
    elif sort_key == "title":
        filtered.sort(key=lambda x: x.title)
    elif sort_key == "place":
        filtered.sort(key=lambda x: x.place)

    # era_pick 은 내부 키 ("전체" 또는 한글 분류명) — 표시는 toggle 라벨 그대로
    _era_disp = T["col_filter_all"] if era_pick == "전체" else era_pick
    st.markdown(
        T["col_result_caption"].format(
            era=_era_disp, sort=sort_pick_label,
            shown=len(filtered), total=n,
        ),
        unsafe_allow_html=True,
    )

    if not filtered:
        # 신규 c_no_results 캐릭터 + 멘트 카드 (A4) — 단순 info 보다 따뜻
        from pathlib import Path as _PathNR
        _nr_png = (_PathNR(__file__).parent / "assets" / "c_no_results.png")
        _nr_pose = "no_results" if _nr_png.exists() else "facedown"
        st.markdown(
            f'<div class="empty-result-card">'
            f'  <div class="empty-result-char">{char_img(_nr_pose, width=140)}</div>'
            f'  <div class="empty-result-text">'
            f'    <p>{T["col_no_results"]}</p>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        if st.button(T["col_clear_filter"], key="col_clear_filter_btn",
                     type="primary"):
            for k in ("col_filter_era_sel", "col_filter_sort_sel", "col_filter_q"):
                st.session_state.pop(k, None)
            st.rerun()
    else:
        # 2-column 그리드 (좁은 화면에서는 자동 1단)
        cols = st.columns(2)
        for i, c in enumerate(filtered):
            with cols[i % 2]:
                st.markdown(
                    f'<div class="evidence-card">'
                    f'<h4>📜 {c.title}</h4>'
                    f'<div class="meta">📅 {c.date} &nbsp;|&nbsp; 📍 {c.place} '
                    f'&nbsp;|&nbsp; 📖 {c.source}</div>'
                    f'<div class="body">{c.summary}</div>'
                    f'<details class="evidence-details">'
                    f'  <summary>📖 원문 발췌 · 라이선스 보기</summary>'
                    f'  <div class="body" style="margin-top:8px;color:#5C4A33;font-size:13px;">'
                    f'    <b>{T["original_excerpt"]}</b>: <em>{c.original_text}</em>'
                    f'  </div>'
                    f'  <div class="license-tag">📄 {c.license}</div>'
                    f'</details>'
                    f'<div style="margin-top:8px;font-size:12.5px;">'
                    f'<a href="{c.source_url}" target="_blank">{T["view_source"]}</a>'
                    f'</div></div>',
                    unsafe_allow_html=True,
                )

    st.markdown("<div style='height:14px;'></div>", unsafe_allow_html=True)
    if st.button(T["back_to_chat"], key="back_chat_bottom"):
        st.session_state.view = "quest"
        st.rerun()


# ─────────────────────────────────────────────────────────────
# 🎮 퀘스트 페이지 — AI가 4지선다 출제, 사용자가 풀고 사초 적립
# ─────────────────────────────────────────────────────────────
def _credit_bar() -> None:
    accuracy = (
        f"{st.session_state.total_correct}/{st.session_state.total_attempts}"
        if st.session_state.total_attempts else "0/0"
    )
    st.markdown(
        f'<div class="credit-bar">'
        f'  <span><b>{T["credit_label"]}</b> '
        f'<span class="credit-num">{st.session_state.credits}</span></span>'
        f'  <span class="credit-sep">·</span>'
        f'  <span><b>{T["streak_label"]}</b> '
        f'<span class="credit-num">{st.session_state.streak}</span> '
        f'<span class="credit-best">(best {st.session_state.best_streak})</span></span>'
        f'  <span class="credit-sep">·</span>'
        f'  <span><b>{T["accuracy_label"]}</b> '
        f'<span class="credit-num">{accuracy}</span></span>'
        f'</div>',
        unsafe_allow_html=True,
    )


def _theme_options() -> dict[str, str]:
    """테마 키 -> 표시 라벨 매핑."""
    return {
        "all":          T["theme_all"],
        "palaces":      T["theme_palaces"],
        "gyeongju":     T["theme_gyeongju"],
        "danyang":      T["theme_danyang"],
        "andong":       T["theme_andong"],
        "imjin":        T["theme_imjin"],
        "joseon_kings": T["theme_joseon_kings"],
        "colonial":     T["theme_colonial"],
        "historians":   T["theme_historians"],
        "kculture":     T["theme_kculture"],
    }


def _course_options() -> dict[str, str]:
    """코스 키 -> 표시 라벨.
    V5 — 가족 모드일 때 쉬운(★1) 코스를 상단으로 정렬 + "👨‍👩‍👧" 뱃지.
    일반 모드는 COURSES dict 순서 그대로.
    """
    lang = st.session_state.language
    name_key = f"name_{lang}"
    is_family = st.session_state.get("mode", "일반") == "가족 (만 8세+)"

    items = []
    for cid, c in COURSES.items():
        label = c.get(name_key, c["name_ko"])
        diff = int(c.get("difficulty", 2) or 2)
        if is_family and diff == 1:
            # 쉬운 코스에 가족 추천 뱃지 prefix
            label = f"👨‍👩‍👧 {label}"
        items.append((cid, label, diff))

    if is_family:
        # 난이도 오름차순 — ★1 위, ★3 아래
        items.sort(key=lambda x: x[2])

    return {cid: label for cid, label, _ in items}


def _reset_question_state() -> None:
    st.session_state.current_q = None
    st.session_state.q_answered = False
    st.session_state.q_user_choice = None
    st.session_state.eliminated_options = []


def _classify_api_error(err: BaseException) -> tuple[str, str]:
    """API 오류 → (type, user_message_key) — 4언어 메시지 lookup 용 (E1).

    type: 'rate_limit' | 'network' | 'auth' | 'timeout' | 'server' | 'unknown'
    """
    name = type(err).__name__
    msg = str(err).lower()
    if name == "SagwanRefusal":
        return "refusal", "err_refusal"
    # 크레딧 부족·지출 한도는 400/402 로 오므로 먼저 구분 (운영자 조치 필요)
    if "credit balance" in msg or "billing" in msg or "payment" in name.lower():
        return "auth", "err_auth"
    # Anthropic SDK 예외 타입별 분기
    if "ratelimit" in name.lower() or "rate_limit" in msg or "429" in msg:
        return "rate_limit", "err_rate_limit"
    if "timeout" in name.lower() or "timeout" in msg:
        return "timeout", "err_timeout"
    if "connection" in name.lower() or "network" in msg or "dns" in msg:
        return "network", "err_network"
    if "auth" in name.lower() or "401" in msg or "403" in msg or "invalid api" in msg:
        return "auth", "err_auth"
    if any(s in msg for s in ("500", "502", "503", "504", "529")):
        return "server", "err_server"
    return "unknown", "err_unknown"


# 4언어 friendly 에러 메시지 — _classify_api_error 의 key 와 매칭
_ERROR_MESSAGES = {
    "ko": {
        "err_rate_limit": "🚦 사관도 잠시 숨 고르는 중이오. 30초 후 다시 청해 주시구려.",
        "err_timeout":    "⏳ 사관이 답을 정리하는 데 시간이 더 걸리는 듯하오. 잠시 후 다시.",
        "err_network":    "🌐 네트워크가 끊긴 듯하오. 연결 확인 후 다시 청해 주시오.",
        "err_auth":       "🔑 사관 호출 권한에 문제가 있소이다. 운영자에게 알려 주시구려.",
        "err_server":     "📜 사관실(서버)이 잠시 막혔소이다. 1~2분 후 다시.",
        "err_unknown":    "😅 사관이 그만 붓을 놓쳤소이다. 다시 한 번 청해 주시오.",
        "err_refusal":    "🙏 이 물음에는 사관이 답하기 어렵소이다. 다르게 물어 주시오.",
    },
    "en": {
        "err_rate_limit": "🚦 The Sagwan is catching breath. Try again in 30 seconds.",
        "err_timeout":    "⏳ The reply is taking longer than usual. Please retry.",
        "err_network":    "🌐 Network seems disconnected. Check your connection.",
        "err_auth":       "🔑 An auth issue with the Sagwan. Please notify the admin.",
        "err_server":     "📜 The Sagwan's room (server) is briefly blocked. Retry in 1–2 min.",
        "err_unknown":    "😅 The Sagwan dropped the brush. Please ask once more.",
        "err_refusal":    "🙏 The Sagwan cannot answer this one. Please ask in another way.",
    },
    "ja": {
        "err_rate_limit": "🚦 史官が一息ついております。30秒後にもう一度。",
        "err_timeout":    "⏳ 答えの整理に時間がかかっております。少し後に。",
        "err_network":    "🌐 ネットワークが切れたようでござる。接続確認を。",
        "err_auth":       "🔑 史官呼び出しの権限に問題が。運営者にお伝えを。",
        "err_server":     "📜 史官室(サーバー)が一時詰まっております。1〜2分後に。",
        "err_unknown":    "😅 史官、筆を落としました。もう一度どうぞ。",
        "err_refusal":    "🙏 この問いには史官がお答えできませぬ。別の聞き方でどうぞ。",
    },
    "zh": {
        "err_rate_limit": "🚦 史官正在歇口气。30秒后再问。",
        "err_timeout":    "⏳ 整理回复需要更多时间。请稍后再试。",
        "err_network":    "🌐 网络似乎断了。请检查连接。",
        "err_auth":       "🔑 史官调用权限有问题。请告知管理员。",
        "err_server":     "📜 史官室(服务器)一时受阻。1~2分钟后再试。",
        "err_unknown":    "😅 史官手一抖,笔掉了。请再问一次。",
        "err_refusal":    "🙏 此问史官难以作答。请换个方式提问。",
    },
}


def _friendly_error_message(err: BaseException, lang: str = "ko") -> str:
    """예외 → 사용자 친화 메시지 (raw exception text 미노출).
    개발자용 원문은 stderr 로만."""
    err_type, key = _classify_api_error(err)
    lang_msgs = _ERROR_MESSAGES.get(lang, _ERROR_MESSAGES["ko"])
    import sys
    print(f"[api_err] {err_type}: {type(err).__name__}: {err}", file=sys.stderr)
    return lang_msgs.get(key, lang_msgs["err_unknown"])


def _generate_with_card(card: SourceCard) -> None:
    """주어진 카드로 문제를 생성해 세션에 저장 (스피너 포함).
    같은 카드라도 직전에 쓴 qtype을 피해서 매번 다른 각도로 출제.
    """
    # 이 카드에 대해 이번 세션에서 사용된 qtype 추적
    used_qtypes = st.session_state.setdefault("qtypes_per_card", {})
    avoid = used_qtypes.get(card.id, [])

    # LLM 호출 카운트 (수익화 데이터 수집 — M3, 동작에 영향 X)
    try:
        from core.monetization import record_llm_call as _rec_llm
        _rec_llm(st.session_state, "quiz_gen")
    except Exception:
        pass
    # 퀴즈 생성 실패 시 friendly 에러 + 재시도 옵션 (E1)
    # AI 없이 사료 데이터로 출제 (비용 0):
    #   무료 이용자(언제나) · 오프라인 모드 · API 키 없음
    _is_offline = (_is_trial() or not api_key_present
                   or st.session_state.get("offline_mode", False))
    try:
        with st.spinner(T["quest_thinking"]):
            new_q = generate_question(
                card,
                language=st.session_state.language,
                mode=st.session_state.mode,
                avoid_qtypes=avoid[-3:],  # 최근 3개 유형 회피
                offline=_is_offline,
            )
    except Exception as _gen_err:
        st.error(_friendly_error_message(_gen_err, st.session_state.language))
        # O3 — 첫 실패면 오프라인 모드 권유 toast (이미 권유한 적 있으면 skip)
        if not st.session_state.get("_offline_suggested", False):
            try:
                st.toast(T["offline_auto_toast"], icon="📡")
            except Exception:
                pass
            st.session_state._offline_suggested = True
        # current_q 는 None 유지 → 호출자가 자연스럽게 랜딩으로
        st.session_state.current_q = None
        return
    # AI 출제가 실패해 오프라인 문제로 대체된 경우 — 숨기지 않고 알린다
    if new_q.get("_ai_failed"):
        st.toast(T["ai_quiz_fallback_toast"], icon="📡")
    # 이번 qtype 기록
    used_qtypes.setdefault(card.id, []).append(new_q.get("qtype", "?"))

    st.session_state.current_q = new_q
    st.session_state.q_answered = False
    st.session_state.q_user_choice = None
    st.session_state.eliminated_options = []
    st.session_state.q_seen_ids.append(card.id)
    # 문제 시작 시각 기록 — 시간 보너스/페널티 계산용
    st.session_state.q_start_time = time.time()


# ─── 캐릭터 모션 + 멘트 ───
# 정답 응원 / 오답 조롱 — 4언어 (포즈는 공통, 텍스트는 lang별 분기)
CHEERS_BY_LANG = {
    "ko": [
        ("celebrate", "오오! 정답이외다! 사관도 놀랐소이다"),
        ("happy",     "참으로 박학다식하시오! 사관의 동무가 될 만하오"),
        ("proud",     "그렇소이다! 다음 단서로 가시지요"),
        ("start",     "정답이외다! 붓을 들고 적어 두겠소"),
        ("cheer",     "훌륭하외다! 연속 정답이라니, 사관도 부럽소이다"),
    ],
    "en": [
        ("celebrate", "Oh! Correct! Even this Sagwan is surprised!"),
        ("happy",     "Truly learned! You'd make a fine companion to the Sagwan."),
        ("proud",     "Indeed! On to the next clue."),
        ("start",     "Correct! Let me note this down with my brush."),
        ("cheer",     "Splendid! Such a streak — the Sagwan is impressed."),
    ],
    "ja": [
        ("celebrate", "おお!正解にござる!史官も驚き入った"),
        ("happy",     "誠に博識でござるな!史官の友となるに足る"),
        ("proud",     "さよう!次の手がかりへ参りましょう"),
        ("start",     "正解!筆を取って書き留めますぞ"),
        ("cheer",     "見事!連続正解とは、史官も羨ましいかぎり"),
    ],
    "zh": [
        ("celebrate", "哦!答对了!连史官也吃了一惊"),
        ("happy",     "真是博学!可与史官为伴"),
        ("proud",     "正是!请往下一线索"),
        ("start",     "答对了!容我执笔记下"),
        ("cheer",     "妙哉!连连正解,史官也甚是羡慕"),
    ],
}
TAUNTS_BY_LANG = {
    "ko": [
        ("facedown",  "허허… 그게 정답인 줄 아셨소이까? 졸자가 다 부끄럽소이다"),
        ("yawning",   "이런… 오늘은 두루마리를 좀 더 펼쳐 보시구려"),
        ("hmm",       "어이쿠, 옆 마을 무녀 할매도 이건 맞히실 텐데"),
        ("snack",     "사초가 슬슬 부족해 보이시는데, 한 문제만 더?"),
        ("confused",  "흠… 사관도 한참 생각해야 알 일이긴 하오만…"),
        ("facedown",  "어어… 졸자가 본 두루마리에는 분명 답이 있는데 말이외다"),
    ],
    "en": [
        ("facedown",  "Oh dear… you thought that was the answer? This Sagwan blushes for you."),
        ("yawning",   "Ah well… let's open a few more scrolls today, shall we?"),
        ("hmm",       "Goodness, the village shamaness next door would have got this one…"),
        ("snack",     "Your Sacho's running thin — care for just one more?"),
        ("confused",  "Hmm… even this Sagwan had to ponder this one a while…"),
        ("facedown",  "Strange… the scroll I read clearly held the answer."),
    ],
    "ja": [
        ("facedown",  "ふむ… それが正解とお思いか? 卑職、いささか恥ずかしゅうござる"),
        ("yawning",   "おお… 今日はもう少し巻物を開きませぬか"),
        ("hmm",       "おやおや、隣村の巫女婆さんでも当てそうなものを"),
        ("snack",     "史草が乏しくなってまいった。もう一問いかが?"),
        ("confused",  "ふむ… 史官もしばし考えねばわからぬ問いではござるが…"),
        ("facedown",  "はて… 卑職の見た巻物にはたしかに答えがあったはず"),
    ],
    "zh": [
        ("facedown",  "嗯… 您以为那是正解吗? 在下都替您害羞了"),
        ("yawning",   "哎… 今日不妨多翻几卷如何"),
        ("hmm",       "哎呀,邻村巫女老婆婆都答得出来"),
        ("snack",     "史草见少了,再来一题?"),
        ("confused",  "嗯… 史官也得想一会儿才明白这道…"),
        ("facedown",  "怪了… 在下读过的卷子里分明有答案"),
    ],
}

# 문제 유형 → 출제 시 캐릭터 포즈
QTYPE_POSES = {
    "source_inference":     "cheek",          # 사료 보며 생각
    "character_motivation": "hmm",            # 인물 생각 갸우뚱
    "place_significance":   "pointing",       # 장소 가리키기
    "wrong_compare":        "reading",        # 책 펴 비교
    "consequence":          "writing",        # 결과 기록
    "fallback":             "cheek",
}


def _result_character(is_correct: bool) -> tuple[str, str]:
    """결과에 맞는 캐릭터 포즈 + 멘트 (라운드마다 다르게, 4언어)."""
    _lang = st.session_state.language
    src = CHEERS_BY_LANG if is_correct else TAUNTS_BY_LANG
    pool = src.get(_lang, src["ko"])
    # streak 또는 question count로 시드를 살짝 분산
    idx = (st.session_state.total_attempts +
           (1 if is_correct else 7)) % len(pool)
    return pool[idx]


def _time_bonus(elapsed: float, is_correct: bool = True) -> tuple[int, str]:
    """경과 시간 → 사초 보너스/페널티 + 안내 멘트.

    is_correct=False 시 보너스/페널티 멘트는 시간만 노출 (수치는 정답일 때만
    실제 적용되므로 사용자 혼동 방지)."""
    _lang = st.session_state.get("language", "ko")
    _sacho = {"ko": "사초", "en": "Sacho", "ja": "史草", "zh": "史草"}[_lang]
    _sec = {"ko": "초", "en": "s", "ja": "秒", "zh": "秒"}[_lang]
    if elapsed <= 15:
        if is_correct:
            msg = {
                "ko": f"⚡ {elapsed:.0f}초만에! +5 {_sacho} 시간 보너스",
                "en": f"⚡ {elapsed:.0f}s! +5 {_sacho} time bonus",
                "ja": f"⚡ {elapsed:.0f}秒で! +5 {_sacho} タイムボーナス",
                "zh": f"⚡ {elapsed:.0f}秒! +5 {_sacho} 时间奖励",
            }[_lang]
        else:
            msg = {
                "ko": f"⚡ {elapsed:.0f}초 — 다음엔 정답까지 (보너스 -)",
                "en": f"⚡ {elapsed:.0f}s — get it right next time (bonus pending)",
                "ja": f"⚡ {elapsed:.0f}秒 — 次は正解で (ボーナス保留)",
                "zh": f"⚡ {elapsed:.0f}秒 — 下次答对就有奖 (奖励待发)",
            }[_lang]
        return +5, msg
    if elapsed <= 60:
        msg = {
            "ko": f"⏱ {elapsed:.0f}초 걸렸소이다",
            "en": f"⏱ {elapsed:.0f}{_sec} elapsed",
            "ja": f"⏱ {elapsed:.0f}秒かかり申した",
            "zh": f"⏱ 用时 {elapsed:.0f}秒",
        }[_lang]
        return 0, msg
    if elapsed <= 120:
        if is_correct:
            msg = {
                "ko": f"🐢 {elapsed:.0f}초… -3 {_sacho} 시간 페널티",
                "en": f"🐢 {elapsed:.0f}s… -3 {_sacho} time penalty",
                "ja": f"🐢 {elapsed:.0f}秒… -3 {_sacho} タイムペナルティ",
                "zh": f"🐢 {elapsed:.0f}秒… -3 {_sacho} 时间罚",
            }[_lang]
        else:
            msg = {
                "ko": f"🐢 {elapsed:.0f}초 걸렸소이다",
                "en": f"🐢 {elapsed:.0f}s elapsed",
                "ja": f"🐢 {elapsed:.0f}秒かかり申した",
                "zh": f"🐢 用时 {elapsed:.0f}秒",
            }[_lang]
        return -3, msg
    if is_correct:
        msg = {
            "ko": f"💤 {elapsed:.0f}초… 사관이 잠들 뻔했소이다 (-5 {_sacho})",
            "en": f"💤 {elapsed:.0f}s… the Sagwan nearly nodded off (-5 {_sacho})",
            "ja": f"💤 {elapsed:.0f}秒… 史官が居眠りしかけ申した (-5 {_sacho})",
            "zh": f"💤 {elapsed:.0f}秒… 史官几乎打盹 (-5 {_sacho})",
        }[_lang]
    else:
        msg = {
            "ko": f"💤 {elapsed:.0f}초 — 시간이 꽤 흘렀소이다",
            "en": f"💤 {elapsed:.0f}s — that took a while",
            "ja": f"💤 {elapsed:.0f}秒 — だいぶ時が流れ申した",
            "zh": f"💤 {elapsed:.0f}秒 — 时间过得不少",
        }[_lang]
    return -5, msg


def render_quest_page() -> None:
    # ── 연승 milestone toast (직전 답변에서 set 된 메시지) ──
    _toast = st.session_state.pop("_pending_toast", None)
    if _toast:
        _msg, _icon = _toast
        try:
            st.toast(_msg, icon=_icon)
        except Exception:
            # 구버전 Streamlit fallback
            pass

    # ── 코스 종료 화면 ──
    if st.session_state.course_finished:
        cid = st.session_state.course_id
        total = course_card_count(cid)
        score = st.session_state.course_score
        tier = ending_tier(score, total)
        tier_msg = T.get(f"ending_{tier}", T["ending_apprentice"])
        # 칭호별 전용 일러스트 우선 — 파일 있으면 c_tier_<tier>.png 사용
        # 없으면 기존 포즈로 graceful fallback (asset 없어도 앱 작동)
        _tier_fallback = {
            "master":     "celebrate",
            "companion":  "happy",
            "apprentice": "careful_write",
            "novice":     "facedown",
        }
        from pathlib import Path as _PathTier
        _tier_png = (_PathTier(__file__).parent / "assets"
                     / f"c_tier_{tier}.png")
        if _tier_png.exists():
            char_pose = f"tier_{tier}"     # c_tier_master.png → char_img("tier_master")
            char_width = 150               # tier 일러스트는 살짝 크게
        else:
            char_pose = _tier_fallback.get(tier, "careful_write")
            char_width = 130

        course_name = _course_options().get(cid, cid)
        accuracy_pct = int(round(score / max(total, 1) * 100))
        # 상위 칭호일 때 컨페티 애니메이션 추가
        ending_cls = "quest-ending"
        if tier in ("master", "companion"):
            ending_cls += " celebration"
        st.markdown(
            f'<div class="{ending_cls}">'
            f'  <div class="ending-char">{char_img(char_pose, width=char_width)}</div>'
            f'  <div class="ending-text">'
            f'    <h3>{T["ending_title"]}</h3>'
            f'    <p class="ending-score">'
            f'{T["ending_score_line"].format(score=score, total=total)}</p>'
            f'    <p class="ending-tier">{tier_msg}</p>'
            f'    <div class="ending-meta">'
            f'      <span class="end-pill">🗺 {course_name}</span>'
            f'      <span class="end-pill">{T["ending_pill_acc"].format(pct=accuracy_pct)}</span>'
            f'      <span class="end-pill">{T["ending_pill_credits"].format(n=st.session_state.credits)}</span>'
            f'      <span class="end-pill">{T["ending_pill_streak"].format(n=st.session_state.best_streak)}</span>'
            f'    </div>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        # 공유 카드 — 텍스트 다운로드/복사용 (SNS 자랑·캡처 대용)
        tier_emoji = {
            "master": "🏆",
            "companion": "🌿",
            "apprentice": "📚",
            "novice": "🌱",
        }.get(tier, "📜")
        share_text = (
            f"{tier_emoji} 사초(史草) AI — {course_name}\n"
            f"{tier_msg}\n"
            f"🎯 {score}/{total} ({accuracy_pct}%) · "
            f"📜 사초 {st.session_state.credits} · "
            f"🔥 최고 연승 {st.session_state.best_streak}\n"
            f"https://sacho-ai.streamlit.app\n"
            f"#사초AI #한국사 #문체부AI공모전"
        )
        with st.expander(T["share_export_h"], expanded=False):
            # X3 — 카톡·인스타용 PNG 이미지 (1080x1080 정사각)
            try:
                from core.share_card import render_share_card
                _png_bytes = render_share_card(
                    course_name=course_name,
                    tier=tier,
                    tier_label=tier_msg,
                    score=score, total=total,
                    nickname=st.session_state.get("current_profile", "사관"),
                    accuracy_pct=accuracy_pct,
                    credits=st.session_state.credits,
                    lang=st.session_state.language,
                )
                if _png_bytes:
                    _img_lbls = {
                        "ko": "🎨 결과 이미지 (카톡·인스타용)",
                        "en": "🎨 Result image (for sharing)",
                        "ja": "🎨 結果画像 (シェア用)",
                        "zh": "🎨 结果图片 (分享用)",
                    }
                    st.download_button(
                        _img_lbls.get(
                            st.session_state.language, _img_lbls["ko"]
                        ),
                        data=_png_bytes,
                        file_name=f"sacho_ai_result_{cid}.png",
                        mime="image/png",
                        use_container_width=True,
                        type="primary",
                    )
            except Exception as _share_err:
                import sys as _sys
                print(f"[share_card] {_share_err}", file=_sys.stderr)
            st.code(share_text, language=None)
            st.download_button(
                "📄 결과 텍스트 저장 (.txt)",
                data=share_text,
                file_name=f"sacho_ai_result_{cid}.txt",
                mime="text/plain",
                use_container_width=True,
            )

        # ── R4: 완주 시 현재 랭킹 표시 (프로파일 2개 이상일 때만) ──
        _cur_nick = st.session_state.get("current_profile", "")
        if _cur_nick:
            _all_profs = _list_profiles()
            if len(_all_profs) >= 2:
                _ranked = _rank_profiles(_all_profs, "credits")
                _me_in_rank = next(
                    (p for p in _ranked if p["nickname"] == _cur_nick), None
                )
                if _me_in_rank:
                    _my_rank = _me_in_rank["rank"]
                    _total_profs = len(_ranked)
                    if _my_rank == 1:
                        _rank_msg = T["rank_ending_first"]
                    else:
                        _rank_msg = T["rank_ending_kept"].format(after=_my_rank)
                    st.markdown(
                        f'<div class="lb-chase-msg'
                        f'{" lb-chase-first" if _my_rank == 1 else ""}">'
                        f'{_rank_msg}'
                        f'  <div style="margin-top:6px;font-size:12px;color:var(--ink-soft);">'
                        f'    {_total_profs}두루마리 중 · 🏆 → 리더보드'
                        f'  </div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

        # ── 다음 추천 코스 (P1-3) — 완주 후 자연스러운 다음 walk 제안 ──
        _next_cid = next_course_for(
            cid, tier,
            completed=st.session_state.completed_courses,
        )
        if _next_cid and _next_cid != cid:
            _next_label = _course_options().get(_next_cid, _next_cid)
            _next_area = COURSES.get(_next_cid, {}).get("area_ko", "")
            _next_thumb = course_thumb(_next_cid, width=110)
            _next_meta = course_meta(_next_cid)
            _next_diff_n = _next_meta["difficulty"]
            _next_stars = (
                f'<span class="star-on">{"★" * _next_diff_n}</span>'
                f'<span class="star-off">{"★" * (3 - _next_diff_n)}</span>'
            )
            _next_diff_lbl = difficulty_label(
                _next_cid, st.session_state.language
            )
            _next_km = _next_meta["distance_km"]
            _next_km_str = (
                f'{int(_next_km * 1000)}m' if _next_km < 1.0
                else f'{_next_km:.1f}km'.replace('.0km', 'km')
            )
            _hook = next_course_hook(tier, st.session_state.language)
            _thumb_html = (
                f'<div class="next-course-rec-thumb">{_next_thumb}</div>'
                if _next_thumb else ''
            )
            _badges_block = (
                f'<div class="course-badges">'
                f'  <span class="course-badge course-badge--diff-{_next_diff_n}">'
                f'    {_next_stars} {_next_diff_lbl}'
                f'  </span>'
                f'  <span class="course-badge">⏱ {_next_meta["est_minutes"]}{T["badge_minutes"]}</span>'
                f'  <span class="course-badge">📏 {_next_km_str}</span>'
                f'  <span class="course-badge">🗺 {T["badge_clues"]} {_next_meta["card_count"]}</span>'
                f'</div>'
            )
            st.markdown(
                f'<div class="next-course-rec">'
                f'  <p class="next-course-rec-hook">{_hook}</p>'
                f'  <div class="next-course-rec-body">'
                f'    {_thumb_html}'
                f'    <div class="next-course-rec-info">'
                f'      <p class="next-course-rec-name">{_next_label}</p>'
                f'      <p class="next-course-rec-area">📍 {_next_area or "—"}</p>'
                f'      {_badges_block}'
                f'    </div>'
                f'  </div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            # CTA — 다음 코스 바로 시작 (한 번 클릭으로 진입)
            if st.button(
                T["next_course_cta"].format(name=_next_label),
                key=f"ending_next_{_next_cid}",
                use_container_width=True,
                type="primary",
            ):
                st.session_state.course_id = _next_cid
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
                st.session_state.course_finished = False
                _reset_question_state()
                _first = pick_course_card(_next_cid, 0)
                if _first is not None:
                    _generate_with_card(_first)
                st.rerun()

        # 3개 옵션 — 같은 코스 재도전 / 다른 코스 / 지도(랜딩)
        end_l, end_m, end_r = st.columns(3)
        with end_l:
            if st.button("🔁 " + T["ending_restart_btn"],
                         key="ending_restart",
                         use_container_width=True):
                st.session_state.course_finished = False
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
                _reset_question_state()
                # 자동으로 첫 카드 생성 (사용자 한 번 더 클릭 안 해도 됨)
                first_card = pick_course_card(
                    st.session_state.course_id, 0
                )
                if first_card is not None:
                    _generate_with_card(first_card)
                st.rerun()
        with end_m:
            if st.button(T["pick_other_course"],
                         key="ending_pick_other",
                         use_container_width=True):
                st.session_state.course_finished = False
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
                _reset_question_state()
                st.rerun()
        with end_r:
            if st.button(T["back_to_landing"],
                         key="ending_back_landing",
                         use_container_width=True):
                st.session_state.course_finished = False
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
                _reset_question_state()
                # 랜딩 지도 강제 펼침 (사용자가 다음 액션 보기 쉽게)
                st.session_state.landing_map_collapsed = False
                st.rerun()
        return

    _credit_bar()

    q = st.session_state.current_q

    # ── 문제 없을 때 — 랜딩 지도 + 모드/주제 선택 + 시작 ──
    if q is None:
        # ── 퀘스트 랜딩 hero banner (이미지 있을 때만, 캐싱 base64) ──
        _qh_b64 = asset_b64("hero_scene.png")
        if _qh_b64:
            st.markdown(
                f'<div class="quest-hero-banner">'
                f'  <img src="data:image/png;base64,{_qh_b64}" alt="사관의 책상" />'
                f'</div>',
                unsafe_allow_html=True,
            )

        # API 키 누락 시 가장 위에 노출 — 클릭 후 알게 되는 일 방지
        if not api_key_present:
            st.markdown(
                '<div class="api-key-warn">'
                '  ⚠ <b>사관이 잠들어 있소이다.</b> '
                '관리자에게 API 키 설정을 요청해 주오. '
                '<small>(ANTHROPIC_API_KEY 환경변수)</small>'
                '</div>',
                unsafe_allow_html=True,
            )

        # ── P4: 이어서 하기 카드 — 미완료 코스 진행 자동 복구 ──
        # localStorage 로 복원된 진행이 있고, dismiss 안 했으면 노출
        if (_has_resumable(st.session_state)
                and not st.session_state.get("_resume_dismissed", False)):
            _r_cid = st.session_state.course_id
            _r_name = _course_options().get(_r_cid, _r_cid)
            _r_total = course_card_count(_r_cid)
            _r_idx = st.session_state.course_idx
            _r_score = st.session_state.course_score
            _r_thumb = course_thumb(_r_cid, width=110)
            _r_thumb_html = (
                f'<div class="resume-thumb">{_r_thumb}</div>'
                if _r_thumb else ''
            )
            st.markdown(
                f'<div class="resume-card">'
                f'  <p class="resume-hook">{T["resume_title"]}</p>'
                f'  <div class="resume-body">'
                f'    {_r_thumb_html}'
                f'    <div class="resume-info">'
                f'      <p class="resume-progress">'
                f'        {T["resume_progress"].format(name=_r_name, idx=_r_idx, total=_r_total, score=_r_score)}'
                f'      </p>'
                f'    </div>'
                f'  </div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            _rb_l, _rb_m, _rb_r = st.columns([2, 2, 1])
            with _rb_l:
                if st.button(T["resume_btn"], key="resume_continue",
                             use_container_width=True, type="primary"):
                    # 코스 진행 그대로 — 현재 idx 카드로 새 문제 생성
                    _resume_card = pick_course_card(_r_cid, _r_idx)
                    if _resume_card is not None:
                        _generate_with_card(_resume_card)
                    st.session_state._resume_dismissed = True
                    st.rerun()
            with _rb_m:
                if st.button(T["resume_new_btn"], key="resume_restart",
                             use_container_width=True):
                    # 같은 코스 처음부터
                    st.session_state.course_idx = 0
                    st.session_state.course_score = 0
                    st.session_state.course_finished = False
                    _reset_question_state()
                    _first = pick_course_card(_r_cid, 0)
                    if _first is not None:
                        _generate_with_card(_first)
                    st.session_state._resume_dismissed = True
                    _persist_save_now()
                    st.rerun()
            with _rb_r:
                if st.button(T["resume_dismiss"], key="resume_skip",
                             use_container_width=True,
                             help="아래에서 직접 코스/모드 고를 수 있소"):
                    st.session_state._resume_dismissed = True
                    st.rerun()
            st.markdown('<div style="height:14px"></div>',
                        unsafe_allow_html=True)

        # 첫 화면: 지도 (사용자 위치 + 모든 게임 장소 카테고리 아이콘)
        render_landing_map()
        st.markdown('<div style="height:14px"></div>', unsafe_allow_html=True)

        # ── 처음이라면 onboarding 카드 (사초·연승·정답률 의미 + 추천 시작) ──
        is_first_time = (
            st.session_state.total_attempts == 0
            and not st.session_state.q_seen_ids
        )
        if is_first_time:
            st.markdown(
                f'<div class="onboarding-card">'
                f'  <div class="onb-head">'
                f'    <span class="onb-badge">처음 이용 안내</span>'
                f'    <h4>이 세 가지만 알면 됩니다</h4>'
                f'  </div>'
                f'  <div class="onb-grid">'
                f'    <div class="onb-cell">'
                f'      <div class="onb-icon">📜</div>'
                f'      <b>사초</b>'
                f'      <p>정답 <b>+10~15</b> (시간 보너스 ±5), 오답 <b>0</b>, 힌트 <b>-3</b>. '
                f'      모으면 칭호 획득.</p>'
                f'    </div>'
                f'    <div class="onb-cell">'
                f'      <div class="onb-icon">🔥</div>'
                f'      <b>연속</b>'
                f'      <p>연달아 맞힌 횟수. 틀리면 0부터.</p>'
                f'    </div>'
                f'    <div class="onb-cell">'
                f'      <div class="onb-icon">🎯</div>'
                f'      <b>정답률</b>'
                f'      <p>맞힌 횟수 / 푼 횟수.</p>'
                f'    </div>'
                f'  </div>'
                f'  <div class="onb-rec">'
                f'    <b>처음이라면</b> &nbsp;정동·덕수궁 7단서 (★★, 35분)'
                f'  </div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            # F1 — 첫 진입자 1-click 시작 버튼 (스크롤 없이 즉시 첫 문제로)
            if st.button(
                f"🎯 {T.get('start_first_course', '첫 코스 바로 시작')}",
                key="onboarding_quick_start",
                use_container_width=True,
                type="primary",
            ):
                st.session_state.course_id = "jeongdong"
                st.session_state.play_mode = "course"
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
                st.session_state.course_finished = False
                _reset_question_state()
                _first_card = pick_course_card("jeongdong", 0)
                if _first_card is not None:
                    _generate_with_card(_first_card)
                _persist_save_now()
                st.rerun()

        st.markdown(
            f'<div class="quest-intro">'
            f'  <div class="quest-intro-char">{char_img("start", width=110)}</div>'
            f'  <div class="quest-intro-text">'
            f'    <h3>{T["quest_intro_title"]}</h3>'
            f'    <p>{T["quest_intro_desc"]}</p>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )

        # 놀이 방식 선택 (라디오 — 코스 / 자유 테마 / 내 근처)
        play_modes = {
            T["play_mode_course"]: "course",
            T["play_mode_theme"]:  "theme",
            T["play_mode_nearby"]: "nearby",
        }
        cur_label = next((k for k, v in play_modes.items()
                          if v == st.session_state.play_mode), list(play_modes)[0])
        picked = st.radio(
            T["play_mode_label"],
            list(play_modes.keys()),
            index=list(play_modes.keys()).index(cur_label),
            horizontal=True,
            key="play_mode_radio",
        )
        st.session_state.play_mode = play_modes[picked]

        # 모드별 picker
        if st.session_state.play_mode == "nearby":
            st.markdown(
                f'<div class="nearby-hint">{T["nearby_hint"]}</div>',
                unsafe_allow_html=True,
            )
            # 지도에서 이미 위치를 받았으면 그대로 쓴다
            loc = (geo_button("loc_quest", st.session_state.language)
                   or st.session_state.get("user_geo"))

            if loc:
                lat, lon = loc
                st.session_state.user_geo = (lat, lon)

                # 3단계 트리거 — 현장(200m) / 도보권(2km) / 당일권(30km)
                on_site = pick_nearby_cards(lat, lon, max_km=0.2,
                                            exclude_ids=st.session_state.q_seen_ids[-5:])
                walk    = pick_nearby_cards(lat, lon, max_km=2.0,
                                            exclude_ids=st.session_state.q_seen_ids[-5:])
                day     = pick_nearby_cards(lat, lon, max_km=30.0,
                                            exclude_ids=st.session_state.q_seen_ids[-5:])

                if on_site:
                    tier_label = (f"🎯 <b>현장</b> (200m 안) 사적 {len(on_site)}곳 발견! "
                                  f"바로 그 자리에서 푸시오")
                    cards_to_show = on_site
                    radius_km = 0.2
                elif walk:
                    tier_label = (f"🚶 <b>도보권</b> (2km 안) {len(walk)}곳 사적이 있소이다")
                    cards_to_show = walk
                    radius_km = 2.0
                elif day:
                    tier_label = (f"🚆 <b>당일 이동권</b> (30km 안) {len(day)}곳 사적이 있소이다")
                    cards_to_show = day
                    radius_km = 30.0
                else:
                    st.warning(T["nearby_too_far"])
                    return

                st.markdown(
                    f'<div class="nearby-tier">{tier_label}</div>',
                    unsafe_allow_html=True,
                )

                # ── 큰 무작위 출제 버튼 (가까울수록 가중치 ↑) ──
                st.markdown('<div class="start-btn-wrap">', unsafe_allow_html=True)
                random_clicked = st.button(
                    "🎲 가까운 사적 중 무작위로 출제 받기",
                    key="quest_start_nearby_random",
                    use_container_width=True,
                )
                st.markdown('</div>', unsafe_allow_html=True)
                if random_clicked:
                    picked = pick_random_nearby(
                        lat, lon, max_km=radius_km,
                        exclude_ids=st.session_state.q_seen_ids[-5:],
                    )
                    if picked is None and cards_to_show:
                        picked = cards_to_show[0][0]
                    if picked is None:
                        st.error(T["nearby_no_card"])
                        return
                    _generate_with_card(picked)
                    st.rerun()

                # ── 직접 골라서 출제 받기 (가까운 8곳) ──
                st.markdown(
                    '<div class="nearby-list-head">또는 직접 골라서 — '
                    '<small>(같은 자리도 누를 때마다 다른 문제)</small>'
                    '</div>',
                    unsafe_allow_html=True,
                )
                for i, (card, dist_km) in enumerate(cards_to_show[:8]):
                    dist_str = (
                        f"{dist_km*1000:.0f} m" if dist_km < 1
                        else f"{dist_km:.1f} km"
                    )
                    icon, color, cat_label = _site_category(card)
                    row_l, row_r = st.columns([5, 1])
                    with row_l:
                        st.markdown(
                            f'<div class="nearby-row">'
                            f'  <div class="nearby-row-title">'
                            f'    <span style="color:{color}">{icon}</span> '
                            f'    <b>{card.title}</b>'
                            f'  </div>'
                            f'  <div class="nearby-row-meta">'
                            f'    📍 {dist_str} · {card.place} · '
                            f'    <span class="cat-pill" style="background:{color}22;color:{color}">{cat_label}</span>'
                            f'  </div>'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                    with row_r:
                        if st.button("🎲", key=f"nearby_pick_{i}",
                                     help="이 사적에서 문제 받기 (매번 다른 문제)"):
                            _generate_with_card(card)
                            st.rerun()
            else:
                st.info(T["nearby_no_perm"])
            return

        # 코스 / 테마 셀렉트 — 풀-너비 단일 행 (위), 시작 버튼은 별도 행 (아래)
        # 이전 col_a/col_b 분할은 권역 태그가 추가되면 정렬이 어긋나 제거
        if st.session_state.play_mode == "course":
            courses = _course_options()
            course_keys = list(courses.keys())
            course_labels = [courses[k] for k in course_keys]
            cur_cid = st.session_state.course_id
            cur_idx = course_keys.index(cur_cid) if cur_cid in course_keys else 0
            picked_label = st.selectbox(
                T["course_label"],
                course_labels,
                index=cur_idx,
                key="course_select",
            )
            new_cid = course_keys[course_labels.index(picked_label)]
            if new_cid != st.session_state.course_id:
                st.session_state.course_id = new_cid
                st.session_state.course_idx = 0
                st.session_state.course_score = 0
            area = COURSES.get(new_cid, {}).get("area_ko", "")
            # ── 코스별 짧은 흐름 안내 (선택 후 기대치 셋업) ──
            _course_one_liners = {
                "jeongdong":         "🍂 덕수궁 대한문 → 정동길 단풍 → 손탁호텔 옛터까지. 대한제국 마지막 풍경.",
                "jongno_palaces":    "🏯 경복궁·창덕궁·창경궁·덕수궁 4대궁 산책. 한 발짝마다 다른 왕조 향기.",
                "bukchon_kpdh":      "🎬 케데헌·도깨비·미스터션샤인 무대 + 북촌 한옥마을 골목.",
                "jongno_kculture":   "🎬 K-드라마·영화 5장면이 펼쳐졌던 실제 장소를 돌아봅니다.",
                "gyeongju_5":        "🗿 첨성대·동궁과 월지·불국사·석굴암·대릉원. 신라 천년 5선.",
                "danyang_palgyeong": "🏞 도담삼봉·사인암 등 단양 8경 중 절경 핵심.",
                "gbg_inside":        "🏯 경복궁 광화문→근정전→경회루→건청궁. 한 궁 안 7방 미스터리.",
                "dsg_inside":        "🏛 덕수궁 대한문→중화전→석조전→함녕전. 동서양 건축이 한 궁에.",
                "ghm_secrets":       "🔍 광화문 600년 비사 — 현판 변천·동십자각·월대 복원·광통교 묘석…",
            }
            _course_intro = _course_one_liners.get(new_cid, "")

            # ── 코스 preview 카드 (썸네일 있으면) ─ 없으면 area-tag 폴백 ──
            _course_thumb_html = course_thumb(new_cid, width=140)
            _total_cards = course_card_count(new_cid)
            # 메타 배지 (난이도·시간·거리) — P1-2
            _meta = course_meta(new_cid)
            _diff_n = _meta["difficulty"]
            _stars_html = (
                f'<span class="star-on">{"★" * _diff_n}</span>'
                f'<span class="star-off">{"★" * (3 - _diff_n)}</span>'
            )
            _diff_label = difficulty_label(new_cid, st.session_state.language)
            _km = _meta["distance_km"]
            _km_str = (
                f'{int(_km * 1000)}m' if _km < 1.0
                else f'{_km:.1f}km'.replace('.0km', 'km')
            )
            _badges_html = (
                f'<div class="course-badges">'
                f'  <span class="course-badge course-badge--diff-{_diff_n}">'
                f'    {_stars_html} {_diff_label}'
                f'  </span>'
                f'  <span class="course-badge">⏱ {_meta["est_minutes"]}{T["badge_minutes"]}</span>'
                f'  <span class="course-badge">📏 {_km_str}</span>'
                f'  <span class="course-badge">🗺 {T["badge_clues"]} {_total_cards}</span>'
                f'</div>'
            )
            if _course_thumb_html:
                _intro_html = (
                    f'<div class="course-preview-intro">{_course_intro}</div>'
                    if _course_intro else ''
                )
                st.markdown(
                    f'<div class="course-preview">'
                    f'  <div class="course-preview-thumb">{_course_thumb_html}</div>'
                    f'  <div class="course-preview-text">'
                    f'    <div class="course-preview-name">{picked_label}</div>'
                    f'    <div class="course-preview-meta">📍 {area or "—"}</div>'
                    f'    {_badges_html}'
                    f'    {_intro_html}'
                    f'  </div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            elif area:
                if _course_intro:
                    st.markdown(
                        f'<div class="area-tag">📍 권역 — {area}</div>'
                        f'{_badges_html}'
                        f'<div class="area-intro">{_course_intro}</div>',
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        f'<div class="area-tag">📍 권역 — {area}</div>'
                        f'{_badges_html}',
                        unsafe_allow_html=True,
                    )
        else:
            themes = _theme_options()
            theme_keys = list(themes.keys())
            theme_labels = [themes[k] for k in theme_keys]
            current_theme = st.session_state.quest_theme
            cur_t = theme_keys.index(current_theme) if current_theme in theme_keys else 0
            picked_label = st.selectbox(
                T["quest_theme_label"],
                theme_labels,
                index=cur_t,
                key="theme_select",
            )
            st.session_state.quest_theme = theme_keys[theme_labels.index(picked_label)]
            # K-콘텐츠 테마 선택 시 — "1905→2026 떨어진 사관" 페르소나 인트로
            # 전용 일러스트 (c_kculture_intro.png) 있으면 120px, 없으면 hmm 72px 폴백
            if st.session_state.quest_theme == "kculture":
                from pathlib import Path as _PathKC
                _kc_png = (_PathKC(__file__).parent / "assets"
                           / "c_kculture_intro.png")
                if _kc_png.exists():
                    _kc_char = char_img("kculture_intro", width=120)
                    _kc_char_cls = "kculture-intro-char kc-illust"
                else:
                    _kc_char = char_img("hmm", width=72)
                    _kc_char_cls = "kculture-intro-char"
                st.markdown(
                    f'<div class="kculture-intro">'
                    f'  <div class="{_kc_char_cls}">{_kc_char}</div>'
                    f'  <div class="kculture-intro-text">'
                    f'    <div class="kc-tag">🎬 K-콘텐츠 모드</div>'
                    f'    <b>1905년 정동에서 갑자기 2026년으로 떨어진 사관이외다.</b><br>'
                    f'    드라마·영화·예능 속 한국을 골라드리니, '
                    f'    <b>실제 사적</b>과 <b>가상 각색</b>을 가려내 보시구려. '
                    f'    <small>(케데헌·낭만닥터·정년이·도깨비·미스터션샤인 등 다수)</small>'
                    f'  </div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

        # 시작 버튼 — 풀-너비, picker 바로 아래
        st.markdown('<div class="start-btn-wrap">', unsafe_allow_html=True)
        clicked = st.button(
            T["quest_start_btn"], key="quest_start", use_container_width=True
        )
        st.markdown('</div>', unsafe_allow_html=True)
        if clicked:
            if st.session_state.play_mode == "course":
                card = pick_course_card(
                    st.session_state.course_id,
                    st.session_state.course_idx,
                )
            else:
                card = pick_card(
                    st.session_state.quest_theme,
                    exclude_ids=st.session_state.q_seen_ids[-10:],
                )
            if card is None:
                # dead-end 방지 — c_lost 캐릭터 + 다음 액션 버튼 (A5, U7)
                _err_msgs = {
                    "ko": "사료를 찾지 못했소이다. 다른 코스를 골라 보시구려.",
                    "en": "Couldn't find a clue. Please pick a different course.",
                    "ja": "史料が見つかりませぬ。別のコースをお選びくだされ。",
                    "zh": "未找到史料。请选择其他路线。",
                }
                from pathlib import Path as _PathLost
                _lost_png = (_PathLost(__file__).parent / "assets" / "c_lost.png")
                _lost_pose = "lost" if _lost_png.exists() else "confused"
                st.markdown(
                    f'<div class="empty-result-card">'
                    f'  <div class="empty-result-char">{char_img(_lost_pose, width=140)}</div>'
                    f'  <div class="empty-result-text">'
                    f'    <p>{_err_msgs.get(st.session_state.language, _err_msgs["ko"])}</p>'
                    f'  </div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
                if st.button(T["pick_other_course"],
                             key="course_err_pick_other",
                             use_container_width=True,
                             type="primary"):
                    st.session_state.course_finished = False
                    st.session_state.course_idx = 0
                    st.session_state.course_score = 0
                    _reset_question_state()
                    st.rerun()
                return
            _generate_with_card(card)
            st.rerun()
        return

    # ── 문제 표시 ──
    # 코스 진행 표시 + 전체 코스 지도
    if st.session_state.play_mode == "course":
        cid = st.session_state.course_id
        total = course_card_count(cid)
        idx_show = st.session_state.course_idx + 1
        course_name = _course_options()[cid]
        # 진행 dot 시리즈 — 지나온/현재/남은 단서 시각화
        dots_html = ''
        for _i in range(total):
            if _i < st.session_state.course_idx:
                _cls = 'done'
            elif _i == st.session_state.course_idx:
                _cls = 'current'
            else:
                _cls = ''
            dots_html += f'<div class="course-progress-step {_cls}"></div>'
        # 미니 코스 썸네일 (52px) — 진행 헤더 좌측 부착, 지속적 시각 정체성
        _mini_thumb = course_thumb(cid, width=52)
        _thumb_wrap = (
            f'<div class="course-progress-mini">{_mini_thumb}</div>'
            if _mini_thumb else ''
        )
        st.markdown(
            f'<div class="course-progress">'
            f'  {_thumb_wrap}'
            f'  <div class="course-progress-main">'
            f'    <div>'
            f'      <b>🗺 {course_name}</b>'
            f'      <span class="course-progress-meter">'
            f'        {idx_show}<small style="color:var(--ink-soft);font-size:13px;">/{total}</small>'
            f'      </span>'
            f'      · {T["course_score"]}: <b>'
            f'{st.session_state.course_score}/{idx_show - 1 if not st.session_state.q_answered else idx_show}'
            f'</b>'
            f'    </div>'
            f'    <div class="course-progress-bar">{dots_html}</div>'
            f'  </div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        # 코스 전체 지도 (모든 단서 위치 + 현재 강조 + 사용자 위치)
        render_course_map(
            cid, st.session_state.course_idx,
            user_loc=st.session_state.user_geo,
        )

    st.markdown(
        f'<div class="quest-q">'
        f'  <div class="quest-q-tag">Q.</div>'
        f'  <div class="quest-q-body">{q["question"]}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    answered = st.session_state.q_answered
    eliminated = set(st.session_state.eliminated_options)
    marks = ["①", "②", "③", "④"]

    # ── 키보드 단축키 (1·2·3·4 답안, H 힌트, N 다음/Enter)
    # st.markdown 안의 <script> 는 실행되지 않으므로 st.html 을 쓴다.
    # e.key 대신 e.code(키 위치)로 봐서 한글 입력 상태에서도 H·N 이 듣는다.
    st.html(
        """
        <script>
        (function() {
            const TYPING = 'textarea, select, [contenteditable="true"], '
                + 'input:not([type="radio"]):not([type="checkbox"])';
            function press(key) {
                document.querySelector('.st-key-' + key + ' button')?.click();
            }
            function onKey(e) {
                if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
                const el = e.target instanceof Element ? e.target : document.body;
                if (el.closest(TYPING)) return;
                if (document.querySelector('[role="dialog"]')) return;
                const num = /^(?:Digit|Numpad)([1-4])$/.exec(e.code);
                if (num) press('quest_opt_' + (num[1] - 1));
                else if (e.code === 'KeyH') press('quest_hint');
                else if (e.code === 'KeyN') press('quest_next');
                // Enter 는 초점이 놓인 버튼·링크의 원래 동작을 가로채지 않는다
                else if (e.key === 'Enter' && !el.closest('button, a, summary'))
                    press('quest_next');
            }
            if (window._sachoKbd)
                document.removeEventListener('keydown', window._sachoKbd);
            window._sachoKbd = onKey;
            document.addEventListener('keydown', onKey);
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )

    # ── 답변 전 — 힌트 + 4지선다 ──
    if not answered:
        # ── 시간 보너스 인라인 힌트 (시간 압박감) ──
        # 단순한 가이드 라인 — JS-기반 live 타이머는 Streamlit rerun과 충돌
        _sacho = T["hint_credits_line"]
        _ans = T["hint_answer_line"]
        _h = T["hint_hint_line"]
        _nx = T["hint_next_line"]
        _min_ = T["badge_minutes"]
        # 시간 라벨 — 짧은 표기는 언어별 그대로 둠 (15초/1분/2분/그 이상)
        _t_15 = {"ko": "~15초", "en": "~15s", "ja": "~15秒",
                 "zh": "~15秒"}[st.session_state.language]
        _t_60 = {"ko": "~1분", "en": "~1m", "ja": "~1分",
                 "zh": "~1分钟"}[st.session_state.language]
        _t_120 = {"ko": "~2분", "en": "~2m", "ja": "~2分",
                  "zh": "~2分钟"}[st.session_state.language]
        _t_more = {"ko": "그 이상", "en": "longer",
                   "ja": "それ以上", "zh": "更久"}[st.session_state.language]
        st.markdown(
            f'<div class="time-hint-row">'
            f'  <span class="time-hint-pill bonus">⚡ {_t_15} <b>+5 {_sacho}</b></span>'
            f'  <span class="time-hint-pill neutral">⏱ {_t_60} <b>0</b></span>'
            f'  <span class="time-hint-pill penalty">🐢 {_t_120} <b>-3 {_sacho}</b></span>'
            f'  <span class="time-hint-pill bad">💤 {_t_more} <b>-5 {_sacho}</b></span>'
            f'</div>'
            f'<div class="kbd-hint-row">'
            f'  ⌨ <span class="kbd-key">1</span><span class="kbd-key">2</span>'
            f'  <span class="kbd-key">3</span><span class="kbd-key">4</span> {_ans} · '
            f'  <span class="kbd-key">H</span> {_h} · '
            f'  <span class="kbd-key">N</span> {_nx}'
            f'</div>',
            unsafe_allow_html=True,
        )
        # ── 힌트 행 (이전 col 분할은 우측이 비어 어색했음 — 단일 행으로) ──
        # quest-hint-zone 마커 → :has() 로 hint 버튼 전용 스타일 매칭
        st.markdown(
            '<div class="quest-hint-zone"></div>', unsafe_allow_html=True,
        )
        if eliminated:
            st.markdown(
                f'<div class="hint-tag hint-used-tag">{T["hint_used"]}</div>',
                unsafe_allow_html=True,
            )
        elif st.session_state.credits >= 3:
            if st.button(T["hint_btn"], key="quest_hint",
                         use_container_width=True):
                wrong = [i for i in range(4) if i != q["correct_idx"]]
                _random.shuffle(wrong)
                st.session_state.eliminated_options = wrong[:2]
                st.session_state.credits -= 3
                st.rerun()
        else:
            st.markdown(
                f'<div class="hint-tag hint-locked-tag">{T["hint_locked"]}</div>',
                unsafe_allow_html=True,
            )
        # zone-end 마커 — :has() reset 으로 hint 스타일 영향 종료
        st.markdown(
            '<div class="quest-hint-end"></div>', unsafe_allow_html=True,
        )

        # 4지선다 버튼 — 마커 div 로 zone 정의 (CSS ~ 형제 선택자가 stamp 스타일 적용)
        st.markdown('<div class="quest-opts-zone"></div>', unsafe_allow_html=True)
        for i, opt in enumerate(q["options"]):
            if i in eliminated:
                st.markdown(
                    f'<div class="opt-eliminated">{marks[i]}  {opt} '
                    f'<small>{T["option_eliminated"]}</small></div>',
                    unsafe_allow_html=True,
                )
                continue
            if st.button(
                f"{marks[i]}  {opt}",
                key=f"quest_opt_{i}",
                use_container_width=True,
            ):
                st.session_state.q_user_choice = i
                st.session_state.q_answered = True
                st.session_state.total_attempts += 1
                # 경과 시간 계산 + 보너스
                elapsed = (
                    time.time() - st.session_state.q_start_time
                    if st.session_state.q_start_time else 30.0
                )
                st.session_state.last_elapsed = elapsed
                bonus, _ = _time_bonus(elapsed)
                st.session_state.last_bonus = bonus
                is_correct = (i == q["correct_idx"])
                if is_correct:
                    st.session_state.credits += 10 + bonus
                    st.session_state.streak += 1
                    st.session_state.total_correct += 1
                    if st.session_state.streak > st.session_state.best_streak:
                        st.session_state.best_streak = st.session_state.streak
                    # 연승 milestone — 다음 render 시 toast 표시 (장난스러움)
                    _s = st.session_state.streak
                    _milestone_msgs = {
                        3:  ("🔥 3연승! 사관이 놀라기 시작했소이다", "🔥"),
                        5:  ("🔥🔥 5연승! 두루마리에 이름 적히는 중", "✨"),
                        10: ("🏆 10연승! 사관의 으뜸 후보이시오", "🏆"),
                        15: ("👑 15연승! 사초의 전설로 기록 중", "👑"),
                        20: ("🎊 20연승! 사관이 절을 올리오", "🎊"),
                    }
                    if _s in _milestone_msgs:
                        msg, icon = _milestone_msgs[_s]
                        st.session_state._pending_toast = (msg, icon)
                else:
                    # 오답이면 시간 페널티만 적용 (보너스 없음)
                    if bonus < 0:
                        st.session_state.credits = max(0, st.session_state.credits + bonus)
                    # 연승이 끊긴 순간이라면 그 사실도 토스트 (3 이상에서만)
                    if st.session_state.streak >= 3:
                        st.session_state._pending_toast = (
                            f"💔 {st.session_state.streak}연승이 끊겼소이다… 다시 한 번",
                            "💔",
                        )
                    st.session_state.streak = 0
                # 코스 점수
                if st.session_state.play_mode == "course" and is_correct:
                    st.session_state.course_score += 1
                # 영속화 — 답변 직후 진행 상태 + 누적 통계 저장 (P3)
                _persist_save_now()
                st.rerun()
        # zone-end 마커: 이후 stButton 은 stamp 스타일 reset (이 함수는 곧 return 하지만
        # 안전을 위해 명시)
        st.markdown('<div class="quest-opts-end"></div>', unsafe_allow_html=True)
        return

    # ── 답변 후 — 결과 + 캐릭터 멘트 + 시간 + 선지 회고 ──
    user = st.session_state.q_user_choice
    correct = q["correct_idx"]
    is_correct = (user == correct)
    char_pose, taunt_text = _result_character(is_correct)
    # 정답 여부 반영 — 오답 시 보너스/페널티 수치 표시 안 함 (사용자 혼동 방지)
    _, time_msg = _time_bonus(st.session_state.last_elapsed, is_correct=is_correct)

    result_cls = "correct" if is_correct else "wrong"
    result_label = T["quest_correct"] if is_correct else (
        f"{T['quest_wrong']} <b>{marks[correct]} {q['options'][correct]}</b>"
    )

    # 동적 다음 버튼 라벨
    if st.session_state.play_mode == "course":
        _total = course_card_count(st.session_state.course_id)
        _next_idx = st.session_state.course_idx + 1
        if _next_idx > _total:
            _btn_label = f"{T['quest_finish_btn']} ({_total}/{_total})"
        else:
            _btn_label = f"{T['quest_next_clue_btn']} ({_next_idx}/{_total})"
    else:
        _btn_label = T["quest_next_btn"]

    st.markdown(
        f'<div class="quest-result-panel {result_cls}">'
        f'  <div class="qr-char">{char_img(char_pose, width=100)}</div>'
        f'  <div class="qr-body">'
        f'    <div class="qr-label">{result_label}</div>'
        f'    <div class="qr-taunt">"{taunt_text}"</div>'
        f'    <div class="qr-time">{time_msg}</div>'
        f'  </div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # (이전엔 "빠른 다음" 작은 버튼이 결과 패널 직후에 있었으나, 하단의
    #  풀-너비 next 버튼과 라벨이 유사해 사용자가 망설임 → 단일 경로로 정리.
    #  서둘러 진행하려는 사용자는 키보드 N 단축키로 즉시 다음 가능.)

    # 회고 (정답=녹색, 오답=취소선)
    rows = []
    for i, opt in enumerate(q["options"]):
        cls = ""
        if i == correct:
            cls = "opt-correct"
        elif i == user:
            cls = "opt-wrong"
        rows.append(f'<div class="opt-row {cls}">{marks[i]} {opt}</div>')
    st.markdown('<div class="opt-recap">' + "".join(rows) + '</div>',
                unsafe_allow_html=True)

    # 선지별 코멘트 (option_notes)
    notes = q.get("option_notes") or []
    if any(notes):
        st.markdown(f"##### {T['option_notes_title']}")
        note_html = '<div class="opt-notes-block">'
        for i, opt in enumerate(q["options"]):
            note = notes[i] if i < len(notes) else ""
            row_cls = "note-correct" if i == correct else "note-wrong"
            note_html += (
                f'<div class="opt-note-row {row_cls}">'
                f'<span class="opt-note-mark">{marks[i]}</span>'
                f'<div><b>{opt}</b><br><small>{note}</small></div>'
                f'</div>'
            )
        note_html += '</div>'
        st.markdown(note_html, unsafe_allow_html=True)

    # 본 해설
    card_id = q["card_id"]
    cards = [c for c in load_corpus() if c.id == card_id]
    st.markdown(f"##### {T['quest_explanation']}")
    st.markdown(_display_text(q["explanation"], cards))

    # 사료 카드 + 지도
    if cards:
        render_evidence_cards(cards)
        render_evidence_map(cards)
        # 수집 milestone — 10/30/50/100/132 사료 도달 시 처리.
        # 10/30 은 toast (가벼움), 50/100/132 은 인라인 축하 카드 (임팩트)
        _before = len(st.session_state.collection)
        for cc in cards:
            st.session_state.collection[cc.id] = cc
        _after = len(st.session_state.collection)
        _ms_thresholds = (10, 30, 50, 100, 132)
        _ms_msgs = {
            "ko": {
                10:  ("📚 사료 10개 수집!", "보관함이 부풀기 시작했소."),
                30:  ("🌿 사료 30개 수집!", "사관 견습 통과 — 두루마리 정리가 능숙해지오."),
                50:  ("🏛 사료 50개 수집!", "사관 동무 칭호의 자격이오."),
                100: ("👑 사료 100개 달성!", "두루마리 100권의 주인이시오. 사관이 머리를 숙이오."),
                132: ("🏆 모든 사료 수집 완료!", "이제 그대가 사관이외다."),
            },
            "en": {
                10:  ("📚 10 Sacho!", "Your scrolls begin to fill."),
                30:  ("🌿 30 Sacho!", "Apprentice level cleared."),
                50:  ("🏛 50 Sacho!", "Worthy of the Sagwan's Companion title."),
                100: ("👑 100 Sacho!", "Master of a hundred scrolls. The Sagwan bows."),
                132: ("🏆 All Sacho collected!", "You ARE the Sagwan now."),
            },
            "ja": {
                10:  ("📚 史草10!", "巻物が増え始めました。"),
                30:  ("🌿 史草30!", "見習いを修了。"),
                50:  ("🏛 史草50!", "史官の同行の資格あり。"),
                100: ("👑 史草100!", "百巻の主。史官も頭を下げます。"),
                132: ("🏆 全史料制覇!", "今あなたが史官です。"),
            },
            "zh": {
                10:  ("📚 史草10!", "卷子开始堆起来了。"),
                30:  ("🌿 史草30!", "见习毕业。"),
                50:  ("🏛 史草50!", "史官之伴名号近矣。"),
                100: ("👑 史草100!", "百卷之主,史官也低头致敬。"),
                132: ("🏆 史料全收!", "您就是史官。"),
            },
        }
        _lang = st.session_state.language
        _ms_lang_msgs = _ms_msgs.get(_lang, _ms_msgs["ko"])
        for _n in _ms_thresholds:
            if _before < _n <= _after:
                _t, _d = _ms_lang_msgs[_n]
                if _n >= 50:
                    # 임팩트 마일스톤 — 인라인 축하 카드 (다음 render 에 노출)
                    st.session_state._pending_milestone = (_n, _t, _d)
                else:
                    # 작은 마일스톤 — toast 만
                    st.session_state._pending_toast = (
                        f"{_t} {_d}", _t.split()[0],
                    )
                break

        # 직전 답변에서 큰 마일스톤 트리거 — 인라인 축하 카드 렌더
        _ms = st.session_state.pop("_pending_milestone", None)
        if _ms:
            _ms_n, _ms_t, _ms_d = _ms
            # c_milestone 자산 있으면 사용, 없으면 celebrate fallback
            from pathlib import Path as _PathMs
            _ms_png = (_PathMs(__file__).parent / "assets" / "c_milestone.png")
            _ms_pose = "milestone" if _ms_png.exists() else "celebrate"
            st.markdown(
                f'<div class="milestone-card">'
                f'  <div class="milestone-char">'
                f'    {char_img(_ms_pose, width=130, css_class="ms-bounce")}'
                f'  </div>'
                f'  <div class="milestone-body">'
                f'    <p class="milestone-title">{_ms_t}</p>'
                f'    <p class="milestone-desc">{_ms_d}</p>'
                f'  </div>'
                f'</div>',
                unsafe_allow_html=True,
            )

    # 다음 문제 / 코스 다음 단서 / 코스 종료
    st.markdown('<div style="height:10px"></div>', unsafe_allow_html=True)
    next_clicked = st.button(
        _btn_label, key="quest_next", use_container_width=True
    )
    # 두 위치(상단 빠른 버튼 + 하단 버튼)에서 동일 advance 트리거 처리
    if next_clicked or st.session_state.pop("_advance_next", False):
        if st.session_state.play_mode == "course":
            st.session_state.course_idx += 1
            _cur_cid = st.session_state.course_id
            if st.session_state.course_idx >= course_card_count(_cur_cid):
                st.session_state.course_finished = True
                st.session_state.completed_courses.add(_cur_cid)  # U10
                _reset_question_state()
                _persist_save_now()  # 완주 — 영속화
                st.rerun()
                return
            # 다음 코스 사료
            next_card = pick_course_card(
                _cur_cid, st.session_state.course_idx
            )
            if next_card is None:
                st.session_state.course_finished = True
                st.session_state.completed_courses.add(_cur_cid)  # U10
                _reset_question_state()
            else:
                _generate_with_card(next_card)
        else:
            _reset_question_state()
        _persist_save_now()  # 다음 단서 진행도 — 영속화
        st.rerun()


def render_meta(usage: dict | None, rag_cards: list[SourceCard]) -> None:
    if usage:
        _krw = usage.get("est_cost_krw")
        _cost = f"₩{_krw:.2f}" if _krw is not None else "—"
        st.markdown(
            f"<div class='meta-row'>"
            f"<span><b>{T['tokens_in']}</b> {usage.get('input_tokens', 0):,}</span>"
            f"<span><b>{T['tokens_out']}</b> {usage.get('output_tokens', 0):,}</span>"
            f"<span><b>{T['est_cost_krw']}</b> {_cost}</span>"
            f"<span style='opacity:0.55;'>· {usage.get('model', '-')}</span>"
            f"</div>",
            unsafe_allow_html=True,
        )
    if st.session_state.show_rag_debug and rag_cards:
        with st.expander(T["rag_debug_title"], expanded=False):
            df = pd.DataFrame(
                [
                    {"id": c.id, "title": c.title, "score": c.score,
                     "matched": ", ".join(c.matched_tokens)}
                    for c in rag_cards
                ]
            )
            st.dataframe(df, hide_index=True, use_container_width=True)


# ─────────────────────────────────────────────────────────────
# 뷰 라우팅
# ─────────────────────────────────────────────────────────────
if st.session_state.view == "collection":
    render_collection_page()
    st.stop()

if st.session_state.view == "leaderboard":
    render_leaderboard_page()
    st.stop()

if st.session_state.view == "sources":
    render_sources_index_page()
    st.stop()

if st.session_state.view == "quest":
    render_quest_page()
    st.stop()


# ─────────────────────────────────────────────────────────────
# 빈 화면: 인사 + 추천 카드
# ─────────────────────────────────────────────────────────────
if not st.session_state.messages:
    # API 키 누락 시 빈 인사 위에 미리 경고 (입력 후에야 에러 받는 일 방지)
    if not api_key_present:
        st.markdown(
            '<div class="api-key-warn">'
            '  ⚠ <b>사관이 잠들어 있소이다.</b> '
            '관리자에게 API 키 설정을 요청해 주오. '
            '<small>(ANTHROPIC_API_KEY 환경변수)</small>'
            '</div>',
            unsafe_allow_html=True,
        )

    greeting = GREETING_BY_LANG[st.session_state.language]
    st.markdown(
        f'<div class="greeting-card">'
        f'  <div class="greeting-char">{char_img("umbrella", width=130)}</div>'
        f'  <div class="greeting-bubble">{greeting}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )

    # Why 카드는 게이트(로그인) 화면으로 이동 — 메인에서는 노출하지 않음

    st.markdown(
        f'<div class="suggest-section"><h5>{T["suggested_header"]}</h5></div>',
        unsafe_allow_html=True,
    )
    questions = SUGGESTED_QUESTIONS_BY_LANG[st.session_state.language]
    SUGGEST_POSES = ["start", "celebrate", "careful_write", "books"]
    qcols = st.columns(len(questions))
    for i, q in enumerate(questions):
        with qcols[i]:
            pose = SUGGEST_POSES[i % len(SUGGEST_POSES)]
            st.markdown(
                f'<div class="suggest-char">{char_img(pose, width=90)}</div>',
                unsafe_allow_html=True,
            )
            if st.button(q, key=f"suggest_{i}", use_container_width=True):
                st.session_state._pending_query = q
                st.rerun()


# ─────────────────────────────────────────────────────────────
# 이전 메시지 렌더링
# ─────────────────────────────────────────────────────────────
MOOD_EMOJI = {"사료 확인됨": "✨", "AI 각색": "🖌", "추정": "🌫"}

for msg in st.session_state.messages:
    if msg["role"] == "assistant":
        avatar = MOOD_EMOJI.get(msg.get("badge", ""), "📜")
    else:
        avatar = "🙋"
    with st.chat_message(msg["role"], avatar=avatar):
        if msg["role"] == "assistant":
            if msg.get("badge"):
                st.markdown(
                    render_badge_html(msg["badge"], st.session_state.language),
                    unsafe_allow_html=True,
                )
            st.markdown(_display_text(msg["content"], msg.get("cards") or []))
            if msg.get("cards"):
                render_evidence_cards(msg["cards"])
                render_evidence_map(msg["cards"])
            render_meta(msg.get("usage"), msg.get("cards", []))
        else:
            st.markdown(msg["content"])


# ─────────────────────────────────────────────────────────────
# 사용자 입력 — O4: 오프라인 모드면 채팅 차단 (LLM 호출 불가)
# 단일 chat_input 호출 + disabled 인자만 분기 (Streamlit 위젯 식별 안정성)
# 화면 맨 바깥에서 부르면 Streamlit 이 페이지를 맨 아래로 끌어내려 제목과 답변
# 첫머리가 가려지므로, 컨테이너 안에 둔다. 새 질문·답변은 그 위(_live)에 그린다.
# ─────────────────────────────────────────────────────────────
pending = st.session_state.pop("_pending_query", None)
_is_offline_mode = st.session_state.get("offline_mode", False)
if _is_offline_mode and not pending:
    st.info(T["offline_chat_blocked"])
# chat_input 항상 한 번만 호출 — 오프라인 모드에서만 disabled
_live = st.container(key="live_area")
if _trial_blocked():
    st.info(T["trial_used_up"].format(limit=TRIAL_AI_LIMIT))
with st.container(key="chat_bar"):
    _typed = st.chat_input(T["placeholder"], disabled=_is_offline_mode)
user_query = pending or _typed


def _answer_without_ai(query: str, note: str = "") -> None:
    """AI 호출 없이 질문과 가까운 사료 카드를 찾아 보여 준다."""
    st.session_state.messages.append({"role": "user", "content": query})
    with _live.chat_message("user", avatar="🙋"):
        st.markdown(query)
    found = search_corpus(query, top_k=3, min_score=0.6)
    body = (T["chat_search_found"].format(n=len(found)) if found
            else T["chat_search_none"])
    if note:
        body = f"{note}\n\n{body}"
    with _live.chat_message("assistant", avatar="🔎"):
        st.markdown(body)
        if found:
            render_evidence_cards(found)
            render_evidence_map(found)
    st.session_state.messages.append({
        "role": "assistant", "content": body, "badge": "",
        "cards": found, "usage": None,
    })
    for _c in found:
        st.session_state.collection[_c.id] = _c


# 무료 이용자 — 대화 횟수를 다 썼거나 사이트 하루 상한에 닿으면 AI 없이 답한다
if user_query and _is_trial():
    _rest_note = ""
    _ai_ok = api_key_present and not _trial_blocked()
    if _ai_ok and not _site_ai_take():
        _ai_ok = False
        _rest_note = T["chat_site_rest"]
    if not _ai_ok:
        _answer_without_ai(user_query, _rest_note)
        user_query = None

if user_query:
    if not api_key_present:
        with _live.chat_message("user", avatar="🙋"):
            st.markdown(user_query)
        with _live.chat_message("assistant", avatar="💤"):
            st.error(
                f"{T['api_key_missing_title']}\n\n"
                f"{T['api_key_missing_body']}\n\n"
                "```\nANTHROPIC_API_KEY=sk-ant-...\n```"
            )
        st.stop()

    st.session_state.messages.append({"role": "user", "content": user_query})
    with _live.container(key="live_question"):
        with st.chat_message("user", avatar="🙋"):
            st.markdown(user_query)
    # 방금 한 질문을 화면 위로 — 답변을 첫머리부터 읽을 수 있게
    with _live:
        st.html(
            f"""<script>
            // 질문 {len(st.session_state.messages)}
            setTimeout(() => document.querySelector(".st-key-live_question")
                ?.scrollIntoView({{behavior: "smooth", block: "start"}}), 250);
            </script>""",
            unsafe_allow_javascript=True,
        )

    cards = search_corpus(user_query, top_k=3, min_score=0.6)

    history_msgs: list[dict] = []
    for m in st.session_state.messages[-9:-1]:
        if m["role"] in ("user", "assistant"):
            history_msgs.append({"role": m["role"], "content": m["content"]})

    with _live.chat_message("assistant", avatar="📜"):
        placeholder = st.empty()
        # 채팅 응답 생성 중 — 신규 c_replying (노트북에서 답변 정리) 우선,
        # 없으면 기존 writing 으로 graceful fallback
        from pathlib import Path as _PathReply
        _reply_pose = "replying" if (
            _PathReply(__file__).parent / "assets" / "c_replying.png"
        ).exists() else "writing"
        placeholder.markdown(
            f'<div class="thinking">'
            f'<span class="thinking-char">{char_img(_reply_pose, width=70)}</span>'
            f'<span>{T["thinking"]}<span class="thinking-dots"></span></span>'
            f'</div>',
            unsafe_allow_html=True,
        )

        full = ""
        usage_box: dict = {}

        def _capture_usage(u: dict) -> None:
            usage_box.update(u)

        # 사용량 카운트 (수익화 활성화 전부터 데이터 수집 — M3)
        try:
            from core.monetization import record_chat as _rec_chat, \
                record_llm_call as _rec_llm
            _rec_chat(st.session_state)
            _rec_llm(st.session_state, "chat")
        except Exception:
            pass
        _trial_count()
        _trial_note()
        try:
            for chunk in stream_sagwan_response(
                query=user_query,
                cards=cards,
                history=history_msgs,
                language=st.session_state.language,
                mode=st.session_state.mode,
                on_complete=_capture_usage,
            ):
                full += chunk
                visible = sanitize_streaming_text(full)
                if visible:
                    placeholder.markdown(
                        _display_text(visible, order_cards(visible, [
                            c for c in cards if c.id in cited_ids(visible)
                        ])) + " ▌")
        except Exception as e:
            placeholder.empty()
            # E1 — 에러 타입별 friendly 메시지 (raw exception 미노출)
            st.error(_friendly_error_message(e, st.session_state.language))
            # U6 — 사용자 질문은 보존 (pop X). 대화 흐름 유지용 marker.
            _err_marker = {
                "ko": "*(생성 실패 — 다시 시도해 주오)*",
                "en": "*(generation failed — please retry)*",
                "ja": "*(生成失敗 — もう一度どうぞ)*",
                "zh": "*(生成失败 — 请重试)*",
            }
            st.session_state.messages.append({
                "role": "assistant",
                "content": _err_marker.get(st.session_state.language,
                                            _err_marker["ko"]),
                "badge": "error",
                "cards": [],
            })
            st.stop()

        badge, source_ids, body = parse_response(full)
        placeholder.empty()
        st.markdown(
            render_badge_html(badge, st.session_state.language),
            unsafe_allow_html=True,
        )
        _used = set(source_ids) | set(cited_ids(body))
        cited_cards = order_cards(
            body, [c for c in cards if c.id in _used] or cards)
        st.markdown(_display_text(body, cited_cards))

        render_evidence_cards(cited_cards)
        render_evidence_map(cited_cards)
        render_meta(usage_box or None, cards)

    st.session_state.messages.append({
        "role": "assistant",
        "content": body,
        "badge": badge,
        "source_ids": source_ids,
        "cards": cited_cards,
        "usage": usage_box or None,
    })

    # 보관함에 새로 마주한 사료 누적 (id 기준 dedupe)
    for _c in cited_cards or []:
        st.session_state.collection[_c.id] = _c


# ─────────────────────────────────────────────────────────────
# 푸터 — 걸어가는 사관 + 부드러운 한 줄 (개발 메타 노출 X)
# ─────────────────────────────────────────────────────────────
FOOTER_TAGLINE = {
    "ko": "당신이 쓰는, 살아 있는 실록.",
    "en": "A living chronicle, written with you.",
    "ja": "あなたと書く、生きた実録。",
    "zh": "与你共同写就的、活着的実録。",
}
FOOTER_ATTRIB = {
    "ko": (
        "데이터: 국사편찬위원회 「조선왕조실록·승정원일기·한국사DB」 · "
        "한국고전번역원 「한국고전종합DB」 · 문화재청 「문화재 공간정보」 · "
        "한국관광공사 「TourAPI 4.0·Visit Korea」 · "
        "국립국악원·한국공예디자인문화진흥원 「한복·전통문양·국악」 (공모전 특별제공) · "
        "지자체 향토 사료 — 공공누리/공공데이터포털 라이선스 준수."
    ),
    "en": (
        "Data: National Institute of Korean History (Annals of Joseon, Seungjeongwon Ilgi, Korean History DB) · "
        "ITKC Korean Classics DB · Cultural Heritage Administration (heritage geo-data) · "
        "Korea Tourism Organization (TourAPI 4.0, Visit Korea) · "
        "National Gugak Center & KCDF (hanbok, traditional patterns, Korean music — competition-provided) · "
        "local government archives — used under KOGL / public-data licenses."
    ),
    "ja": (
        "データ: 国史編纂委員会(朝鮮王朝実録・承政院日記・韓国史DB)・"
        "韓国古典翻訳院(韓国古典総合DB)・文化財庁(文化財空間情報)・"
        "韓国観光公社(TourAPI 4.0・Visit Korea)・"
        "国立国楽院・韓国工芸デザイン文化振興院(韓服・伝統文様・国楽 — コンテスト特別提供)・"
        "自治体郷土資料 — 公共ヌリ/公共データポータルに準拠。"
    ),
    "zh": (
        "数据:国史编纂委员会(朝鲜王朝实录·承政院日记·韩国史DB)·"
        "韩国古典翻译院(韩国古典综合DB)·文化财厅(文化遗产空间信息)·"
        "韩国观光公社(TourAPI 4.0·Visit Korea)·"
        "国立国乐院·韩国工艺设计文化振兴院(韩服·传统纹样·国乐 — 大赛特别提供数据)·"
        "地方政府乡土资料 — 遵守公共Nuri/公共数据门户许可。"
    ),
}
# Footer — 모바일에선 attribution 이 길어 답답하므로 <details> 로 접기
_footer_summary_label = {
    "ko": "📜 데이터 출처·라이선스 (펼치기)",
    "en": "📜 Data sources & licenses (open)",
    "ja": "📜 データ出典・ライセンス (開く)",
    "zh": "📜 数据来源·许可证 (展开)",
}
_footer_summary = _footer_summary_label.get(st.session_state.language, _footer_summary_label["ko"])
st.markdown(
    f'<div style="text-align:center;">'
    f'<div class="footer-strip">'
    f'  <div class="footer-char">{char_img("cheer", width=58)}</div>'
    f'  <div class="footer-text">{FOOTER_TAGLINE[st.session_state.language]}</div>'
    f'</div>'
    f'<details class="footer-attrib-wrap">'
    f'  <summary class="footer-attrib-summary">{_footer_summary}</summary>'
    f'  <div class="footer-attrib">'
    f'    📜 {FOOTER_ATTRIB[st.session_state.language]}'
    f'  </div>'
    f'</details>'
    f'</div>',
    unsafe_allow_html=True,
)
