from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from engine.prepress import load_materials_csv
from scripts import rebuild_300dpi_assets as assets


def test_release_contains_sources_for_all_print_jobs():
    specs = load_materials_csv(assets.FIXTURES / "materials_spec.csv")
    assert len(specs) == 10
    for spec in specs:
        if not (assets.DESIGNS / spec.design_file).is_file():
            assert assets._find_nb3_artwork(spec.material_id) is not None
            assert spec.design_file in {"M08_design.png", "M10_design.png"}


def test_render_missing_sample_once(tmp_path, monkeypatch):
    calls = []
    spec = assets.build_materials_10_300dpi()[7]

    def render(template, dest, palette):
        calls.append(template.material_id)
        dest.write_bytes(b"sample")

    monkeypatch.setattr(assets, "DESIGNS", tmp_path)
    monkeypatch.setattr(assets, "generate_design_png_or_jpg", render)
    with ThreadPoolExecutor(2) as pool:
        paths = list(pool.map(assets.sample_design, [spec, spec]))
    assert paths == [tmp_path / spec.design_file] * 2
    assert paths[0].read_bytes() == b"sample"
    assert calls == ["M08"]
    with pytest.raises(FileNotFoundError):
        assets.sample_design(replace(spec, design_file="customer.png"))


def test_failed_render_leaves_no_partial_file(tmp_path, monkeypatch):
    def fail(template, dest, palette):
        dest.write_bytes(b"incomplete")
        raise OSError("disk full")

    monkeypatch.setattr(assets, "DESIGNS", tmp_path)
    monkeypatch.setattr(assets, "generate_design_png_or_jpg", fail)
    with pytest.raises(OSError):
        assets.sample_design(assets.build_materials_10_300dpi()[9])
    assert not list(tmp_path.iterdir())
