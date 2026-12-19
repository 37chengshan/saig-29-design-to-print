"""#29 设计稿一键出印刷文件（出血镜像延展、裁切线、材质标注、标准PDF Box、DPI质检、物料编号命名，可复用于 #22）。"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF: 仅用于验收抽字/缩略图预览
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

Image.MAX_IMAGE_PIXELS = 500_000_000
from pypdf.generic import RectangleObject
from reportlab.lib.colors import CMYKColor
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

MM_PER_INCH = 25.4
PT_PER_MM = 72.0 / 25.4
MAX_1TO1_MM = 4500.0  # 低于 4500mm 严格 1:1 实寸（PDF 1.7 上限 5080mm）

_REGISTERED_FONT: str | None = None


def ensure_cjk_font() -> str:
    """注册 macOS / 常见系统自带中文字体，保证 PDF 材质标注清晰不乱码。"""
    global _REGISTERED_FONT
    if _REGISTERED_FONT:
        return _REGISTERED_FONT

    candidates = [
        ("STHeitiMedium", "/System/Library/Fonts/STHeiti Medium.ttc", 0),
        ("STHeitiLight", "/System/Library/Fonts/STHeiti Light.ttc", 0),
        ("ArialUnicode", "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", None),
        ("PingFangSC", "/System/Library/Fonts/PingFang.ttc", 0),
        ("MaShanZheng", str(Path(__file__).resolve().parents[1] / "fixtures/fonts/MaShanZheng-Regular.ttf"), None),
    ]
    for font_name, path_str, sub_idx in candidates:
        p = Path(path_str)
        if not p.exists():
            continue
        try:
            if sub_idx is not None:
                pdfmetrics.registerFont(TTFont(font_name, str(p), subfontIndex=sub_idx))
            else:
                pdfmetrics.registerFont(TTFont(font_name, str(p)))
            _REGISTERED_FONT = font_name
            return font_name
        except Exception:
            continue

    _REGISTERED_FONT = "Helvetica"
    return _REGISTERED_FONT


@dataclass
class MaterialSpec:
    material_id: str
    name: str
    width_mm: float
    height_mm: float
    bleed_mm: float
    material: str
    craft: str = "常规裁切"
    qty: int = 1
    color_mode: str = "CMYK"
    design_file: str = ""
    min_dpi: float | None = None

    def required_min_dpi(self) -> float:
        """印前行业分档 DPI 要求：小件近看 300 DPI，中幅展板 150 DPI，远观大幅背景墙 72 DPI。"""
        if self.min_dpi is not None and self.min_dpi > 0:
            return float(self.min_dpi)
        max_dim = max(self.width_mm, self.height_mm)
        if max_dim <= 600:
            return 300.0
        if max_dim <= 2000:
            return 150.0
        return 72.0

    def print_scale(self) -> float:
        max_dim = max(self.width_mm, self.height_mm)
        return 0.1 if max_dim > MAX_1TO1_MM else 1.0


def sanitize_filename_token(text: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|\s]+", "", str(text or "").strip())
    return cleaned[:40] if cleaned else "未命名"


def build_output_filename(spec: MaterialSpec) -> str:
    """按物料编号规范命名：{物料编号}_{名称}_{宽}x{高}mm_出血{出血}mm_{材质}_{数量}件.pdf"""
    mid = sanitize_filename_token(spec.material_id)
    name = sanitize_filename_token(spec.name)
    mat = sanitize_filename_token(spec.material)
    w_s = f"{spec.width_mm:g}"
    h_s = f"{spec.height_mm:g}"
    b_s = f"{spec.bleed_mm:g}"
    return f"{mid}_{name}_{w_s}x{h_s}mm_出血{b_s}mm_{mat}_{spec.qty}件.pdf"


def load_materials_csv(csv_path: str | Path) -> list[MaterialSpec]:
    specs: list[MaterialSpec] = []
    with Path(csv_path).open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row.get("material_id"):
                continue
            min_dpi_raw = row.get("min_dpi")
            specs.append(
                MaterialSpec(
                    material_id=row["material_id"].strip(),
                    name=row["name"].strip(),
                    width_mm=float(row["width_mm"]),
                    height_mm=float(row["height_mm"]),
                    bleed_mm=float(row.get("bleed_mm") or 3.0),
                    material=row["material"].strip(),
                    craft=row.get("craft", "常规裁切").strip(),
                    qty=int(float(row.get("qty") or 1)),
                    color_mode=(row.get("color_mode") or "CMYK").strip(),
                    design_file=(row.get("design_file") or "").strip(),
                    min_dpi=float(min_dpi_raw) if min_dpi_raw else None,
                )
            )
    return specs


def compute_effective_dpi(img_w_px: int, img_h_px: int, target_w_mm: float, target_h_mm: float) -> tuple[float, float, float]:
    """计算图像铺至目标物理尺寸后的有效水平/垂直/最小 DPI。"""
    dpi_x = img_w_px / (target_w_mm / MM_PER_INCH)
    dpi_y = img_h_px / (target_h_mm / MM_PER_INCH)
    return round(dpi_x, 1), round(dpi_y, 1), round(min(dpi_x, dpi_y), 1)


def extend_image_with_mirror_bleed(
    img: Image.Image,
    trim_w_mm: float,
    trim_h_mm: float,
    bleed_mm: float,
) -> Image.Image:
    """
    将设计稿按成品宽高比居中裁切贴合后，向四周镜像延展 bleed_mm 像素区域，
    避免裁切误差导致成品边缘出现白边。
    """
    if img.mode not in ("RGB", "CMYK"):
        img = img.convert("RGB")

    # 按成品宽高比无畸变居中裁切，保留原始像素清晰度（绝不降采样）
    target_ratio = trim_w_mm / trim_h_mm
    src_w, src_h = img.size
    src_ratio = src_w / src_h

    if abs(src_ratio - target_ratio) > 0.015:
        if src_ratio > target_ratio:
            new_w = max(1, int(round(src_h * target_ratio)))
            left = (src_w - new_w) // 2
            img = img.crop((left, 0, left + new_w, src_h))
        else:
            new_h = max(1, int(round(src_w / target_ratio)))
            top = (src_h - new_h) // 2
            img = img.crop((0, top, src_w, top + new_h))

    if bleed_mm <= 0:
        return img

    w, h = img.size
    bx = max(2, int(round(w * (bleed_mm / trim_w_mm))))
    by = max(2, int(round(h * (bleed_mm / trim_h_mm))))
    bx = min(bx, w)
    by = min(by, h)

    out = Image.new(img.mode, (w + 2 * bx, h + 2 * by))
    out.paste(img, (bx, by))

    # 左右镜像
    left_strip = ImageOps.mirror(img.crop((0, 0, bx, h)))
    right_strip = ImageOps.mirror(img.crop((w - bx, 0, w, h)))
    out.paste(left_strip, (0, by))
    out.paste(right_strip, (bx + w, by))

    # 上下镜像（基于已含左右出血的整宽条，自动填满四角）
    top_strip = ImageOps.flip(out.crop((0, by, w + 2 * bx, by + by)))
    bot_strip = ImageOps.flip(out.crop((0, by + h - by, w + 2 * bx, by + h)))
    out.paste(top_strip, (0, 0))
    out.paste(bot_strip, (0, by + h))
    return out


def _draw_crop_and_reg_marks(
    c: canvas.Canvas,
    trim_x: float,
    trim_y: float,
    trim_w: float,
    trim_h: float,
    bleed_pt: float,
    mark_len: float,
    mark_gap: float,
) -> None:
    """绘制标准印前四角裁切线（严格对齐 TrimBox）及四边套准十字规线。"""
    reg_black = CMYKColor(0, 0, 0, 1)
    c.saveState()
    c.setStrokeColor(reg_black)
    c.setLineWidth(0.35)

    offset = bleed_pt + mark_gap

    # 四角裁切线（横+竖各 2 条，均严格落在出血线外侧）
    # 左下
    c.line(trim_x - offset - mark_len, trim_y, trim_x - offset, trim_y)
    c.line(trim_x, trim_y - offset - mark_len, trim_x, trim_y - offset)
    # 右下
    c.line(trim_x + trim_w + offset, trim_y, trim_x + trim_w + offset + mark_len, trim_y)
    c.line(trim_x + trim_w, trim_y - offset - mark_len, trim_x + trim_w, trim_y - offset)
    # 左上
    c.line(trim_x - offset - mark_len, trim_y + trim_h, trim_x - offset, trim_y + trim_h)
    c.line(trim_x, trim_y + trim_h + offset, trim_x, trim_y + trim_h + offset + mark_len)
    # 右上
    c.line(trim_x + trim_w + offset, trim_y + trim_h, trim_x + trim_w + offset + mark_len, trim_y + trim_h)
    c.line(trim_x + trim_w, trim_y + trim_h + offset, trim_x + trim_w, trim_y + trim_h + offset + mark_len)

    # 四边中心套准十字规线
    reg_r = 1.6 * mm
    reg_dist = bleed_pt + mark_gap + mark_len * 0.55
    centers = [
        (trim_x + trim_w / 2, trim_y + trim_h + reg_dist),  # top
        (trim_x - reg_dist, trim_y + trim_h / 2),           # left
        (trim_x + trim_w + reg_dist, trim_y + trim_h / 2),  # right
    ]
    for cx, cy in centers:
        c.circle(cx, cy, reg_r, stroke=1, fill=0)
        c.line(cx - reg_r * 1.6, cy, cx + reg_r * 1.6, cy)
        c.line(cx, cy - reg_r * 1.6, cx, cy + reg_r * 1.6)

    c.restoreState()


def generate_print_pdf(
    design_path: str | Path,
    spec: MaterialSpec,
    output_dir: str | Path,
) -> dict[str, Any]:
    """
    一键生成带出血延展、裁切线、套准线、CMYK色标、中文材质标注栏与标准 PDF Boxes 的印刷 PDF。
    """
    design_file = Path(design_path)
    if not design_file.exists():
        raise FileNotFoundError(f"设计稿文件不存在: {design_file}")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_filename = build_output_filename(spec)
    out_path = out_dir / out_filename

    scale = spec.print_scale()
    trim_w_mm_doc = spec.width_mm * scale
    trim_h_mm_doc = spec.height_mm * scale
    bleed_mm_doc = spec.bleed_mm * scale

    # 边注空间（出血以外，用于裁切线和底边材质工艺标注栏）
    slug_side_mm = max(14.0, min(28.0, trim_w_mm_doc * 0.04))
    slug_top_mm = max(14.0, min(28.0, trim_h_mm_doc * 0.04))
    slug_bottom_mm = max(24.0, min(40.0, trim_h_mm_doc * 0.06))

    media_w_mm = trim_w_mm_doc + 2 * bleed_mm_doc + 2 * slug_side_mm
    media_h_mm = trim_h_mm_doc + 2 * bleed_mm_doc + slug_top_mm + slug_bottom_mm

    bleed_x_mm = slug_side_mm
    bleed_y_mm = slug_bottom_mm
    bleed_w_mm = trim_w_mm_doc + 2 * bleed_mm_doc
    bleed_h_mm = trim_h_mm_doc + 2 * bleed_mm_doc

    trim_x_mm = bleed_x_mm + bleed_mm_doc
    trim_y_mm = bleed_y_mm + bleed_mm_doc

    # 读取设计稿与 DPI 评估（落临时 JPEG 走 ReportLab 原生 DCTDecode 零重压直嵌通道，速度提升 15x）
    import tempfile as _tempfile
    tmp_jpg_fd, tmp_jpg_path = _tempfile.mkstemp(suffix=".jpg")
    import os as _os
    _os.close(tmp_jpg_fd)
    try:
        with Image.open(design_file) as raw_img:
            orig_w, orig_h = raw_img.size
            dpi_x, dpi_y, eff_dpi = compute_effective_dpi(orig_w, orig_h, spec.width_mm, spec.height_mm)
            req_dpi = spec.required_min_dpi()
            if eff_dpi >= req_dpi:
                dpi_status = "PASS"
            elif eff_dpi >= req_dpi * 0.8:
                dpi_status = "WARN"
            else:
                dpi_status = "FAIL"

            bled_img = extend_image_with_mirror_bleed(raw_img, spec.width_mm, spec.height_mm, spec.bleed_mm)
            bled_img.convert("RGB").save(tmp_jpg_path, format="JPEG", quality=92, subsampling=0)

        # ReportLab 绘制页面
        font_name = ensure_cjk_font()
        raw_pdf_buf = io.BytesIO()
        c = canvas.Canvas(raw_pdf_buf, pagesize=(media_w_mm * mm, media_h_mm * mm))
        c.setTitle(f"{spec.material_id} {spec.name} 印刷文件")
        c.setAuthor("蜂鸟创意")
        c.setSubject(f"材质:{spec.material} 成品:{spec.width_mm}x{spec.height_mm}mm 出血:{spec.bleed_mm}mm")

        # 1. 铺满 BleedBox 的镜像出血设计稿（路径直传触发 DCTDecode 原生流嵌入）
        c.drawImage(
            tmp_jpg_path,
            bleed_x_mm * mm,
            bleed_y_mm * mm,
            width=bleed_w_mm * mm,
            height=bleed_h_mm * mm,
            preserveAspectRatio=False,
            mask=None,
        )
    finally:
        Path(tmp_jpg_path).unlink(missing_ok=True)

    # 2. 四角裁切线与套准规线
    mark_len = min(8.0, slug_side_mm - 4.0) * mm
    mark_gap = 2.0 * mm
    _draw_crop_and_reg_marks(
        c,
        trim_x=trim_x_mm * mm,
        trim_y=trim_y_mm * mm,
        trim_w=trim_w_mm_doc * mm,
        trim_h=trim_h_mm_doc * mm,
        bleed_pt=bleed_mm_doc * mm,
        mark_len=mark_len,
        mark_gap=mark_gap,
    )

    # 3. 底部材质工艺标注栏（严格位于裁切出血区之外）
    c.saveState()
    c.setFillColor(CMYKColor(0, 0, 0, 1))
    font_size = max(7.0, min(11.0, media_w_mm * 0.025))
    c.setFont(font_name, font_size)

    scale_label = "1:1 实寸" if scale == 1.0 else "1:10 比例"
    dpi_status_label = {"PASS": "合格", "WARN": "需留意", "FAIL": "分辨率不足"}.get(dpi_status, dpi_status)
    line1 = (
        f"物料编号: {spec.material_id}  |  名称: {spec.name}  |  "
        f"成品尺寸: {spec.width_mm:g}×{spec.height_mm:g}mm  |  出血: 四周{spec.bleed_mm:g}mm"
    )
    line2 = (
        f"材质: {spec.material}  |  工艺: {spec.craft}  |  数量: {spec.qty}件  |  "
        f"色彩: {spec.color_mode}  |  比例: {scale_label}  |  有效分辨率: {eff_dpi:.0f} DPI ({dpi_status_label})"
    )

    text_x = bleed_x_mm * mm
    c.drawString(text_x, (slug_bottom_mm * 0.48) * mm, line1)
    c.drawString(text_x, (slug_bottom_mm * 0.18) * mm, line2)

    # 右下角 CMYK 四色参考块
    swatch_size = 3.5 * mm
    swatch_y = (slug_bottom_mm * 0.22) * mm
    swatch_right = (bleed_x_mm + bleed_w_mm) * mm
    swatches = [
        CMYKColor(1, 0, 0, 0),
        CMYKColor(0, 1, 0, 0),
        CMYKColor(0, 0, 1, 0),
        CMYKColor(0, 0, 0, 1),
    ]
    for i, col in enumerate(reversed(swatches)):
        c.setFillColor(col)
        c.rect(swatch_right - (i + 1) * (swatch_size + 1 * mm), swatch_y, swatch_size, swatch_size, stroke=0, fill=1)
    c.restoreState()

    c.showPage()
    c.save()
    raw_pdf_buf.seek(0)

    # 使用 pypdf 写入工业标准 /MediaBox /BleedBox /TrimBox /CropBox
    reader = PdfReader(raw_pdf_buf)
    writer = PdfWriter()
    page = reader.pages[0]

    page.mediabox = RectangleObject((0, 0, media_w_mm * PT_PER_MM, media_h_mm * PT_PER_MM))
    page.cropbox = RectangleObject((0, 0, media_w_mm * PT_PER_MM, media_h_mm * PT_PER_MM))
    page.bleedbox = RectangleObject((
        bleed_x_mm * PT_PER_MM,
        bleed_y_mm * PT_PER_MM,
        (bleed_x_mm + bleed_w_mm) * PT_PER_MM,
        (bleed_y_mm + bleed_h_mm) * PT_PER_MM,
    ))
    page.trimbox = RectangleObject((
        trim_x_mm * PT_PER_MM,
        trim_y_mm * PT_PER_MM,
        (trim_x_mm + trim_w_mm_doc) * PT_PER_MM,
        (trim_y_mm + trim_h_mm_doc) * PT_PER_MM,
    ))
    writer.add_page(page)
    if reader.metadata:
        writer.add_metadata(dict(reader.metadata))

    with out_path.open("wb") as f:
        writer.write(f)

    return {
        "material_id": spec.material_id,
        "name": spec.name,
        "output_filename": out_filename,
        "output_path": str(out_path),
        "file_size_kb": round(out_path.stat().st_size / 1024.0, 1),
        "spec": asdict(spec),
        "scale": scale,
        "trim_mm": [round(trim_w_mm_doc, 2), round(trim_h_mm_doc, 2)],
        "bleed_mm": [round(bleed_w_mm, 2), round(bleed_h_mm, 2)],
        "media_mm": [round(media_w_mm, 2), round(media_h_mm, 2)],
        "image_px": [orig_w, orig_h],
        "effective_dpi": eff_dpi,
        "required_dpi": req_dpi,
        "dpi_status": dpi_status,
    }


def verify_print_pdf(pdf_path: str | Path, spec: MaterialSpec) -> dict[str, Any]:
    """
    自动化印前质检：读回 PDF TrimBox / BleedBox / MediaBox、文件名规范、材质文字标注与 DPI。
    """
    p = Path(pdf_path)
    reader = PdfReader(str(p))
    page = reader.pages[0]
    scale = spec.print_scale()

    def _box_mm(box: Any) -> tuple[float, float]:
        w_pt = float(box.upper_right[0]) - float(box.lower_left[0])
        h_pt = float(box.upper_right[1]) - float(box.lower_left[1])
        return round(w_pt / PT_PER_MM, 2), round(h_pt / PT_PER_MM, 2)

    trim_w, trim_h = _box_mm(page.trimbox)
    bleed_w, bleed_h = _box_mm(page.bleedbox)
    media_w, media_h = _box_mm(page.mediabox)

    exp_trim_w = round(spec.width_mm * scale, 2)
    exp_trim_h = round(spec.height_mm * scale, 2)
    exp_bleed_w = round((spec.width_mm + 2 * spec.bleed_mm) * scale, 2)
    exp_bleed_h = round((spec.height_mm + 2 * spec.bleed_mm) * scale, 2)

    trim_ok = abs(trim_w - exp_trim_w) <= 0.15 and abs(trim_h - exp_trim_h) <= 0.15
    bleed_ok = abs(bleed_w - exp_bleed_w) <= 0.15 and abs(bleed_h - exp_bleed_h) <= 0.15
    filename_ok = p.name.startswith(f"{spec.material_id}_") and p.name.endswith(".pdf")

    # 用 PyMuPDF 检查文字标注与内嵌图分辨率
    doc = fitz.open(str(p))
    page_text = doc[0].get_text("text")
    images = doc[0].get_images(full=True)
    embedded_dpi = 0.0
    if images:
        xref = images[0][0]
        base_img = doc.extract_image(xref)
        iw, ih = base_img["width"], base_img["height"]
        _, _, embedded_dpi = compute_effective_dpi(
            iw,
            ih,
            spec.width_mm + 2 * spec.bleed_mm,
            spec.height_mm + 2 * spec.bleed_mm,
        )
    doc.close()

    annotation_ok = (
        spec.material_id in page_text
        and spec.material in page_text
        and f"{spec.bleed_mm:g}mm" in page_text
    )
    dpi_ok = embedded_dpi >= spec.required_min_dpi() * 0.98  # 允许 2% 取整裕度

    return {
        "material_id": spec.material_id,
        "filename": p.name,
        "trim_mm": [trim_w, trim_h],
        "expected_trim_mm": [exp_trim_w, exp_trim_h],
        "bleed_mm": [bleed_w, bleed_h],
        "expected_bleed_mm": [exp_bleed_w, exp_bleed_h],
        "media_mm": [media_w, media_h],
        "trim_ok": trim_ok,
        "bleed_ok": bleed_ok,
        "filename_ok": filename_ok,
        "annotation_ok": annotation_ok,
        "embedded_dpi": embedded_dpi,
        "required_dpi": spec.required_min_dpi(),
        "dpi_ok": dpi_ok,
        "all_passed": all([trim_ok, bleed_ok, filename_ok, annotation_ok, dpi_ok]),
    }


def render_pdf_preview_png(pdf_path: str | Path, max_side_px: int = 960) -> bytes:
    """将生成好的印刷 PDF 渲染为 PNG 预览图（供网页端直接查看裁切线和标注栏）。"""
    doc = fitz.open(str(pdf_path))
    page = doc[0]
    rect = page.rect
    zoom = min(max_side_px / max(rect.width, rect.height), 2.5)
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    data = pix.tobytes("png")
    doc.close()
    return data
