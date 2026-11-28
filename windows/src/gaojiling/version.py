"""营销版本与 Mac 版 VERSION 对齐。Windows 构建号单独从 1 起算。"""

MARKETING = "1.17"
BUILD = 8
BUNDLE_ID = "com.gaoseries.GaoJiLing"


def display() -> str:
    return f"{MARKETING}+{BUILD}"
