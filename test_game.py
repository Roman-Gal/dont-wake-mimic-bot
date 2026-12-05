import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import APIError, process_callback, process_update
from bot_ui import render, SHORT_RULES
from build import build
from game import RISKS, REWARDS, Store, initial, snapshot, transition


class RulesTests(unittest.TestCase):
    def test_first_lock_is_safe(self):
        def must_not_roll(_):
            self.fail("The first lock must not roll")
        state = transition(initial(), "o:0", must_not_roll)
        self.assertEqual((state["step"], state["gold"], state["v"]), (1, 15, 1))
        self.assertEqual(snapshot(state)["risk"], 12)

    def test_bank_once_and_stale_retry(self):
        state = transition(initial(), "o:0")
        state = transition(state, "b:1")
        self.assertEqual((state["bank"], state["best"], state["rounds"]), (15, 15, 1))
        self.assertEqual(transition(state, "b:1"), state)
        self.assertEqual(transition(state, "o:2"), state)
        again = transition(state, "n:2")
        self.assertEqual((again["gold"], again["step"], again["bank"]), (0, 0, 15))

    def test_loss_keeps_previous_bank(self):
        state = transition(transition(initial(), "o:0"), "b:1")
        state = transition(state, "n:2")
        state = transition(state, "o:3")
        state = transition(state, "o:4", lambda _: 0)
        self.assertEqual((state["status"], state["gold"], state["bank"]), ("lost", 0, 15))
        self.assertEqual(state["rounds"], 2)

    def test_all_locks_auto_bank_and_replay_cannot_pay_twice(self):
        state = initial()
        for i in range(6):
            self.assertEqual(snapshot(state)["risk"], RISKS[i])
            self.assertEqual(snapshot(state)["reward"], REWARDS[i])
            state = transition(state, f"o:{i}", lambda _: 99)
        self.assertEqual((state["status"], state["bank"], state["best"]), ("cleared", 405, 405))
        self.assertEqual(transition(state, "b:6"), state)
        self.assertEqual(transition(state, "o:5"), state)
        self.assertEqual(snapshot(state)["reward"], 0)

    def test_probability_boundary(self):
        state = transition(initial(), "o:0")
        self.assertEqual(transition(state, "o:1", lambda _: 11)["status"], "lost")
        self.assertEqual(transition(state, "o:1", lambda _: 12)["status"], "playing")

    def test_invalid_moves_and_no_discard(self):
        self.assertEqual(transition(initial(), "n:0"), initial())
        self.assertEqual(transition(initial(), "b:0"), initial())
        for action in ("o", "cheat:0", "b:hello", "o:0:1", ""):
            with self.assertRaises(ValueError):
                transition(initial(), action)


class FakeTelegram:
    def __init__(self, fail_answer=False, edit_error=None, send_error=None):
        self.calls = []
        self.fail_answer = fail_answer
        self.edit_error = edit_error
        self.send_error = send_error

    def call(self, method, data=None):
        self.calls.append((method, data))
        if self.fail_answer and method == "answerCallbackQuery":
            raise APIError("Simulated expired response")
        if method == "editMessageText" and self.edit_error:
            raise APIError(self.edit_error)
        if method == "sendMessage":
            if self.send_error:
                raise APIError(self.send_error)
            return {"message_id": 44}
        if "widget" in method.lower():
            raise AssertionError("The native bot must not use widget methods")
        return True


class StorageAndBotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "game.sqlite3"
        self.store = Store(self.path)
        self.store.ensure("tg:7:44", 7)

    def tearDown(self):
        self.temp.cleanup()

    def query(self, action, owner=7):
        return dict(id="query-1", message={"chat": {"id": 7, "type": "private"}, "message_id": 44},
                    **{"from": {"id": owner}}, data="m:" + action)

    def test_reopen_persists_state(self):
        state = self.store.act("tg:7:44", 7, "o:0")
        self.assertEqual(Store(self.path).act("tg:7:44", 7, "s"), state)

    def test_concurrent_taps_only_advance_once(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            states = list(pool.map(lambda _: self.store.act("tg:7:44", 7, "o:0"), range(2)))
        self.assertEqual(states[0], states[1])
        self.assertEqual(states[0]["gold"], 15)

    def test_owner_cannot_be_replaced(self):
        with self.assertRaises(PermissionError):
            self.store.ensure("tg:7:44", 8)
        with self.assertRaises(PermissionError):
            self.store.act("tg:7:44", 8, "o:0")

    def test_callback_answers_and_edits_the_same_message(self):
        api = FakeTelegram()
        process_callback(api, self.store, self.query("o:0"))
        self.assertEqual([call[0] for call in api.calls], ["answerCallbackQuery", "editMessageText"])
        edited = api.calls[1][1]
        self.assertEqual((edited["chat_id"], edited["message_id"]), (7, 44))
        self.assertIn("У руках: <b>15</b>", edited["text"])
        self.assertIn("12%", edited["text"])
        buttons = [b for row in edited["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("m:o:1", [b["callback_data"] for b in buttons])
        self.assertIn("m:b:1", [b["callback_data"] for b in buttons])

    def test_failed_answer_cannot_reroll(self):
        api = FakeTelegram(fail_answer=True)
        process_callback(api, self.store, self.query("o:0"))
        process_callback(api, self.store, self.query("o:0"))
        self.assertEqual(self.store.act("tg:7:44", 7, "s")["gold"], 15)

    def test_failed_edit_recovered_without_rerolling(self):
        api = FakeTelegram(edit_error="editMessageText: connection failed")
        process_callback(api, self.store, self.query("o:0"))
        good_api = FakeTelegram()
        process_callback(good_api, self.store, self.query("o:0"))
        self.assertEqual(self.store.act("tg:7:44", 7, "s")["gold"], 15)
        self.assertIn("У руках: <b>15</b>", good_api.calls[-1][1]["text"])

    def test_forged_query_rejected(self):
        api = FakeTelegram()
        process_callback(api, self.store, self.query("o:0", owner=8))
        self.assertEqual(len(api.calls), 1)
        self.assertTrue(api.calls[0][1]["show_alert"])
        self.assertEqual(self.store.act("tg:7:44", 7, "s")["v"], 0)

    def test_start_and_play_create_native_cards_and_registered_games(self):
        api = FakeTelegram()
        for command in ("/start", "/play"):
            process_update(api, self.store, {
                "message": {"text": command, "chat": {"id": 9, "type": "private"}, "from": {"id": 9}}
            })
        self.assertEqual([call[0] for call in api.calls], ["sendMessage", "sendMessage"])
        self.assertIn("inline_keyboard", api.calls[0][1]["reply_markup"])
        self.assertEqual(self.store.act("tg:9:44", 9, "o:0")["gold"], 15)
        self.assertEqual(self.store.get_meta("last_card:9"), "44")

    def test_malformed_and_inline_callbacks_rejected(self):
        for action in ("o:-1", "o:1:2", "evil", "o:" + "1" * 65):
            api = FakeTelegram()
            process_callback(api, self.store, self.query(action))
            self.assertTrue(api.calls[0][1]["show_alert"])
            self.assertEqual(len(api.calls), 1)
        api = FakeTelegram()
        query = self.query("o:0")
        del query["message"]
        query["inline_message_id"] = "inline-id"
        process_callback(api, self.store, query)
        self.assertTrue(api.calls[0][1]["show_alert"])

    def test_help_and_refresh_do_not_advance(self):
        api = FakeTelegram()
        process_update(api, self.store, {"callback_query": self.query("h")})
        self.assertTrue(api.calls[-1][1]["show_alert"])
        self.assertLessEqual(len(api.calls[-1][1]["text"]), 200)
        self.assertEqual(self.store.act("tg:7:44", 7, "s")["v"], 0)
        process_callback(api, self.store, self.query("s"))
        self.assertEqual(self.store.act("tg:7:44", 7, "s")["v"], 0)

    def test_missing_game_does_not_create_new_session_from_callback(self):
        api = FakeTelegram()
        query = self.query("o:0")
        query["message"]["message_id"] = 999
        process_callback(api, self.store, query)
        self.assertTrue(api.calls[0][1]["show_alert"])
        with self.assertRaises(PermissionError):
            self.store.act("tg:7:999", 7, "s")

    def test_send_failure_does_not_create_a_game(self):
        api = FakeTelegram(send_error="sendMessage: connection failed")
        with self.assertRaises(APIError):
            process_update(api, self.store, {
                "message": {"text": "/start", "chat": {"id": 9, "type": "private"}, "from": {"id": 9}}
            })
        with self.assertRaises(PermissionError):
            self.store.act("tg:9:44", 9, "s")

    def test_banked_card_has_next_chest_and_keeps_bank(self):
        self.store.act("tg:7:44", 7, "o:0")
        api = FakeTelegram()
        process_callback(api, self.store, self.query("b:1"))
        self.assertIn("Сховище: <b>15</b>", api.calls[-1][1]["text"])
        rows = api.calls[-1][1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(rows[0][0]["callback_data"], "m:n:2")
        process_callback(api, self.store, self.query("n:2"))
        self.assertEqual(self.store.act("tg:7:44", 7, "s")["bank"], 15)

    def test_render_escapes_text_and_uses_valid_callback_lengths(self):
        state = snapshot(initial())
        state["note"] = "<script> & text"
        card = render(state)
        self.assertIn("&lt;script&gt; &amp; text", card["text"])
        for row in card["reply_markup"]["inline_keyboard"]:
            for b in row:
                self.assertLessEqual(len(b["callback_data"].encode()), 64)
        self.assertLessEqual(len(SHORT_RULES), 200)


class PayloadTests(unittest.TestCase):
    def test_widget_is_single_file_and_under_both_limits(self):
        html, raw, packed = build()
        self.assertLessEqual(raw, 32768)
        self.assertLessEqual(packed, 4096)
        for forbidden in ("fetch(", "XMLHttpRequest", "<iframe", "<script src", "<link", "<input", "/*SCRIPT*/", "/*STYLE*/"):
            self.assertNotIn(forbidden, html)
        self.assertIn("tg.request(action)", html)


if __name__ == "__main__":
    unittest.main()
