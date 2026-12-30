# My Goals: launch steps

Status: committed on the `my-goals` branch. Not pushed, not live.
Step 2 is the launch. Everything before it changes nothing on the site.

## Before launch
Needed from Dallin:
- An explicit "go" for steps 1 and 2.
- Which agents go first, and who besides Dallin can edit goals.

Before those agents' goals are confirmed (step 5), not before launch:
- The open questions about individual agents' goals (kept out of this file on purpose).
- Whether July 5, 2027 is closed. New Year's Day is counted as open. (`closed_days` in `src/isadash/goals.py`)

Pick a quiet time: the site restarts for a few seconds. Not at the start or end of a shift, not during a
payroll run, and not around the 5 AM sync.

## 1. Back up the database (Claude, on Dallin's go)
Runs `scripts/backup_db.py` on the server while the site stays up. The copy goes in `data/backups/`.
From Git Bash, in the project folder:

    ssh root@DROPLET \
      "sudo -u isdash /home/isdash/brooks-is-dash/.venv/bin/python - --name before-my-goals" < scripts/backup_db.py

Go on only if the last line starts with `OK`.

## 2. Deploy (Claude, on Dallin's go)
1. `git fetch`. If `main` has moved, merge it into `my-goals` and run all the tests again.
2. Merge `my-goals` into `main` and push. GitHub runs the tests, then the server updates itself. If the
   new version doesn't start, the server puts the old one back.
3. The first start adds three empty tables: `agent_goals`, `agent_goal_history`, `goal_live_sales`.
   No existing table is changed.

Agents see nothing new: the tab is off for everyone and there are no goals yet.

## 3. Check the live site (Dallin, about 5 minutes)
- [ ] Home and Agent Metrics, IS #'s open as usual. Write down one agent's month to date.
- [ ] Settings has a Goals section.
- [ ] An agent (or Settings, Users, Preview) shows no My Goals tab on their usual page. Dallin's own preview
      does show the tab, because Dallin holds the Goals permission.

## 4. Calculate and test (Dallin)
Best after the 5 AM sync on January 1 or later, so all of 2026 counts. It can be done sooner and
recalculated then: goals nobody has edited or confirmed move, the rest stay.

- [ ] Settings, Goals, 2027, **Calculate 2027 goals**. Expect 24 agents and a total near $19,025,000.
      The approved table was run December 30, so small moves are normal. If an agent moved by more than
      about $50,000, stop and ask why before confirming.
- [ ] **First real test of Refresh.** Until now it has only run on made-up sales. After January 1, open an
      agent's page from the Goals section, pick a sale FieldRoutes shows today with its first service booked,
      and press Refresh. It should be counted, with the time updated.
- [ ] IS #'s month to date from step 3 hasn't changed because of the Refresh.
- [ ] The next morning, after the sync, sold on My Goals matches IS #'s for that agent.

## 5. Start the pilot (Dallin)
For each pilot agent: open the goal, check months and working days, **Confirm goal**, then switch on
"Agent sees it". Anyone else who should edit goals gets the Goals tick in Settings, Users.

Ask the pilot agents after a few days whether the number matches what they think they sold. Then switch
on everyone else.

## If something is wrong
- **One agent's page:** switch it off in Settings, Goals. It disappears for them right away.
- **The whole feature:** revert the merge on `main` and push (`git revert -m 1 <merge>`). The three new
  tables stay, unused. Saved goals are still there if it comes back.
- **The database:** the backup is a last resort. Restoring it loses everything saved since step 1, clock
  punches included, so only do it for real damage and with Dallin's OK.

## Settings that can be tuned
All at the top of `src/isadash/goals.py`; a change is a normal deploy, then Recalculate.
Stretch 10% to 25% (15% when no milestone fits), $250K milestones, last year 65% / year before 35%, 3 weeks
off, closed days, months rising at least 2% February to July, pace labels at 5% and 15%.

## Not finished
- Refresh against the real FieldRoutes (step 4).
- No screen for the settings above.
- Names in `no_goal` (agents who left) are a list in `goals.py`. A disabled login is left out on its own.
