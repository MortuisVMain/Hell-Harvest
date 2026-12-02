# Reward Tests Went Red on 2026-12-02: Fixtures Had a Hardcoded End Date

## Symptom
`python -m pytest core/test_reward*.py` gave 79 failures and `test_sentinel_suite.py::test_reward_campaigns_unit_tests`
failed, with the same result on a clean `origin/main` copy. The assertion text looked like mojibake
(`'������ ���������: ...' is not None`).

## Root cause
Not locale, not a leaked config. The mojibake was only the Windows console code page printing the Russian string
`Нельзя запустить: кампания закончилась.` (`PYTHONIOENCODING=utf-8` shows it). The fixtures used real-clock-relative
dates: `endsAt` / `earnableUntil` of `2026-12-01` (and `2026-12-30/31` in `test_reward_campaigns.py`). On 2026-12-01 the
campaigns became "ended" for `reward_watch._ended`, so every "visible, farmable" case was refused. CI was green only
because its last run (2026-11-29) predated the date.

## Fix
Fixture end dates moved to 2099 (as the other reward fixtures already do). Tests asserting "ended" keep their explicit
past dates (2026-11-19).

## Lesson
A fixture that must mean "still running" must not carry a near-term calendar date; use 2099 or derive it from `now`.
When a Russian assertion string looks garbled, rerun with `PYTHONIOENCODING=utf-8` before suspecting the code's decoding.
