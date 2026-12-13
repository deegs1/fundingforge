# Adapter notes

Status: **nothing here has been checked against a real portal yet.** Every adapter was
written from the design document and tested only against the mock portal and invented
snapshots. Milestone 0 fills this file in from Diego's snapshots (3 forms per portal plus
one Foundant Question List). Until an entry says "Confirmed", treat it as a guess.

How to confirm an entry: save a snapshot of the real page with the side panel's
**Save snapshot (for testing)** button, open it at http://127.0.0.1:8765/snapshots, and
compare the page structure with the entry below. Record what you find under "Findings".

## Foundant GLM (`extension/content/adapters/foundant.js`)

| Belief | Used for | Status |
|---|---|---|
| Portal pages live on `*.grantinterface.com` | detection | Unconfirmed |
| Sections are `.question-group-title` (also `h2`, `h3`) | section headers | Unconfirmed |
| Questions are `.question` with `.question-label` and `.question-help` | labels, guidance | Unconfirmed |
| Page links are `.application-steps a`; safe ones carry `data-safe-nav` | page discovery | Unconfirmed; may need another marker |
| Branched questions carry `data-branch-parent` and `data-branch-values` | conditions, layer 2 | Unconfirmed |
| A JSON download lists groups with `branch: {questionId, answers}` | conditions, layer 1 | Unconfirmed |
| The Question List view has `.question-list` with group titles, a rule sentence, and `li` questions | conditions, layer 3 | Unconfirmed |
| Character counters read "N / MAX" | limits | Unconfirmed |
| Autosave fires on change and while typing | firewall tests | Unconfirmed; the mock portal assumes both |

Write allowlist: empty. Findings: none yet.

## Submittable (`submittable.js`)

| Belief | Status |
|---|---|
| Form fields use `data-testid=form-field`, labels `data-testid=field-label` | Unconfirmed |
| Page tabs use `data-testid=form-page-tab`; none is assumed safe to click | Unconfirmed |
| Autosave indicator `data-testid=autosave-indicator` is portal text to strip | Unconfirmed |

Write allowlist: empty. Findings: none yet.

## Blackbaud Grantmaking, Applicant and Grantee Portal (`blackbaud.js`)

| Belief | Status |
|---|---|
| Wizard steps are `.bb-wizard-step` or `.wizard-steps li` | Unconfirmed |
| Fields are `.form-group` / `.bb-form-field` with `.control-label` | Unconfirmed |
| The visible counter can differ from the field's `maxlength`; both are kept and the conflict flagged | Reported by administrators; unconfirmed |

Write allowlist: empty. Findings: none yet.

## Google Forms (`google_forms.js`)

| Belief | Status |
|---|---|
| The page embeds the whole form in `FB_PUBLIC_LOAD_DATA_ = [...]` | Widely reported; unconfirmed here |
| `data[1][1]` is the item list: `[id, title, description, type, entries]` | Unconfirmed |
| Type 8 is a section break; option `[label, ..., goToSectionId]` gives branching | Unconfirmed |
| Length rule `[6, 202, [N]]` is a maximum character count | Unconfirmed; if wrong, no limit is taken from it |

Without the embedded data the generic extractor runs and Diego clicks through the sections.
Findings: none yet.

## Generic web (`generic.js`)

Used when no adapter recognizes the page. Every item it produces is low confidence and the
report says the portal layout was not recognized.
