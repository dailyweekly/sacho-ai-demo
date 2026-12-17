"""'내 위치로 찾기' 버튼 — 브라우저 위치 권한을 받아 위도·경도를 돌려준다.

기존 streamlit-geolocation 은 설명 없는 회색 아이콘만 보여 주고 모양을 바꿀 수
없어, 같은 일을 하는 작은 컴포넌트로 바꿨다. 위치는 서버에 저장하지 않는다.
"""
from __future__ import annotations

from pathlib import Path

import streamlit.components.v1 as components

_component = components.declare_component(
    "sacho_geo", path=str(Path(__file__).resolve().parent / "geo_button_web")
)

_LABELS = {
    "ko": {"idle": "내 위치로 찾기", "busy": "위치 확인 중…",
           "done": "위치 다시 받기",
           "denied": "브라우저 설정에서 위치 권한을 허용해 주세요.",
           "failed": "위치를 확인하지 못했습니다. 다시 눌러 주세요."},
    "en": {"idle": "Use my location", "busy": "Locating…",
           "done": "Update my location",
           "denied": "Please allow location access in your browser settings.",
           "failed": "Could not get your location. Please try again."},
    "ja": {"idle": "現在地から探す", "busy": "位置を確認中…",
           "done": "現在地を更新",
           "denied": "ブラウザの設定で位置情報を許可してください。",
           "failed": "位置を取得できませんでした。もう一度お試しください。"},
    "zh": {"idle": "使用我的位置", "busy": "正在定位…",
           "done": "更新我的位置",
           "denied": "请在浏览器设置中允许位置权限。",
           "failed": "无法获取位置,请重试。"},
}


def geo_button(key: str, language: str = "ko") -> tuple[float, float] | None:
    """버튼을 그리고, 위치를 받았으면 (위도, 경도)를 돌려준다."""
    loc = _component(labels=_LABELS.get(language, _LABELS["ko"]),
                     key=key, default=None)
    if not loc or loc.get("latitude") is None:
        return None
    return float(loc["latitude"]), float(loc["longitude"])
