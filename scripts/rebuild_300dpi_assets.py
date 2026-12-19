"""重建 #27 (5处+9处错漏样本) 与 #29 (10份 1:1 物理尺寸且全量 >=300 DPI 商业展览级印刷 PDF)。"""

from __future__ import annotations

import copy
import csv
import json
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

Image.MAX_IMAGE_PIXELS = 500_000_000

ROOT = Path(__file__).resolve().parent.parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from engine.prepress import MaterialSpec, generate_print_pdf, verify_print_pdf
from engine.quotation import audit_quote, auto_fix_quote

FIXTURES = ROOT / "fixtures"
ARTWORKS_NB3 = FIXTURES / "artworks_nb3"
DESIGNS = FIXTURES / "designs"
OUT_PDFS = ROOT / "outputs" / "pdfs"

EVENT_BRAND_LINE = "2026 江岸历史街区创意艺术节"
EVENT_VENUE_LINE = "武汉·江岸黎黄陂路历史街区  |  2026.12"

MATERIAL_ROLE_SUBS: dict[str, str] = {
    "M01": "主论坛嘉宾席 · 桌面标识",
    "M02": "开幕式贵宾专席 · 纸质请柬",
    "M03": "街区巡游互动 · 手持打卡牌",
    "M04": "街区文化展览 · A2 官方主题海报",
    "M05": "主会场方向 · 请沿地面标识前行",
    "M06": "黎黄陂路入口 · 迎宾空间导视",
    "M07": "历史街区大道 · 户外双面迎宾道旗",
    "M08": "巴公房子广场 · 外场注水门型主展架",
    "M09": "主会场日程总览 · 签到处议程易拉宝",
    "M10": "开幕盛典主视觉 · 嘉宾留名签到背景墙",
}


def _load_pil_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    sz = max(12, int(size))
    for path in (
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        str(FIXTURES / "fonts" / "MaShanZheng-Regular.ttf"),
    ):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=sz)
            except Exception:
                continue
    return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_size: int,
    min_size: int = 14,
) -> tuple[ImageFont.ImageFont, int, int]:
    """二分缩放字号，确保单行文本像素宽度 100% 落在安全区 max_width 内，绝不裁切越界。"""
    lo = max(12, int(min_size))
    hi = max(lo, int(max_size))
    best_font = _load_pil_font(lo)
    best_w, best_h = _text_size(draw, text, best_font)

    while lo <= hi:
        mid = (lo + hi) // 2
        f = _load_pil_font(mid)
        w, h = _text_size(draw, text, f)
        if w <= max_width:
            best_font, best_w, best_h = f, w, h
            lo = mid + 1
        else:
            hi = mid - 1
    return best_font, best_w, best_h


def _draw_text_anchored(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.ImageFont,
    fill: tuple[int, ...],
    align: str = "left",
    box_w: int = 0,
) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = int(bbox[2] - bbox[0])
    th = int(bbox[3] - bbox[1])
    if align == "center":
        dx = x + (box_w - tw) // 2 - int(bbox[0])
    elif align == "right":
        dx = x + box_w - tw - int(bbox[0])
    else:
        dx = x - int(bbox[0])
    dy = y - int(bbox[1])
    draw.text((dx, dy), text, fill=fill, font=font)
    return tw, th


def _find_nb3_artwork(material_id: str) -> Path | None:
    if not ARTWORKS_NB3.exists():
        return None
    for ext in (".png", ".webp", ".jpg", ".jpeg"):
        p = ARTWORKS_NB3 / f"{material_id}_art{ext}"
        if p.exists() and p.stat().st_size > 4096:
            return p
    return None


def _build_editorial_backdrop(
    px_w: int,
    px_h: int,
    palette: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]],
    is_dark: bool,
) -> Image.Image:
    """无 Banana 3 原图时的现代展览纸纹渐变底图（无粗糙色带、无空心圆圈）。"""
    bg_col, accent_col, ink_col = palette
    # 先在低分辨率生成平滑垂直+斜向双色渐变再 Lanczos 放大，速度极快且零色带
    gw, gh = 240, max(120, int(round(240 * px_h / max(1, px_w))))
    grad = Image.new("RGB", (gw, gh))
    px = grad.load()
    c_top = ink_col if is_dark else bg_col
    c_bot = (
        tuple(max(12, int(c * 0.65)) for c in ink_col)
        if is_dark
        else tuple(int(bg_col[i] * 0.86 + accent_col[i] * 0.14) for i in range(3))
    )
    for y in range(gh):
        t = y / max(1, gh - 1)
        row_c = tuple(int(c_top[i] * (1 - t) + c_bot[i] * t) for i in range(3))
        for x in range(gw):
            s = (x / max(1, gw - 1) - 0.5) * 0.08
            px[x, y] = tuple(max(0, min(255, int(row_c[i] * (1.0 - s)))) for i in range(3))
    return grad.resize((px_w, px_h), resample=Image.Resampling.LANCZOS)


