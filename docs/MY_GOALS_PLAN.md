# My Goals: build plan

Layout: Option C, "Path to the goal" (Dallin, 2026-12-30).
Design: https://claude.ai/artifact/ELf6Rn9W8jub8BzTBeJdQ5

Nothing goes live, and nothing touches the production database, until Dallin says so.

## Decided
- Goal revenue matches the IS #'s tab: renewals in, upsells out, Completed or Pending first service.
- Stretch goals for everyone. The gap to $20M is shown, never scaled away.
- Monthly goals rise every month from February to July. Months that broke the climb share
  their total with their neighbours; the year goal does not change. Booked leave can still lower a month.
- Page order: today and this month on top, the year path as the main picture, then months and earnings.

## Refresh
The existing Sync button is the wrong tool: it reruns every data source for the whole company, managers
are limited to once an hour, and it changes the numbers on every tab.

My Goals gets its own small refresh instead:
1. It asks FieldRoutes only for subscriptions added since the last full sync. It only reads.
2. It saves them in a new table, `goal_live_sales`, that only My Goals uses. It never writes to
   `subscriptions`, `customers` or the sync watermark, so every other tab, and payroll, stays as it is.
3. The page shows sales up to the last full sync from the dashboard's own data, plus newer ones from the
   new table, matched by subscription ID so a sale can never count twice.
4. The next full sync takes over as the source, and the live rows it covers are cleared.

Rules:
- One refresh serves everyone. If anyone refreshed in the last 60 seconds, the click gets that result.
- The page also refreshes itself every 5 minutes while it is open and on screen.
- About 11 FieldRoutes requests each (9 offices plus the details). Even one a minute for 12 hours is about
  8,000 a day, against the 180,000 daily limit all our apps share.
- If a full sync is running, or FieldRoutes does not answer, the last number stays with its time and a plain message.
- "Needed today" is set at the start of the day and holds still. Only sold and to-go move.
- A sale shows once its first service is booked, the same rule as the IS #'s tab. An info icon says so.

## Build steps
1. **Storage.** New tables only: goals, goal change history, live sales. No existing table changes.
2. **Goals from live data.** Calculate on the server with `goals.py`. Recalculating never overwrites an
   edited or confirmed goal.
3. **Refresh.** As above, with its tests, before any screen uses it.
4. **Agent page.** Option C, computer and phone, plus day off, behind, goal hit, and no confirmed goal yet.
5. **Manager Goals section in Settings.** Table, edit goal, months, working days and note, confirm, reset
   with a second step, open any agent's page, and an on/off switch per agent (off to start).
6. **Access.** Agents can only ever get their own numbers, checked on the server. Managers need a new Goals permission.
7. **Checks.** All tests; month and year to date against the IS #'s tab for at least 3 agents; signed in as an
   agent, try to reach someone else's numbers, including by direct request; confirm a refresh leaves
   every other tab's numbers identical.
8. **Review.** Dallin tries it on this computer. Then stop.
9. **Go live, on his OK.** Back up the database, deploy with every agent switched off, managers review and
   confirm goals, then switch on the pilot agents.

## Still needed from Dallin
- Open questions about individual agents' goals (kept out of this file on purpose).
- Whether July 5, 2027 (Monday) is also closed.
- Pilot agents, and who can edit goals.

## Not in this version
Leaderboards, contests, notifications, conversion or contract-value goals, Twine or lead-assignment changes.
