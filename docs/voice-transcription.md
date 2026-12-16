# Local voice transcription accuracy: findings and fix

Date: 2026-12-15. Branch: `ws/voice-transcription`.

## Hard boundary held

No live listener was re-armed, no voice paused flag was lifted, no voice timer was
enabled, no audio device or PulseAudio source was changed, `hud-say` was not
unmuted and nothing was spoken. Investigation read logs, transcripts and config
files only. The eval synthesises speech to WAV files in a temp directory and
never plays them. All code changes are in this worktree. The owner must re-arm
the voice stack manually later, after reviewing this change.

## The two paths that produced the owner's examples

The live hybrid listener is `~/.local/share/hud-listen/listen.py`, a symlink to
`~/Desktop/notes/orchestrator/system/voice/listen.py`. It runs two different
decoders on the same audio:

| Path | Code | Model | Task | Output |
| --- | --- | --- | --- | --- |
| transcript | `system/voice/listen.py:128-133` (`english`) | `EN_MODEL=base.en` (`:43`) | `transcribe` with `language="en"` | the `heard [en p]` log line and the JSONL transcript |
| typed to orchestrator | `system/voice/listen.py:108-117` (`talk_text`), called at `:258`, delivered at `:261` | `TALK_MODEL` (`:47`) | `task="translate"` | the `typed to orchestrator:` log line |

The owner's examples are pairs of those two outputs for the same utterance,
read from `~/.local/share/hud-listen/heard.log`:

| heard.log line | transcript (base.en) | typed (base + translate) |
| --- | --- | --- |
| `:46188-46189` | `en 0.51` "Okay, I'm I clear right now." | "Okay, I might clear it right now." |
| `:46211-46212` | `en 0.79` "The voicing protest final will come through." | "The voice input is finally built and so..." |

`~/.local/state/voice/transcripts/2026-12-15.jsonl` carries the same `lid_p`
values (0.51 and 0.79). Translate rewrites English into a plausible sentence
instead of transcribing the words that were said. That is the direct cause of
the wrong words the owner saw.

## Concrete causes, with file:line

1. **Translate is forced on English speech.** `system/voice/listen.py:113` sets
   `task="translate"` unconditionally in `talk_text`. Whisper's translate task
   is trained to turn non-English speech into English; on English input,
   especially over a bandlimited mic, it rewrites words rather than copying
   them. The two log pairs above show the rewrite.

2. **The talk model was downgraded.** `system/voice/listen.py:47` documents
   `HUD_TALK_MODEL` default `small` (multilingual, chosen by the owner on 16
   Nov). The live drop-in
   `~/.config/systemd/user/hud-listen.service.d/voice-on.conf:5` overrides it
   to `base`. `heard.log:46160` records the switch from `talk=small` to
   `talk=base` at 22:46:21. `base` is markedly weaker than `small` at
   translation and at disambiguating bandlimited speech.

3. **Decoding settings are too strict for a telephony mic.** Both decoders use
   `beam_size=2`, `vad_filter=False`, `no_speech_threshold=0.5` and
   `log_prob_threshold=-1.0` (`:113-115`, `:130-132`). The comment at `:61-62`
   says beam 2 was the best speed/accuracy trade-off, but it predates the CMF
   Buds Pro 2 HSP/HFP test. The HSP/HFP profile passes roughly 300-3400 Hz,
   so segment log-probs are worse and the `-1.0` filter drops real words.
   With `vad_filter=False`, intra-utterance noise is fed to the decoder too.
   The external Silero VAD at `:165-180` segments the transcript path, but
   `talk_text` has no internal VAD.

4. **Language ID fallback is fragile.** `LID_MODEL=base` (`:48`) with
   `EN_MIN_P=0.5` (`:59`) sends English below 0.5 to IndicConformer at
   `:146-148`. In `heard.log:46204-46205`, a 0.34-confidence piece produced
   Devanagari in the transcript and a loose English translation when typed.
   This is secondary here: `talk_text` never calls `language()`, so the typed
   path is affected only by the model and task choice. It is worth revisiting
   separately.

The repo listener `agent/lib/listen.py:63-70` (old) had the same beam 2, no VAD
and -1.0 threshold settings, so it had the same bandlimited-word-loss problem
even though it did not use the translate task.

## Fix implemented here

`agent/lib/voice_decode.py` holds the decoding policy as pure data and pure
functions, no model loading and no audio access:

- `ENGLISH`: `base.en`, `task="transcribe"`, `language="en"`, `beam_size=5`,
  `vad_filter=True`, `no_speech_threshold=0.6`, `log_prob_threshold=-1.5`.
- `TRANSLATE`: `small`, `task="translate"`, language auto.
- `typed_config(lang, p)` returns `ENGLISH` for confident English (`en` with
  `p >= 0.5`), `TRANSLATE` for Hindi, Urdu, `hi?` or unsure English.
- `segment_kept()` applies the tolerant thresholds.

`agent/lib/listen.py:22` imports the policy and `:65-76` uses it in
`transcribe`. Word-level change in `transcribe`:

```diff
-        audio, language="en", beam_size=2, vad_filter=False, condition_on_previous_text=False,
-        no_speech_threshold=0.5, log_prob_threshold=-1.0,
+        audio, condition_on_previous_text=False, **ENGLISH.kwargs()
-    kept = [s.text.strip() for s in segments if s.no_speech_prob < 0.5 and s.avg_logprob > -1.0]
+    kept = [s.text.strip() for s in segments if segment_kept(s.no_speech_prob, s.avg_logprob, cfg)]
```

