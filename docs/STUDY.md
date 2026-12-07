# Running the Desk Buddy study

This guide is for the study team. It covers how to set up the research tools, run lab sessions and
out-of-lab days, check on participants, and read the data you download.

Desk Buddy records study data **only for participants who open an invite link and press Join**.
Anyone else who uses the app adds nothing to the study. For participants, it saves posture
measurements and events about once a second. It never saves video, pictures, or body landmarks.

## Contents

- [Running the Desk Buddy study](#running-the-desk-buddy-study)
  - [Contents](#contents)
  - [Set up](#set-up)
  - [Study setup: conditions and analysis settings](#study-setup-conditions-and-analysis-settings)
  - [Participants, invites, and plans](#participants-invites-and-plans)
  - [A lab session, step by step](#a-lab-session-step-by-step)
  - [Out-of-lab days](#out-of-lab-days)
  - [Is Desk Buddy helping? Reading the results](#is-desk-buddy-helping-reading-the-results)
  - [Downloads and the codebook](#downloads-and-the-codebook)
    - [`ticks.csv`](#tickscsv)
    - [`episodes.csv`](#episodescsv)
    - [`reminders.csv`](#reminderscsv)
    - [`summary.csv`](#summarycsv)
    - [`effect.csv`](#effectcsv)
  - [Joining with surveys and video labels](#joining-with-surveys-and-video-labels)
  - [Withdrawal and deleting data](#withdrawal-and-deleting-data)
  - [Good to know](#good-to-know)

## Set up

The research tools are off until the server has a research key of at least 16 characters.

**Hosted (Azure App Service).** Set the key once as an app setting. App settings survive redeploys:

```sh
az webapp config appsettings set -g <resource-group> -n <app-name> \
  --settings DESK_BUDDY_RESEARCH_KEY='<a long random string>'
```

Then open `https://<app-name>.azurewebsites.net/research` and log in with the key. To skip typing it,
share `https://<app-name>.azurewebsites.net/research?key=<the key>` with the study team: opening it logs
in by itself (URL-encode the key if it has characters like `&`, `#` or spaces). Treat the link like the
key, since anyone with it has researcher access. Study data is
stored under `/home/desk_buddy/study`, which survives restarts.

**On your own computer**, for trying things out:

```sh
DESK_BUDDY_RESEARCH_KEY='<a long random string>' python -m desk_buddy
```

The startup message prints the research page's link, with the key already in it.

Log in on **your own device**, not on a participant's computer: a login lasts 12 hours in that
browser, and anyone using it could see the research page.

## Study setup: conditions and analysis settings

**Study setup** (in the research page's top bar) defines everything about the study. Nothing is fixed
in code. Until you save it, the page shows a starter template with four conditions: `off`, `sparse`,
`moderate`, and `frequent`. Set the real values after the pilot and press **Save study setup**. The
bar with that button appears as soon as you change something; **Discard** puts things back.

**Each condition** is a card. Its switches (explained under "What the switches do" on the page) are:

| Switch | What it does during a block |
|---|---|
| Send reminders | Off makes this a "reminders off" condition. Timers still run and the moment a reminder would have fired is logged, but nothing reaches the participant. This is the control for "Is it helping?". |
| Cover the page | Covers Desk Buddy's page with "Study session in progress", hiding the live posture feedback, so reminders are the only feedback. |
| Ask "Was this right?" | Adds Yes / No buttons under each reminder. |
| Lock settings | Stops the participant from changing settings during the block. |

Its timings (slouch reminder after, phone reminder after, repeat reminders every, ignore corrections
shorter than) and, under **More settings**, sensitivity, phone detection, notifications, and sound, are
applied when the block starts and put back when it ends. Leave one blank to keep the participant's own
setting. Invalid values are refused with a message naming the field.

**Analysis** settings only change how the downloads and summaries are calculated, and you can change
them at any time:

- **Count an episode as sustained after** (default 20 s): an episode at least this long counts as
  "sustained". It's the same for every condition, so frequent and sparse are compared fairly.
- **Count as corrected within** (default 30 s) of a reminder: the window for "corrected within N s".

**Options:** ask participants to recalibrate on a new day, and ask "Was this right?" outside blocks.

Edits apply to blocks started after you save. Every block records the exact settings it used, and
every saved setup is kept in `study/protocol_history.jsonl`. You can't remove a condition that a
participant's plan still uses.

## Participants, invites, and plans

**Participants** lists everyone: who's online, how far they are through their lab order, and today's
field condition. Online participants come first, and withdrawn ones are folded away at the bottom.
Select a participant to open them; their page has three tabs.

**Add participant** fills in the next free ID (`P01`, `P02`, …) and gives the participant a **lab
order**: a row of a balanced Latin square over your conditions, so that across participants every
condition appears in every position equally often. You land on their **Session** tab, which starts
with the invite link:

- **Copy the invite link.** It only works for that participant, can't be guessed, and stops working
  if they withdraw. The same link works again on another computer.

The **Plan** tab holds the lab order (one condition per line; move them up or down, remove, or add) and
the field schedule (a day and a condition per line; **Add a day**). **Fill several days at once** writes
a schedule that alternates two conditions over weekdays; it suggests a different starting condition for
every other participant, so field days are counterbalanced too. Press **Save plan**.

The **Results** tab has "Is it helping?", the summary, this participant's download, and **Delete
participant**.

## A lab session, step by step

Everything here happens on the participant's **Session** tab.

1. Before the participant arrives, check their lab order (right-hand column) and that the study setup
   is saved.
2. On the study laptop, open the participant's **invite link**. They read the notice and press
   **Join the study**. The paper consent form is separate.
3. Make sure notifications are allowed and sound is on. **Test reminder** on their page shows both.
4. The participant sits up straight and presses **Calibrate**. The **Ready?** checklist ticks off
   joined, Desk Buddy open, camera on, and calibrated; anything not ready says what to ask them.
5. Let them settle in for a few minutes without a block. This habituation period absorbs the
   novelty of being watched (the Hawthorne effect). It's logged with no block.
6. Start the recording for the video reference, if you use one. Under **Add a note**, press **Sync
   clap** at a moment the video can see.
7. Press the big **Start** button. It names the next condition in their order that isn't done yet
   (for example **Start sparse**), and it stays disabled, saying why, until they're ready. Their page is
   covered if the condition says so, and a timer shows how long the block has run. They work on the
   task in another window. To run a different condition, use **Start a different condition**.
8. When the block's time is up, press **End block**. Hand them the survey for that block (NASA-TLX
   and Likert items), using the participant ID and the block number shown under the timer.
9. Repeat from step 7 for each condition. The lab order ticks off the ones that are done.
10. Download their data from the **Results** tab, or everyone's later from **Participants**.

Add a note at any time for anything worth noting later: the quick notes cover "Phone call", "Left the
room", and "Survey handed over", or write your own, such as "task score 42". Notes are stored as
`mark` events in `events.csv`.

## Out-of-lab days

Give the participant a field schedule on their **Plan** tab. On each scheduled day, their local date
decides: a block for that day's condition starts on its own whenever Desk Buddy is open, and it ends at
midnight. Days without an entry are free use with their own settings. A block you start by hand takes
precedence. Pressing **End block**, on any block, stops the schedule for the rest of that participant's
day, so another block doesn't start right after; their Session tab says "ended for today", and the
schedule picks up again the next day. To run a condition again the same day, start it by hand.
Schedule changes take effect within 5 seconds.

The template's conditions cover the page and lock settings, which suits a lab block but may be a lot
for a whole workday. Consider separate field conditions, such as `field-off` and `field-on`, with
the cover and the lock turned off.

Each time the participant opens the page counts as a new **visit**. Nothing is ever overwritten: day
two's data is added after day one's. If they use a new browser, they open their invite link again
and the data still goes to the same participant.

Check in daily on each participant's **Results** tab, with the summary by day or by visit. Look for
days with little judged time (the app wasn't open, or the camera couldn't see them), many "away" or
"unclear" seconds, or no feedback answers.

## Is Desk Buddy helping? Reading the results

Both measures compare **the same person with and without reminders**.

**1. Immediate response.** When a reminder is sent, does the person fix their posture sooner than
they would have anyway? In a reminders-off block, the moment a reminder *would* have fired is the
control. The "Is it helping?" panel and `effect.csv` show, for each reminders-on condition:

- the median time from the reminder to sitting up, and the share corrected within the window
- the same, measured from the same point in reminders-off episodes. An off episode counts if it
  was still going at that condition's delay; with a 20 s delay, an off episode fixed at 25 s took 5 s.

Episodes where the person left, paused, or the block ended before they sat up are **censored**: they
aren't counted as corrections and are reported separately.

**2. Overall.** Does the person slouch less in total with reminders? Compare per condition:

- `bad_posture_pct`
- `slouch_min_per_hour`
- `sustained_per_hour`
- `mean_episode_s`

`by_condition.csv` in the all-participants download has one row per participant and condition. Pivot
it for paired tests:

```python
import pandas as pd
from scipy import stats

rows = pd.read_csv("by_condition.csv")
wide = rows.pivot(index="participant", columns="condition", values="bad_posture_pct")
for condition in ["sparse", "moderate", "frequent"]:
    both = wide[["off", condition]].dropna()
    t, p = stats.ttest_rel(both["off"], both[condition])
    print(condition, len(both), round(t, 2), p * 3)  # Bonferroni for 3 comparisons
```

With about 10 participants, consider a permutation test instead, and report
effect sizes with confidence intervals.

## Downloads and the codebook

A participant's zip has a folder named after them. Every summary and table is recalculated from the
raw log on each download.

| File | One row per |
|---|---|
| `ticks.csv` | Second of use |
| `episodes.csv` | Episode of poor posture or phone use |
| `reminders.csv` | Reminder, sent or held back |
| `events.csv` | Other event: join, visit, calibration, block start/end, mark, pause, settings change, … |
| `summary.csv` | Block, condition, local day, and visit |
| `effect.csv` | Reminders-on condition compared with reminders-off |
| `log.jsonl` | The raw log, one JSON record per line |

**Download all data** adds `all_summary.csv`, `all_episodes.csv`, `all_effect.csv`,
`by_condition.csv` (the condition rows of `all_summary.csv`), and `protocol.json`.

Columns every table shares:

| Column | Meaning |
|---|---|
| `time_utc`, `time_local` | When, in UTC and in the participant's local time |
| `t` | Seconds since 1970 (UTC), for exact joins |
| `session` | A short code for the browser. One participant can have several. |
| `visit` | Which page load in that browser, counting from 1 |
| `block`, `condition` | The block number (continuing across days) and its condition; empty outside blocks |

### `ticks.csv`

| Column | Meaning |
|---|---|
| `status` | `good`, `slouching`, `leaning_in`, `tilted`, `phone`, or when Desk Buddy can't judge: `away`, `unclear`, `paused`, `no_feed`, `uncalibrated`, `starting`. While the camera is off, only changes are written. |
| `posture` | The decider's posture label: `upright`, `slouching`, `leaning_in`, `tilted` |
| `rule` | The threshold rule's label for the same second, for comparing Laya with the rule |
| `source` | Who decided: `laya` (live), `stored` (Laya's stored answers), `rule` |
| `p_upright` … `p_tilted` | Laya's probability for each label (empty when the rule decided) |
| `phone`, `phone_p`, `phone_place` | Phone in use; Laya's probability; where the detector saw it (`desk`, `hands`, `face`) |
| `head`, `lean`, `tilted`, `looking_down` | The levels described to Laya (head 0–3, lean 0–2) |
| `head_drop`, `lean_frac`, `tilt`, `look_down` | The measurements against calibration: fraction the head dropped, fraction closer to the screen, degrees of shoulder tilt, change in head pitch. Use these to tune thresholds. |
| `posture_ep`, `phone_ep` | Seconds into the current episode; empty between episodes |
| `rate` | Camera readings per second (about 15 is normal) |

### `episodes.csv`

| Column | Meaning |
|---|---|
| `kind` | `posture` or `phone` |
| `start_utc`, `start_local`, `duration_s` | When it started, and how long until the correction (or until it was cut off) |
| `end_reason` | `corrected`, or censored: `away`, `paused`, `no_feed`, `block_end`, `interrupted` (a gap, such as recalibrating or a server restart) |
| `posture_type`, `max_head_level` | The most common poor-posture label, and the deepest head drop level |
| `reminders`, `first_reminder_s`, `first_reminder_delivered` | How many reminders, when the first came (seconds into the episode), and whether it was sent (`False` in reminders-off blocks) |
| `corrected_after_reminder_s` | Seconds from the first reminder to sitting up |
| `upright_after_s` | How long the correction lasted before the next episode in the same block and visit |

### `reminders.csv`

| Column | Meaning |
|---|---|
| `id`, `kind`, `message` | The reminder |
| `delivered` | Sent to the participant (`False`: held back by a reminders-off condition) |
| `asked` | "Was this right?" was shown |
| `episode_s` | How long the episode had lasted when it fired |
| `answer`, `answer_delay_s` | `right` or `wrong`, and how many seconds later |
| `receipt_notification`, `receipt_sound`, `receipt_visible` | What the browser reported: a notification was shown, the sound played, the Desk Buddy tab was visible |
| `corrected_after_s`, `episode_end_reason` | When the person sat up after this reminder, and how the episode ended |

### `summary.csv`

| Column | Meaning |
|---|---|
| `scope`, `key` | `block` (number), `condition` (name), `day` (local date), or `visit` (`session#visit`) |
| `scheduled_day`, `repeat` | Blocks: the field day that started it; whether the condition was already done |
| `logged_s`, `judged_s` | Seconds logged, and seconds where posture was judged |
| `good_pct`, `bad_posture_pct`, `slouch_min_per_hour` | Share of judged time in good and poor posture; minutes of poor posture per hour |
| `slouching_s`, `leaning_in_s`, `tilted_s`, `phone_s` | Seconds of each |
| `away_s`, `unclear_s`, `paused_s`, `pauses` | Time Desk Buddy couldn't judge, and how often the participant paused |
| `posture_reminders`, `phone_reminders`, `suppressed_reminders`, `reminders_per_hour` | Reminders sent, held back, and the rate per judged hour |
| `answered_right`, `answered_wrong`, `unanswered`, `self_precision_pct` | "Was this right?" answers; precision = right ÷ answered |
| `posture_episodes`, `sustained_episodes`, `sustained_per_hour`, `mean_episode_s` | Posture episodes; those at least the reference length |
| `reminded_episodes`, `median_response_s`, `corrected_within_window_pct` | Episodes with a sent reminder and how fast they were corrected |
| `laya_rule_agree_pct`, `source_*_pct` | How often Laya and the rule agreed, and who decided |

### `effect.csv`

| Column | Meaning |
|---|---|
| `kind`, `condition`, `delay_s`, `window_s` | The reminders-on condition, its reminder delay, and the analysis window |
| `n_reminded`, `n_censored` | Episodes with a sent reminder, and how many ended without a correction |
| `median_response_s`, `corrected_within_window_pct` | Time from the reminder to sitting up |
| `off_n`, `off_censored`, `off_median_response_s`, `off_corrected_within_window_pct` | The same, from the same point in reminders-off episodes |

## Joining with surveys and video labels

- **Surveys and task scores** (external forms): key each response by participant ID and block
  number. Join on `participant` and `key` where `scope == "block"` in `summary.csv`.
- **Video labels**: the `mark` event in `events.csv` with your sync note gives the log's time for
  the moment you marked. Align the annotators' timeline to it, then join their labels to `ticks.csv`
  by second (`t`). Compare their labels with `posture` (Laya) and `rule` to answer whether Laya beats
  the rule, and use them to score reminder precision and missed episodes.

## Withdrawal and deleting data

- A participant can press **Delete my data** on their page at any time. That removes every visit
  and day they took part, and they leave the study. **Leave study** stops recording but keeps what's
  saved.
- **Delete participant** (on the participant's Results tab) does the same. The ID stays reserved and shows as
  withdrawn, so it's never reused and the old invite stops working.
- Study data isn't deleted automatically. Delete it when the study's retention period ends.

## Good to know

- Don't deploy during a lab session. A restart keeps the block running, but the log has a gap and
  any open episode is marked `interrupted`.
- The hosted app judges with Laya's stored answers (`source = stored`), which match live Laya.
- Reminder ids restart when the server restarts. Feedback is matched to the most recent reminder
  with that id in that browser, so this doesn't mix them up.
- The tables count one tick as one second. `logged_s` can be lower than wall-clock time if the
  camera was off.
