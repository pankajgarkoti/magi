#!/usr/bin/env python3
"""No-model regression tests for the voice decoding policy.

Run: python3 -m unittest discover -s tests/agent -p 'test_voice_transcription.py'
"""
import importlib.util
import json
import os
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
LIB = HERE.parents[1] / "agent" / "lib"
sys.path.insert(0, str(LIB))
import voice_decode as vd

EVIDENCE = json.loads((HERE / "voice_transcription_evidence.json").read_text())


class FakeSegment:
    def __init__(self, text, no_speech_prob=0.0, avg_logprob=-0.2):
        self.text = text
        self.no_speech_prob = no_speech_prob
        self.avg_logprob = avg_logprob


class TestDecodePolicy(unittest.TestCase):
    def test_confident_english_uses_english_transcribe(self):
        cfg = vd.typed_config("en", 0.79)
        self.assertIs(cfg, vd.ENGLISH)
        self.assertEqual(cfg.model, "base.en")
        self.assertEqual(cfg.task, "transcribe")
        self.assertEqual(cfg.language, "en")

    def test_low_confidence_english_uses_translate(self):
        cfg = vd.typed_config("en", 0.25)
        self.assertIs(cfg, vd.TRANSLATE)
        self.assertEqual(cfg.model, "small")
        self.assertEqual(cfg.task, "translate")

    def test_hindi_and_urdu_use_translate(self):
        for lang in ("hi", "hi?", "ur"):
            with self.subTest(lang=lang):
                self.assertIs(vd.typed_config(lang, 0.8), vd.TRANSLATE)

    def test_language_id_threshold(self):
        self.assertIs(vd.typed_config("en", 0.5), vd.ENGLISH)
        self.assertIs(vd.typed_config("en", 0.49), vd.TRANSLATE)
        self.assertIs(vd.typed_config("en", 0.51, en_min_p=0.6), vd.TRANSLATE)

    def test_english_kwargs_are_tuned_for_bandlimited_audio(self):
        kw = vd.ENGLISH.kwargs()
        self.assertEqual(kw["beam_size"], 5)
        self.assertTrue(kw["vad_filter"])
        self.assertEqual(kw["no_speech_threshold"], 0.6)
        self.assertEqual(kw["log_prob_threshold"], -1.5)
        self.assertEqual(kw["language"], "en")
        self.assertEqual(kw["task"], "transcribe")

    def test_segment_filter_keeps_words_old_filter_dropped(self):
        self.assertTrue(vd.segment_kept(0.49, -0.9))
        self.assertTrue(vd.segment_kept(0.55, -1.2))
        self.assertFalse(vd.segment_kept(0.7, -0.2))
        self.assertFalse(vd.segment_kept(0.1, -1.6))

    def test_real_logged_pairs_route_to_english(self):
        for pair in EVIDENCE["pairs"]:
            with self.subTest(ts=pair["ts"]):
                cfg = vd.typed_config(pair["lang"], pair["p"])
                self.assertIs(cfg, vd.ENGLISH)
                self.assertNotEqual(
                    pair["heard"].lower().strip(" .,!?"),
                    pair["typed"].lower().strip(" .,!?"),
                )

    def test_narrowband_fixture_wer_improves(self):
        wer = EVIDENCE["narrowband_fixture_wer"]
        old = wer["current_typed_base_translate_beam2"]
        new = wer["proposed_typed_base_en_transcribe_beam5_vad"]
        same_model = wer["proposed_translate_base_beam5_vad"]
        self.assertGreater(old["errors"], new["errors"])
        self.assertGreater(same_model["errors"], new["errors"])


class TestRepoListener(unittest.TestCase):
    def test_transcribe_uses_policy(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")
        os.environ["HUD_SOURCE"] = "test-source"  # avoid pactl at import time
        spec = importlib.util.spec_from_file_location("magi_listen_under_test", LIB / "listen.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        seen = {}

        class FakeModel:
            def transcribe(self, audio, **kwargs):
                seen.update(kwargs)
                return ([FakeSegment("Am I clear right now?")], None)

        pcm = np.zeros(16000, dtype=np.int16).tobytes()
        self.assertEqual(mod.transcribe(FakeModel(), pcm), "Am I clear right now?")
        self.assertEqual(seen["beam_size"], 5)
        self.assertTrue(seen["vad_filter"])
        self.assertEqual(seen["language"], "en")
        self.assertFalse(seen["condition_on_previous_text"])


if __name__ == "__main__":
    unittest.main()