The live hybrid listener is **not** modified. When the owner authorises
deployment, the equivalent production change is to import `typed_config` and
`ENGLISH`, pass `lang` and `p` from `worker` into `talk_text`, and select
`self.en` with `ENGLISH.kwargs()` for confident English while leaving
`self.talk` + translate for Hindi and unsure language. The
`HUD_TALK_MODEL=base` drop-in should be removed so the documented `small`
default returns. This is a proposal only, not applied.

## Reproducible before/after fixture

`tests/agent/voice_transcription_eval.py` synthesises four known English
phrases with the cached Piper en_US voice, with `--noise-scale 0` and
`--noise-w-scale 0` for deterministic output, resamples to 16 kHz, applies a
300-3400 Hz bandpass plus seeded noise to mimic an HSP/HFP earbud mic, and runs
four decode configs. Run with the local voice runtime:

```sh
~/.local/share/hud-listen/venv/bin/python tests/agent/voice_transcription_eval.py --check
```

SHA-256 prefixes of the generated WAV fixtures:

| Fixture | sha256 prefix | Text |
| --- | --- | --- |
| `p0.wav` | `9d43a133e2201cd0` | Okay, am I clear right now? |
| `p1.wav` | `5b3b44cbc5e4210e` | The voice input is finally built and so we can move on. |
| `p2.wav` | `1c65e1790ecadee8` | See if you can change your voice. |
| `p3.wav` | `484d65a69f0e501a` | Let me know when you do it, I will see. |

Word error rates over the 35 words, two consecutive runs gave identical
numbers:

| Config | WER |
| --- | --- |
| Current transcript, `base.en`, beam 2, no VAD | 0/35 (0.0%) |
| Current typed, `base` + translate, beam 2, no VAD | 5/35 (14.3%) |
| Proposed typed, `base.en` transcribe, beam 5, VAD | 0/35 (0.0%) |
| Translate kept, `base` + translate, beam 5, VAD | 4/35 (11.4%) |

The last row matters: beam and VAD alone cut 5 to 4 errors, while switching
confident English to the transcribe model cuts all 5. Example corrections from
the deterministic run: "built until we can move on" becomes "built and so we
can move on"; "Hey, if you can change your voice" becomes "See if you can
change your voice".

## Tradeoff and limits, stated plainly

- Translate is not uniformly wrong. `heard.log:46196-46197` shows it turned
  "CCL denying you" into "ACL denying you", a useful correction. This change
  deliberately gives up that kind of rewrite for confident English in exchange
  for word fidelity, which is what the owner asked for.
- English is fixed; Hindi is not fixed by this PR. `typed_config` still returns
  `TRANSLATE` for `hi`, `hi?` and `ur`, so Hindi and Hinglish typed text still
  goes through the multilingual translate model. Its quality is still limited
  by `HUD_TALK_MODEL=base` in the live drop-in and by `LID_MODEL=base` with
  `EN_MIN_P=0.5`. A Hindi utterance misidentified as confident English would
  be sent to `base.en` and could produce weak or empty text. That is a residual
  risk, not a claim that this PR solves Hindi transcription.
- Translate-only with beam 5 and VAD scored 4/35 (11.4%). Beam and VAD alone
  are a partial improvement; the model and task choice is the dominant factor.
- The fixture set is four English phrases only. No Hindi or Hinglish audio was
  synthesised, so there is no before/after number for the non-English typed
  path. A Hindi fixture should be added before touching that path further.
- Restoring the documented `HUD_TALK_MODEL=small` default is recommended for
  the Hindi path, but is a separate production change and is not applied here.

## Code hashes

| File | sha256 |
| --- | --- |
| `agent/lib/listen.py` before (`git show HEAD:...`) | `6219dfad87095ce281cb40f74f6de29d0205bffff2172640434ee838ef41b465` |
| `agent/lib/listen.py` after | `03f8f61c2cb3957bc2b397f5f24e5cdac431102b6a43c3f926e962d73fff7d10` |
| `agent/lib/voice_decode.py` | `dd3f245f391c1a8c5e309eb4704b919b60fcea984efe23432d25769d4796ccc6` |
| `tests/agent/voice_transcription_eval.py` | `521167bbb71337e44ca7a7dfd921bb553311cb9a6d032d8d5f3caea94c17144a` |
| `tests/agent/test_voice_transcription.py` | `3c7c3d4fa4866f5146b49c763add0b676854850fc23ab05bb81cab4bf94cfbb1` |
| `tests/agent/voice_transcription_evidence.json` | `44882a9e1b666c40c23f9f937b67aefa68c740628296034db130af5aa4b6dfdd` |

## Tests

```sh
python3 -m unittest discover -s tests/agent -p 'test_voice_transcription.py' -v
# Ran 9 tests ... OK
```

The tests cover English routing, Hindi/Urdu routing, the language-ID threshold,
the tuned kwargs, the confidence filter, the three real logged pairs, and that
`agent/lib/listen.py:65-76` actually calls `transcribe` with the new policy
(using a fake model, so no model loading or audio).

## Deployment note

This PR changes repository code only. Nothing live was re-armed or unpaused.
The owner must review, merge, deploy and re-arm voice manually. Re-check the
typed text against a real earbud mic before trusting it again.
