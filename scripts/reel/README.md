# Local reel workflow

Use the repository checkout with Python 3.12, FFmpeg and ffprobe, Git, a built HyperFrames CLI and its Chrome executable. Install the optional Python dependencies in a virtual environment with `python3 -m pip install -r scripts/reel/requirements.txt`. Run from the repository root. These are source-checkout tools. No global CLI installation is needed.

```sh
python3 -m scripts.reel --help
python3 -m unittest discover -s scripts/reel -t .
python3 -m scripts.reel build episode.json work
node packages/cli/bin/hyperframes.mjs preview work/default
```

Use trusted project inputs. Rendering and capturing load executable HTML. Keep private episodes, samples and history outside tracked source. Examples below assume a local working folder.

## Episode configuration

Paths are relative to the JSON file. Use a WAV voice, locally licensed font and local GSAP bundle. Scene times and word times are in seconds. A basic configuration looks like this.

```json
{
  "components": "1.0.0",
  "style": "cards",
  "duration": 6,
  "gsap": "assets/gsap.min.js",
  "voice": "voice.wav",
  "font": "assets/fonts/inter.woff2",
  "words": "words.json",
  "wordCaptions": true,
  "events": [{ "id": "reveal", "phrase": "cache", "occurrence": 2, "offset": -0.15 }],
  "scenes": [
    { "id": "hook", "start": 0, "title": "Cache hits" },
    { "id": "detail", "start": 2, "title": "Second lookup", "reveal": "reveal" }
  ],
  "variants": {
    "vertical": { "format": "portrait", "platform": "Shorts" },
    "wide": { "format": "landscape", "style": "paper", "insets": [5, 5, 5, 5] },
    "cover": { "format": "square", "style": "technical", "captionSize": 34 }
  }
}
```

Use a second occurrence after 2.15s for the example. Set `captions` to a relative SRT for authored subtitles and disable `wordCaptions`. `profile` loads a JSON brand file. `overrides` wins over profile updates. Supported keys include font, ink, background, accent, gain, motion in seconds, captionSize and insets. Colors use six-digit hex. Version 1.1.0 adds a scene with `"component":"flow","nodes":["Client","Cache","API"]`. Keep a version pinned per episode.

The existing numbered card format with beats, a sibling frames.json, words.json, voice.wav, out/captions.srt and local assets also imports. Its generated treatment uses the new card template. Use the separate split-card-reel adapter when preserving the original flat artwork is essential.

Add `--render` to build MP4s and `--only wide` to retry a variant. Outputs are checked for audio, dimensions and duration. Repeated builds verify hashes before reusing a render. Use a fresh output directory for new inputs, quality settings or changed HTML. Only named files in a reviewed release plan go into an archive.

## Existing single-timeline films

For a trusted shortkit generator, work in a copy of the project. Keep its scene definitions, CSS, local fonts, assets/audio/transcript.json and assets/audio/voice.wav. Put the matching GSAP bundle in assets/gsap.min.js. Replace the code that copies and imports shortkit.py with the shared import. Pin the version in the existing constructor.

```python
from scripts.reel.components.film import Film

f = Film(ROOT, BG, version="1.0.0", cut="fade")
```

From the repository root, run `PYTHONPATH="$PWD" python3 /path/to/copy/build.py`. The generator uses trusted HTML and JavaScript. Its output needs only index.html, compositions and assets for playback. Retain components.json for lock checks. Version 1.0.0 supports fade and cut. To change just this film, set version to 1.1.0 and cut to drop. Validate the new copy with the CLI lint and check commands before capturing frames. Leave archived generators pinned.

## Studio and regeneration

Turn on **Safe margins** in Studio, then open the profile selector. Percentages are local workflow estimates, adjustable from 0 to 45 per edge. Custom values are stored for the project in that browser. Use the same `insets` in the build and QA config to share them across machines.

| Profile | Top | Right | Bottom | Left |
| ------- | --: | ----: | -----: | ---: |
| Shorts  |   8 |    16 |     22 |    6 |
| Reels   |  12 |    14 |     25 |    6 |
| TikTok  |  10 |    18 |     24 |    6 |

Keep an untouched generated reference alongside the editable copy. Stop editing during refresh.

```sh
python3 -m scripts.reel migrate edited
python3 -m scripts.reel check edited --voice --renderer
python3 -m scripts.reel refresh edited last-generated newly-generated
python3 -m scripts.reel undo edited
```

Migration records stable host IDs, timing and asset hashes in reel.json. It preserves HTML. Unknown manifest versions block migration. Refresh merges HTML only, using stable IDs for simple double-quoted tags and leaf text and Git for line merges. A conflict leaves the source untouched. Edit marked files in the reported folder and rerun with `--resolution FOLDER`. Review new media or deletions separately. Overrides are recorded in reel.overrides.json. After accepting the refresh, retain newly-generated as the next base. Undo restores the most recent migration, lock, refresh or take change when the affected files have no later edits. Keep .reel-local private.

Set `HYPERFRAMES_BROWSER_PATH` to the renderer executable. Run `python3 -m scripts.reel lock edited` to record the current versions and resource hashes. Capture, renderer checks and variant rendering check an existing lock. Review drift before using `lock edited --upgrade`. Installing matching binaries is separate. The static dependency check covers HTML and CSS references. Use `--renderer` for real browser lint, runtime and audio diagnostics. Dynamic URLs can require separate review.

