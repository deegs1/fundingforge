# Decisions

Where the design document is silent, the builder chose the simplest option that fits
it and wrote the choice here (design document, "Rules for the builder", rule 2).
Items marked **Diego to approve** need a yes or no from Diego.

## Section 12 open decisions: defaults in use

Every Section 12 default is in place until Diego decides otherwise.

| # | Decision | Default in use |
|---|----------|----------------|
| 1 | First portal | Foundant |
| 2 | Section header size | 12 point throughout |
| 3 | Closing sections | Editorial Note, then Capture Report, last |
| 4 | Trigger probe | Allowed, off by default, runs only after a confirmation |
| 5 | Save and Continue is the only way forward | The side panel asks Diego each time |
| 6 | Private captures | Visible only to the capturing organization |
| 7 | File name for non-application forms | `_Grant_Working_Draft` |
| 8 | Blackbaud scope | Applicant and Grantee Portal only |
| 9 | Locations | Word files in `~/Documents/Grant Outlines`; library in `~/OutlineGenerator` |
| 10 | Test set mix | The builder proposes it (see "Evaluation" below) |

## Model calls

- **No temperature setting.** Section 4 says "Temperature 0". The model the document names,
  `claude-sonnet-5-5`, rejects any non-default sampling setting, so a temperature cannot be
  sent. Repeatability comes from the other rules instead: the response must follow a fixed
  JSON schema, the verifier rejects any response that names an unknown item, changes
  wording or changes a count, a rejected response is retried once, and then plain-code
  defaults are used and the item is flagged. Every request and response is saved with the
  capture under `model/`. **Diego to approve.**
- **Refusal fallback is on.** If the model declines a request (rare; for example a form about
  a sensitive health topic), the API may answer with another Claude model instead
  (`fallbacks: "default"`). The saved response records which model answered.
- **No key, no model.** Without an API key the app still works: judgment calls are skipped,
  the plain-code defaults are used, and the report says so. Screenshot uploads need a key.
  Flat PDFs without a key use a simple text heuristic and every item is flagged.

## Safety (Section 6)

- **Reload check uses value fingerprints.** To prove the reload changed nothing, the extension
  keeps a SHA-256 fingerprint of each field's value in the service worker's memory, never the
  value itself, and compares fingerprints after the reload. Nothing about the values leaves the
  browser.
- **Firewall survives page loads.** The page-level firewall stores an "armed" flag and its log
  of blocked attempts (method and address only, never request bodies) in the tab's session
  storage, so a page that reloads or moves to the next page is protected from its first
  script, and the report counts blocked attempts on every page.
- **Network rule is per tab.** The browser-level backstop blocks POST, PUT, PATCH and DELETE
  to the portal's host from the capture tab only, and is removed when the capture ends.
- **Snapshots hide answers.** The snapshot tool removes every typed answer, replaces
  read-only pre-filled values with `[autofilled]`, and disables the page's scripts before
  saving. Snapshot pages open in the local app under a strict content policy.
- **Mock portal access.** The extension may read `http://localhost:8766` so the safety tests
  can run against the mock portal. This permission can be removed before a wider release.
- **Pairing.** The local app listens on 127.0.0.1 only, refuses other host names, and needs
  an 8-character pairing code: the extension sends it in a header; the browser pages get it
  from the bookmark the installer makes. Form posts from other sites are refused.

## Adapters (Section 5)

- **All portal selectors are provisional.** No real portal snapshots were available while
  building, so every selector in the Foundant, Submittable and Blackbaud adapters, and the
  Google Forms data layout, is a belief written from the design document and the mock
  portal. Each is marked PROVISIONAL in code and listed in ADAPTER_NOTES.md, to be confirmed
  or fixed from Milestone 0 snapshots before any live use.
- **Write allowlists are empty.** No request is allowed through the firewall for any portal
  until Milestone 0 snapshots show it is a read (Section 6).

## Conditional questions (Section 5, layers 1 to 4)

- **Question List view is read in the same tab.** Diego opens Foundant's Question List in the
  capture tab and presses Capture this page. That view is never counted as a form page. Its
  questions are matched to captured items by wording and order; a question found only there
  is added as a long-text question, flagged low confidence ("check its type and limit"),
  and marked conditional with trigger unknown unless the view states the rule.
- **Limits are not taken from the Question List view.** Only questions and stated rules are
  used; limits still come only from the form pages.
- **Probe limits.** The trigger finder stops after 60 changes or 3 minutes, never touches
  signature, certification or agreement questions, and puts every value and the page's
  storage back afterwards.

## Outline (Section 8)

- **Limit markers only on narrative questions.** Section 8 places markers after "narrative
  fields". A short-text field's character limit (for example `maxlength=250` on a name field)
  is kept in the record but not printed.
- **Plain numbers in markers.** Markers print `[2000 characters/    characters]`, without a
  thousands separator, matching the Section 8 example.
- **Style profile.** The house style reference file (QuikTrik_Grant_Outline_Over__15,000.docx)
  was not supplied with the design document, so `style_profile.json` does not exist yet and
  the renderer uses the Section 8 values: Times New Roman 12 point, single spacing, no space
  before or after, 1-inch margins on Letter paper. When Diego supplies the file, its
  spacing, margins and numbering go into `local_app/outline_generator/style_profile.json`
  and any difference from Section 8 is listed here. **Diego to approve once the file is in.**
- **A file that fails a check is kept, not delivered.** If the style checker or the round-trip
  check fails, the file is saved with `.FAILED_CHECKS.docx` at the end and the panel says why.

## Verification and report (Section 7)

- **Estimated accuracy is a count for now.** Until the test set measures each adapter's
  accuracy, the report shows "N of M items high confidence" instead of a percentage.
- **Upload reports name the affected questions.** After the "cannot show" caveat, the report
  lists the choice questions whose options may be incomplete and the narrative questions with
  no printed limit.

## Library (Section 9)

- **Only public-tier forms can be exported.** Private and never_share captures are refused by
  every export, sync and bulk operation. never_share is also refused when any capture of the
  same form is never_share.
- **Lowering a tier needs confirmation** and is logged with the date; raising one does not.

## Evaluation (Section 10)

- **Synthetic demo set.** A small invented test set (`tests/fixtures/make_synthetic_test_set.py`)
  proves the evaluation tool, snapshot replay and upload paths run end to end. It is not the
  Section 10 test set and its scores say nothing about real forms.
- **Proposed real test set mix (decision 10):** 15 to 20 of Diego's corrected outlines,
  roughly 6 Foundant, 4 Submittable, 3 Blackbaud, 2 Google Forms, 2 fillable PDF, 1 flat PDF,
  1 screenshot set, with at least 4 multi-page forms and at least 4 with conditional questions;
  5 of them held out for the final run. **Diego to approve.**
- **Draft answer keys need review.** `outline-eval gold-from-docx` reads an old outline into a
  draft. A Word file cannot say whether a sentence under a header is section guidance or a
  question, or whether an unmarked line is a checkbox; those are settled in the review screen.
- **Replay needs a browser.** Snapshot replay runs the extension's own extractor in headless
  Chromium (Playwright). Without it, a case can supply `raw_capture.json`.
