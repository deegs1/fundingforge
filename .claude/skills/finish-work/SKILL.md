---
name: finish-work
description: Takes a job from brief to checked result through build, review and repair rounds. Use when the user asks to finish a piece of work or runs /finish-work with a goal.
---

# Finish work

Use the active goal or the goal given here: $ARGUMENTS

If there is neither, ask the user for the goal before you start.

## Prepare

1. Save the job in `BRIEF.md`. If that file already holds a different job, ask before replacing it.
2. Find and check official references yourself. Record the links in `BRIEF.md`.
3. Define a test for each requirement, with its expected result.
4. Create two different examples, using sample data only.

## Build and check

5. Delegate one change to `finish-builder`. Name the files it may edit.
6. Run the app and open its output yourself. Don't rely on the builder's report.
7. Give `finish-reviewer` the brief and the output, without the builder's conclusions.
8. Run the reviewer's challenge.

## Repair and repeat

9. Repair what failed, then repeat all checks. Never change an expected result to make a check pass.
10. Reopen the app, test the second example and rerun the first.

## Every round

- Show the results in chat after each round, including anything that failed.
- Save progress in `BRIEF.md`, so the work can resume from there.
- If an agent is unavailable, say so and do that step yourself.

## Limits

- Use sample data only.
- Don't publish, spend money or change permissions.