## Reproduce a render

Use a new output directory on each run. The first command creates a local baseline. Review the MP4 and keep the report with the episode inputs. Copy the report and inputs to a clean environment with matching dependencies. Run the second command there. For a multi-variant spec, add the same `--only NAME` to both commands.

```sh
python3 -m scripts.reel reproduce episode.json original
python3 -m scripts.reel reproduce episode.json rebuilt --reference original/reproduction.json
```

The lock records the OS and architecture, Node and Python versions, NumPy, Pillow, built CLI code, workspace lock, installed npm lock when available, Chromium, FFmpeg, components, and referenced scripts and fonts. Earlier locks need an explicit reviewed upgrade. Use `lock PROJECT --upgrade` and `undo PROJECT` to change or restore a project lock. Retain your original renderer build and dependencies separately. A report cannot reinstall them or pin system font fallbacks.

Changed inputs or tools stop the rebuild before rendering with exit code 2. The command compares time-stamped decoded video and audio using FFmpeg frame hashes. It saves reproduction.json with the actual results even on a mismatch. A comparison exits 0 on a match and 1 when a stream differs. The output lists changedStreams. Container metadata alone does not affect the comparison.

## Voice and timing

Word files contain arrays of `{"id":"w1","text":"Cache","start":0.5,"end":0.8}`. Keep IDs stable. A scene can have a start `cue` or a title `reveal` linked to an event. Pin manual events with `{"id":"manual","pinned":true,"at":1.2}`. Effects take a local 16-bit WAV, gain, optional transient in seconds, and either a cue or a scene plus offset.

```sh
python3 -m scripts.reel align words.json events.json --out markers.json
python3 -m scripts.reel replace edited slower.wav slower-words.json
python3 -m scripts.reel captions words.json captions.srt --out captions.json
python3 -m scripts.reel pronounce narration.txt speech.json --config dictionary.json
python3 -m scripts.reel pauses voice.wav words.json gaps.json
python3 -m scripts.reel master cut.mp4 mastered.mp4 --preview
```

Replacement previews changes. Add `--apply` only after reviewing them. Generated projects with timing.json and a blueprint relink word captions, reveals, effects and scene lengths. Supply updated word times. External SRT changes require a rebuild. An unresolved phrase blocks apply. Recorded audio is preserved by default.

Use `{"dictionary":{"API":"A P I"},"overrides":{},"entry":"API"}` for one pronunciation preview. Omit entry for the full script. Provider-specific mappings use a provider name as the key. On macOS, `--listen preview.aiff` speaks the prepared text to a file. For pauses, use `{"origin":"generated","after":{"w1":"heading"},"gaps":{"number":0.2,"heading":0.4,"item":0.3,"sentence":0.35}}`. Only explicit boundaries and punctuated sentences change. Add `--out spaced.wav` to write a separate take and timing file. Return to the raw take to revert. Mastering uses a previewable gain estimate and two-pass FFmpeg processing. Remove `--preview` to create and remeasure a separate encoded file.

## Review and deliver

```sh
python3 -m scripts.reel capture edited samples --config review.json
python3 -m scripts.reel parity samples/samples.json cut.mp4 comparison --strict
python3 -m scripts.reel baseline samples/samples.json references
python3 -m scripts.reel qa cut.mp4 review --project edited --samples samples/samples.json --captions captions.json --config review.json --strict
python3 -m scripts.reel cover cut.mp4 120 cover.png
python3 -m scripts.reel metadata edited publish.json --config copy.json
python3 -m scripts.reel package delivery release-plan.json release.zip
```

Review sample images before explicitly adding `--approve` to create or replace the test baseline. Earlier revisions remain in references. Capture defaults to scene starts and midpoints. Add known motion peaks and dense intervals to the config. Each interval samples every frame. Use constant-rate exports at the same FPS and dimensions. A typical review config follows.

```json
{
  "fps": 30,
  "times": [0.5, 1.5],
  "intervals": [[1.8, 2.2]],
  "platform": "Shorts",
  "keyMedia": ["#logo"],
  "minHeight": 32,
  "minContrast": 3,
  "maxChars": 60,
  "allowOverlap": [["#badge", "#logo"]],
  "ignore": { "unsafe": ["#decorative"] },
  "holds": [[2.4, 3.8]],
  "transitions": [[1.8, 2.2]],
  "fades": [],
  "black": [],
  "silence": [[5.8, 6]],
  "truePeak": -1,
  "silenceSeconds": 1,
  "covers": 3
}
```

Open review/index.html for frame links and neighboring screenshots. Rerun in the same folder to track fixed findings. Evidence and reports are local. Use only trusted sample manifests. `--strict` exits 1 for findings, including review items. Errors exit 2. A failed build variant also returns nonzero.

Pixel changes, stillness and contrast are heuristics. Review low-motion slides and changing backgrounds manually. Text checks use computed size when a selector is unique, plus painted bounds and a bounded line-length sample. Contrast estimates the local luminance range. A referenceMix path enables 50 ms audio energy comparisons. It cannot establish word identity. Caption checks accept aliases, maxCps, minDuration and drift in a separate config. Cover settings accept size, center and optional title with font. Publishing config accepts title, description, tags and field limits. A release plan has a revision and a files object mapping approved relative deliverable paths to SHA-256 digests. Review contents for confidential information before packaging. The archive is created locally and nothing is published.
