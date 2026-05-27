"""소셜 공유 카드 PNG 자동 생성 — 코스 완주 결과를 카톡/인스타에 이미지로 공유.

코스 완주 화면에서 호출:
    png_bytes = render_share_card(
        course_name="정동·덕수궁 7단서",
        tier="master",
        tier_label="🏅 사관의 으뜸",
        score=7, total=7,
        nickname="희주",
        accuracy_pct=100,
        credits=80,
    )
    st.download_button("🎨 결과 이미지", png_bytes, "result.png", "image/png")

크기: 1080×1080 (Instagram·KakaoTalk 정사각 최적), Pillow 미설치 시 None.
"""
from __future__ import annotations

import io
from pathlib import Path


_ASSETS = Path(__file__).resolve().parents[1] / "assets"

# 칭호별 캐릭터 (c_tier_<tier>.png 우선, 없으면 fallback)
_TIER_POSE = {
    "master":     "tier_master",
    "companion":  "tier_companion",
    "apprentice": "tier_apprentice",
    "novice":     "tier_novice",
}
_TIER_POSE_FALLBACK = {
    "master":     "celebrate",
    "companion":  "happy",
    "apprentice": "careful_write",
    "novice":     "facedown",
}
_TIER_BG = {
    "master":     ("#FFE9A6", "#FFD55A"),  # 황금
    "companion":  ("#E8F0DC", "#B5C5A8"),  # 세이지
    "apprentice": ("#FFF8E5", "#F2EBD9"),  # 베이지
    "novice":     ("#F5EEDB", "#E2D8C0"),  # 옅은 베이지
}


