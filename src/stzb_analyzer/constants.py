from __future__ import annotations

from pathlib import Path

APP_NAME = "率土战报分析器"
APP_VERSION = "3.0.5"
ORGANIZATION = "LocalLab"

DEFAULT_SOURCE_CANDIDATES = [
    Path(r"E:\360安全浏览器下载\nxgc\stttt\lkf\slg_memory_spy"),
    Path(r"E:\360安全浏览器下载\nxgc\stttt\slg_memory_spy"),
]

RESULT_NAMES = {
    0: "战败",
    1: "胜利",
    2: "个人占领",
    3: "同盟占领",
    4: "俘虏",
    5: "解救",
    6: "平局",
    7: "双方战败",
    8: "限时平局",
    9: "未交战",
    10: "歼灭敌军",
    11: "压制",
    12: "开发",
    13: "天气撤退",
    14: "AI进攻失败",
    15: "练兵成功",
    16: "练兵失败",
    17: "仅击飞",
    18: "占领沃土",
    19: "摧毁沃土",
    20: "借道成功",
    21: "招揽成功",
    22: "营地占领",
    23: "俘虏黄巾",
    24: "水战平局",
    25: "摧毁敌船",
    26: "战船被毁",
    27: "水战焚敌",
    28: "水战败退",
    29: "屯田",
    30: "占领",
}

WIN_RESULTS = {1}
LOSS_RESULTS = {0}
DRAW_RESULTS = {6, 7, 8}
PVP_RESULTS = WIN_RESULTS | LOSS_RESULTS | DRAW_RESULTS

SIDE_NAMES = {"attack": "进攻", "defend": "防守", "all": "综合"}
SIDE_LABELS = {"attack": "攻", "defend": "守"}

POSITION_NAMES = {
    1: "大营",
    2: "中军",
    3: "前锋",
    4: "前锋",
    5: "中军",
    6: "大营",
}
ATTACK_POSITIONS = (1, 2, 3)
DEFEND_POSITIONS = (6, 5, 4)

WHITEBOARD_RED_MAX_EXCLUSIVE = 5
HIGH_RED_MIN = 12

SPARTAN_MAX_TROOPS = 5000  # 对手低于此兵力视为斯巴达/残兵探路，统计时坚决剔除
STRICT_QUALIFY_TROOPS_MIN = 5000  # 严格合格池每将最低兵力
STRICT_QUALIFY_LEVEL_MIN = 40     # 严格合格池每将最低等级
DEFAULT_MIN_SIDE_TROOPS = 15000
DEFAULT_MIN_SAMPLE = 5
DEFAULT_CHAIN_GAP_SECONDS = 300

# 两套主题共享语义色名；COLORS 保持对象不变，已有 import 会实时看到切换。
GREEN_PALETTE = {
    "bg": "#F5F3ED",
    "bg_soft": "#F0EFE8",
    "surface": "#FFFEFA",
    "surface2": "#ECEFE8",
    "surface3": "#E1E9E0",
    "border": "#DEDFD5",
    "text": "#233B35",
    "muted": "#65776D",
    "faint": "#7B877D",
    "accent": "#24574B",
    "accent2": "#173F38",
    "blue": "#39758B",
    "green": "#25765A",
    "yellow": "#997334",
    "red": "#B6504C",
    "purple": "#8C7953",  # legacy category key, rendered in muted bronze
    "table_alt": "#F8F8F2",
    "selection": "#E1ECE3",
    "sidebar": "#173F38",
    "sidebar_hover": "#254F46",
    "sidebar_text": "#F4F3E8",
    "sidebar_muted": "#A7BFB2",
    "gold": "#B29459",
    "primary": "#174039",
    "primary_hover": "#24584E",
    "primary_text": "#FFFFF9",
    "disabled_bg": "#E2E4DD",
    "disabled_text": "#858D86",
    "focus": "#FFFFFF",
    "hover_border": "#BBCDBE",
    "line": "#EEEEE5",
    "scroll_handle": "#C7CFC4",
    "indicator_border": "#BECABC",
    "indicator_checked": "#A3C2AF",
    "nav_checked": "#2D564B",
    "nav_border": "#42685A",
    # 语义色：正向/负向与行高亮（配置对比等新页面用，避免直接借用 red/green）
    "pos": "#B6504C",
    "neg": "#3E7D63",
    "row_best": "#F7F2E4",
    # 军报牌匾：深松绿带 + 金线 + 匾额文字
    "band": "#235246",
    "band2": "#16382F",
    "band_text": "#F6F4EA",
    "band_muted": "#A9C2B5",
    "card_border": "#DED5BF",
    "team_name": "#8A6A33",
    "gold_line": "#C9B98F",
}

RED_PALETTE = {
    "bg": "#100F10",
    "bg_soft": "#141617",
    "surface": "#17191A",
    "surface2": "#202324",
    "surface3": "#292B2B",
    "border": "#494137",
    "text": "#EEE6DA",
    "muted": "#B9ACA0",
    "faint": "#A3978B",
    "accent": "#BFA783",
    "accent2": "#D2C1A5",
    "blue": "#91ADB6",
    "green": "#72A68F",
    "yellow": "#C2A477",
    "red": "#E16B58",
    "purple": "#B5A698",
    "table_alt": "#191B1C",
    "selection": "#51181C",
    "sidebar": "#141617",
    "sidebar_hover": "#282021",
    "sidebar_text": "#EEE6DA",
    "sidebar_muted": "#B9ACA0",
    "gold": "#D6B477",
    "primary": "#8C252D",
    "primary_hover": "#A72C32",
    "primary_text": "#F5ECE1",
    "disabled_bg": "#292422",
    "disabled_text": "#958A80",
    "focus": "#251D1C",
    "hover_border": "#827052",
    "line": "#303333",
    "scroll_handle": "#66564A",
    "indicator_border": "#827052",
    "indicator_checked": "#A72C32",
    "nav_checked": "#681C23",
    "nav_border": "#827052",
    "pos": "#E16B58",
    "neg": "#72A68F",
    "row_best": "#2B241D",
    "band": "#681C23",
    "band2": "#35151C",
    "band_text": "#EEE6DA",
    "band_muted": "#D0B9AD",
    "card_border": "#494137",
    "team_name": "#EEE6DA",
    "gold_line": "#827052",
}

THEME_PALETTES = {"red": RED_PALETTE, "green": GREEN_PALETTE}
COLORS = dict(RED_PALETTE)
