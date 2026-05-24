"""신규 6포즈 시트 분할 — assets/_new_poses_sheet.png → c_*.png 6장.

시트 구성 (2행 × 3열, 각 셀 512×512 영역):
    [엎드려 생각]      [돋보기 검토]     [노트북 작성]
    [메달 + 축하]      [비구름 슬픔]     [길 잃음]

각 셀 내에는 캐릭터 + 멘트 말풍선이 같이 있는데, 캐릭터 본체만
잘라 사용 (멘트는 코드의 T 라벨로 자체 노출).

사용:
    1) assets/_new_poses_sheet.png 준비 (1536x1024)
    2) python -m scripts._split_new_poses_sheet
    3) assets/c_searching.png 외 5장 생성
"""
from __future__ import annotations
import sys
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    print("[ERROR] Pillow 미설치. pip install pillow")
    sys.exit(1)

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SRC = ASSETS / "_new_poses_sheet.png"

# (col, row) 위치 → 출력 파일명
# 시트 좌상단 (0,0), 좌우 3칸·상하 2칸
POSES = [
    # 상단 — LLM 진행 단계 (search → review → reply)
    (0, 0, "c_searching.png"),     # 사료를 찾는 중
    (1, 0, "c_reviewing.png"),     # 기록 검토 (돋보기)
    (2, 0, "c_replying.png"),      # 답변 정리 (노트북)
    # 하단 — 결과/상태 (milestone, empty, lost)
    (0, 1, "c_milestone.png"),     # 100개 수집 (메달)
    (1, 1, "c_no_results.png"),    # 검색 결과 없음 (비구름)
    (2, 1, "c_lost.png"),          # 기록 못 찾음 (보물지도)
]


def main() -> None:
    if not SRC.exists():
        print(f"[ERROR] {SRC} 없음")
        sys.exit(1)

    src = Image.open(SRC).convert("RGBA")
    W, H = src.size
    print(f"[INFO] 시트 원본: {W}x{H}")

    # 2x3 grid 셀 크기
    cell_w = W // 3
    cell_h = H // 2
    print(f"        cell: {cell_w}x{cell_h}")

    # 각 셀의 멘트 말풍선(하단)을 제외하기 위해 셀의 상단 ~72% 만 사용
    # (말풍선은 코드의 다국어 T 라벨로 별도 노출 — 시트의 말풍선은 한글 고정이라 미사용)
    crop_top_ratio = 0.72

    for col, row, fname in POSES:
        left = col * cell_w
        top = row * cell_h
        right = left + cell_w
        bottom = top + int(cell_h * crop_top_ratio)
        cropped = src.crop((left, top, right, bottom))

        # 추가 padding 으로 캐릭터 주변만 더 타이트하게 (좌우 12%)
        cw, ch = cropped.size
        side_trim = int(cw * 0.10)
        cropped2 = cropped.crop((side_trim, 0, cw - side_trim, ch))

        out_path = ASSETS / fname
        cropped2.save(out_path, "PNG", optimize=True)
        print(f"  [SAVE] {fname}  ({cropped2.size[0]}x{cropped2.size[1]})")

    print()
    print("[DONE] 다음 단계:")
    print("  git add assets/c_searching.png assets/c_reviewing.png "
          "assets/c_replying.png \\")
    print("        assets/c_milestone.png assets/c_no_results.png "
          "assets/c_lost.png")
    print("  git commit -m 'assets: 신규 6포즈 (search/review/reply/milestone/empty/lost)'")


if __name__ == "__main__":
    main()
