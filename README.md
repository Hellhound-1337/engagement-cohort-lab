# Engagement Tracker

Twenty people finish the journey. That’s 50% of the 40 who entered and 67% of the 30 who reached the previous step. Open the sample funnel to see which question each number answers, then check the observation window before comparing cohorts.

## Run locally

From the repository root with Python 3.12 and SQLite, run the focused test, then start the browser demo.

```sh
python3.12 -B -m unittest discover -s tests -p 'test_journey.py' -v
python3.12 -B app.py --port 0
```

At the printed address, open `/journey`, select the bundled fictional Journey sample and check the stage counts and percentages. Then inspect the separate purchase cohort report and export an aggregate. Stop with Ctrl+C. The checked historic purchase aggregate is attributed to [UCI Online Retail](https://doi.org/10.24432/C5BW33); the replay has no live analytics accounts or customer rows.

## Who counts at each step

**Data path.** Validate and map the event table → select UTC acquisition and observation boundaries → anchor each user to their first instance of the entry event → accept subsequent stages only in strict timestamp order and inside the follow-up limit → compare the application counts to an independent SQLite query. The SQL reconstruction uses a window function for the first event and an indexed lookup for the next valid timestamp. A cohort must have both a full acquisition bucket and complete follow-up to enter the comparison. A user with several sessions remains one user; an event count is not the funnel denominator.

**Validation and tradeoff.** On the fictional replay the 212 events and 111 sessions belong to an activity view with 80 active users. The selected funnel is a different question: 40 eligible entry users, then 30 and 20. This is why the final stage is half of entry users but two-thirds of the preceding stage. The separate historical example uses monthly purchase returns, not browser sessions; January’s three offsets are counts at different times, not mutually exclusive groups. A live adapter or acquisition-channel comparison would need its own mapping and checks for late events and completeness.

[Case study and screenshots · private access](https://app.notion.com/p/43298b9d1809814386dddbb780390bea)

## Sources and redistribution

Private review snapshot; no public distribution license is granted here.

Included references: [DATA_SOURCES.md](DATA_SOURCES.md).
