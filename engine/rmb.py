"""国标人民币财务大写金额转换与一致性核对模块（零外部依赖，Decimal 精确计算）。"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Tuple

DIGITS = "零壹贰叁肆伍陆柒捌玖"
SMALL_UNITS = ["", "拾", "佰", "仟"]
BIG_UNITS = ["", "万", "亿", "兆"]


def to_decimal_money(value: int | float | str | Decimal) -> Decimal:
    """将金额转为保留 2 位小数的 Decimal（四舍五入）。"""
    if isinstance(value, Decimal):
        dec = value
    else:
        cleaned = str(value).strip().replace(",", "").replace("¥", "").replace("￥", "")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"金额格式不正确: {value!r}") from exc
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _convert_4digit_section(section: int) -> str:
    """将 0..9999 转换为大写中文片段，正确处理内部连续零。"""
    if section == 0:
        return ""
    parts: list[str] = []
    zero_pending = False
    for idx in range(3, -1, -1):
        divisor = 10 ** idx
        digit = (section // divisor) % 10
        if digit == 0:
            if parts:
                zero_pending = True
        else:
            if zero_pending:
                parts.append("零")
                zero_pending = False
            parts.append(DIGITS[digit] + SMALL_UNITS[idx])
    return "".join(parts)


def amount_to_rmb_uppercase(
    amount: int | float | str | Decimal,
    include_prefix: bool = True,
) -> str:
    """
    严格按中国人民银行《支付结算办法》财务大写规范将金额转为人民币大写。

    示例:
    - 0        -> 人民币零元整
    - 0.05     -> 人民币伍分
    - 0.50     -> 人民币伍角整
    - 10.00    -> 人民币壹拾元整
    - 100.50   -> 人民币壹佰元零伍角整
    - 10004.09 -> 人民币壹万元零肆元零玖分 -> 修正: 人民币壹万零肆元零玖分
    - 105000.00 -> 人民币壹拾万零伍仟元整
    """
    dec = to_decimal_money(amount)
    negative = dec < 0
    dec = abs(dec)

    total_cents = int((dec * 100).to_integral_value(rounding=ROUND_HALF_UP))
    prefix = "人民币" if include_prefix else ""
    if negative:
        prefix += "负"

    if total_cents == 0:
        return f"{prefix}零元整"

    yuan = total_cents // 100
    jiao = (total_cents % 100) // 10
    fen = total_cents % 10

    # 转换整数元部分
    int_parts: list[str] = []
    if yuan > 0:
        sections: list[int] = []
        tmp = yuan
        while tmp > 0:
            sections.append(tmp % 10000)
            tmp //= 10000

        need_zero = False
        for sec_idx in range(len(sections) - 1, -1, -1):
            sec_val = sections[sec_idx]
            if sec_val == 0:
                if int_parts:
                    need_zero = True
                continue
            sec_str = _convert_4digit_section(sec_val)
            # 若高位已有输出，且本段 < 1000 或前面跳过全零段，需要补“零”
            if int_parts and (need_zero or sec_val < 1000):
                int_parts.append("零")
            int_parts.append(sec_str + BIG_UNITS[sec_idx])
            need_zero = False

        int_text = "".join(int_parts) + "元"
    else:
        int_text = ""

    # 转换角分部分
    if jiao == 0 and fen == 0:
        frac_text = "整"
    elif jiao > 0 and fen == 0:
        # 财务规范：角后无分可写“整”，且若元位个位为 0（如 100.50）习惯可带或不带零，标准写 壹佰元伍角整
        frac_text = f"{DIGITS[jiao]}角整"
    elif jiao == 0 and fen > 0:
        if yuan > 0:
            frac_text = f"零{DIGITS[fen]}分"
        else:
            frac_text = f"{DIGITS[fen]}分"
    else:
        frac_text = f"{DIGITS[jiao]}角{DIGITS[fen]}分"

    return f"{prefix}{int_text}{frac_text}"


def normalize_rmb_uppercase(text: str) -> str:
    """归一化大写金额文本以便比对（统一 圆->元、正->整、去空格与可选人民币前缀、允许元后可选零角）。"""
    s = re.sub(r"\s+", "", str(text or ""))
    s = s.replace("人民币", "").replace("圆", "元").replace("正", "整")
    # 兼容习惯写法如“壹佰元零伍角整”与“壹佰元伍角整”、“壹拾万零伍仟”与“壹拾万伍仟”
    s = re.sub(r"元零([壹贰叁肆伍陆柒捌玖])角", r"元\1角", s)
    s = re.sub(r"([万亿])零([壹贰叁肆伍陆柒捌玖])仟", r"\1\2仟", s)
    # 兼容“伍角”与“伍角整”
    if s.endswith("角"):
        s += "整"
    return s


def compare_rmb_uppercase(
    amount: int | float | str | Decimal,
    given_uppercase: str,
) -> Tuple[bool, str, str]:
    """
    核对给定大写金额是否与数值金额一致。
    返回: (是否一致, 标准大写金额, 差异说明)
    """
    expected = amount_to_rmb_uppercase(amount, include_prefix=True)
    if not given_uppercase or not str(given_uppercase).strip():
        return False, expected, f"未填写大写金额，应为「{expected}」"

    norm_given = normalize_rmb_uppercase(given_uppercase)
    norm_expected = normalize_rmb_uppercase(expected)

    if norm_given == norm_expected:
        return True, expected, "大小写金额一致"

    return (
        False,
        expected,
        f"大写金额不符：当前为「{given_uppercase.strip()}」，按含税合计 {to_decimal_money(amount)} 元应为「{expected}」",
    )
