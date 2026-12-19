from engine.prepress import MaterialSpec, build_output_filename, compute_effective_dpi


def test_resolution_limited_by_shortfall_on_one_axis() -> None:
    assert compute_effective_dpi(3000, 1200, 254, 101.6) == (300, 300, 300)
    assert compute_effective_dpi(3000, 600, 254, 101.6) == (300, 150, 150)


def test_large_format_scale_switch() -> None:
    assert MaterialSpec("M1", "展板", 4500, 800, 5, "背胶").print_scale() == 1
    assert MaterialSpec("M2", "展板", 800, 4501, 5, "背胶").print_scale() == 0.1


def test_filename_carries_trim_bleed_and_order_details() -> None:
    spec = MaterialSpec("M03", "签/到牌", 200, 100, 3, "白卡纸", qty=8)
    assert build_output_filename(spec) == "M03_签到牌_200x100mm_出血3mm_白卡纸_8件.pdf"
