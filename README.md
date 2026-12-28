# Chatterguru Consulting website

This is the source for [chatterguru.com](https://www.chatterguru.com/), a static site about Chatterguru Consulting and Sensor Scenario Studio (S³).

## Preview locally

From the repository root, start a loopback web server.

```bash
python -m http.server 8000 --bind 127.0.0.1
```

Open [the local homepage](http://127.0.0.1:8000/). Use the server for the 3D scenes so the browser can load the imagery and models.

## Find your way around

- [Home](index.html) introduces the practice and links to the [capabilities](capabilities.html).
- [S³ Studio](s3-studio.html) is the demo gallery. It links to the King Farm and South Mountain Workbench exports (`demos/s3/studio/`), three AESA search-while-track scenes (`demos/s3/aesa/`), a recorded radar replay, and the original browser explorers. The evidence labels explain what produced each view.
- [Survey Flight](demos/s3/fly/index.html) is a browser lesson with a scripted replay and manual flight. It shares the site's pinned Cesium and fictional aircraft assets. Replay regenerates the Workbench's 7.5-second reference maneuver locally from its timed input sequence. Manual flight uses a browser implementation of the same airborne six-degree-of-freedom reference. The demo uses still air, one fictional airframe and an airborne reference plane.
- [South Mountain coverage in 3D](demos/s3/coverage/south-mountain/index.html) drapes the radar repository's coverage studio over the USGS 3DEP terrain with the site's pinned Cesium. Regenerate it from the radar repository with `python examples/build_radar_coverage_cesium.py --out <website>/demos/s3/coverage/south-mountain/index.html --cesium-base-url ../../vendor/cesium-1.119.0/ --back ../../../../s3-studio.html "Chatterguru S³ Studio"`; never edit the page by hand.
- [Signal Journey](demos/s3/signal-journey/index.html) follows one message through a simulated 5G-style link with live browser Python. The S³ repository builds the whole folder: run `python tools/build_signal_journey_web.py --out <website>/demos/s3/signal-journey` there from a clean checkout, and never edit the folder by hand.
- [Radar coverage model guide](s3-coverage-guide.html) explains the coverage demo's chain, equations, worked examples and limits. It is an original public summary of the radar repository's coverage documentation; recheck its equations and examples against that repository when the engine changes.
- [S³ systems engineering](s3-mbse.html) hosts the ConOps, candidate requirements, SysML-style explorer and exported evidence. The [engineering reference](s3-engineering-reference.html) adds model theory, worked examples, and a public documentation coverage catalog. See the [MBSE documentation review guide](docs/S3_MBSE_DOCUMENTATION.md) when updating either page.
- [Learn sensor physics](s3-learn.html) opens the first interactive SAR lesson and the public learning roadmap. The [education production guide](docs/S3_EDUCATION_ROADMAP.md) links the coverage review, teaching references, and companion media plan.
- [Career Intel](career-intel.html) showcases the privacy-first, AI-built Python and Streamlit job-search workbench, its real Workbench preview screenshot (`assets/career-intel/`), hosted demo architecture, and desktop release roadmap.
- `demos/s3/shared/` holds the phone layout every 3D scene loads: on a phone the map gets the screen, and the controls live in one Menu sheet. The radar repository's `scripts/publish_website_viewer.py` writes it.
- [Founder & Lab](about.html) covers Chatterpaul Joseph’s career, the lab, and community service. [Run for Jericho](run-for-jericho.html) has its own public address.
- [Contact](contact.html) lists ways to get in touch about a briefing or a technical question.
- `team.html` and `case-study-templates.html` are forwarding pages. Nothing links to them on purpose: they send visitors who still have the old addresses to Founder & Lab and S³ Studio.
- `favicon.ico` is the browser tab icon, and `assets/og-s3-studio.jpg` is the picture shown when a page is shared.
- The site installs as an app ("Chatterguru") from a phone's browser: `manifest.webmanifest`, the icons in `assets/icons/`, and the service worker `sw.js`, which `assets/site.js` registers. The phone menu offers "Install app" where the browser supports it and the Add to Home Screen steps on iPhone. The worker keeps site pages and the pinned Cesium build on the phone, never the 3D scene pages or map tiles, and shows `offline.html` (reached only through the worker, so nothing links to it) when a page is not available offline. Change `VERSION` in `sw.js` when the site's styles or scripts change.

## Validate before publishing

For Survey Flight, open the S³ Studio gallery from the local server and follow
the Survey Flight link. Play, scrub and orbit the reference flight. Switch to
Fly it yourself, hold and release a bank input, pause, and reset. Repeat with
the on-screen controls at a phone viewport. When changing the flight model,
compare every timed sample in the Workbench reference maneuver against the
browser's position, velocity and body-to-NED quaternion.

### Replace lesson narration

Use one WAV, MP3, or M4A recording per lesson from a source cleared for
website publication. The [Radar repository's lesson builder](https://github.com/chatterguru-consulting/chatterguru-radar-eccm-sandbox/pull/1918)
accepts the audio and a same-named JSON file containing a `cues` array.
Each cue records the caption sentence and its measured times in the new
recording, using seconds from the beginning of that file.

```json
{"cues": [{"text": "First caption sentence.", "start_s": 0.2, "end_s": 2.4}]}
```

Run the builder from the Radar repository and write to a fresh staging
directory.

```bash
PYTHONPATH=src python scripts/build_learning_videos.py \
  --out ../lesson-preview --narration-dir ../approved-narration \
  --narration-credit "Narration credit"
```

Review each rebuilt MP4, audio-only M4A, caption track, and poster
before copying the staged outputs into `assets/learn/`. For a pilot,
`--only <lesson-id>` writes a manifest for the selected lessons. Preserve
the other lesson entries if you use a partial build. Carry the narration
credit into `lessons.json` and match the disclosure on the Learn page
to the published audio.

### Stage a Learn release

Use [local narration](https://github.com/chatterguru-consulting/chatterguru-radar-eccm-sandbox/pull/1918)
to build each lesson you want to review. Then stage that selection from the
website checkout. Each input directory should contain one lesson's manifest,
video, audio, captions, and poster.

```sh
python -B tools/stage_learning_release.py --site-root . \
  --lesson-dir ../association-preview/lesson \
  --lesson-dir ../waveform-preview/lesson \
  --out ../learn-release-overlay
```

The new overlay contains the Learn page and only the selected lessons.
The staging tool checks media hashes, updates each lesson's narration
credit and transcript, and versions the media URLs so the browser fetches
matching captions and audio. Review the overlay on a local copy of the
site before publishing. Keep reference recordings and model files private.
Pass `--append-new` when the selected release includes reviewed lessons
that do not yet have a card on the source page.

The [personalized narration pilot](docs/LEARN_PERSONAL_NARRATION_PLAN.md)
describes the invite-only **Hear it in my voice** preview.

### Site checks

```bash
python -B -m unittest discover -s tools
python -B tools/verify_s3_preview.py . --bundle demos/s3/recorded-crossing
python -B tools/verify_site_app.py . --browser msedge
```

`verify_site_app.py` (needs Playwright) checks that the browser can install the site, that the service worker takes over and works offline, and that it never stores scenes or map tiles.

`tools/verify_s3_studio.py` checks every Studio and AESA scene, plays each one in a browser at desktop and phone sizes, and fails a phone layout whose floating controls cover more than 15% of the screen.

See [S³ viewer verification](docs/S3_VIEWER_VERIFICATION.md) for the scene and Cesium integrity checks, browser tests, attribution, and the iPhone Safari checklist. GitHub Pages serves the live site from `main`. Review changes on the open website PR before merging.
