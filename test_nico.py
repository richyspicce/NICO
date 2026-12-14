"""Run:  python -m pytest test_nico.py   (works without internet or a microphone)"""
import os
import tempfile

os.environ.setdefault("NICO_HOME", tempfile.mkdtemp(prefix="nico_test_"))

import database
import local_brain
from groq_client import build_messages
from config import SIMPLE_NUM_PREDICT, COMPLEX_NUM_PREDICT


def test_profile_answers_locally():
    assert "Richard Otieno Obiero" in local_brain.handle("what is my name")
    assert "Maseno School" in local_brain.handle("which school do I go to")


def test_memory_round_trip():
    assert "remember" in local_brain.handle("remember that my favourite team is Arsenal").lower()
    assert "Arsenal" in local_brain.handle("what do you remember about my team")
    assert database.search_knowledge("which team do I support")  # reaches the AI prompt too
    assert "Forgotten" in local_brain.handle("forget my favourite team")
    assert "Arsenal" not in " ".join(database.list_facts())


def test_unknown_goes_to_ai():
    assert local_brain.handle("explain how photosynthesis works") is None


def test_prompt_sizes():
    _, simple = build_messages([], "hello")
    _, complex_ = build_messages([], "Explain the difference between sync and async")
    assert simple == SIMPLE_NUM_PREDICT and complex_ == COMPLEX_NUM_PREDICT


def test_tool_labels_never_reach_the_user():
    import assistant
    leaked = "NOT DONE YET. This needs the user's permission first. Ask them this, in your own words: Shall I close chrome? Then wait."
    assert assistant.clean_reply(leaked) == "Shall I close chrome?"


def test_tool_selection_is_small_and_relevant():
    import pc_tools
    names = [t["function"]["name"] for t in pc_tools.select_tools("show me a picture of lions")]
    assert "show_image" in names and len(names) <= 16
    assert "close_app" in [t["function"]["name"] for t in pc_tools.select_tools("close chrome")]


def test_picture_commands_reach_the_hud(monkeypatch):
    import hud
    monkeypatch.setattr(hud, "show", lambda q: f"showing {q}")
    assert local_brain.handle("show me pictures of lions") == "showing lions"
    assert "Cleared" in local_brain.handle("hide the picture")
