from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import fitz
import genanki

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from audit_apkg import audit_apkg
from build_apkg import build_apkg_from_cards_json, build_apkg_from_pages
from common import normalize_page_html
from common import compile_cloze_spans, escape_stray_angle_brackets
from crop_figures import crop_from_spec
from init_workspace import init_workspace
from inspect_deck import export_workspace_from_package, inspect_source
from normalize_chapters import mapping_from_toc, normalize_chapter_mapping
from normalize_html import normalize_directory
from preview_cards import preview_apkg
from render_pages import render_pdf_pages
from slice_pages import slice_pages
from upgrade_deck import upgrade_legacy_deck


def make_synthetic_pdf(pdf_path: Path) -> None:
    doc = fitz.open()
    for page_idx in range(1, 4):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 70), f"Synthetic Study Page {page_idx}", fontsize=18)
        if page_idx == 1:
            rect = fitz.Rect(100, 220, 460, 480)
            page.draw_rect(rect, color=(0.0, 0.44, 0.75), fill=(0.9, 0.95, 1.0), width=2)
            page.draw_circle((280, 350), 65, color=(0.85, 0.2, 0.2), width=3)
            page.insert_text((210, 355), "Figure 1 Diagram", fontsize=14)
    doc.set_toc(
        [
            [1, "第一篇 总论", 1],
            [2, "第一章 酸碱平衡", 1],
            [2, "第二章 血常规解读", 3],
        ]
    )
    doc.save(str(pdf_path))
    doc.close()