def _find_korean_font(size: int):
    """한국어 지원 폰트 1개 찾기 — 없으면 PIL 기본."""
    from PIL import ImageFont
    # Streamlit Cloud (Linux) + 로컬 (Windows/Mac) 공통 시도
    candidates = [
        # Linux (Streamlit Cloud) — DejaVu 는 한글 미지원이라 NotoSansCJK 시도
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.otf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.otf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        # macOS
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/Library/Fonts/AppleSDGothicNeo.ttc",
        # Windows
        "C:\\Windows\\Fonts\\malgun.ttf",
        "C:\\Windows\\Fonts\\malgunbd.ttf",
    ]
    for p in candidates:
        try:
            if Path(p).exists():
                return ImageFont.truetype(p, size)
        except Exception:
            continue
    # 최후 — PIL 기본 (한글 깨질 수 있으나 fallback)
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def render_share_card(
    course_name: str,
    tier: str = "master",
    tier_label: str = "🏅 사관의 으뜸",
    score: int = 0,
    total: int = 0,
    nickname: str = "사관",
    accuracy_pct: int | None = None,
    credits: int = 0,
    lang: str = "ko",
) -> bytes | None:
    """결과 카드 PNG bytes 반환. Pillow 미설치/에러 시 None."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    try:
        W, H = 1080, 1080
        bg_start, bg_end = _TIER_BG.get(tier, _TIER_BG["apprentice"])

        # 베이스 — 단색 (그라데이션은 Pillow 직접 그리기 복잡, 단색으로 충분)
        img = Image.new("RGB", (W, H), bg_start)
        draw = ImageDraw.Draw(img)

        # 카드 영역 — 안쪽 라운드 사각
        margin = 50
        card_box = (margin, margin, W - margin, H - margin)
        # cream background card
        draw.rounded_rectangle(
            card_box, radius=40, fill="#FFFCEF",
            outline="#3A2A1F", width=8,
        )

        # 폰트 로드
        f_title = _find_korean_font(58)
        f_tier = _find_korean_font(46)
        f_body = _find_korean_font(32)
        f_small = _find_korean_font(26)
        f_brand = _find_korean_font(28)

        # ── 헤더: 브랜드 ──
        brand_text = "📜 사초(史草) AI"
        if f_brand:
            try:
                bw = draw.textlength(brand_text, font=f_brand)
            except Exception:
                bw = len(brand_text) * 16
            draw.text(
                ((W - bw) / 2, 110),
                brand_text, fill="#A8554A", font=f_brand,
            )

        # 칭호 (가운데, 크게)
        # tier_label 에서 이모지·텍스트 분리 어려우니 통째로
        if f_tier:
            try:
                tw = draw.textlength(tier_label, font=f_tier)
            except Exception:
                tw = len(tier_label) * 22
            draw.text(
                ((W - tw) / 2, 200),
                tier_label, fill="#3A2A1F", font=f_tier,
            )

        # 캐릭터 일러스트 (있으면) — 중앙
        char_y = 290
        char_size = 380
        char_pose = _TIER_POSE.get(tier, "tier_apprentice")
        char_png = _ASSETS / f"c_{char_pose}.png"
        if not char_png.exists():
            fb = _TIER_POSE_FALLBACK.get(tier, "celebrate")
            char_png = _ASSETS / f"c_{fb}.png"
        if char_png.exists():
            try:
                ch = Image.open(char_png).convert("RGBA")
                # 비율 유지 리사이즈
                ratio = min(char_size / ch.width, char_size / ch.height)
                new_w = int(ch.width * ratio)
                new_h = int(ch.height * ratio)
                ch = ch.resize((new_w, new_h), Image.LANCZOS)
                # 중앙 배치
                paste_x = (W - new_w) // 2
                img.paste(ch, (paste_x, char_y), ch)
            except Exception:
                pass

        # 코스명
        if f_body:
            course_full = f"🗺  {course_name}"
            # 너무 길면 줄임 (40자 +)
            if len(course_full) > 36:
                course_full = course_full[:34] + "…"
            try:
                cw = draw.textlength(course_full, font=f_body)
            except Exception:
                cw = len(course_full) * 18
            draw.text(
                ((W - cw) / 2, 720),
                course_full, fill="#3A2A1F", font=f_body,
            )

        # 점수 stat 박스 (3-up)
        stats_y = 800
        stat_w = 220
        stat_gap = 30
        total_stats_w = stat_w * 3 + stat_gap * 2
        stats_x = (W - total_stats_w) // 2
        stats = [
            (f"{score}/{total}", "정답"),
            (f"{accuracy_pct}%" if accuracy_pct is not None else "—", "정답률"),
            (f"{credits}", "📜 사초"),
        ]
        for i, (n, lbl) in enumerate(stats):
            x = stats_x + i * (stat_w + stat_gap)
            # box
            draw.rounded_rectangle(
                (x, stats_y, x + stat_w, stats_y + 130),
                radius=20, fill="#FFF8E5",
                outline="#3A2A1F", width=4,
            )
            # 수치
            if f_tier:
                try:
                    nw = draw.textlength(n, font=f_tier)
                except Exception:
                    nw = len(n) * 22
                draw.text(
                    (x + (stat_w - nw) / 2, stats_y + 18),
                    n, fill="#A8554A", font=f_tier,
                )
            # 라벨
            if f_small:
                try:
                    lw = draw.textlength(lbl, font=f_small)
                except Exception:
                    lw = len(lbl) * 13
                draw.text(
                    (x + (stat_w - lw) / 2, stats_y + 80),
                    lbl, fill="#6B5A40", font=f_small,
                )

        # 닉네임 + URL
        if f_small:
            footer_text = f"👤 {nickname}  ·  sacho-ai.streamlit.app"
            try:
                fw = draw.textlength(footer_text, font=f_small)
            except Exception:
                fw = len(footer_text) * 13
            draw.text(
                ((W - fw) / 2, 970),
                footer_text, fill="#6B5A40", font=f_small,
            )

        # PNG bytes 반환
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception as e:
        import sys
        print(f"[share_card] render failed: {e}", file=sys.stderr)
        return None


__all__ = ["render_share_card"]
