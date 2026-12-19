"""SAIG #27 报价核算与审查 + #29 设计稿一键出印刷文件 本地离线全自动验收测试。"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

from engine.prepress import MaterialSpec, build_output_filename, generate_print_pdf, load_materials_csv, verify_print_pdf
from engine.quotation import (
    audit_quote,
    auto_fix_quote,
    calculate_quote,
    export_csv_quote,
    export_excel_quote,
    export_pdf_quote,
    parse_excel_quote,
    parse_pasted_quote,
)
from engine.rmb import amount_to_rmb_uppercase, compare_rmb_uppercase

FIXTURES = ROOT / "fixtures"
DESIGNS = FIXTURES / "designs"
OUT_PDFS = ROOT / "outputs" / "pdfs"


def test_rmb_uppercase() -> None:
    cases = [
        ("0", "人民币零元整"),
        ("0.00", "人民币零元整"),
        ("0.05", "人民币伍分"),
        ("0.50", "人民币伍角整"),
        ("0.58", "人民币伍角捌分"),
        ("1.00", "人民币壹元整"),
        ("10000.00", "人民币壹万元整"),
        ("10105.50", "人民币壹万零壹佰零伍元伍角整"),
        ("100000.04", "人民币壹拾万元零肆分"),
        ("123456789.12", "人民币壹亿贰仟叁佰肆拾伍万陆仟柒佰捌拾玖元壹角贰分"),
    ]
    for num, expected in cases:
        got = amount_to_rmb_uppercase(num)
        assert got == expected, f"RMB mismatch for {num}: got={got}, expected={expected}"
        ok, _, _ = compare_rmb_uppercase(num, got)
        assert ok


def test_totals_tax_paste_and_exports(tmp_path: Path) -> None:
    sample = json.loads((FIXTURES / "sample_quote.json").read_text(encoding="utf-8"))
    price_table = json.loads((FIXTURES / "price_table.json").read_text(encoding="utf-8"))
    points_list = json.loads((FIXTURES / "points_list.json").read_text(encoding="utf-8"))

    for rate in [0.0, 0.01, 0.03, 0.06, 0.09, 0.13]:
        res = calculate_quote(sample["items"], tax_rate=rate)
        sub = Decimal(str(res["subtotal_before_tax"]))
        tax = (sub * Decimal(str(rate))).quantize(Decimal("0.01"))
        grand = sub + tax
        assert Decimal(str(res["tax_amount"])) == tax
        assert Decimal(str(res["grand_total"])) == grand
        ok, _, _ = compare_rmb_uppercase(grand, res["uppercase_rmb"])
        assert ok

    # 测试 Excel 公式导出 + 解析
    workbook = tmp_path / "quote.xlsx"
    export_excel_quote(sample, workbook)
    parsed = parse_excel_quote(workbook)
    assert len(parsed["items"]) == len(sample["items"])

    # 测试 CSV 导出 + 粘贴 TSV/CSV 解析审查
    csv_text = export_csv_quote(sample)
    assert "未税合计" in csv_text and "大写金额" in csv_text

    tsv_dirty = "\n".join([
        "点位编号\t物料名称\t材质工艺\t宽(m)\t高(m)\t面积(㎡)\t单位\t数量\t单价(元)\t小计(元)",
        "P01\t主舞台背景板\t桁架+黑底加厚喷绘布\t6\t3\t20\t㎡\t1\t135\t2430",
        "P02\t嘉宾签到墙\t桁架+黑底加厚喷绘布\t3\t2\t6\t㎡\t1\t135\t999",
        "P03\t活动导视展板\t5mm高密KT板UV直喷+包边\t0.6\t0.9\t0.54\t㎡\t6\t120\t275.4",
        "\t\t\t\t\t\t\t\t未税合计\t5000",
        "\t\t\t\t\t\t\t\t税额(6%)\t100",
        "\t\t\t\t\t\t\t\t含税合计\t5100",
        "大写金额\t人民币伍仟元整",
    ])
    pasted = parse_pasted_quote(tsv_dirty)
    rep = audit_quote(pasted, price_table=price_table, points_list=points_list)
    assert rep["error_count"] >= 5
    assert all("reason_label" in iss for iss in rep["issues"])

    # 测试客户正式报价 PDF 导出
    pdf_bytes = export_pdf_quote(sample)
    assert pdf_bytes.startswith(b"%PDF-") and len(pdf_bytes) > 1500


def test_audit_5_and_9_error_cases() -> None:
    price_table = json.loads((FIXTURES / "price_table.json").read_text(encoding="utf-8"))
    points_list = json.loads((FIXTURES / "points_list.json").read_text(encoding="utf-8"))
    cases = json.loads((FIXTURES / "errors_5x10.json").read_text(encoding="utf-8"))
    assert len(cases) >= 11

    for c in cases:
        rep = audit_quote(c["quote"], price_table=price_table, points_list=points_list)
        found_types = {iss["error_type"] for iss in rep["issues"]}
        expected = set(c["expected_types"])
        assert rep["error_count"] >= 5, f"{c['case_id']} found only {rep['error_count']}"
        assert expected.issubset(found_types), f"{c['case_id']} missed {expected - found_types}"
        if c["case_id"] == "C11":
            assert rep["error_count"] == 9
        fixed = auto_fix_quote(c["quote"], price_table=price_table, points_list=points_list)
        assert audit_quote(fixed, price_table=price_table, points_list=points_list)["passed"]


def test_prepress_10_pdfs_300dpi_and_boxes(tmp_path: Path) -> None:
    specs = load_materials_csv(FIXTURES / "materials_spec.csv")
    assert len(specs) == 10
    for s in specs:
        assert s.bleed_mm >= 3.0
        pdf_path = OUT_PDFS / build_output_filename(s)
        assert pdf_path.exists(), f"Missing {pdf_path}"
        ver = verify_print_pdf(pdf_path, s)
        assert ver["all_passed"], f"{s.material_id} failed: {ver}"
        assert ver["embedded_dpi"] >= 300.0, f"{s.material_id} DPI < 300: {ver['embedded_dpi']}"

    low_spec = MaterialSpec("M99", "低分拦截测试", 420, 594, 3, "200g铜版纸", "精裁", 1, "CMYK", "low_res_test.png", 300)
    low_gen = generate_print_pdf(DESIGNS / "low_res_test.png", low_spec, tmp_path)
    assert low_gen["dpi_status"] == "FAIL"


def test_redlines_offline_privacy() -> None:
    external_url_pat = re.compile(r"https?://(?!127\.0\.0\.1|localhost|www\.w3\.org/2000/svg)", re.IGNORECASE)
    phone_pat = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
    idcard_pat = re.compile(r"(?<!\d)[1-9]\d{5}(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")

    for d in (ROOT / "engine", ROOT / "server", ROOT / "web"):
        for p in d.rglob("*"):
            if p.is_file() and p.suffix in {".py", ".html", ".css", ".js"}:
                txt = p.read_text(encoding="utf-8")
                assert not external_url_pat.search(txt), f"External URL found in {p}"
                assert not phone_pat.search(txt), f"Phone-like number found in {p}"
                assert not idcard_pat.search(txt), f"ID card number found in {p}"
