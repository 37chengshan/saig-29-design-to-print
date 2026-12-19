"""SAIG Item 55 (#27 报价核算与审查 + #29 印刷文件一键生成) 本地离线 FastAPI 服务。"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.prepress import (
    MaterialSpec,
    build_output_filename,
    generate_print_pdf,
    load_materials_csv,
    render_pdf_preview_png,
    verify_print_pdf,
)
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
from engine.rmb import amount_to_rmb_uppercase
from scripts.rebuild_300dpi_assets import sample_design

FIXTURES = ROOT / "fixtures"
OUT_PDFS = ROOT / "outputs" / "pdfs"
WEB_DIR = ROOT / "web"

app = FastAPI(title="蜂鸟创意 · 报价核算与一键印前工作台", version="1.0.0")


from server.press import router as press_router
app.include_router(press_router)

def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class QuoteCalcRequest(BaseModel):
    project_name: str = "活动空间布置报价单"
    client_name: str = "示例活动方"
    tax_rate: float = 0.06
    items: list[dict[str, Any]]


class QuoteAuditRequest(BaseModel):
    quote: dict[str, Any]
    price_table: list[dict[str, Any]] | None = None
    points_list: list[dict[str, Any]] | None = None


class QuotePasteRequest(BaseModel):
    raw_text: str
    tax_rate: float = 0.06


class SinglePrepressRequest(BaseModel):
    material_id: str
    name: str
    width_mm: float
    height_mm: float
    bleed_mm: float = 3.0
    material: str
    craft: str = "常规裁切"
    qty: int = 1
    color_mode: str = "CMYK"
    design_file: str = "M01_design.png"
    min_dpi: float | None = None


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "item55-quote-prepress",
        "offline": True,
        "privacy": "local-only-no-external-upload",
    }


# ============================ #27 报价核算与审查 ============================

@app.get("/api/quote/sample")
def get_quote_sample() -> dict[str, Any]:
    return {
        "price_table": _load_json(FIXTURES / "price_table.json"),
        "points_list": _load_json(FIXTURES / "points_list.json"),
        "quote": _load_json(FIXTURES / "sample_quote.json"),
        "error_cases": [
            {"case_id": c["case_id"], "desc": c["desc"], "quote": c["quote"]}
            for c in _load_json(FIXTURES / "errors_5x10.json")
        ],
    }


@app.post("/api/quote/calculate")
def api_quote_calculate(req: QuoteCalcRequest) -> dict[str, Any]:
    return calculate_quote(
        req.items,
        tax_rate=req.tax_rate,
        project_name=req.project_name,
        client_name=req.client_name,
    )


@app.post("/api/quote/audit")
def api_quote_audit(req: QuoteAuditRequest) -> dict[str, Any]:
    price_table = req.price_table if req.price_table is not None else _load_json(FIXTURES / "price_table.json")
    points_list = req.points_list if req.points_list is not None else _load_json(FIXTURES / "points_list.json")
    return audit_quote(req.quote, price_table=price_table, points_list=points_list)


@app.post("/api/quote/autofix")
def api_quote_autofix(req: QuoteAuditRequest) -> dict[str, Any]:
    price_table = req.price_table if req.price_table is not None else _load_json(FIXTURES / "price_table.json")
    points_list = req.points_list if req.points_list is not None else _load_json(FIXTURES / "points_list.json")
    fixed = auto_fix_quote(req.quote, price_table=price_table, points_list=points_list)
    report = audit_quote(fixed, price_table=price_table, points_list=points_list)
    return {"fixed_quote": fixed, "audit": report}


@app.get("/api/quote/rmb")
def api_quote_rmb(amount: str) -> dict[str, Any]:
    return {"amount": amount, "uppercase": amount_to_rmb_uppercase(amount)}


@app.post("/api/quote/upload-excel")
async def api_upload_excel(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的报价单文件")
    data = await file.read()
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            parsed = parse_excel_quote(tmp.name)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"表格解析失败，请检查文件格式：{exc}") from exc
    price_table = _load_json(FIXTURES / "price_table.json")
    points_list = _load_json(FIXTURES / "points_list.json")
    report = audit_quote(parsed, price_table=price_table, points_list=points_list)
    return {"parsed_quote": parsed, "audit": report}


@app.post("/api/quote/export-excel")
def api_export_excel(req: QuoteCalcRequest) -> Response:
    result = calculate_quote(
        req.items,
        tax_rate=req.tax_rate,
        project_name=req.project_name,
        client_name=req.client_name,
    )
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=True) as tmp:
        export_excel_quote(result, tmp.name)
        content = Path(tmp.name).read_bytes()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="quotation_verified.xlsx"'},
    )


@app.post("/api/quote/parse-paste")
def api_parse_paste(req: QuotePasteRequest) -> dict[str, Any]:
    try:
        parsed = parse_pasted_quote(req.raw_text, default_tax_rate=req.tax_rate)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"粘贴内容解析失败，请检查格式：{exc}") from exc
    price_table = _load_json(FIXTURES / "price_table.json")
    points_list = _load_json(FIXTURES / "points_list.json")
    report = audit_quote(parsed, price_table=price_table, points_list=points_list)
    return {"parsed_quote": parsed, "audit": report}


@app.post("/api/quote/export-csv")
def api_export_csv(req: QuoteCalcRequest) -> Response:
    result = calculate_quote(
        req.items,
        tax_rate=req.tax_rate,
        project_name=req.project_name,
        client_name=req.client_name,
    )
    csv_text = export_csv_quote(result)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="quotation_verified.csv"'},
    )


@app.post("/api/quote/export-pdf")
def api_export_pdf(req: QuoteCalcRequest) -> Response:
    result = calculate_quote(
        req.items,
        tax_rate=req.tax_rate,
        project_name=req.project_name,
        client_name=req.client_name,
    )
    pdf_bytes = export_pdf_quote(result)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="quotation_customer.pdf"'},
    )


# ============================ #29 一键出印刷文件 ============================

@app.get("/api/prepress/materials")
def api_prepress_materials() -> dict[str, Any]:
    specs = load_materials_csv(FIXTURES / "materials_spec.csv")
    manifest_map: dict[str, dict[str, Any]] = {}
    manifest_file = OUT_PDFS / "manifest.json"
    if manifest_file.exists():
        try:
            for row in json.loads(manifest_file.read_text(encoding="utf-8")):
                mid = row.get("generated", {}).get("material_id") or row.get("verified", {}).get("material_id")
                if mid and row.get("verified"):
                    manifest_map[mid] = row["verified"]
        except Exception:
            manifest_map = {}

    items = []
    for s in specs:
        out_name = build_output_filename(s)
        out_path = OUT_PDFS / out_name
        ver = manifest_map.get(s.material_id)
        if ver is None and out_path.exists():
            ver = verify_print_pdf(out_path, s)
        items.append({
            "material_id": s.material_id,
            "name": s.name,
            "width_mm": s.width_mm,
            "height_mm": s.height_mm,
            "bleed_mm": s.bleed_mm,
            "material": s.material,
            "craft": s.craft,
            "qty": s.qty,
            "color_mode": s.color_mode,
            "design_file": s.design_file,
            "required_dpi": s.required_min_dpi(),
            "output_filename": out_name,
            "ready": out_path.exists(),
            "verified": ver,
        })
    return {"materials": items}


@app.post("/api/prepress/batch-generate")
def api_prepress_batch_generate() -> dict[str, Any]:
    specs = load_materials_csv(FIXTURES / "materials_spec.csv")
    results = []
    for s in specs:
        dpath = sample_design(s)
        gen = generate_print_pdf(dpath, s, OUT_PDFS)
        ver = verify_print_pdf(gen["output_path"], s)
        gen_clean = {**gen, "output_path": f"./outputs/pdfs/{Path(gen['output_path']).name}"}
        results.append({"generated": gen_clean, "verified": ver})
    (OUT_PDFS / "manifest.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "count": len(results),
        "all_passed": all(r["verified"]["all_passed"] for r in results),
        "results": results,
    }


@app.post("/api/prepress/generate-upload")
async def api_prepress_generate_upload(
    material_id: str = Form(...),
    name: str = Form(...),
    width_mm: float = Form(...),
    height_mm: float = Form(...),
    bleed_mm: float = Form(3.0),
    material: str = Form(...),
    craft: str = Form("常规裁切"),
    qty: int = Form(1),
    color_mode: str = Form("CMYK"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    spec = MaterialSpec(
        material_id=material_id,
        name=name,
        width_mm=width_mm,
        height_mm=height_mm,
        bleed_mm=bleed_mm,
        material=material,
        craft=craft,
        qty=qty,
        color_mode=color_mode,
    )
    suffix = Path(file.filename or "upload.png").suffix or ".png"
    raw = await file.read()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
        tmp.write(raw)
        tmp.flush()
        gen = generate_print_pdf(tmp.name, spec, OUT_PDFS)
    ver = verify_print_pdf(gen["output_path"], spec)
    return {"generated": gen, "verified": ver}


@app.get("/api/prepress/pdf/{filename}")
def api_prepress_download_pdf(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = OUT_PDFS / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="PDF 文件不存在")
    return FileResponse(target, media_type="application/pdf", filename=safe_name)


@app.get("/api/prepress/preview/{filename}")
def api_prepress_preview(filename: str) -> Response:
    safe_name = Path(filename).name
    target = OUT_PDFS / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="PDF 文件不存在")
    png_bytes = render_pdf_preview_png(target, max_side_px=1100)
    return Response(content=png_bytes, media_type="image/png")


@app.get("/api/prepress/download-all-zip")
def api_prepress_download_zip() -> StreamingResponse:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in load_materials_csv(FIXTURES / 'materials_spec.csv'):
            pdf_file=OUT_PDFS / build_output_filename(item)
            if not pdf_file.is_file():raise HTTPException(409, '示例未生成完整')
            zf.write(pdf_file, arcname=pdf_file.name)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="item55_print_pdfs_10.zip"'},
    )


@app.get("/")
def index_root(request: Request, tab: str | None = None, classic: str | None = None) -> Response:
    if not classic and tab != 'quote' and (request.url.port == 4194 or request.url.hostname=='print.citygenius.top' or os.getenv('DEFAULT_TAB')=='prepress'):
        return FileResponse(WEB_DIR/'press.html',media_type='text/html; charset=utf-8')
    default_tab = os.environ.get("DEFAULT_TAB", "").strip()
    if tab is None and default_tab in ("quote", "prepress"):
        return RedirectResponse(url=f"/?tab={default_tab}", status_code=302)
    return FileResponse(WEB_DIR / "index.html", media_type="text/html; charset=utf-8")


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
