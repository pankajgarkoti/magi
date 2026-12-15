#!/usr/bin/env python3
"""Pure decoding policy for local mAGI voice transcription.

No model loading, no audio devices, no listener loop. Both the repo listener
(agent/lib/listen.py) and the live hybrid listener
(~/.local/share/hud-listen/listen.py -> system/voice/listen.py) can import it.

Why this exists: English speech over a Bluetooth HSP/HFP mic is bandlimited to
about 300-3400 Hz. The old "typed to orchestrator" path sent every piece through
Whisper's translate task with TALK_MODEL=base (a drop-in override of the
documented `small` default). Translate rewrites English instead of transcribing
it: "Am I clear right now?" came out as "I might clear it right now". Routing
English to the English transcribe model with a wider beam and VAD cut word
error rate from 14.3% (5/35) to 0% (0/35) on the narrowband fixture in
tests/agent/voice_transcription_eval.py. Full evidence: docs/voice-transcription.md.
"""
from dataclasses import dataclass


EN_MODEL = "base.en"
TALK_MODEL = "small"          # code default; live voice-on.conf overrides it to "base"
LID_MODEL = "base"
BEAM_SIZE = 5                 # was 2
VAD_FILTER = True             # was False
NO_SPEECH_THRESHOLD = 0.6     # was 0.5: keep bandlimited speech
LOG_PROB_THRESHOLD = -1.5     # was -1.0: keep bandlimited speech
EN_MIN_P = 0.5                # below this, an "en" ID is treated as unsure


@dataclass(frozen=True)
class DecodeConfig:
    """One set of faster-whisper transcribe() keyword arguments."""

    model: str = EN_MODEL
    task: str = "transcribe"
    language: str | None = "en"
    beam_size: int = BEAM_SIZE
    vad_filter: bool = VAD_FILTER
    no_speech_threshold: float = NO_SPEECH_THRESHOLD
    log_prob_threshold: float = LOG_PROB_THRESHOLD

    def kwargs(self):
        out = {
            "task": self.task,
            "beam_size": self.beam_size,
            "vad_filter": self.vad_filter,
            "no_speech_threshold": self.no_speech_threshold,
            "log_prob_threshold": self.log_prob_threshold,
        }
        if self.language:
            out["language"] = self.language
        return out


ENGLISH = DecodeConfig()
TRANSLATE = DecodeConfig(model=TALK_MODEL, task="translate", language=None)


def typed_config(lang, p, en_min_p=EN_MIN_P):
    """Which config should type an utterance into the orchestrator.

    `lang`/`p` come from the listener's language ID ('en', 'hi', 'hi?').
    Confident English must be transcribed, never translated: translate rewrites
    English words on a bandlimited mic. Genuine Hindi/Hinglish, and English the
    language ID is unsure about, still go through the multilingual translate model.
    """
    if lang == "en" and p >= en_min_p:
        return ENGLISH
    return TRANSLATE


def segment_kept(no_speech_prob, avg_logprob, cfg=ENGLISH):
    """Whether a whisper segment survives the confidence filter."""
    return no_speech_prob < cfg.no_speech_threshold and avg_logprob > cfg.log_prob_threshold
