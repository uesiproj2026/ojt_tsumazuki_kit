"""ほしなみ珈琲舎の全日版マップの構成と書き出し。"""

# 架空のほしなみ珈琲舎の研修順。店独自に追加した業務は全日版の対象外。
HOSHINAMI_DAY = ("P-OPEN", "P-STOCK", "P-ORDER", "P-BREW", "P-SERVE", "P-PAY", "P-WRAP", "P-CLOSE")
HOSHINAMI_TITLE = "ほしなみ珈琲舎の一日（模擬完全版）"


def day_markdown(sections: list[str]) -> str:
    return f"# {HOSHINAMI_TITLE}\n\n架空のカフェの新人研修用マップです。\n\n" + "\n\n".join(
        "\n".join("#" + line if line.startswith("#") else line for line in section.splitlines())
        for section in sections
    ) + "\n"
