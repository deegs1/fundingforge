# Testing the Outline Generator

This is a prototype. Do every step here against the **mock portal** first.
Do not use it on a real funder portal until every mock portal test below has passed.

One action per line. Words in **bold** are buttons or menu items you will see.

---

## 1. Install (once)

1. Open the Terminal app (Applications, then Utilities, then Terminal).
2. Type `cd ` (with a space), drag the `outline-generator` folder into the Terminal window, and press Return.
3. Type `bash install.sh` and press Return.
4. When it asks for your Anthropic API key, paste it and press Return. (You can press Return to skip; outlines still work, without the wording checks.)
5. Wait for the word **Done**. Write down the pairing code it shows.
6. Leave the `outline-generator` folder where it is. The app runs from it.

## 2. Start the app

1. On your Desktop, double-click **Start Outline Generator.command**.
2. A Terminal window opens and says the app is running. Leave it open.
3. On your Desktop, double-click **Outline Generator.webloc**.
4. Chrome opens the app's home page. You should see your pairing code and "Anthropic API key: set".

## 3. Add the Chrome extension (once)

1. In Chrome, type `chrome://extensions` in the address bar and press Return.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked**.
4. Choose the `extension` folder inside `outline-generator`.
5. Click the puzzle-piece icon in Chrome's toolbar and pin **Application Outline Generator**.
6. Click the pinned icon. The side panel opens.
7. Type your pairing code and click **Pair**.

## 4. Safety test on the mock portal

The mock portal is a fake funder portal on your computer. It records every save it receives, so you can see that the tool saved nothing.

1. In Finder, open your home folder, then `OutlineGenerator`.
2. Double-click **Start Mock Portal.command**. Leave its window open.
3. In Chrome, go to `http://localhost:8766/apply`.
4. In a second tab, go to `http://localhost:8766/__writes`. It should show `[]` (nothing saved yet).
5. Go back to the first tab. Open the side panel.
6. Type the funder name: `Prairie Valley Community Foundation`.
7. Check the short name it fills in: `PrairieValley`.
8. Type the opportunity name: `2027 Community Impact Grant`.
9. Leave the access tier as **Private**.
10. Click **Capture**.
11. A yellow banner appears at the top of the form. The tool moves to page 2 by itself.
12. Wait until both pages show a tick in the side panel.
13. Click **Finish**.
14. Wait for the result line, for example "13 items captured, 3 to check".
15. Go to the `__writes` tab and reload it. It must still show `[]`.
16. If it shows anything else, stop and send Diego's builder a screenshot. Do not go on.

## 5. Check the Word file

1. In the side panel, click **Open Word file**.
2. Check the title, section headers and questions against the mock form.
3. Check that "Describe the need your project addresses" has a yellow marker `[2000 characters/    characters]`.
4. Check that the last two sections are **Editorial Note** and then **Capture Report**.
5. In the Capture Report, read the **Check these** list. Each line names one item and one action.
6. Find the file in `Documents/Grant Outlines`. Its name is `PrairieValley_Grant_Working_Draft.docx`.

## 6. Hidden questions (Question List and trigger finder)

1. In the mock portal tab, go to `http://localhost:8766/apply`.
2. Open the side panel and start a new capture as in section 4, steps 6 to 12.
3. In the same tab, go to `http://localhost:8766/question-list`.
4. Click **Capture this page**. The panel says it captured the question list view.
5. Go back to `http://localhost:8766/apply` in the same tab.
6. Click **Run trigger finder**. Read the warning and click **OK**.
7. Click **Finish**.
8. Reload the `__writes` tab. It must still show `[]`.
9. Open the Word file.
10. Check that "Describe the other service area" says it appears only if "Primary service area" is answered "Other, please specify".
11. Check that "Fiscal sponsor EIN" and a "Capital Projects" section appear, and that the Capture Report asks you to check them.

## 7. Upload a PDF

1. In the app, click **Upload** (or go to `http://127.0.0.1:8765/upload`).
2. Fill in the funder name and opportunity name.
3. Choose any funder's PDF application form.
4. Click **Process**.
5. Open the Word file it makes.
6. Read the first lines of the Capture Report: they say what a PDF cannot show and name the questions to check.

## 8. Library

1. Go to `http://127.0.0.1:8765/library`.
2. Find the Prairie Valley capture in the list.
3. Click it. Check the source, date, portal and tier shown.
4. Choose **Public**, tick **I confirm lowering the tier**, and click **Change tier**. (Without the tick it refuses, because Public is less strict.)
5. Choose **Never share** and click **Change tier**.
6. Go back to the library page and click **Export allowed records**. If Prairie Valley is your only capture, the page must say "Exported 0 record(s)" and "Not exported (tier rules): 1".
7. On the capture page, log a correction: pick an item, say what was wrong, type the right value, and click **Save correction**.

## 9. Save snapshots of real portals (Milestone 0)

This only reads the page. It never clicks or types.

1. Log in to the portal as you do today and open an application form.
2. Open the side panel.
3. Click **Save snapshot (for testing)**.
4. Go to `http://127.0.0.1:8765/snapshots` and open the snapshot.
5. Check that no typed answers are visible. Auto-filled fields show `[autofilled]`.
6. Repeat for 3 forms per portal and one Foundant Question List page.

## 10. Evaluation run

For the builder or for Diego in Terminal. This replays saved forms and scores the outlines.

1. In Terminal, type `cd ` and drag the `outline-generator` folder in, then press Return.
2. Type `~/OutlineGenerator/venv/bin/outline-eval run --test-set tests/fixtures/synthetic_test_set` and press Return.
3. Open the `eval_report.html` file it names.

### Latest result (synthetic demo set only)

These four forms are invented. They show that the scoring works; they do not measure accuracy on real forms. The real test set needs Diego's past outlines and Milestone 0 snapshots.

| Form | Score | Items found |
|---|---|---|
| Mock Foundant (2 pages, conditional section, script-only question) | 99.1% | 13 of 13 |
| Google Form with a branch | 100% | 4 of 4 |
| Fillable PDF | 100% | 4 of 4 |
| Flat PDF (no API key) | 100% | 3 of 3 |

Every pass bar was met. The one error (the script-only question's trigger) was listed in the Capture Report, and the trigger finder finds it on the live mock portal.

## What is not ready

- No real portal has been checked. Every portal adapter is a first guess (see ADAPTER_NOTES.md).
- The house style reference file has not been applied yet (see DECISIONS.md).
- The wording checks by the model were built but not run with a real key during building.
- Submittable and Blackbaud adapters have not been tried on any form.