class PipelineEndToEndTests(unittest.TestCase):
    def test_full_pipeline_interactive_v6_and_visual_qa(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "work"
            pdf_path = Path(tmpdir) / "sample_book.pdf"
            make_synthetic_pdf(pdf_path)

            init_res = init_workspace(
                root,
                book_name="临床检验测试",
                deck_name="临床检验测试",
                pdf_path=str(pdf_path),
                page_offset=2,
                preset="interactive-v6",
            )
            self.assertTrue(Path(init_res["book_meta"]).exists())

            render_res = render_pdf_pages(
                pdf_path,
                root / "pages_png",
                dpi=150,
                manifest_out=root / "manifests" / "render_manifest.json",
                toc_out=root / "manifests" / "pdf_toc.json",
            )
            self.assertEqual(render_res["total_pdf_pages"], 3)
            self.assertEqual(render_res["rendered_now"], 3)

            render_resume = render_pdf_pages(pdf_path, root / "pages_png", dpi=150)
            self.assertEqual(render_resume["skipped_existing"], 3)
            self.assertEqual(render_resume["rendered_now"], 0)

            figures_spec = {
                "figures": [
                    {
                        "pdf_page": 1,
                        "bbox": [250, 150, 580, 790],
                        "coord_mode": "norm1000",
                        "order": "yx",
                        "output_filename": "fig_p0001_01.png",
                        "caption": "图1 酸碱平衡示意图",
                    }
                ]
            }
            spec_path = root / "manifests" / "figures_spec.json"
            spec_path.write_text(json.dumps(figures_spec, ensure_ascii=False), encoding="utf-8")
            crop_res = crop_from_spec(spec_path, root / "pages_png", root / "media")
            self.assertEqual(crop_res["cropped_count"], 1)
            self.assertTrue((root / "media" / "fig_p0001_01.png").exists())

            raw_page_1 = """<!DOCTYPE html>
<html><head><style>body{color:red;}</style></head>
<body>
<h1>第一章 酸碱平衡</h1>
<p>失代偿代谢性酸中毒可见 {{c1::pH<7.35}}，且动脉血 PaCO<sub>2</sub>{{c2::<35 mmHg::代偿方向}}。</p>
<figure class="figure"><img src="production_batch/fig_p0001_01.png" alt="图1"></figure>
</body></html>"""
            raw_page_2 = """<div>
<h2>血气分析对照表</h2>
<table>
<thead><tr><th>类型</th><th>pH</th><th>原发指标</th></tr></thead>
<tbody><tr><td>代谢性酸中毒</td><td>&lt;7.35</td><td>{{c1::HCO<sub>3</sub><sup>-</sup>下降}}</td></tr></tbody>
</table>
</div>"""
            raw_page_3 = """<div>
<h2>第二章 血常规解读</h2>
<p>成人白细胞参考区间下限常表现为 {{c1::WBC<4.0×10^9/L}}。</p>
</div>"""

            (root / "pages_html" / "page_0001.html").write_text(raw_page_1, encoding="utf-8")
            (root / "pages_html" / "page_0002.html").write_text(raw_page_2, encoding="utf-8")
            (root / "pages_html" / "page_0003.html").write_text(raw_page_3, encoding="utf-8")

            norm_res = normalize_directory(
                root / "pages_html",
                root / "pages_html",
                cloze_mode="interactive",
                page_offset=2,
                media_dir=root / "media",
            )
            self.assertEqual(norm_res["missing_media_count"], 0)
            self.assertEqual(norm_res["total_clozes"], 4)

            toc_mapping = mapping_from_toc(root / "manifests" / "pdf_toc.json", total_pages=3)
            norm_mapping, chap_report = normalize_chapter_mapping(
                toc_mapping,
                root_deck="临床检验测试",
                page_offset=2,
            )
            self.assertEqual(chap_report["anomaly_count"], 0)
            mapping_path = root / "manifests" / "page_chapter_mapping.json"
            mapping_path.write_text(json.dumps(norm_mapping, ensure_ascii=False, indent=2), encoding="utf-8")

            out_apkg = root / "dist" / "test_v6.apkg"
            build_res = build_apkg_from_pages(
                html_dir=root / "pages_html",
                media_dir=root / "media",
                mapping_path=mapping_path,
                root_deck="临床检验测试",
                source_book="临床检验测试",
                out_apkg=out_apkg,
                preset="interactive-v6",
                page_offset=2,
            )
            self.assertEqual(build_res["note_count"], 3)
            self.assertEqual(build_res["media_count"], 1)

            audit_res = audit_apkg(out_apkg)
            self.assertTrue(audit_res["passed"], msg=json.dumps(audit_res, ensure_ascii=False))
            self.assertEqual(audit_res["error_count"], 0)
            self.assertEqual(audit_res["warning_count"], 0)

            preview_res = preview_apkg(out_apkg, root / "_qa_renders", limit=2)
            self.assertTrue(preview_res["passed"], msg=json.dumps(preview_res, ensure_ascii=False))
            self.assertEqual(preview_res["console_errors"], 0)
            self.assertEqual(preview_res["broken_images"], 0)
            self.assertEqual(preview_res["interactive_failures"], [])
            for card_item in preview_res["cards"]:
                self.assertLessEqual(card_item["mobile_overflow_px"], 2)
                self.assertTrue(Path(card_item["screenshots"]["desktop_front"]).exists())
                self.assertTrue(Path(card_item["screenshots"]["night_front"]).exists())

            inspect_summary, pkg_data = inspect_source(apkg_path=out_apkg)
            self.assertEqual(inspect_summary["note_count"], 3)
            self.assertEqual(inspect_summary["doctype_wrapped_notes"], 0)
            exported_dir = Path(tmpdir) / "reexported"
            export_res = export_workspace_from_package(pkg_data, export_dir=exported_dir, apkg_path=out_apkg)
            self.assertEqual(export_res["exported_html_pages"], 3)
            self.assertEqual(export_res["copied_media_files"], 1)

    def test_medical_angle_brackets_and_presets(self) -> None:
        norm = normalize_page_html("<p>指标 pH<7.35 且 K+>5.5 mmol/L，参考 <b>关键值</b> {{c1::有效}}</p>")
        self.assertIn("pH&lt;7.35", norm["html"])
        self.assertIn("K+&gt;5.5", norm["html"])
        self.assertIn("<b>关键值</b>", norm["html"])
        self.assertEqual(norm["cloze_count"], 1)

    def test_nested_cloze_and_fake_bare_tag_regressions(self) -> None:
        compiled, count = compile_cloze_spans(
            '<span class="interactive-cloze">{{c1::答案}}</span>', mode="interactive"
        )
        self.assertEqual(count, 1)
        self.assertEqual(
            compiled,
            '<span class="interactive-cloze" data-cloze-id="1">答案</span>',
        )

        self.assertEqual(escape_stray_angle_brackets("a<b and c>d"), "a&lt;b and c&gt;d")
        self.assertEqual(escape_stray_angle_brackets("<b>关键值</b>"), "<b>关键值</b>")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            cards_path = tmp_root / "cards.json"
            cards_path.write_text(
                json.dumps(
                    [
                        {
                            "card_id": "c01",
                            "pdf_page": 1,
                            "book_page": 1,
                            "deck_path": "测试::01 第一章",
                            "chapter_path": "01 第一章",
                            "topic_title": "酸碱阈值",
                            "question_html": "<p>酸中毒为 {{c1::pH<7.35}}</p>",
                            "answer_html": "<p>注意血钾变化</p>",
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            for preset_name in ("atomic-qa", "native-cloze", "interactive-v5", "ref-values-v7"):
                apkg_file = tmp_root / f"{preset_name}.apkg"
                build_apkg_from_cards_json(
                    cards_json=cards_path,
                    media_dir=None,
                    root_deck="测试",
                    source_book="测试书",
                    out_apkg=apkg_file,
                    preset=preset_name,
                )
                audit_res = audit_apkg(apkg_file)
                self.assertTrue(audit_res["passed"], msg=f"{preset_name}: {audit_res}")

    def test_audit_catches_legacy_defects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_apkg = Path(tmpdir) / "broken.apkg"
            model = genanki.Model(
                1900001234,
                "Legacy Broken",
                fields=[{"name": "Content"}, {"name": "PageNumber"}],
                templates=[{"name": "Card 1", "qfmt": "{{Content}}", "afmt": "{{Content}}"}],
            )
            deck = genanki.Deck(1900005678, "Legacy::第二章 未补零")
            bad_html = '<!DOCTYPE html><html><body><p>pH<7.35 {{c1::uncompiled}}</p><img src="production_batch/missing.png"></body></html>'
            deck.add_note(genanki.Note(model=model, fields=[bad_html, "10"]))
            genanki.Package(deck).write_to_file(str(bad_apkg))

            report = audit_apkg(bad_apkg)
            self.assertFalse(report["passed"])
            error_codes = {item["code"] for item in report["errors"]}
            warning_codes = {item["code"] for item in report["warnings"]}
            self.assertIn("missing_referenced_media", error_codes)
            self.assertIn("non_flattened_media_path", error_codes)
            self.assertIn("full_document_wrapper_in_field", error_codes)
            self.assertIn("uncompiled_cloze_syntax", error_codes)
            self.assertIn("unescaped_angle_bracket", error_codes)
            self.assertIn("unpadded_subdeck_names", warning_codes)

    def test_slice_pages_and_one_command_legacy_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            pdf_path = tmp_root / "dense.pdf"
            make_synthetic_pdf(pdf_path)
            slice_res = slice_pages(
                pdf_path=pdf_path,
                page_numbers=[1],
                dpi=220,
                bands=3,
                overlap_px=60,
                out_dir=tmp_root / "slices",
            )
            self.assertEqual(slice_res["total_slices"], 3)
            for item in slice_res["pages"][0]["slices"]:
                self.assertTrue(Path(item["path"]).exists())

            fig_path = tmp_root / "page_182.png"
            fig_path.write_bytes((tmp_root / "slices" / "page_0001_slice_01.png").read_bytes())
            legacy_apkg = tmp_root / "legacy.apkg"
            legacy_model = genanki.Model(
                1900008888,
                "PDF Custom Interactive v5",
                fields=[{"name": "Content"}, {"name": "PageNumber"}],
                templates=[{"name": "Card 1", "qfmt": "<div id='anki-page'>{{Content}}</div>", "afmt": "<div id='anki-page-back'>{{Content}}</div>"}],
            )
            legacy_deck = genanki.Deck(1900009999, "临床测试::第一章 血常规")
            legacy_html = (
                "<!DOCTYPE html><html><head><style>body{margin:0;}</style></head><body>"
                "<p>www.lab.ac.cn</p>"
                "<p>贫血阈值 {{c1::Hb<110 g/L\n分度}}，并见 {{c2::MCV<80 fl}}。</p>"
                '<img src="production_batch/page_182.png">'
                "</body></html>"
            )
            legacy_deck.add_note(genanki.Note(model=legacy_model, fields=[legacy_html, "185"]))
            pkg = genanki.Package(legacy_deck)
            pkg.media_files = [str(fig_path)]
            pkg.write_to_file(str(legacy_apkg))

            upgraded_apkg = tmp_root / "upgraded_v6.apkg"
            upgrade_res = upgrade_legacy_deck(
                apkg_path=legacy_apkg,
                out_apkg=upgraded_apkg,
                work_dir=tmp_root / "upgrade_work",
                strip_watermarks=True,
                run_preview=True,
            )
            self.assertGreater(upgrade_res["before_audit"]["error_count"], 0)
            self.assertEqual(upgrade_res["after_audit"]["error_count"], 0)
            self.assertTrue(upgrade_res["after_audit"]["passed"])
            self.assertTrue(upgrade_res["preview"]["passed"])
            self.assertEqual(upgrade_res["html_normalization"]["stripped_watermarks"], 1)
            self.assertEqual(upgrade_res["build"]["root_deck"], "临床测试")


if __name__ == "__main__":
    unittest.main(verbosity=2)