def build_materials_10_300dpi() -> list[MaterialSpec]:
    """10 份全场景活动印刷物料：全部 >=3mm 出血、1:1 实寸 TrimBox/BleedBox、实测有效分辨率 >=300 DPI。"""
    return [
        MaterialSpec("M01", "导师席三折台卡", 200, 100, 3, "300g白卡纸覆哑膜", "模切压痕", 30, "CMYK", "M01_design.png", 300),
        MaterialSpec("M02", "活动嘉宾邀请函", 210, 148, 3, "250g艺术特种纸", "烫哑金+对折", 120, "CMYK", "M02_design.png", 300),
        MaterialSpec("M03", "互动打卡手举牌", 400, 300, 5, "5mm雪弗板UV直喷", "异形裁切+圆角", 12, "CMYK", "M03_design.png", 300),
        MaterialSpec("M04", "街区活动A2海报", 420, 594, 3, "200g铜版纸覆哑膜", "四边精裁", 20, "CMYK", "M04_design.png", 300),
        MaterialSpec("M05", "动线指引防滑地贴", 500, 500, 5, "防滑磨砂PVC地贴", "覆加厚防滑冷裱膜", 20, "CMYK", "M05_design.png", 300),
        MaterialSpec("M06", "迎宾区导视KT板", 600, 900, 5, "5mm高密KT板", "高清写真+铝合金包边", 6, "CMYK", "M06_design.png", 300),
        MaterialSpec("M07", "户外迎宾双面道旗", 600, 1200, 8, "双面加密旗帜布", "热升华+穿杆筒缝边", 8, "CMYK", "M07_design.png", 300),
        MaterialSpec("M08", "外场注水门型展架", 800, 1600, 8, "加厚PVC展架画面", "四角打金属扣眼", 2, "CMYK", "M08_design.png", 300),
        MaterialSpec("M09", "会场议程易拉宝", 800, 1800, 8, "哑面PP合成纸", "覆哑膜+装铝合金底座", 4, "CMYK", "M09_design.png", 300),
        MaterialSpec("M10", "主会场嘉宾签到墙", 1600, 900, 10, "黑底加厚无网喷绘布", "四周折边打扣眼", 1, "CMYK", "M10_design.png", 300),
    ]


