"""#27 物料清单与报价自动核算、错漏审查、Excel 公式读写引擎（可复用于 #26）。"""

from __future__ import annotations

import copy
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .rmb import amount_to_rmb_uppercase, compare_rmb_uppercase, to_decimal_money

AREA_UNITS = {"㎡", "m2", "m²", "平方米", "平米", "平方"}
LINEAR_UNITS = {"m", "米", "延米"}

HEADER_ALIASES: dict[str, list[str]] = {
    "point_id": ["点位编号", "物料编号", "编号", "点位ID", "point_id", "id", "序号"],
    "name": ["物料名称", "项目名称", "点位名称", "名称", "name", "品名"],
    "material": ["材质", "材质工艺", "规格材质", "材料", "material"],
    "width_m": ["宽(m)", "宽", "宽度", "长(m)", "长", "width_m", "width"],
    "height_m": ["高(m)", "高", "高度", "宽2", "height_m", "height"],
    "area_m2": ["面积(㎡)", "面积", "单件面积", "area_m2", "area"],
    "unit": ["单位", "计量单位", "unit"],
    "qty": ["数量", "qty", "quantity"],
    "unit_price": ["单价(元)", "单价", "含税单价", "未税单价", "unit_price", "price"],
    "subtotal": ["小计(元)", "小计", "金额", "行小计", "合价", "subtotal", "amount"],
    "remark": ["备注", "说明", "工艺", "remark"],
}


