#!/usr/bin/env python3
"""Reproduce the transcription comparison offline. No mic, no hud-say, no live listener.

Usage (uses the local MAGI voice runtime; models must already be cached):
  ~/.local/share/hud-listen/venv/bin/python tests/agent/voice_transcription_eval.py
  ~/.local/share/hud-listen/venv/bin/python tests/agent/voice_transcription_eval.py --check

Piper synthesises known English phrases to WAV files in a temp dir (never plays
them). Each phrase is resampled to 16 kHz and bandlimited to 300-3400 Hz with a
little noise to mimic an HSP/HFP earbud mic. Four decode configs are compared
against the known text with word error rate. `--check` asserts that the proposed
English-transcribe path beats the current base/translate path.
"""
import argparse
import hashlib
import os
import pathlib
import subprocess
import tempfile
import wave

os.environ.setdefault("HF_HUB_OFFLINE", "1")
import numpy as np
from faster_whisper import WhisperModel

HOME = pathlib.Path.home()
VENV = pathlib.Path(os.environ.get("MAGI_VOICE_VENV", HOME / ".local/share/hud-listen/venv"))
VOICE = pathlib.Path(os.environ.get("MAGI_VOICE_MODEL", HOME / ".local/share/hud-listen/voices/en_US-hfc_female-medium.onnx"))
PHRASES = [
    "Okay, am I clear right now?",
    "The voice input is finally built and so we can move on.",
    "See if you can change your voice.",
    "Let me know when you do it, I will see.",
]


def synth(text, out):
    # noise 0 makes Piper deterministic, so hashes and WER are reproducible
    subprocess.run([str(VENV / "bin/piper"), "-m", str(VOICE), "-f", str(out),
                    "--noise-scale", "0", "--noise-w-scale", "0"],
                   input=text, text=True, check=True, capture_output=True)
    with wave.open(str(out), "rb") as w:
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        return raw, w.getframerate()


def resample(x, sr, target=16000):
    if sr == target:
        return x
    n = int(len(x) * target / sr)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def narrowband(x, sr=16000, noise=0.012):
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / sr)
    spec[(freqs < 300) | (freqs > 3400)] = 0
    y = np.fft.irfft(spec, len(x))
    y = y / max(1e-6, np.max(np.abs(y))) * 0.8
    return (y + np.random.default_rng(7).normal(0, noise, len(y))).astype(np.float32)


def decode(model, audio, **kw):
    segments, _ = model.transcribe(audio, condition_on_previous_text=False, **kw)
    kept = [s.text.strip() for s in segments if s.no_speech_prob < 0.5 and s.avg_logprob > -1.0]
    return " ".join(kept).strip()


def wer(ref, hyp):
    r, h = ref.lower().split(), hyp.lower().split()
    d = [[0] * (len(h) + 1) for _ in range(len(r) + 1)]
    for i in range(len(r) + 1):
        d[i][0] = i
    for j in range(len(h) + 1):
        d[0][j] = j
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1,
                          d[i - 1][j - 1] + (r[i - 1] != h[j - 1]))
    return d[len(r)][len(h)], len(r)


CONFIGS = {
    "current_transcript_base.en_beam2": ("base.en", dict(language="en", beam_size=2, vad_filter=False, no_speech_threshold=0.5, log_prob_threshold=-1.0)),
    "current_typed_base_translate_beam2": ("base", dict(task="translate", beam_size=2, vad_filter=False, no_speech_threshold=0.5, log_prob_threshold=-1.0)),
    "proposed_typed_base.en_beam5_vad": ("base.en", dict(language="en", beam_size=5, vad_filter=True, no_speech_threshold=0.6, log_prob_threshold=-1.5)),
    "proposed_translate_base_beam5_vad": ("base", dict(task="translate", beam_size=5, vad_filter=True, no_speech_threshold=0.6, log_prob_threshold=-1.5)),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="assert the proposed path beats the current path")
    args = ap.parse_args()
    models = {name: WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4)
              for name in {m for m, _ in CONFIGS.values()}}
    totals = {name: [0, 0] for name in CONFIGS}
    with tempfile.TemporaryDirectory() as td:
        for i, phrase in enumerate(PHRASES):
            wav = pathlib.Path(td) / f"p{i}.wav"
            raw, sr = synth(phrase, wav)
            digest = hashlib.sha256(wav.read_bytes()).hexdigest()[:16]
            print(f"FIXTURE p{i}.wav sha256:{digest}  {phrase}", flush=True)
            audio = narrowband(resample(raw, sr))
            for name, (mk, kw) in CONFIGS.items():
                text = decode(models[mk], audio, **kw)
                err, n = wer(phrase, text)
                totals[name][0] += err
                totals[name][1] += n
                print(f"{name:38} {err:2}/{n:2}  {text}", flush=True)
            print("-" * 90, flush=True)
    for name, (err, n) in totals.items():
        print(f"TOTAL {name:38} {err}/{n} = {100 * err / n:.1f}% WER")
    if args.check:
        old = totals["current_typed_base_translate_beam2"][0]
        new = totals["proposed_typed_base.en_beam5_vad"][0]
        assert new < old, f"proposed ({new}) did not beat current ({old})"
        print("CHECK PASSED")


if __name__ == "__main__":
    main()
