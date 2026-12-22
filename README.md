# Engagement Cohort Lab

A funnel is only as honest as its denominator. Compare the bundled event fixtures, trace the eligible population through each stage and export the aggregate.

## How the funnel earns its denominators

**Data path.** Validate and map the event table → select UTC acquisition and observation boundaries → anchor each user to their first instance of the entry event → accept subsequent stages only in strict timestamp order and inside the follow-up limit → compare the application counts to an independent SQLite query. The SQL reconstruction uses a window function for the first event and an indexed lookup for the next valid timestamp. A cohort must have both a full acquisition bucket and complete follow-up to enter the comparison. A user with several sessions remains one user; an event count is not the funnel denominator.

**Validation and tradeoff.** On the fictional replay the 212 events and 111 sessions belong to an activity view with 80 active users. The selected funnel is a different question: 40 eligible entry users, then 30 and 20. This is why the final stage is half of entry users but two-thirds of the preceding stage. The separate historical example uses monthly purchase returns, not browser sessions; January’s three offsets are counts at different times, not mutually exclusive groups. A live adapter or acquisition-channel comparison would need its own mapping and checks for late events and completeness.

**Reproduce.** With Python 3.12 (including SQLite) and a browser, run `python3.12 -B app.py --port 0` from the repository root. At the printed address, open `/journey`, select the bundled fictional Journey sample and check the stage counts and percentages. Then inspect the separate purchase cohort report and export an aggregate. Stop with Ctrl+C. The checked historic purchase aggregate is attributed to [UCI Online Retail](https://doi.org/10.24432/C5BW33); the replay has no live analytics accounts or customer rows.

## Case study

[Portfolio case index](https://opposite-pudding-f4d.notion.site/Will-Patel-Projects-Life-Selected-Cases-43d98b9d1809817ba545c5c5d28013b0)

## Sources and redistribution

Portfolio demonstration. Copyright remains with the author; no public reuse license has been granted. See source notices for third-party data.

Included references: [DATA_SOURCES.md](DATA_SOURCES.md).