def _d(val: Any, default: str = "0") -> Decimal:
    if val is None or str(val).strip() == "":
        return Decimal(default)
    s = str(val).strip().replace(",", "").replace("¥", "").replace("￥", "").replace("%", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        return Decimal(default)


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def normalize_tax_rate(raw_rate: Any) -> Decimal:
    """把税率统一为小数形式（如 6 或 '6%' 或 0.06 均转为 Decimal('0.06')）。"""
    s = str(raw_rate if raw_rate is not None else "0.06").strip()
    is_pct = s.endswith("%")
    val = _d(s, "0.06")
    if is_pct or val > Decimal("1"):
        val = val / Decimal("100")
    if val < 0 or val > Decimal("1"):
        raise ValueError(f"税率设置不正确: {raw_rate!r}")
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def compute_item_expected(item: dict[str, Any]) -> dict[str, Any]:
    """根据单行规格与计量单位计算应有面积与行小计（Decimal 精确到分）。"""
    width = _d(item.get("width_m"), "0")
    height = _d(item.get("height_m"), "0")
    qty = _d(item.get("qty"), "0")
    unit_price = _d(item.get("unit_price"), "0")
    unit = str(item.get("unit") or "件").strip()
    unit_lower = unit.lower()

    expected_area = _q4(width * height) if (width > 0 and height > 0) else Decimal("0.0000")

    if unit_lower in AREA_UNITS or unit in AREA_UNITS:
        bill_basis = "area"
        expected_subtotal = _q2(expected_area * qty * unit_price)
    elif unit_lower in LINEAR_UNITS or unit in LINEAR_UNITS:
        bill_basis = "linear"
        length_factor = width if width > 0 else Decimal("1")
        expected_subtotal = _q2(length_factor * qty * unit_price)
    else:
        bill_basis = "count"
        expected_subtotal = _q2(qty * unit_price)

    return {
        "bill_basis": bill_basis,
        "expected_area_m2": float(expected_area.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "expected_area_exact": expected_area,
        "expected_subtotal": expected_subtotal,
    }


def calculate_quote(
    items: list[dict[str, Any]],
    tax_rate: Any = 0.06,
    project_name: str = "活动空间布置报价单",
    client_name: str = "示例活动方",
) -> dict[str, Any]:
    """根据物料清单自动核算面积、行小计、未税合计、税额、含税合计与国标大写金额。"""
    rate = normalize_tax_rate(tax_rate)
    computed_items: list[dict[str, Any]] = []
    subtotal_before_tax = Decimal("0.00")

    for idx, raw in enumerate(items, start=1):
        calc = compute_item_expected(raw)
        line_sub: Decimal = calc["expected_subtotal"]
        subtotal_before_tax += line_sub

        row = copy.deepcopy(raw)
        row["row_no"] = idx
        row["width_m"] = float(_d(raw.get("width_m"), "0"))
        row["height_m"] = float(_d(raw.get("height_m"), "0"))
        row["area_m2"] = calc["expected_area_m2"]
        row["qty"] = float(_d(raw.get("qty"), "0"))
        row["unit_price"] = float(_q2(_d(raw.get("unit_price"), "0")))
        row["subtotal"] = float(line_sub)
        row["bill_basis"] = calc["bill_basis"]
        computed_items.append(row)

    subtotal_before_tax = _q2(subtotal_before_tax)
    tax_amount = _q2(subtotal_before_tax * rate)
    grand_total = _q2(subtotal_before_tax + tax_amount)
    uppercase_rmb = amount_to_rmb_uppercase(grand_total, include_prefix=True)

    return {
        "project_name": project_name,
        "client_name": client_name,
        "tax_rate": float(rate),
        "tax_rate_percent": f"{(rate * 100).normalize():f}%",
        "items": computed_items,
        "subtotal_before_tax": float(subtotal_before_tax),
        "tax_amount": float(tax_amount),
        "grand_total": float(grand_total),
        "uppercase_rmb": uppercase_rmb,
    }


def quote(rows: list[dict[str, Any]], taxPercent: float = 6.0) -> dict[str, Any]:
    """跨单兼容封装（对齐 #26 astra-b 预留接口：行含 id,width,height,qty,unit,price，返回 subtotal,tax,total,uppercase_rmb）。"""
    normalized_items = []
    for r in rows:
        normalized_items.append({
            "point_id": r.get("id") or r.get("point_id", ""),
            "name": r.get("name") or r.get("id", ""),
            "material": r.get("material", ""),
            "width_m": r.get("width", r.get("width_m", 0)),
            "height_m": r.get("height", r.get("height_m", 0)),
            "qty": r.get("qty", 1),
            "unit": r.get("unit", "㎡"),
            "unit_price": r.get("price", r.get("unit_price", 0)),
        })
    res = calculate_quote(normalized_items, tax_rate=taxPercent)
    return {
        "subtotal": res["subtotal_before_tax"],
        "tax": res["tax_amount"],
        "total": res["grand_total"],
        "uppercase_rmb": res["uppercase_rmb"],
        "items": res["items"],
    }


def _build_price_lookup(price_table: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    if not price_table:
        return lookup
    for entry in price_table:
        for key_field in ("material_code", "material", "name"):
            k = str(entry.get(key_field) or "").strip()
            if k:
                lookup[k] = entry
    return lookup


def audit_quote(
    quote_data: dict[str, Any],
    price_table: list[dict[str, Any]] | None = None,
    points_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    全面核对报价单 7 大类错漏：
    1. area_mismatch: 面积 != 宽×高
    2. subtotal_mismatch: 行小计 != 应算小计（含手工覆盖公式错算）
    3. unit_price_mismatch: 单价与基准价格表不一致
    4. subtotal_sum_mismatch / tax_mismatch / grand_total_mismatch: 汇总/税额/含税合计错算
    5. uppercase_mismatch: 大写金额与含税合计不一致
    6. missing_point / point_qty_mismatch / point_size_mismatch / extra_point: 对照点位清单漏项或规格偏差
    7. duplicate_point / invalid_value: 重复计项、数量/单价/尺寸非法
    """
    issues: list[dict[str, Any]] = []
    items = quote_data.get("items") or []
    rate = normalize_tax_rate(quote_data.get("tax_rate", 0.06))
    price_lookup = _build_price_lookup(price_table)

    expected_subtotal_sum = Decimal("0.00")
    given_subtotal_sum = Decimal("0.00")
    seen_points: dict[str, int] = {}
    quote_by_point: dict[str, dict[str, Any]] = {}

    for idx, item in enumerate(items, start=1):
        pid = str(item.get("point_id") or "").strip()
        name = str(item.get("name") or f"第{idx}行").strip()
        material = str(item.get("material") or "").strip()
        unit = str(item.get("unit") or "").strip()
        width = _d(item.get("width_m"), "0")
        height = _d(item.get("height_m"), "0")
        qty = _d(item.get("qty"), "0")
        unit_price = _d(item.get("unit_price"), "0")

        # 7a. 重复点位检测
        if pid:
            if pid in seen_points:
                issues.append({
                    "error_type": "duplicate_point",
                    "severity": "error",
                    "row_no": idx,
                    "point_id": pid,
                    "field": "point_id",
                    "current_value": pid,
                    "expected_value": "唯有点位编号",
                    "message": f"第 {idx} 行点位「{pid} {name}」与第 {seen_points[pid]} 行重复计项",
                })
            else:
                seen_points[pid] = idx
                quote_by_point[pid] = item

        # 7b. 非法数值检测
        if qty <= 0:
            issues.append({
                "error_type": "invalid_value",
                "severity": "error",
                "row_no": idx,
                "point_id": pid,
                "field": "qty",
                "current_value": float(qty),
                "expected_value": "> 0",
                "message": f"第 {idx} 行「{name}」数量需为大于 0 的数字（当前 {qty}）",
            })
        if unit_price <= 0:
            issues.append({
                "error_type": "invalid_value",
                "severity": "error",
                "row_no": idx,
                "point_id": pid,
                "field": "unit_price",
                "current_value": float(unit_price),
                "expected_value": "> 0",
                "message": f"第 {idx} 行「{name}」单价需为大于 0 的数字（当前 {unit_price}）",
            })

        calc = compute_item_expected(item)
        expected_area = calc["expected_area_exact"]
        expected_sub: Decimal = calc["expected_subtotal"]
        expected_subtotal_sum += expected_sub

        # 1. 面积核算（若行填写了 area_m2 且有宽/高）
        if item.get("area_m2") is not None and str(item.get("area_m2")).strip() != "":
            given_area = _d(item.get("area_m2"), "0")
            if (width > 0 and height > 0) and abs(given_area - expected_area) > Decimal("0.01"):
                issues.append({
                    "error_type": "area_mismatch",
                    "severity": "error",
                    "row_no": idx,
                    "point_id": pid,
                    "field": "area_m2",
                    "current_value": float(given_area),
                    "expected_value": float(_q2(expected_area)),
                    "message": f"第 {idx} 行「{name}」面积算错：当前 {given_area}㎡，按 {width}×{height} 应为 {_q2(expected_area)}㎡",
                })

        # 2. 行小计核算
        if item.get("subtotal") is not None and str(item.get("subtotal")).strip() != "":
            given_sub = _q2(_d(item.get("subtotal"), "0"))
            given_subtotal_sum += given_sub
            if abs(given_sub - expected_sub) > Decimal("0.01"):
                issues.append({
                    "error_type": "subtotal_mismatch",
                    "severity": "error",
                    "row_no": idx,
                    "point_id": pid,
                    "field": "subtotal",
                    "current_value": float(given_sub),
                    "expected_value": float(expected_sub),
                    "message": f"第 {idx} 行「{name}」小计算错：当前 ¥{given_sub}，应为 ¥{expected_sub}",
                })
        else:
            given_subtotal_sum += expected_sub

        # 3. 价格表基准单价核对
        if price_lookup:
            ref = (
                price_lookup.get(str(item.get("material_code") or "").strip())
                or price_lookup.get(material)
            )
            if ref is not None:
                ref_price = _q2(_d(ref.get("unit_price"), "0"))
                if abs(_q2(unit_price) - ref_price) > Decimal("0.01"):
                    issues.append({
                        "error_type": "unit_price_mismatch",
                        "severity": "error",
                        "row_no": idx,
                        "point_id": pid,
                        "field": "unit_price",
                        "current_value": float(_q2(unit_price)),
                        "expected_value": float(ref_price),
                        "message": f"第 {idx} 行「{name}」（{material}）单价与价格表不符：当前 ¥{_q2(unit_price)}/{unit}，价格表标准为 ¥{ref_price}/{ref.get('unit', unit)}",
                    })

    # 4. 汇总与税额核算
    expected_subtotal_sum = _q2(expected_subtotal_sum)
    expected_tax = _q2(expected_subtotal_sum * rate)
    expected_grand_total = _q2(expected_subtotal_sum + expected_tax)

    if quote_data.get("subtotal_before_tax") is not None:
        given_before_tax = _q2(_d(quote_data.get("subtotal_before_tax"), "0"))
        if abs(given_before_tax - expected_subtotal_sum) > Decimal("0.01"):
            issues.append({
                "error_type": "subtotal_sum_mismatch",
                "severity": "error",
                "row_no": 0,
                "point_id": "SUMMARY",
                "field": "subtotal_before_tax",
                "current_value": float(given_before_tax),
                "expected_value": float(expected_subtotal_sum),
                "message": f"未税合计错误：当前 ¥{given_before_tax}，各行准确累加应为 ¥{expected_subtotal_sum}",
            })

    if quote_data.get("tax_amount") is not None:
        given_tax = _q2(_d(quote_data.get("tax_amount"), "0"))
        if abs(given_tax - expected_tax) > Decimal("0.01"):
            issues.append({
                "error_type": "tax_mismatch",
                "severity": "error",
                "row_no": 0,
                "point_id": "SUMMARY",
                "field": "tax_amount",
                "current_value": float(given_tax),
                "expected_value": float(expected_tax),
                "message": f"税额算错（税率 {(rate * 100).normalize():f}%）：当前 ¥{given_tax}，应为 ¥{expected_tax}",
            })

    if quote_data.get("grand_total") is not None:
        given_grand = _q2(_d(quote_data.get("grand_total"), "0"))
        if abs(given_grand - expected_grand_total) > Decimal("0.01"):
            issues.append({
                "error_type": "grand_total_mismatch",
                "severity": "error",
                "row_no": 0,
                "point_id": "SUMMARY",
                "field": "grand_total",
                "current_value": float(given_grand),
                "expected_value": float(expected_grand_total),
                "message": f"含税总计错误：当前 ¥{given_grand}，应为 ¥{expected_grand_total}",
            })

    # 5. 大写金额核对（既与含税准确总额比，也检测是否与手填含税总额不符）
    given_upper = str(quote_data.get("uppercase_rmb") or "").strip()
    upper_ok, expected_upper, upper_msg = compare_rmb_uppercase(expected_grand_total, given_upper)
    if not upper_ok:
        issues.append({
            "error_type": "uppercase_mismatch",
            "severity": "error",
            "row_no": 0,
            "point_id": "SUMMARY",
            "field": "uppercase_rmb",
            "current_value": given_upper or "(空)",
            "expected_value": expected_upper,
            "message": upper_msg,
        })

    # 6. 对照点位清单检查漏项、数量偏差、尺寸偏差
    missing_points: list[dict[str, Any]] = []
    if points_list:
        expected_pids = set()
        for pt in points_list:
            pid = str(pt.get("point_id") or "").strip()
            pname = str(pt.get("name") or pid).strip()
            expected_pids.add(pid)
            if pid not in quote_by_point:
                missing_points.append(pt)
                issues.append({
                    "error_type": "missing_point",
                    "severity": "error",
                    "row_no": 0,
                    "point_id": pid,
                    "field": "items",
                    "current_value": "缺失",
                    "expected_value": f"{pid} {pname}",
                    "message": f"点位清单漏项：缺少点位「{pid} {pname}」（位置：{pt.get('zone', '-')}，要求数量 {pt.get('qty', 1)}）",
                })
            else:
                qrow = quote_by_point[pid]
                req_qty = _d(pt.get("qty"), "1")
                got_qty = _d(qrow.get("qty"), "0")
                if abs(got_qty - req_qty) > Decimal("0.001"):
                    issues.append({
                        "error_type": "point_qty_mismatch",
                        "severity": "error",
                        "row_no": seen_points.get(pid, 0),
                        "point_id": pid,
                        "field": "qty",
                        "current_value": float(got_qty),
                        "expected_value": float(req_qty),
                        "message": f"点位「{pid} {pname}」数量与点位清单不符：报价单为 {got_qty}，点位清单要求 {req_qty}",
                    })
                req_w = _d(pt.get("width_m"), "0")
                req_h = _d(pt.get("height_m"), "0")
                got_w = _d(qrow.get("width_m"), "0")
                got_h = _d(qrow.get("height_m"), "0")
                if req_w > 0 and req_h > 0:
                    if abs(got_w - req_w) > Decimal("0.01") or abs(got_h - req_h) > Decimal("0.01"):
                        issues.append({
                            "error_type": "point_size_mismatch",
                            "severity": "error",
                            "row_no": seen_points.get(pid, 0),
                            "point_id": pid,
                            "field": "size",
                            "current_value": f"{got_w}×{got_h}m",
                            "expected_value": f"{req_w}×{req_h}m",
                            "message": f"点位「{pid} {pname}」尺寸与点位清单不符：报价单为 {got_w}×{got_h}m，点位清单要求 {req_w}×{req_h}m",
                        })

        for pid, rno in seen_points.items():
            if pid and pid not in expected_pids:
                issues.append({
                    "error_type": "extra_point",
                    "severity": "warning",
                    "row_no": rno,
                    "point_id": pid,
                    "field": "point_id",
                    "current_value": pid,
                    "expected_value": "应在点位清单中",
                    "message": f"第 {rno} 行点位「{pid}」不在点位清单内（疑似多余项或编号写错）",
                })

    recalculated = calculate_quote(
        items,
        tax_rate=rate,
        project_name=quote_data.get("project_name", "活动空间布置报价单"),
        client_name=quote_data.get("client_name", "示例活动方"),
    )

    reason_labels = {
        "area_mismatch": "面积核算错误（宽×高不符）",
        "subtotal_mismatch": "行小计乘法或面积换算算错",
        "unit_price_mismatch": "单价与标准价格表不符",
        "subtotal_sum_mismatch": "未税小计汇总算错",
        "tax_mismatch": "增值税税额/税点算错",
        "grand_total_mismatch": "含税总计加总算错",
        "uppercase_mismatch": "人民币大写汉字与小写不一致",
        "missing_point": "对照点位清单漏报物料",
        "point_qty_mismatch": "物料数量与点位清单不符",
        "point_size_mismatch": "物料尺寸与点位清单不符",
        "duplicate_point": "同一点位重复计项",
        "invalid_value": "数量或单价存在异常值",
        "extra_point": "点位不在标准点位清单内",
    }
    for iss in issues:
        iss.setdefault("reason_label", reason_labels.get(iss["error_type"], "报价数据异常"))

    return {
        "passed": len([x for x in issues if x["severity"] == "error"]) == 0,
        "error_count": len([x for x in issues if x["severity"] == "error"]),
        "warning_count": len([x for x in issues if x["severity"] == "warning"]),
        "issues": issues,
        "missing_points": missing_points,
        "recalculated": recalculated,
    }


def auto_fix_quote(
    quote_data: dict[str, Any],
    price_table: list[dict[str, Any]] | None = None,
    points_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """一键修复错算、单价偏差、重复项、点位漏项/规格偏差与大写金额。"""
    price_lookup = _build_price_lookup(price_table)
    points_by_id = {str(p.get("point_id") or "").strip(): p for p in (points_list or [])}

    fixed_items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for raw in quote_data.get("items") or []:
        row = copy.deepcopy(raw)
        pid = str(row.get("point_id") or "").strip()
        if pid and pid in seen:
            continue  # 去重
        if pid:
            seen.add(pid)
        if pid in points_by_id:
            pt = points_by_id[pid]
            if pt.get("qty"):
                row["qty"] = pt["qty"]
            if pt.get("width_m"):
                row["width_m"] = pt["width_m"]
            if pt.get("height_m"):
                row["height_m"] = pt["height_m"]
        mat = str(row.get("material") or "").strip()
        ref = price_lookup.get(str(row.get("material_code") or "").strip()) or price_lookup.get(mat)
        if ref:
            row["unit_price"] = ref["unit_price"]
            row["unit"] = ref.get("unit", row.get("unit", "㎡"))
        fixed_items.append(row)

    # 补齐漏项点位
    for pt in points_list or []:
        pid = str(pt.get("point_id") or "").strip()
        if pid and pid not in seen:
            mat = str(pt.get("material") or "").strip()
            ref = price_lookup.get(str(pt.get("material_code") or "").strip()) or price_lookup.get(mat)
            fixed_items.append({
                "point_id": pid,
                "name": pt.get("name", pid),
                "material": mat or (ref["material"] if ref else "标准物料"),
                "material_code": pt.get("material_code") or (ref.get("material_code") if ref else ""),
                "width_m": pt.get("width_m", 0),
                "height_m": pt.get("height_m", 0),
                "unit": pt.get("unit") or (ref["unit"] if ref else "㎡"),
                "qty": pt.get("qty", 1),
                "unit_price": ref["unit_price"] if ref else pt.get("unit_price", 100),
                "remark": f"自动补漏（{pt.get('zone', '')}）",
            })

    return calculate_quote(
        fixed_items,
        tax_rate=quote_data.get("tax_rate", 0.06),
        project_name=quote_data.get("project_name", "活动空间布置报价单"),
        client_name=quote_data.get("client_name", "示例活动方"),
    )


def export_excel_quote(quote_result: dict[str, Any], output_path: str | Path) -> Path:
    """导出带真实 Excel 原生公式、清晰财务格式和大写金额的 .xlsx 报价单。"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "物料报价单"

    title_font = Font(name="PingFang SC", size=14, bold=True, color="1E293B")
    header_font = Font(name="PingFang SC", size=10, bold=True, color="0F172A")
    body_font = Font(name="PingFang SC", size=10, color="1E293B")
    bold_font = Font(name="PingFang SC", size=10, bold=True, color="0F172A")

    header_fill = PatternFill("solid", fgColor="EEF2F6")
    summary_fill = PatternFill("solid", fgColor="F8FAFC")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # 标题区
    ws.merge_cells("A1:K1")
    ws["A1"] = quote_result.get("project_name", "活动空间布置报价单")
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws["A2"] = "客户名称"
    ws["B2"] = quote_result.get("client_name", "示例活动方")
    ws["E2"] = "适用税率"
    ws["F2"] = float(quote_result.get("tax_rate", 0.06))
    ws["F2"].number_format = "0.0%"
    ws["H2"] = "币种"
    ws["I2"] = "人民币 (CNY)"
    for cell_ref in ("A2", "E2", "H2"):
        ws[cell_ref].font = bold_font

    headers = [
        "点位编号",
        "物料名称",
        "材质工艺",
        "宽(m)",
        "高(m)",
        "面积(㎡)",
        "单位",
        "数量",
        "单价(元)",
        "小计(元)",
        "备注",
    ]
    header_row = 4
    ws.row_dimensions[header_row].height = 24
    for col_idx, text in enumerate(headers, start=1):
        c = ws.cell(row=header_row, column=col_idx, value=text)
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    start_row = 5
    items = quote_result.get("items") or []
    for idx, item in enumerate(items):
        r = start_row + idx
        ws.row_dimensions[r].height = 22
        unit = str(item.get("unit") or "件").strip()
        w = float(_d(item.get("width_m"), "0"))
        h = float(_d(item.get("height_m"), "0"))
        qty = float(_d(item.get("qty"), "0"))
        price = float(_q2(_d(item.get("unit_price"), "0")))

        ws.cell(r, 1, item.get("point_id", f"P{idx+1:02d}"))
        ws.cell(r, 2, item.get("name", ""))
        ws.cell(r, 3, item.get("material", ""))
        ws.cell(r, 4, w)
        ws.cell(r, 5, h)
        # 面积公式
        ws.cell(r, 6, f"=ROUND(D{r}*E{r},2)" if (w > 0 and h > 0) else 0)
        ws.cell(r, 7, unit)
        ws.cell(r, 8, qty)
        ws.cell(r, 9, price)

        if unit.lower() in AREA_UNITS or unit in AREA_UNITS:
            ws.cell(r, 10, f"=ROUND(F{r}*H{r}*I{r},2)")
        elif unit.lower() in LINEAR_UNITS or unit in LINEAR_UNITS:
            ws.cell(r, 10, f"=ROUND(IF(D{r}>0,D{r},1)*H{r}*I{r},2)")
        else:
            ws.cell(r, 10, f"=ROUND(H{r}*I{r},2)")

        ws.cell(r, 11, item.get("remark", ""))

        for c_idx in range(1, 12):
            cell = ws.cell(r, c_idx)
            cell.font = body_font
            cell.border = border
            if c_idx in (4, 5, 6, 8):
                cell.number_format = "0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif c_idx in (9, 10):
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif c_idx in (1, 7):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    end_row = start_row + len(items) - 1
    sum_row = end_row + 1
    tax_row = sum_row + 1
    grand_row = tax_row + 1
    upper_row = grand_row + 1

    # 未税合计
    ws.cell(sum_row, 9, "未税合计").font = bold_font
    ws.cell(sum_row, 10, f"=ROUND(SUM(J{start_row}:J{end_row}),2)" if items else 0)
    ws.cell(sum_row, 10).number_format = "#,##0.00"
    ws.cell(sum_row, 10).font = bold_font

    # 税额
    ws.cell(tax_row, 9, "税额").font = bold_font
    ws.cell(tax_row, 10, f"=ROUND(J{sum_row}*F2,2)")
    ws.cell(tax_row, 10).number_format = "#,##0.00"
    ws.cell(tax_row, 10).font = bold_font

    # 含税合计
    ws.cell(grand_row, 9, "含税合计").font = bold_font
    ws.cell(grand_row, 10, f"=ROUND(J{sum_row}+J{tax_row},2)")
    ws.cell(grand_row, 10).number_format = "#,##0.00"
    ws.cell(grand_row, 10).font = bold_font

    # 大写金额
    ws.cell(upper_row, 1, "大写金额").font = bold_font
    ws.merge_cells(start_row=upper_row, start_column=2, end_row=upper_row, end_column=11)
    ws.cell(upper_row, 2, quote_result.get("uppercase_rmb", "")).font = bold_font

    for r in (sum_row, tax_row, grand_row, upper_row):
        ws.row_dimensions[r].height = 24
        for c_idx in range(1, 12):
            c = ws.cell(r, c_idx)
            c.fill = summary_fill
            c.border = border

    widths = [12, 22, 20, 9, 9, 11, 8, 9, 12, 14, 18]
    for i, w_val in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w_val

    wb.save(out)
    return out


def _match_header_col(header_text: str) -> str | None:
    clean = re.sub(r"\s+", "", str(header_text or "")).lower()
    if not clean:
        return None
    for field, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if clean == alias.lower() or alias.lower() in clean:
                return field
    return None


def parse_excel_quote(xlsx_path: str | Path) -> dict[str, Any]:
    """
    解析上传的 .xlsx 报价单（兼容别名表头，自动读取手填数值以便揪出覆盖公式的错算）。
    """
    wb_val = openpyxl.load_workbook(xlsx_path, data_only=True)
    wb_fml = openpyxl.load_workbook(xlsx_path, data_only=False)
    ws_val = wb_val.active
    ws_fml = wb_fml.active

    project_name = str(ws_val["A1"].value or "导入报价单").strip()
    client_name = "导入客户"
    tax_rate = Decimal("0.06")

    # 扫描前 4 行寻找税率与客户名称
    for r in range(1, min(6, ws_val.max_row + 1)):
        for c in range(1, ws_val.max_column + 1):
            v = str(ws_val.cell(r, c).value or "").strip()
            if "税率" in v or "税点" in v:
                nxt = ws_val.cell(r, c + 1).value
                if nxt is not None:
                    tax_rate = normalize_tax_rate(nxt)
            if "客户" in v:
                nxt = ws_val.cell(r, c + 1).value
                if nxt:
                    client_name = str(nxt).strip()

    # 定位表头行
    header_row = None
    col_map: dict[int, str] = {}
    for r in range(1, min(15, ws_val.max_row + 1)):
        candidate: dict[int, str] = {}
        for c in range(1, ws_val.max_column + 1):
            field = _match_header_col(ws_val.cell(r, c).value)
            if field and field not in candidate.values():
                candidate[c] = field
        if len(candidate) >= 4 and ("name" in candidate.values() or "unit_price" in candidate.values()):
            header_row = r
            col_map = candidate
            break

    if header_row is None:
        raise ValueError("未能识别报价单表头（至少需包含名称、数量、单价等列）")

    items: list[dict[str, Any]] = []
    subtotal_before_tax = None
    tax_amount = None
    grand_total = None
    uppercase_rmb = ""

    for r in range(header_row + 1, ws_val.max_row + 1):
        row_texts = [str(ws_val.cell(r, c).value or "").strip() for c in range(1, ws_val.max_column + 1)]
        joined = "".join(row_texts)
        if not joined:
            continue

        # 检测汇总行
        if any(k in joined for k in ("未税合计", "小计合计", "不含税合计")):
            for c in range(1, ws_val.max_column + 1):
                fv = ws_val.cell(r, c).value
                if isinstance(fv, (int, float)):
                    subtotal_before_tax = fv
            continue
        if "税额" in joined or "税金" in joined:
            for c in range(1, ws_val.max_column + 1):
                fv = ws_val.cell(r, c).value
                if isinstance(fv, (int, float)):
                    tax_amount = fv
            continue
        if "含税合计" in joined or "总计" in joined or "报价合计" in joined:
            for c in range(1, ws_val.max_column + 1):
                fv = ws_val.cell(r, c).value
                if isinstance(fv, (int, float)):
                    grand_total = fv
            continue
        if "大写" in joined:
            for c in range(1, ws_val.max_column + 1):
                tv = str(ws_val.cell(r, c).value or "").strip()
                if tv and "大写" not in tv:
                    uppercase_rmb = tv
                    break
            continue

        item: dict[str, Any] = {}
        for c, field in col_map.items():
            v_val = ws_val.cell(r, c).value
            v_fml = ws_fml.cell(r, c).value
            # 若是纯数字手填值（无 cached value 时直接取原单元格）
            if v_val is None and v_fml is not None and not str(v_fml).startswith("="):
                v_val = v_fml
            if field in ("width_m", "height_m", "area_m2", "qty", "unit_price", "subtotal"):
                if v_val is not None and str(v_val).strip() != "":
                    item[field] = float(_d(v_val, "0"))
            else:
                item[field] = str(v_val or "").strip()

        if item.get("name") or item.get("point_id"):
            items.append(item)

    result: dict[str, Any] = {
        "project_name": project_name,
        "client_name": client_name,
        "tax_rate": float(tax_rate),
        "items": items,
        "uppercase_rmb": uppercase_rmb,
    }
    if subtotal_before_tax is not None:
        result["subtotal_before_tax"] = subtotal_before_tax
    if tax_amount is not None:
        result["tax_amount"] = tax_amount
    if grand_total is not None:
        result["grand_total"] = grand_total
    return result


def parse_pasted_quote(raw_text: str, default_tax_rate: float = 0.06) -> dict[str, Any]:
    """解析粘贴的报价单文本（支持 JSON、Excel 复制的 TSV 制表符文本、CSV 逗号分隔文本）。"""
    import csv as _csv
    import io as _io
    import json as _json

    txt = (raw_text or "").strip()
    if not txt:
        raise ValueError("粘贴内容为空，请粘贴 CSV / Excel 表格区域或标准报价文本")

    if txt.startswith("{") or txt.startswith("["):
        obj = _json.loads(txt)
        if isinstance(obj, list):
            return {
                "project_name": "粘贴导入报价单",
                "client_name": "示例活动方",
                "tax_rate": float(normalize_tax_rate(default_tax_rate)),
                "items": obj,
                "uppercase_rmb": "",
            }
        if isinstance(obj, dict) and "items" in obj:
            obj.setdefault("project_name", "粘贴导入报价单")
            obj.setdefault("client_name", "示例活动方")
            obj["tax_rate"] = float(normalize_tax_rate(obj.get("tax_rate", default_tax_rate)))
            return obj
        raise ValueError("报价数据须包含物料明细列表")

    delim = "\t" if "\t" in txt.splitlines()[0] else ","
    rows = [r for r in _csv.reader(_io.StringIO(txt), delimiter=delim) if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        raise ValueError("至少需要表头行与 1 行报价数据")

    project_name = "粘贴导入报价单"
    client_name = "示例活动方"
    tax_rate = normalize_tax_rate(default_tax_rate)
    header_idx = None
    col_map: dict[int, str] = {}

    for idx, row in enumerate(rows[:10]):
        joined = "".join(row)
        if "税率" in joined or "税点" in joined:
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", joined)
            if m:
                tax_rate = normalize_tax_rate(m.group(0))
        candidate: dict[int, str] = {}
        for c_i, cell in enumerate(row):
            f = _match_header_col(cell)
            if f and f not in candidate.values():
                candidate[c_i] = f
        if len(candidate) >= 3 and ("name" in candidate.values() or "unit_price" in candidate.values()):
            header_idx = idx
            col_map = candidate
            break

    if header_idx is None:
        raise ValueError("未能识别粘贴表头（需含点位/名称/数量/单价/小计等列）")

    items: list[dict[str, Any]] = []
    subtotal_before_tax = None
    tax_amount = None
    grand_total = None
    uppercase_rmb = ""

    def _last_num(cells: list[str]) -> float | None:
        for cell in reversed(cells):
            s = str(cell).strip().replace(",", "").replace("¥", "").replace("￥", "")
            if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
                return float(s)
        return None

    for row in rows[header_idx + 1 :]:
        joined = "".join(str(x).strip() for x in row)
        if not joined:
            continue
        if any(k in joined for k in ("未税合计", "小计合计", "不含税合计")):
            v = _last_num(row)
            if v is not None:
                subtotal_before_tax = v
            continue
        if "税额" in joined or "税金" in joined:
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", joined)
            if m:
                tax_rate = normalize_tax_rate(m.group(0))
            v = _last_num(row)
            if v is not None:
                tax_amount = v
            continue
        if any(k in joined for k in ("含税合计", "含税总计", "总计", "报价合计")):
            v = _last_num(row)
            if v is not None:
                grand_total = v
            continue
        if "大写" in joined:
            for cell in row:
                tv = str(cell).strip()
                if tv and any(ch in tv for ch in "壹贰叁肆伍陆柒捌玖拾佰仟万亿元圆角分整零"):
                    uppercase_rmb = tv.replace("大写金额", "").replace("大写", "").strip(" ：:")
                    break
            continue

        item: dict[str, Any] = {}
        for c_i, field in col_map.items():
            if c_i >= len(row):
                continue
            raw_v = str(row[c_i]).strip()
            if field in ("width_m", "height_m", "area_m2", "qty", "unit_price", "subtotal"):
                if raw_v != "":
                    item[field] = float(_d(raw_v, "0"))
            else:
                item[field] = raw_v
        if item.get("name") or item.get("point_id"):
            items.append(item)

    if not items:
        raise ValueError("未识别出有效的物料报价行")

    out: dict[str, Any] = {
        "project_name": project_name,
        "client_name": client_name,
        "tax_rate": float(tax_rate),
        "items": items,
        "uppercase_rmb": uppercase_rmb,
    }
    if subtotal_before_tax is not None:
        out["subtotal_before_tax"] = subtotal_before_tax
    if tax_amount is not None:
        out["tax_amount"] = tax_amount
    if grand_total is not None:
        out["grand_total"] = grand_total
    return out


def export_csv_quote(quote_result: dict[str, Any]) -> str:
    """导出带 UTF-8 BOM 的标准财务核验报价单 CSV。"""
    import csv as _csv
    import io as _io

    buf = _io.StringIO()
    writer = _csv.writer(buf)
    writer.writerow([quote_result.get("project_name", "活动空间布置报价单")])
    writer.writerow([
        "客户名称",
        quote_result.get("client_name", "示例活动方"),
        "适用税率",
        f"{round(float(quote_result.get('tax_rate', 0.06)) * 100, 2):g}%",
        "核算模式",
        "离线精确核算",
    ])
    writer.writerow([
        "点位编号",
        "物料名称",
        "材质工艺",
        "宽(m)",
        "高(m)",
        "面积(㎡)",
        "单位",
        "数量",
        "单价(元)",
        "小计(元)",
        "备注",
    ])
    for idx, it in enumerate(quote_result.get("items") or [], start=1):
        writer.writerow([
            it.get("point_id", f"P{idx:02d}"),
            it.get("name", ""),
            it.get("material", ""),
            f"{float(_d(it.get('width_m'), '0')):.2f}",
            f"{float(_d(it.get('height_m'), '0')):.2f}",
            f"{float(_d(it.get('area_m2'), '0')):.2f}",
            it.get("unit", "件"),
            f"{float(_d(it.get('qty'), '0')):g}",
            f"{float(_q2(_d(it.get('unit_price'), '0'))):.2f}",
            f"{float(_q2(_d(it.get('subtotal'), '0'))):.2f}",
            it.get("remark", ""),
        ])
    writer.writerow(["", "", "", "", "", "", "", "", "未税合计", f"{float(quote_result.get('subtotal_before_tax', 0)):.2f}", ""])
    writer.writerow(["", "", "", "", "", "", "", "", "税额", f"{float(quote_result.get('tax_amount', 0)):.2f}", ""])
    writer.writerow(["", "", "", "", "", "", "", "", "含税合计", f"{float(quote_result.get('grand_total', 0)):.2f}", ""])
    writer.writerow(["大写金额", quote_result.get("uppercase_rmb", ""), "", "", "", "", "", "", "", "", ""])
    return "\ufeff" + buf.getvalue()


def export_pdf_quote(quote_result: dict[str, Any]) -> bytes:
    """本机离线生成干净、正式的客户报价单 PDF（零英文内部字段、零外网依赖）。"""
    import io as _io
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm as _mm
    from reportlab.pdfgen import canvas as _canvas
    from .prepress import ensure_cjk_font

    font_name = ensure_cjk_font()
    page_w, page_h = landscape(A4)
    buf = _io.BytesIO()
    c = _canvas.Canvas(buf, pagesize=(page_w, page_h))
    c.setTitle(str(quote_result.get("project_name") or "客户活动空间布置报价单"))
    c.setAuthor("蜂鸟创意 · 报价核算")

    ink = HexColor("#18181B")
    muted = HexColor("#64646C")
    brand = HexColor("#0F766E")
    line_col = HexColor("#E5E3DC")
    soft_bg = HexColor("#FAF9F6")

    margin_x = 16 * _mm
    top_y = page_h - 16 * _mm

    # 顶部品牌细线与标题
    c.setFillColor(brand)
    c.rect(margin_x, top_y - 6 * _mm, 1.4 * _mm, 7.5 * _mm, stroke=0, fill=1)
    c.setFillColor(ink)
    c.setFont(font_name, 16)
    c.drawString(margin_x + 4 * _mm, top_y - 4.5 * _mm, str(quote_result.get("project_name") or "客户活动空间布置报价单"))

    c.setFillColor(muted)
    c.setFont(font_name, 9.5)
    rate_pct = f"{round(float(quote_result.get('tax_rate', 0.06)) * 100, 2):g}%"
    meta_str = f"客户：{quote_result.get('client_name') or '示例客户'}    适用税率：{rate_pct}    报价有效期：15 天    核算方式：离线精确核验"
    c.drawString(margin_x, top_y - 12 * _mm, meta_str)

    # 表格列定义
    cols = [
        ("点位", 18 * _mm, "left"),
        ("物料名称", 44 * _mm, "left"),
        ("材质与工艺", 68 * _mm, "left"),
        ("尺寸(m)", 26 * _mm, "right"),
        ("面积(㎡)", 22 * _mm, "right"),
        ("单位", 14 * _mm, "center"),
        ("数量", 16 * _mm, "right"),
        ("单价(元)", 26 * _mm, "right"),
        ("小计(元)", 31 * _mm, "right"),
    ]
    table_w = sum(w for _, w, _ in cols)
    y = top_y - 21 * _mm
    row_h = 7.4 * _mm

    def _draw_header(cur_y: float) -> float:
        c.setFillColor(soft_bg)
        c.rect(margin_x, cur_y - row_h, table_w, row_h, stroke=0, fill=1)
        c.setStrokeColor(ink)
        c.setLineWidth(0.6)
        c.line(margin_x, cur_y - row_h, margin_x + table_w, cur_y - row_h)
        cx = margin_x
        c.setFillColor(ink)
        c.setFont(font_name, 9)
        for title, w, align in cols:
            ty = cur_y - row_h + 2.3 * _mm
            if align == "right":
                c.drawRightString(cx + w - 2 * _mm, ty, title)
            elif align == "center":
                c.drawCentredString(cx + w / 2, ty, title)
            else:
                c.drawString(cx + 2 * _mm, ty, title)
            cx += w
        return cur_y - row_h

    y = _draw_header(y)
    items = quote_result.get("items") or []
    for idx, it in enumerate(items, start=1):
        if y - row_h < 34 * _mm:
            c.showPage()
            y = _draw_header(page_h - 18 * _mm)
        w_m = float(_d(it.get("width_m"), "0"))
        h_m = float(_d(it.get("height_m"), "0"))
        size_txt = f"{w_m:g}×{h_m:g}" if (w_m > 0 and h_m > 0) else "—"
        vals = [
            str(it.get("point_id") or f"P{idx:02d}"),
            str(it.get("name") or "")[:18],
            str(it.get("material") or "")[:24],
            size_txt,
            f"{float(_d(it.get('area_m2'), '0')):.2f}",
            str(it.get("unit") or "件"),
            f"{float(_d(it.get('qty'), '0')):g}",
            f"{float(_q2(_d(it.get('unit_price'), '0'))):,.2f}",
            f"{float(_q2(_d(it.get('subtotal'), '0'))):,.2f}",
        ]
        cx = margin_x
        ty = y - row_h + 2.3 * _mm
        c.setFillColor(ink)
        c.setFont(font_name, 8.8)
        for val, (_, w, align) in zip(vals, cols):
            if align == "right":
                c.drawRightString(cx + w - 2 * _mm, ty, val)
            elif align == "center":
                c.drawCentredString(cx + w / 2, ty, val)
            else:
                c.drawString(cx + 2 * _mm, ty, val)
            cx += w
        c.setStrokeColor(line_col)
        c.setLineWidth(0.4)
        c.line(margin_x, y - row_h, margin_x + table_w, y - row_h)
        y -= row_h

    # 汇总票据区
    y -= 4 * _mm
    box_h = 18 * _mm
    c.setFillColor(soft_bg)
    c.rect(margin_x, y - box_h, table_w, box_h, stroke=0, fill=1)
    c.setFillColor(brand)
    c.rect(margin_x, y - box_h, 1.2 * _mm, box_h, stroke=0, fill=1)

    sub_v = float(quote_result.get("subtotal_before_tax", 0))
    tax_v = float(quote_result.get("tax_amount", 0))
    grand_v = float(quote_result.get("grand_total", 0))
    upper_v = str(quote_result.get("uppercase_rmb") or "")

    c.setFillColor(muted)
    c.setFont(font_name, 9)
    c.drawString(margin_x + 5 * _mm, y - 6.2 * _mm, f"未税合计：¥{sub_v:,.2f}    增值税（{rate_pct}）：¥{tax_v:,.2f}")
    c.setFillColor(ink)
    c.setFont(font_name, 10.5)
    c.drawString(margin_x + 5 * _mm, y - 13.5 * _mm, f"大写金额：{upper_v}")

    c.setFillColor(brand)
    c.setFont(font_name, 14)
    c.drawRightString(margin_x + table_w - 5 * _mm, y - 12 * _mm, f"含税总计  ¥{grand_v:,.2f}")

    c.setFillColor(muted)
    c.setFont(font_name, 8)
    c.drawString(margin_x, 10 * _mm, "注：本报价单由蜂鸟创意报价系统按标准价格表精确计算，历史及项目报价数据仅保存在您的设备上，不会上传第三方。")
    c.showPage()
    c.save()
    return buf.getvalue()
