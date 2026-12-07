from __future__ import annotations

import ipaddress
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse

from app import create_app, get_db


class ZixinAppTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "DATABASE": str(Path(self.temp.name) / "test.db"),
                "TESTING": True,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def start(self, mode: str, count: int = 2, words: int = 2) -> dict:
        response = self.client.post(
            "/api/session",
            json={
                "mode": mode,
                "count": count,
                "words_per_option": words,
                "weeks": [],
                "force": True,
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["session"]

    def stored_questions(self, session_id: str) -> list[dict]:
        with self.app.app_context():
            row = get_db().execute(
                "SELECT questions_json FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return json.loads(row["questions_json"])

    def test_seed_bank_has_expected_scope(self) -> None:
        with self.app.app_context():
            db = get_db()
            pinyin_chars = db.execute(
                "SELECT COUNT(DISTINCT char) FROM pinyin_words"
            ).fetchone()[0]
            glyph_groups = db.execute(
                "SELECT COUNT(DISTINCT group_no) FROM glyph_words"
            ).fetchone()[0]
            pinyin_rows = db.execute(
                "SELECT COUNT(*) FROM pinyin_words"
            ).fetchone()[0]
            glyph_rows = db.execute(
                "SELECT COUNT(*) FROM glyph_words"
            ).fetchone()[0]
        self.assertEqual(pinyin_chars, 260)
        self.assertEqual(glyph_groups, 83)
        self.assertGreaterEqual(pinyin_rows, 900)
        self.assertGreaterEqual(glyph_rows, 500)

    def test_question_shape_and_single_error_options(self) -> None:
        for mode in ("pinyin", "glyph", "mixed"):
            session = self.start(mode, count=4, words=3)
            questions = self.stored_questions(session["id"])
            self.assertEqual(len(questions), 4)
            session_words = []
            for question in questions:
                self.assertEqual(len(question["options"]), 4)
                self.assertEqual(
                    [len(option["tokens"]) for option in question["options"]],
                    [3, 3, 3, 3],
                )
                self.assertEqual(
                    sum(option["is_correct"] for option in question["options"]), 1
                )
                for option in question["options"]:
                    bad_count = sum(token["bad"] for token in option["tokens"])
                    self.assertEqual(bad_count, 0 if option["is_correct"] else 1)
                words = [
                    token["correct_word"]
                    for option in question["options"]
                    for token in option["tokens"]
                ]
                self.assertEqual(len(words), len(set(words)))
                session_words.extend(words)
            self.assertEqual(len(session_words), len(set(session_words)))

    def test_wrong_answer_is_saved_and_two_correct_reviews_master_it(self) -> None:
        session = self.start("pinyin", count=1, words=2)
        questions = self.stored_questions(session["id"])
        correct_index = questions[0]["correct_index"]
        wrong_index = next(index for index in range(4) if index != correct_index)
        response = self.client.post(
            f"/api/session/{session['id']}/answer",
            json={"selected": wrong_index},
        )
        self.assertEqual(response.status_code, 200)
        feedback = response.get_json()["feedback"]
        self.assertFalse(feedback["correct"])
        self.assertEqual(len(feedback["explanations"]), 3)
        self.client.post(f"/api/session/{session['id']}/next", json={})

        with self.app.app_context():
            wrong = get_db().execute(
                "SELECT id, correct_streak FROM wrongs WHERE kind = 'pinyin'"
            ).fetchone()
        self.assertIsNotNone(wrong)

        for expected_streak in (1, 2):
            review = self.start("wrong_pinyin", count=1, words=2)
            review_questions = self.stored_questions(review["id"])
            self.assertEqual(len(review_questions), 1)
            answer = self.client.post(
                f"/api/session/{review['id']}/answer",
                json={"selected": review_questions[0]["correct_index"]},
            )
            self.assertTrue(answer.get_json()["feedback"]["correct"])
            self.client.post(f"/api/session/{review['id']}/next", json={})
            with self.app.app_context():
                row = get_db().execute(
                    "SELECT correct_streak, mastered FROM wrongs WHERE id = ?",
                    (wrong["id"],),
                ).fetchone()
            self.assertEqual(row["correct_streak"], expected_streak)
            self.assertEqual(row["mastered"], 1 if expected_streak == 2 else 0)

    def test_session_resume_and_summary(self) -> None:
        session = self.start("glyph", count=1, words=2)
        current = self.client.get("/api/session/current").get_json()["session"]
        self.assertEqual(current["id"], session["id"])
        question = self.stored_questions(session["id"])[0]
        self.client.post(
            f"/api/session/{session['id']}/answer",
            json={"selected": question["correct_index"]},
        )
        finished = self.client.post(
            f"/api/session/{session['id']}/next", json={}
        ).get_json()["session"]
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["summary"]["score"], 100)
        self.assertIsNone(self.client.get("/api/session/current").get_json()["session"])

    def test_exam_mode_selection_navigation_and_bulk_submit(self) -> None:
        response = self.client.post(
            "/api/session",
            json={
                "mode": "pinyin",
                "count": 2,
                "words_per_option": 2,
                "weeks": [],
                "delivery": "exam",
                "force": True,
            },
        )
        session = response.get_json()["session"]
        self.assertEqual(session["delivery"], "exam")
        self.assertEqual(len(session["questions"]), 2)
        self.assertEqual(session["selections"], {})

        selected = self.client.post(
            f"/api/session/{session['id']}/select",
            json={"index": 0, "selected": 0},
        ).get_json()["session"]
        self.assertEqual(selected["selections"]["0"], 0)
        moved = self.client.post(
            f"/api/session/{session['id']}/position",
            json={"index": 1},
        ).get_json()["session"]
        self.assertEqual(moved["current_index"], 1)
        self.client.post(
            f"/api/session/{session['id']}/select",
            json={"index": 1, "selected": 1},
        )
        completed = self.client.post(
            f"/api/session/{session['id']}/submit",
            json={"selections": {"0": 0, "1": 1}},
        ).get_json()["session"]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["summary"]["total"], 2)
        self.assertEqual(len(completed["summary"]["details"]), 2)

    def test_practice_check_does_not_double_count_on_finish(self) -> None:
        session = self.start("pinyin", count=1, words=2)
        with self.app.app_context():
            questions = self.stored_questions(session["id"])
            wrong_index = next(
                index
                for index in range(4)
                if index != questions[0]["correct_index"]
            )
        checked = self.client.post(
            f"/api/session/{session['id']}/check",
            json={"index": 0, "selected": wrong_index},
        ).get_json()["session"]
        self.assertFalse(checked["feedback"]["correct"])
        with self.app.app_context():
            wrong_count = get_db().execute(
                "SELECT SUM(wrong_count) FROM wrongs"
            ).fetchone()[0]
        self.assertGreaterEqual(wrong_count, 1)
        self.client.post(
            f"/api/session/{session['id']}/submit",
            json={"selections": {"0": wrong_index}},
        )
        with self.app.app_context():
            after_finish = get_db().execute(
                "SELECT SUM(wrong_count) FROM wrongs"
            ).fetchone()[0]
        self.assertEqual(after_finish, wrong_count)

    def test_bank_crud(self) -> None:
        created = self.client.post(
            "/api/bank",
            json={
                "kind": "pinyin",
                "char": "行",
                "reading": "háng",
                "word": "银行",
                "week": 3,
                "note": "自建测试",
            },
        )
        self.assertEqual(created.status_code, 201)
        item_id = created.get_json()["id"]
        listing = self.client.get(
            "/api/bank?kind=pinyin&q=银行&status=all"
        ).get_json()
        item = next(entry for entry in listing["items"] if entry["id"] == item_id)
        self.assertEqual(item["reading"], "háng")
        updated = self.client.put(
            f"/api/bank/pinyin/{item_id}",
            json={
                "kind": "pinyin",
                "char": "行",
                "reading": "xíng",
                "word": "银行",
                "week": 3,
                "note": "已修改",
            },
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(
            self.client.delete(f"/api/bank/pinyin/{item_id}").status_code, 200
        )

    def test_mobile_access_metadata(self) -> None:
        payload = self.client.get("/api/mobile-access").get_json()
        self.assertIn("addresses", payload)
        self.assertEqual(payload["desktop_url"], "http://127.0.0.1:5050")
        self.assertIsInstance(payload["port"], int)
        for address in payload["addresses"]:
            self.assertTrue(ipaddress.ip_address(urlparse(address).hostname).is_private)
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("手机快捷导航", page)
        self.assertIn("manifest.webmanifest", page)

    def test_android_landscape_assets(self) -> None:
        root = Path(__file__).resolve().parents[1]
        manifest = (root / "android-app" / "AndroidManifest.xml").read_text(
            encoding="utf-8"
        )
        css = (root / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn('android:screenOrientation="sensor"', manifest)
        self.assertIn("@media (orientation: landscape)", css)
        self.assertIn(".android-app .mobile-dock", css)


if __name__ == "__main__":
    unittest.main()
