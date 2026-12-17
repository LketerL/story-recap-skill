"""Offline regression tests. All mutations are confined to a temporary fictional project."""
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills/story-recap/scripts/recall.py"
spec = importlib.util.spec_from_file_location("recall", SCRIPT)
recall = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recall)

DRAFT = "故事设计-样本.md"
OTHER = "美术设计记录.md"
POINT = "**正文停在**　[第二段](故事设计-样本.md#序曲)末句「雨停了。」"
TEXT = "## 序曲\n\n**用户原文**\n\n灯亮了。\n\n雨停了。\n\n---\n\n## 备选\n\n雨没停。"


class RecallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.put(recall.PROGRESS, "## 故事续写与待定问题\n" + POINT)
        self.put(recall.INDEX, f"[正文]({DRAFT}) [前文]({DRAFT}#序曲) [图]({OTHER})")
        self.put(DRAFT, TEXT)
        self.put(OTHER, "## 草图\n灯是蓝色。")

    def put(self, file, text):
        (self.root / file).write_text(text, encoding="utf-8-sig")

    def run_cli(self, *args, rc=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = recall.main(["--root", str(self.root), *args])
        self.assertEqual(code, rc, err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_resume_reports_two_paragraphs_and_line_numbers(self):
        out, _ = self.run_cli("--resume")
        self.assertIn(DRAFT + ":5", out)
        self.assertIn(DRAFT + ":7", out)
        self.assertNotIn("雨没停", out)

    def test_art_reference_is_not_a_story_ending(self):
        ref = "相关美术稿见[塔顶](美术设计记录.md#塔顶)。"
        self.put(DRAFT, TEXT.replace("雨停了。", "雨停了。\n\n" + ref))
        for args in [("--resume",), ("--at", DRAFT + "#序曲")]:
            out, _ = self.run_cli(*args)
            self.assertIn("灯亮了。", out)
            self.assertIn("雨停了。", out)
            self.assertNotIn("塔顶", out)
        self.put(DRAFT, TEXT.replace("雨停了。", "雨停了。\n" + ref + "他还在等。"))
        self.assertFalse(self.run_cli("--resume", rc=3)[0])

    def test_progress_must_match_last_paragraph(self):
        for new in ["雪停了。", "雨停了。\n\n他走了。", "雨停了。\n\n**他走了。**"]:
            with self.subTest(new=new):
                self.put(DRAFT, TEXT.replace("雨停了。", new))
                out, err = self.run_cli("--resume", rc=3)
                self.assertFalse(out)
                self.assertIn("不符", err)

    def test_missing_or_ambiguous_progress(self):
        for point in ["", "正文停在某处", POINT + "\n" + POINT, POINT.replace("#序曲", "#尾声")]:
            self.put(recall.PROGRESS, point)
            self.assertFalse(self.run_cli("--resume", rc=3)[0])

    def test_duplicate_heading_fails_closed(self):
        self.put(DRAFT, TEXT + "\n## 序曲\n雨停了。")
        self.assertIn("重名", self.run_cli("--resume", rc=3)[1])

    def test_progress_cannot_follow_external_target(self):
        self.put(recall.PROGRESS, POINT.replace(DRAFT, "../" + DRAFT))
        self.assertFalse(self.run_cli("--resume", rc=3)[0])

    def test_query_is_literal_and_separates_sources(self):
        self.put(OTHER, "## 音乐\n[FX+] 两种声部。")
        out, _ = self.run_cli("雨停了", "[fx+]", "--limit", "2")
        self.assertIn(DRAFT + ":7", out)
        self.assertIn(OTHER + ":2", out)

    def test_distinct_links_and_fenced_examples(self):
        self.put(OTHER, "## A\n~~~txt\n## B\n假设。\n~~~\n![假设](a.png)\n[线索](假设.md)\n灯亮了。")
        self.assertNotIn("假设", self.run_cli("假设")[0])
        out, _ = self.run_cli("灯亮了")
        self.assertEqual(out.count(DRAFT), 1)
        self.assertIn(OTHER + ":8  [A]", out)

    def test_does_not_scan_old_or_unrelated_text(self):
        self.put("故事设计-旧稿.md", "旧例")
        self.put("工具改动记录.md", "旧例")
        self.put(recall.INDEX, f"[当前]({DRAFT}) [旧](备份/故事设计-旧稿.md) [工具](工具改动记录.md)")
        self.put(recall.PROGRESS, "## 旧进度\n旧例")
        out, _ = self.run_cli("旧例")
        self.assertIn("未找到匹配", out)
        self.assertNotIn("旧例", out)

    def test_partial_source_loss_is_reported(self):
        self.put(recall.INDEX, f"[正文]({DRAFT}) [坏链接](故事设计-遗失.md)")
        out, err = self.run_cli("灯亮了", rc=3)
        self.assertIn("灯亮了", out)
        self.assertIn("遗失", err)

    def test_no_usable_index(self):
        self.put(recall.INDEX, "[外部](https://example.org/故事设计-样本.md)")
        self.assertFalse(self.run_cli("雨停了", rc=3)[0])

    def test_no_cache_or_writeback(self):
        def snapshot():
            return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.iterdir()}
        before = snapshot()
        self.run_cli("蓝色")
        self.run_cli("--resume")
        self.assertEqual(before, snapshot())
        self.put(OTHER, "## 新方向\n灯是橙色。")
        out, _ = self.run_cli("灯是")
        self.assertIn("橙色", out)
        self.assertNotIn("蓝色", out)

    def test_long_line_preserves_both_distant_hits(self):
        self.put(OTHER, "灯灭了。" + "暗" * 700 + "灯又亮了。")
        out, _ = self.run_cli("灯灭了", "灯又亮了")
        self.assertIn("灯灭了", out)
        self.assertIn("灯又亮了", out)
        self.assertLess(len(out), 400)

    def test_limit_reports_any_missing_term(self):
        out, _ = self.run_cli("蓝色", "雨没停", "--limit", "1")
        self.assertIn("未展示", out)
        self.assertEqual(out.count(".md:"), 1)

    def test_progress_cannot_displace_primary_sources(self):
        self.put(recall.PROGRESS, "## 故事续写与待定问题\n灯亮了，雨停了。")
        out, _ = self.run_cli("灯亮了", "雨停了", "--limit", "2")
        self.assertIn(DRAFT + ":5", out)
        self.assertIn(DRAFT + ":7", out)

    def test_progress_can_fill_a_gap(self):
        self.put(recall.PROGRESS, "## 故事续写与待定问题\n颜色未定。")
        out, _ = self.run_cli("灯", "颜色", "--limit", "2")
        self.assertIn(recall.PROGRESS + ":2", out)
        self.assertIn("灯", out)

    def test_read_rejects_non_drafts(self):
        for name in ["../" + DRAFT, "AGENTS.md", "旧稿/" + OTHER, DRAFT + ".bak"]:
            with self.assertRaises(ValueError):
                recall.read(self.root, name)

    def test_index_skips_links_in_fences_and_images(self):
        self.put("正文-旧.md", "不可见的旧句")
        self.put(recall.INDEX, f"[稿]({DRAFT})\n~~~\n[旧](正文-旧.md)\n~~~\n图 ![稿](正文-旧.md)")
        out, _ = self.run_cli("不可见的旧句")
        self.assertIn("未找到匹配", out)

    def test_game_design_drafts_are_visible_in_index_and_at(self):
        cards = "卡牌战斗-渡口.md"
        language = "英语玩法设计-码头.md"
        self.put(recall.INDEX, f"[牌]({cards}) [学习]({language})")
        self.put(cards, "## 过河\n消耗一枚船票。")
        self.put(language, "## 问路\n听清船名。\n## 下船\n拿到新的船名。")
        out, _ = self.run_cli("消耗一枚", "听清船名")
        self.assertIn(cards + ":2", out)
        self.assertIn(language + ":2", out)
        out, _ = self.run_cli("--at", language + "#问路", "船名")
        self.assertIn("听清船名", out)
        self.assertNotIn("新的船名", out)

    def test_portable_title_and_explicit_folder(self):
        self.put("chapter-01.md", "## Ferry\nA brass key.")
        self.put(recall.INDEX, "[Ferry](chapter-01.md)")
        out, _ = self.run_cli("BRASS KEY")
        self.assertIn("chapter-01.md:2", out)
        self.assertNotIn(str(self.root), out)

    def test_missing_root_stays_read_only(self):
        folder = self.root / "missing"
        self.run_cli("--root", str(folder), "--resume", rc=3)
        self.assertFalse(folder.exists())

    def test_symlink_is_not_a_draft(self):
        real = self.root / DRAFT
        link = self.root / "正文-引用.md"
        try:
            link.symlink_to(real)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ValueError):
            recall.read(self.root, link.name)

    def test_at_includes_prior_and_nested_scenes_not_future_or_index(self):
        self.put(DRAFT, "## 一\n窗前的人。\n## 二\n窗台。\n### 局部\n窗框。\n## 三\n窗外藏着答案。")
        self.put(OTHER, "窗的另一版。")
        out, _ = self.run_cli("--at", DRAFT + "#二", "窗")
        for term in ("窗前的人", "窗台", "窗框", DRAFT + ":6"):
            self.assertIn(term, out)
        for term in ("藏着答案", "另一版", OTHER):
            self.assertNotIn(term, out)

    def test_at_does_not_need_index_or_progress(self):
        (self.root / recall.INDEX).unlink()
        (self.root / recall.PROGRESS).unlink()
        out, _ = self.run_cli("--at", DRAFT + "#序曲", "雨没停")
        self.assertIn("未找到", out)
        self.assertNotIn("雨没停", out)

    def test_at_without_query_returns_only_end_of_selected_scene(self):
        self.put(DRAFT, "## 前章\n之前。\n## 现在\n第一行。\n第二行。\n第三行。\n## 未来\n事后。")
        out, _ = self.run_cli("--at", DRAFT + "#现在")
        self.assertIn("第二行", out)
        self.assertIn("第三行", out)
        for s in ("第一行", "之前", "事后"):
            self.assertNotIn(s, out)

    def test_at_ambiguous_missing_and_unsafe_have_no_output(self):
        self.put(DRAFT, TEXT + "\n## 序曲\n泄露。")
        for ref in [DRAFT + "#序曲", DRAFT + "#不存在", "../" + DRAFT + "#序曲",
                    "AGENTS.md#序曲", "https://example.org/#序曲", DRAFT, DRAFT + "#"]:
            with self.subTest(ref=ref):
                out, _ = self.run_cli("--at", ref, "雨", rc=3)
                self.assertEqual(out, "")

    def test_at_fences_and_separators(self):
        self.put(DRAFT, "~~~\n## 同名\n剧情样例\n~~~\n## 同名\n剧情甲\n---\n剧情乙")
        out, _ = self.run_cli("剧情", "--at", DRAFT + "#同名")
        self.assertIn("剧情甲", out)
        self.assertNotIn("样例", out)
        self.assertNotIn("剧情乙", out)

    def test_at_is_one_shot(self):
        out, _ = self.run_cli("--at", DRAFT + "#序曲", "雨", "--limit", "1")
        self.assertEqual(out.count(".md:"), 1)
        self.assertIn("雨没停", self.run_cli("雨没停")[0])

    def test_simulated_reparse_point_is_rejected_before_read(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_file_attributes=1024)), \
             patch.object(recall.stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024, create=True), \
             patch.object(Path, "read_text", side_effect=AssertionError("unexpected read")):
            with self.assertRaises(ValueError):
                recall.read(self.root, DRAFT)


if __name__ == "__main__":
    unittest.main()
