# Third-party notices

JARVIS adapts a small number of ideas and code paths from open-source projects.
This file records attribution and licenses. It is informational, not legal
advice; verify the upstream license texts before distributing binaries or
models.

## PersonalJarvis

- Project: https://github.com/PersonalJarvis/PersonalJarvis (audited fork:
  https://github.com/tbckdev/PersonalJarvis, commit `bfc177a`, v3.1.1)
- License: Apache License 2.0 (releases up to 1.6.0 remain MIT)
- Copyright 2026 Ruben Lütke and contributors
- Adapted in JARVIS:
  - `jarvis/voice/vad.py`: torch-free Silero VAD ONNX wrapper, including the
    context/state handling and generic state-shape support.
  - `jarvis/voice/vosk_wake.py`: Vosk grammar + free-decode wake design,
    simplified for the single Spanish wake word and VAD-segmented audio.
  - `jarvis/voice/wake.py`: hybrid wake selection influenced by its provider
    architecture.
- These files are modified from the upstream design and do not use the
  PersonalJarvis name, logo, mascot, UI, or visual identity.
- Full Apache-2.0 license: `LICENSE` in this repository.
- Upstream NOTICE: https://github.com/PersonalJarvis/PersonalJarvis/blob/main/NOTICE

## Silero VAD

- Project: https://github.com/snakers4/silero-vad
- Model license: MIT
- The ONNX model is used locally through ONNX Runtime; no audio leaves the
  machine. The model file is `models/vad/silero_vad.onnx` after setup.

## Vosk

- Project: https://alphacephei.com/vosk/
- License: Apache License 2.0
- Spanish small model: `vosk-model-small-es-0.42` (Apache-2.0), downloaded by
  `python -m jarvis setup-models` into `models/vosk/`.
- The model is used for the always-on grammar wake detector and a short
  free-decode confirmation. No audio is persisted.

## openWakeWord

- Project: https://github.com/dscripka/openWakeWord
- The optional fast wake path uses `hey_jarvis_v0.1` and the bundled feature
  models. Disabled by default in JARVIS; Vosk is the primary exact wake engine.
- Check the upstream license/NOTICE before redistribution.

## Speech and model stack

| Component | License / notice |
| --- | --- |
| faster-whisper | MIT; see upstream |
| CTranslate2 | MIT; see upstream |
| ONNX Runtime | MIT; see upstream |
| Piper TTS | Check the installed `piper-tts`/`piper1-gpl` license and each voice license before distribution |
| Piper voice `es_ES-davefx-medium` | See https://huggingface.co/rhasspy/piper-voices |
| Windows Media OCR / WGC / UIA | Windows OS APIs |
| LM Studio | Proprietary application; local use under its terms |
| OpenCode | See upstream license and provider terms |

## Agent skills (development tooling)

These skills are instruction files for AI coding agents. The JARVIS service
does not load them at runtime and they are not shipped as executable features of
the assistant. They live in `.opencode/skills/` and keep their upstream
licenses and notices.

| Skill(s) | Upstream | License | Local notice |
| --- | --- | --- | --- |
| `impeccable` | https://github.com/pbakaus/impeccable | Apache-2.0 | `skills/impeccable/LICENSE`, `skills/impeccable/NOTICE.md` |
| `frontend-design` | https://github.com/anthropics/skills | Apache-2.0 | `skills/frontend-design/LICENSE.txt` |
| `animate`, `review-animations`, `improve-animations`, `find-animation-opportunities`, `choreograph`, `animation-performance`, `animation-vocabulary`, `emil-design-eng`, `learn-taste` | https://github.com/emilkowalski/skills | MIT | `skills/emil-skills-LICENSE.txt` |
| `motion-design` | https://github.com/LottieFiles/motion-design-skill | MIT | `skills/motion-design-LICENSE.txt` |
| `lighting`, `indirect-lighting`, `glass`, `metal`, `material-composition`, `tsl-materials`, `procedural-geometry`, `threejs-director` | https://github.com/wolffe/three.js-skills | MIT | `skills/threejs-skills-LICENSE.txt` |
| `composition-patterns`, `react-best-practices`, `web-design-guidelines` | Vercel agent skills | MIT per upstream frontmatter | see upstream |

Notes:

- The requested `emil-design` skill exists upstream as `emil-design-eng`; it was
  installed once under its real name, without duplicates.
- `review-animations` includes the Claude-specific field
  `disable-model-invocation: true`. OpenCode ignores unknown frontmatter and
  lists the skill; invoke it explicitly when needed.
- The Three.js skills target Three.js 0.187 / WebGPU / TSL. They are reference
  guidance only: no `three` package, WebGPU runtime or new npm dependency was
  added to JARVIS.
- `design-taste-frontend` and `ui-ux-pro-max` were already present in the
  project before this audit; they were preserved unchanged. Check their upstream
  terms if they are redistributed.
- Impeccable's optional `scripts/impeccable.cmd` launcher downloads its engine
  binary on first use. The skill text itself is usable without that binary; no
  engine binary was installed or redistributed here.

## Trademarks and identity

JARVIS is an independent project. It is not affiliated with, endorsed by, or
sponsored by PersonalJarvis, Marvel, Disney, or any company whose product or
character may share a name. Third-party product names are used only for
identification. Do not reuse PersonalJarvis' name, logo, mascot, artwork, or UI
in JARVIS distributions.
