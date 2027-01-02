"""Synthetic numbered-exercise parsing, source scope and retrieval regressions."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from deeptutor.services.rag.pipelines.llamaindex.exercise_lookup import (
    _source_hash,
    collect_exercises,
    lookup_exercises,
    requested_exercises,
)


def text(s, page=1, **kwargs):
    return {"type": "text", "text": s, "original_page": page, **kwargs}


def listing(*items, page=1):
    """A numbered or lettered list, as MinerU and Docling return it."""
    return {"type": "list", "list_items": list(items), "original_page": page}


class ExerciseLookupTests(unittest.TestCase):
    def test_number_intent_and_exclusions(self):
        self.assertEqual(requested_exercises("2-13 2－14")[0], [(2, 13), (2, 14)])
        self.assertEqual(requested_exercises("帮我找第二章第13题")[0], [(2, 13)])
        self.assertEqual(requested_exercises("习题 9.1")[0], [(9, 1)])
        self.assertEqual(requested_exercises("帮我找2-13")[0], [(2, 13)])
        self.assertEqual(requested_exercises("习题2-13至2-15")[0], [(2, 13), (2, 14), (2, 15)])
        for query in [
            "解释公式2-13",
            "图2-13是什么意思",
            "第2.13节讲什么",
            "计算 2-3",
            "重力加速度9.8",
            "解释随机误差",
        ]:
            self.assertEqual(requested_exercises(query)[0], [], query)

    def test_a_measurement_in_a_question_is_not_an_exercise_number(self):
        for query in [
            "The problem says the mass is 2.5 kg and the speed is 3.2 m/s",
            "How do I solve this problem: 2.5x + 3.1 = 0?",
            "problem 2.5x + 3 = 0",
            "solve this problem: 2.5 * 3.1",
            "the problem uses 2.5/x",
            "In this exercise x = 2.5",
            "I have a problem with version 3.11 of Python",
            "Which exercises does section 3.5 have?",
            "exercise 2.5 hours per day",
            "find the pH when 2.5 mol is added",
            "find 2.5% of 80",
            "a car in the problem moves for 2.5 s",
            "这道题目里 3.5 米是什么意思",
            "这道题的质量是2.5千克，怎么解",
            "题目：2.5千克的物体",
            "这道题目的答案为2.5",
            "In this problem the answer is 2.5, why?",
            "In this problem the final temperature was 36.6",
            "In this problem x is 2.5",
            "The problem states the pH is 6.5",
            "题目中质量为2.5，怎么做",
            "题目里x的值是3.5，怎么解",
        ]:
            self.assertEqual(requested_exercises(query)[0], [], query)

    def test_a_dotted_exercise_number_is_still_found(self):
        for query, keys in [
            ("9.1", [(9, 1)]),
            ("Exercise 3.5 asks for a proof", [(3, 5)]),
            ("Exercise 3.5 A block slides down", [(3, 5)]),
            ("Exercise 3.5 N students sit", [(3, 5)]),
            ("Exercise 3.5 = ?", [(3, 5)]),
            ("Exercise 3.5* is hard", [(3, 5)]),
            ("exercise 3.5a - a hint", [(3, 5)]),
            ("solve problem #3.5 for me", [(3, 5)]),
            ("How do I solve 3.5 in this exercise?", [(3, 5)]),
            ("Exercise 3.5, where the mass is 2.5 kg", [(3, 5)]),
            ("Exercises 3.1, 3.2, and 3.5", [(3, 1), (3, 2), (3, 5)]),
            ("Exercises 3.5/3.6", [(3, 5), (3, 6)]),
            ("find 3.5/3.6", [(3, 5), (3, 6)]),
            ("请讲解习题里的2-13倍数问题", [(2, 13)]),
            ("Solve 3.5 and 3.6 problems", [(3, 5), (3, 6)]),
            ("帮我找一下2.13", [(2, 13)]),
            ("我要问的题目是2.13", [(2, 13)]),
            ("习题2.13度量空间", [(2, 13)]),
            ("找2.13度量空间", [(2, 13)]),
            ("教材2.13、2.14习题", [(2, 13), (2, 14)]),
            ("习题9.1至9.3", [(9, 1), (9, 2), (9, 3)]),
            ("My homework problem is 3.5, how do I start?", [(3, 5)]),
            ("The exercise I need is 3.5", [(3, 5)]),
            ("the hardest problem was 3.5", [(3, 5)]),
            ("The problem I can't answer is 3.5", [(3, 5)]),
            ("The exercise on density is 3.5", [(3, 5)]),
            ("The exercise I did this time was 4.2", [(4, 2)]),
            ("作业是3.5和3.6这两道习题", [(3, 5), (3, 6)]),
            ("题目是3.5", [(3, 5)]),
            ("题号为3.5，怎么做", [(3, 5)]),
        ]:
            self.assertEqual(requested_exercises(query)[0], keys, query)

    def test_long_input_with_many_numbers_is_read_in_linear_time(self):
        started = time.perf_counter()
        requested_exercises("find 3.5" + "3.5 " * 12_000 + "exercise 3.5 " * 4_000)
        requested_exercises("exercise 3.5" + " " * 50_000 + "3.6")
        self.assertLess(time.perf_counter() - started, 2)

    def test_oversized_range_asks_for_batches_instead_of_looking_up_only_endpoints(self):
        self.assertEqual(requested_exercises("习题2-1至2-30")[0], [(2, n) for n in range(1, 31)])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for query in ("习题2-1至2-31", "习题3.10到3.100", "习题4-12~4-999"):
                with self.subTest(query=query):
                    result = lookup_exercises(query, root, root)
                    self.assertIsNotNone(result)
                    self.assertIn("分批检索", result["content"])
                    self.assertEqual(result["sources"], [])
                    self.assertEqual(result["exercise_status"], [])

    def test_a_range_from_an_impossible_number_does_not_fail(self):
        self.assertEqual(requested_exercises("习题2-0至2-3")[0], [(2, 3)])

    def test_join_cross_page_table_and_stop_at_next_problem(self):
        blocks = [
            text("第二章 测量"),
            text("习题"),
            text("2-14 测得值如下："),
            {"type": "equation", "text": "甲 = 20", "original_page": 1},
            text("56", type="page_number"),
            {"type": "header", "text": "第二章 测量", "original_page": 2},
            {"type": "table", "table_body": "<table>乙 = 25</table>", "original_page": 2},
            text("试求测量结果。", 2),
            text("2-15 下一题", 2),
        ]
        found = collect_exercises(blocks)
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0].pages, {1, 2})
        self.assertEqual(len(found[0].parts), 4)
        self.assertNotIn("56", "\n".join(found[0].parts))

    def test_chapter_only_numbers_multiple_questions_and_footer(self):
        found = collect_exercises(
            [
                text("目录\n第二章 解析函数……13"),
                text("第二章 解析函数"),
                text("习题"),
                text("13. 第一题\n14. 第二题"),
                {"type": "header", "text": "习题"},
                text("续文"),
                text("第三章 复变积分"),
                text("13. 不属于习题"),
            ]
        )
        self.assertEqual([(x.chapter, x.number) for x in found], [(2, 13), (2, 14)])
        self.assertIn("续文", found[1].parts)

    def test_listed_parts_stay_with_their_exercise(self):
        found = collect_exercises(
            [
                text("Exercises"),
                text("3.5 A block slides down a ramp. Find:"),
                listing("(a) its acceleration", "(b) its speed after 2 s", page=2),
                text("3.6 Next problem.", 2),
            ]
        )
        self.assertEqual([(x.chapter, x.number) for x in found], [(3, 5), (3, 6)])
        self.assertEqual(found[0].parts[1:], ["(a) its acceleration", "(b) its speed after 2 s"])
        self.assertEqual(found[0].pages, {1, 2})
        self.assertEqual(found[1].parts, ["3.6 Next problem."])

    def test_exercises_returned_as_a_list_are_found(self):
        found = collect_exercises(
            [
                text("Exercises"),
                listing("3.1 Find the speed.", "3.2 Find each value:", "(a) mass"),
                listing("3.3 Find the time.", page=2),
                text("第四章 能量"),
                text("习题"),
                text("1. 按步骤"),
                listing("1. 画图", "2. 求解"),
                text("2. 求加速度。"),
                listing("3. 求速度。", "4. 求位移。"),
            ]
        )
        self.assertEqual(
            [(x.chapter, x.number) for x in found],
            [(3, 1), (3, 2), (3, 3), (4, 1), (4, 2), (4, 3), (4, 4)],
        )
        self.assertEqual(found[1].parts, ["3.2 Find each value:", "(a) mass"])
        self.assertEqual(found[2].pages, {2})
        self.assertEqual(found[4].parts, ["2. 求加速度。"])

    def test_instructions_before_the_first_exercise_are_not_exercises(self):
        instructions = listing("1. 写出单位", "2. 画出受力图")
        for first in ["3.1 求加速度", "1. 求加速度"]:
            found = collect_exercises(
                [text("第三章 力学"), text("习题"), instructions, text(first)]
            )
            self.assertEqual([(x.chapter, x.number) for x in found], [(3, 1)])
            self.assertEqual(found[0].parts, [first])

    def test_a_list_inside_an_exercise_does_not_start_new_ones(self):
        steps = ["1. Draw the forces.", "2. Find the acceleration.", "3. Check the units."]
        misread = ["1. Draw the forces.", "3. Check the units."]
        local = [text("第三章 力学"), text("习题")]
        for name, blocks in {
            "chapter-qualified section": [
                text("Exercises"),
                text("3.1 Follow these steps."),
                listing(*steps),
                text("3.2 Next."),
            ],
            "chapter-qualified section, step 2 not recognized": [
                text("Exercises"),
                text("3.1 Follow these steps."),
                listing(*misread),
                text("3.2 Next."),
            ],
            "chapter-local section": [
                *local,
                text("2. 按步骤"),
                listing(*steps[:2]),
                text("3. 下一题"),
            ],
            "steps that continue on the next page": [
                *local,
                text("2. 按步骤"),
                listing(*steps[:2]),
                listing(*steps[2:], page=2),
                text("3. 下一题", 2),
            ],
            "measurements": [
                *local,
                text("2. 已知："),
                listing("3.2 kg block", "3.5 m ramp"),
                text("3. 下一题"),
            ],
            "an ellipsis": [
                text("Exercises"),
                text("3.1 Find the sum."),
                listing("(a) 1 + 2 + ... + n", "(b) 1 + 4 + ... + n^2"),
                text("3.2 Next."),
            ],
        }.items():
            with self.subTest(name):
                found = collect_exercises(blocks)
                self.assertEqual(len(found), 2)
                self.assertEqual(found[1].number, found[0].number + 1)
                items = [i for b in blocks for i in b.get("list_items", [])]
                self.assertEqual(found[0].parts[1:], items)

    def test_a_new_section_can_number_its_exercises_differently(self):
        found = collect_exercises(
            [
                text("第三章 力学"),
                text("思考题"),
                text("3-1 惯性"),
                text("习题"),
                text("1. 求加速度。"),
                listing("2. 求速度。"),
            ]
        )
        self.assertEqual([(x.chapter, x.number) for x in found], [(3, 1), (3, 1), (3, 2)])

    def test_a_bibliography_is_not_part_of_the_last_exercise(self):
        references = {**listing("1. Smith, Mechanics."), "sub_type": "ref_text"}
        found = collect_exercises([text("Exercises"), text("3.5 Last one."), references])
        self.assertEqual(found[0].parts, ["3.5 Last one."])

    def test_figure_equation_and_section_numbers_are_not_questions(self):
        found = collect_exercises(
            [
                text("第二章 测量"),
                text("2.13 正文小节", text_level=2),
                text("图2-13"),
                text("习题"),
                text("2-13 求数值"),
                text("图2-14"),
                {"type": "equation", "text": "公式2-16"},
                text("50.82, 50.83;"),
                text("2-14 下一题"),
            ]
        )
        self.assertEqual([(x.chapter, x.number) for x in found], [(2, 13), (2, 14)])
        self.assertIn("公式2-16", found[0].parts)
        self.assertIn("50.82, 50.83;", found[0].parts)

    def test_an_ellipsis_in_an_exercise_does_not_end_the_section(self):
        for exercise in [
            "3.5 Show that 1 + 2 + ... + n = n(n+1)/2.",
            "3.5 求 1+2+…+n。",
            "3.5 求 1+2+……+100",
            "3.5 Let x_1, ..., x_n be real numbers.",
            "3.5 Find the next term: 1, 1/2, 1/4, ...",
            "3.5 Sum the integers 1, 2, 3, ... 10",
            "3.5 求 1、2、……100 的和",
            "3.5 Find 1 + 2 + ... 10",
            "3.5 Think about what happens next...",
        ]:
            found = collect_exercises(
                [text("Exercises"), text("3.4 First."), text(exercise), text("3.6 Next.")]
            )
            self.assertEqual([x.number for x in found], [4, 5, 6], exercise)
            self.assertEqual(found[1].parts, [exercise])

    def test_a_table_of_contents_still_ends_the_section(self):
        for line in [
            "第三章 复变积分……45",
            "3.1 Contour integrals ........ 45",
            "Exercises 3.1 ........ 45",
            "3.1 Contour integrals ... 45",
            "3.1 Contour integrals ........ 45-50",
            "What is a limit? ........ 45",
            "Exercises 3.1 ... 45",
            "第三章 复变积分……(45)",
            "第三章 复变积分……45页",
            "Preface …… iv",
        ]:
            found = collect_exercises(
                [text("习题"), text("2-13 求值"), text(line), text("3-1 正文")]
            )
            self.assertEqual([(x.chapter, x.number) for x in found], [(2, 13)], line)
            self.assertEqual(found[0].parts, ["2-13 求值"])

    def test_problem_types_and_images_are_preserved(self):
        found = collect_exercises(
            [
                text("第二章 磁场"),
                text("思 考 题"),
                text("2-13 电子"),
                {"type": "image", "image_caption": ["思考题2-13"], "original_page": 2},
                text("续文"),
                text("习 题"),
                text("2-13 球面"),
            ]
        )
        self.assertEqual([x.kind for x in found], ["思考题", "习题"])
        self.assertTrue(found[0].images)
        self.assertFalse(found[1].images)

    def test_missing_chapter_title_and_body_cross_reference(self):
        found = collect_exercises(
            [
                text("第一章 绪论"),
                text("习题"),
                text("1.1 第一题"),
                text("第二章 磁场", text_level=2),
                text("第一章4.6节已证明，当条件满足时成立。"),
                text("习题"),
                text("2-13 球面"),
                text("9.1 线性化", text_level=2),
                text("习题"),
                text("9.1 扰动"),
            ]
        )
        self.assertEqual([(x.chapter, x.number) for x in found], [(1, 1), (2, 13), (9, 1)])

    def test_missing_next_label_does_not_merge_distinct_question(self):
        found = collect_exercises(
            [
                text("第二章 磁场"),
                text("习题"),
                text("2-18 本题内容"),
                text("习题2-19"),
                text("另一道题的残缺后半段"),
                text("2-20 下一题"),
            ]
        )
        self.assertEqual(found[0].parts, ["2-18 本题内容"])

    def test_cache_scope_incomplete_parse_and_missing_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kb = root / "knowledge_bases" / "one"
            raw = kb / "raw"
            raw.mkdir(parents=True)
            source = raw / "book.pdf"
            source.write_bytes(b"fake pdf for hash")
            st = source.stat()
            digest = _source_hash(str(source), st.st_mtime_ns, st.st_size)
            cache = root / "parse_cache"
            folder = cache / digest[:2] / digest / "sig"
            folder.mkdir(parents=True)
            (folder / "full_content_list.json").write_text(
                json.dumps(
                    [
                        text("第二章 磁场"),
                        text("思考题"),
                        text("2-13 电子"),
                        text("习题"),
                        text("2-13 球面"),
                    ]
                )
            )
            self.assertIsNone(lookup_exercises("习题2-13", kb, cache))
            (folder / "manifest.json").write_text(json.dumps({"source_hash": digest}))
            result = lookup_exercises("2-13", kb, cache)
            self.assertEqual(result["exercise_status"][0]["status"], "ambiguous")
            self.assertEqual(len(result["sources"]), 2)
            result = lookup_exercises("习题2-13 2-14", kb, cache)
            self.assertEqual(
                [x["status"] for x in result["exercise_status"]], ["found", "not_found"]
            )
            self.assertIn("球面", result["content"])
            self.assertNotIn("电子", result["content"])
            other = root / "knowledge_bases" / "two"
            (other / "raw").mkdir(parents=True)
            self.assertIsNone(lookup_exercises("习题2-13", other, cache))
            self.assertIsNone(lookup_exercises("图2-13", kb, cache))


class PipelineRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_parse_keeps_existing_retrieval(self) -> None:
        from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = LlamaIndexPipeline(kb_base_dir=tmp)
            with patch.object(
                pipeline, "_configure_settings", side_effect=RuntimeError("normal retrieval")
            ):
                with self.assertRaisesRegex(RuntimeError, "normal retrieval"):
                    await pipeline.search("习题2-13", "no-parsed-source")

    async def test_lookup_error_keeps_existing_retrieval(self) -> None:
        from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = LlamaIndexPipeline(kb_base_dir=tmp)
            with (
                patch.object(
                    pipeline, "_configure_settings", side_effect=RuntimeError("normal retrieval")
                ),
                patch(
                    "deeptutor.services.rag.pipelines.llamaindex.exercise_lookup.lookup_exercises",
                    side_effect=OSError("unreadable cache"),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "normal retrieval"):
                    await pipeline.search("习题2-13", "kb")

    async def test_exact_lookup_precedes_embedding_and_topk(self):
        from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

        expected = {
            "content": "all eight questions",
            "sources": list(range(8)),
            "retrieval_method": "exercise_exact",
        }
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "kb").mkdir()
            p = LlamaIndexPipeline(kb_base_dir=tmp)
            with patch.object(
                p, "_configure_settings", side_effect=AssertionError("No embedding allowed")
            ):
                with patch(
                    "deeptutor.services.rag.pipelines.llamaindex.exercise_lookup.lookup_exercises",
                    return_value=expected,
                ):
                    result = await p.search("习题2-13", "kb", top_k=1)
            self.assertEqual(result, expected)

    async def test_a_question_with_a_measurement_keeps_existing_retrieval(self):
        from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

        exercise = {"content": "2.5 An unrelated exercise", "sources": [1]}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "kb").mkdir()
            p = LlamaIndexPipeline(kb_base_dir=tmp)
            with (
                patch.object(p, "_configure_settings", side_effect=RuntimeError("original path")),
                patch(
                    "deeptutor.services.rag.pipelines.llamaindex.exercise_lookup.lookup_exercises",
                    return_value=exercise,
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "original path"):
                    await p.search("The problem says the mass is 2.5 kg", "kb")

    async def test_concept_queries_keep_existing_retrieval(self):
        from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline

        p = LlamaIndexPipeline(kb_base_dir="/tmp")
        with patch.object(p, "_configure_settings", side_effect=RuntimeError("original path")):
            with self.assertRaisesRegex(RuntimeError, "original path"):
                await p.search("解释高斯定理", "kb")


if __name__ == "__main__":
    unittest.main(verbosity=2)