def generate_design_png_or_jpg(
    spec: MaterialSpec,
    out_path: Path,
    palette: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]],
) -> None:
    """商业展览级 310 DPI 印前图文排版引擎（优先 Banana 3 原图 + 安全区精确测宽零裁切）。"""
    target_dpi = 310.0  # 稳超 300 DPI 门禁（含出血镜像延展后内嵌流实测 >=308 DPI）
    px_w = max(800, int(round((spec.width_mm / 25.4) * target_dpi)))
    px_h = max(600, int(round((spec.height_mm / 25.4) * target_dpi)))

    bg_col, accent_col, ink_col = palette
    is_dark = spec.material_id == "M10"

    nb3_path = _find_nb3_artwork(spec.material_id)
    if nb3_path is not None:
        with Image.open(nb3_path) as raw_art:
            base = ImageOps.fit(
                raw_art.convert("RGB"),
                (px_w, px_h),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5),
            )
    else:
        base = _build_editorial_backdrop(px_w, px_h, palette, is_dark=is_dark)

    # Typography lives in the print template, never in the image-model prompt.
    draw = ImageDraw.Draw(base)
    brush = FIXTURES / 'fonts' / 'MaShanZheng-Regular.ttf'
    def line(text, x, y, width, height, color, art=False):
        lo, hi = 8, int(px_h * height * 1.45)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            font = ImageFont.truetype(str(brush), mid) if art else _load_pil_font(mid)
            w, h = _text_size(draw, text, font)
            if w <= width * px_w and h <= height * px_h: lo = mid
            else: hi = mid - 1
        font = ImageFont.truetype(str(brush), lo) if art else _load_pil_font(lo)
        draw.text((int(px_w*x),int(px_h*y)),text,fill=color,font=font,anchor='mm')
    paper='#fff7e5'; ink='#272726'; red='#a4422a'; teal='#0a5550'; gold='#e5c48d'
    def heading(text,x,y,w,h,c=ink): line(text,x,y,w,h,c,True)
    def sub(text,x,y,w,h,c=ink): line(text,x,y,w,h,c)
    festival='江岸历史街区创意艺术节'
    n=spec.material_id
    if n=='M01':
        heading('导师席',.36,.48,.50,.34);sub(festival,.36,.77,.48,.048,red)
    elif n=='M02':
        heading('邀请函',.29,.41,.42,.225,red);sub(festival,.29,.63,.46,.05);sub('武汉 · 黎黄陂路     2026.12',.29,.73,.43,.033)
    elif n=='M03':
        heading('我在江岸',.50,.44,.60,.20,'#1e376c');heading('等风来',.5,.635,.38,.125,red)
    elif n=='M04':
        heading('江岸',.47,.195,.64,.19,paper);heading('艺游记',.54,.36,.69,.135,paper)
        sub('2026  /  12     武汉 · 黎黄陂路',.5,.88,.78,.04,ink)
    elif n=='M05':
        heading('主会场',.5,.47,.275,.08,teal);sub('沿箭头前行',.5,.80,.45,.045,teal)
    elif n=='M06':
        heading('欢迎入场',.5,.55,.76,.15,teal);sub(festival,.5,.67,.68,.035);sub('嘉宾签到    →',.5,.805,.46,.05,red)
    elif n=='M07':
        for i,ch in enumerate('艺聚江岸'): heading(ch,.50,.27+i*.145,.39,.125,'#133e49')
        sub('武汉  ·  2026',.50,.80,.45,.026)
    elif n=='M08':
        heading('街巷',.5,.135,.65,.13,ink);heading('漫游',.5,.265,.66,.13,red)
        sub('巴公房子广场',.5,.37,.56,.034,paper)
    elif n=='M09':
        heading('今日议程',.50,.26,.75,.12,teal)
        for i,(time,title) in enumerate([('09:30','嘉宾签到'),('10:00','开幕仪式'),('11:00','街巷导览'),('14:30','创意市集'),('17:00','江岸夜游')]):
            y=.39+i*.085;sub(time,.25,y,.225,.033,teal);sub(title,.65,y,.41,.031)
        sub(festival,.50,.814,.72,.025,teal)
    elif n=='M10':
        heading('相聚江岸',.50,.26,.55,.20,gold);sub('2026    /    '+festival,.50,.43,.43,.04,paper)
        sub('嘉 宾 签 到',.50,.56,.18,.039,gold)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    base.save(out_path, format='PNG', compress_level=1)


def ensure_9error_case() -> None:
    sample_quote = json.loads((FIXTURES / "sample_quote.json").read_text(encoding="utf-8"))
    price_table = json.loads((FIXTURES / "price_table.json").read_text(encoding="utf-8"))
    points_list = json.loads((FIXTURES / "points_list.json").read_text(encoding="utf-8"))
    cases = [c for c in json.loads((FIXTURES / "errors_5x10.json").read_text(encoding="utf-8")) if c["case_id"] != "C11"]

    q = copy.deepcopy(sample_quote)
    q["items"][0]["area_m2"] = 20.00
    q["items"][2]["subtotal"] = 300.00
    q["items"][3]["unit_price"] = 200.00
    q["items"][3]["subtotal"] = 960.00
    q["items"][6]["qty"] = 5
    q["items"][6]["subtotal"] = 825.00
    q["subtotal_before_tax"] = 7777.00
    q["tax_amount"] = 188.00
    q["grand_total"] = 8888.00
    q["uppercase_rmb"] = "人民币捌仟捌佰捌拾元整"
    q["items"] = [x for x in q["items"] if x["point_id"] != "P09"]

    rep = audit_quote(q, price_table=price_table, points_list=points_list)
    assert rep["error_count"] == 9, f"Expected exact 9 errors in C11, got {rep['error_count']}: {rep['issues']}"
    fixed = auto_fix_quote(q, price_table=price_table, points_list=points_list)
    assert audit_quote(fixed, price_table=price_table, points_list=points_list)["passed"]

    cases.append({
        "case_id": "C11",
        "desc": "9处全类型综合错漏（面积/小计/单价/数量/未税合计/税额/总计/大写/漏项）",
        "expected_types": [
            "area_mismatch",
            "subtotal_mismatch",
            "unit_price_mismatch",
            "point_qty_mismatch",
            "subtotal_sum_mismatch",
            "tax_mismatch",
            "grand_total_mismatch",
            "uppercase_mismatch",
            "missing_point",
        ],
        "quote": q,
    })
    (FIXTURES / "errors_5x10.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[#27] Updated errors_5x10.json: {len(cases)} cases (C01..C10 5-error + C11 exact {rep['error_count']}-error case)")


