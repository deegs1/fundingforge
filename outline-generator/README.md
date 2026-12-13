# Application Outline Generator (prototype)

Turns a grant application form (a Foundant, Submittable, Blackbaud or Google Forms page,
a PDF, or screenshots) into a Word outline in Diego's house style: every question in order,
with options, limit markers and conditions, plus an Editorial Note and a Capture Report
that names each item to check. It never saves anything in a funder portal.

Built from *Application Outline Generator: Design Document* (December 13, 2026).

- **Diego:** start with [TESTING.md](TESTING.md).
- Choices the design document left open: [DECISIONS.md](DECISIONS.md).
- What each portal adapter assumes, to confirm from real snapshots: [ADAPTER_NOTES.md](ADAPTER_NOTES.md).

## Parts

| Folder | What it is |
|---|---|
| `extension/` | Chrome extension (Manifest V3). Side panel, page reader, two-level write firewall, reload check, trigger finder, snapshot tool. |
| `extension/page/firewall.js` | Runs in the page before the portal's own scripts. Blocks every non-GET request, form submit, beacon and WebSocket send while a capture runs. |
| `extension/content/` | Generic extractor plus one adapter per portal. Answer values are stripped before anything leaves the browser. |
| `local_app/outline_generator/` | Local app on 127.0.0.1:8765 (FastAPI): normalizer, model judgment step, verifier, Word renderer and style checker, library, uploads, evaluation. |
| `mock_portal/pages/` | Fake Foundant-style portal with autosave, beacons, Save and Continue and a Question List view. Records every write it receives. |
| `tests/` | Safety, end-to-end and unit tests; the synthetic demo test set. |
| `install.sh` | One-command macOS installer. |

## How a capture flows

1. The side panel arms the firewall (page level and a per-tab network rule) and reads each page.
2. Pages the adapter can reach by plain links are visited; Diego clicks to the rest.
3. Optional: the Question List view (layer 3) and the trigger finder (layer 4) find hidden questions.
4. Finish reloads the page with the firewall on and checks every value fingerprint is unchanged.
5. The local app normalizes the capture, asks the model only for wording judgments it cannot
   change the field list with, runs the Section 7 checks, renders the Word file, checks its style
   and reads it back, then files everything in the library.

## Developer commands

```bash
uv venv .venv --python 3.12 && uv pip install -p .venv -e 'local_app[dev]'
.venv/bin/python -m pytest tests -q          # safety, end-to-end and unit tests (needs Chromium)
.venv/bin/outline-app                         # local app on http://127.0.0.1:8765
.venv/bin/outline-mock-portal                 # mock portal on http://localhost:8766/apply
.venv/bin/outline-eval run --no-model --test-set tests/fixtures/synthetic_test_set
.venv/bin/python tests/fixtures/make_synthetic_test_set.py   # rebuild the synthetic set
```

Set `OG_HOME` to keep test data out of `~/OutlineGenerator`, and `OG_CHROMIUM` to point the
tests at a Chromium binary.