PALETTES = [
    ((246, 243, 236), (174, 78, 56), (34, 42, 53)),
    ((242, 245, 242), (48, 102, 82), (28, 38, 43)),
    ((248, 244, 238), (192, 128, 52), (40, 34, 30)),
    ((241, 244, 249), (58, 92, 148), (24, 34, 52)),
    ((247, 242, 244), (146, 68, 92), (38, 30, 36)),
    ((244, 246, 240), (88, 118, 66), (30, 38, 28)),
    ((246, 244, 240), (156, 86, 48), (34, 32, 30)),
    ((240, 245, 247), (44, 114, 132), (24, 38, 44)),
    ((247, 245, 241), (124, 96, 62), (34, 32, 28)),
    ((242, 243, 246), (217, 180, 106), (22, 26, 36)),
]

_RENDER_LOCK = Lock()


def sample_design(spec: MaterialSpec) -> Path:
    """Return the shipped design or render an omitted large sample on first use."""
    target = DESIGNS / spec.design_file
    if target.is_file():
        return target
    catalog = {s.material_id: (s, p) for s, p in zip(build_materials_10_300dpi(), PALETTES, strict=True)}
    if spec.material_id not in catalog or spec.design_file != catalog[spec.material_id][0].design_file:
        raise FileNotFoundError(f"找不到设计稿 {spec.design_file}")
    template, palette = catalog[spec.material_id]
    if _find_nb3_artwork(spec.material_id) is None:
        raise FileNotFoundError(f"缺少 {spec.material_id} 的示例底图")
    with _RENDER_LOCK:
        if not target.is_file():
            DESIGNS.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=DESIGNS) as tmp:
                result = Path(tmp) / template.design_file
                generate_design_png_or_jpg(template, result, palette)
                result.replace(target)
    return target


def main() -> None:
    # Keep quotation fixtures separate from print jobs.

    DESIGNS.mkdir(parents=True, exist_ok=True)
    OUT_PDFS.mkdir(parents=True, exist_ok=True)
    # Never remove previously uploaded jobs.

    specs = build_materials_10_300dpi()
    csv_path = FIXTURES / "materials_spec.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["material_id", "name", "width_mm", "height_mm", "bleed_mm", "material", "craft", "qty", "color_mode", "design_file", "min_dpi"])
        for s in specs:
            writer.writerow([s.material_id, s.name, s.width_mm, s.height_mm, s.bleed_mm, s.material, s.craft, s.qty, s.color_mode, s.design_file, s.min_dpi])

    manifest = []
    for spec, pal in zip(specs, PALETTES, strict=True):
        dpath = DESIGNS / spec.design_file
        art_used = _find_nb3_artwork(spec.material_id)
        generate_design_png_or_jpg(spec, dpath, pal)
        gen = generate_print_pdf(dpath, spec, OUT_PDFS)
        ver = verify_print_pdf(gen["output_path"], spec)
        assert ver["all_passed"], f"{spec.material_id} failed verification: {ver}"
        assert ver["embedded_dpi"] >= 300.0, f"{spec.material_id} DPI < 300: {ver['embedded_dpi']}"
        gen_rel = dict(gen)
        if isinstance(gen_rel.get("output_path"), str):
            try:
                gen_rel["output_path"] = str(Path(gen_rel["output_path"]).relative_to(ROOT))
            except ValueError:
                gen_rel["output_path"] = f"outputs/pdfs/{Path(gen_rel['output_path']).name}"
        manifest.append({"generated": gen_rel, "verified": ver})
        src_tag = f"nb3:{art_used.name}" if art_used else "editorial-backdrop"
        print(f"[#29] {spec.material_id} {spec.name} ({src_tag}) -> {ver['filename']} | Trim={ver['trim_mm']} | Bleed={ver['bleed_mm']} | DPI={ver['embedded_dpi']} PASS")

    (OUT_PDFS / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[DONE] All 10 print PDFs verified >= 300 DPI with physical TrimBox & BleedBox.")


if __name__ == "__main__":
    main()
