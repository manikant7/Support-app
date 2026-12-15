# 8. Store when a timer is due, not how much time has passed

**Status:** accepted

**Context.** Service levels count working time, with pauses, holidays and daylight saving time. Lists must sort a
million tickets by what is due next.

**Decision.** A running timer stores when it started, the working seconds used before that, and the
moment it will be due. These only change when something happens to the ticket. Whether a timer is overdue is
worked out when someone looks.

Timers react to the category of a status, not its name. The resolution time pauses while waiting. The first
response never does, because otherwise a ticket could be parked without an answer.

**Consequences**
- Nothing runs every minute, and an idle worker cannot make times wrong.
- Sorting uses an index on the ticket.
- A change to a calendar needs a job that recalculates running timers.
- New targets do not change existing tickets by themselves, so a promise does not change afterwards.
- Warnings before something is due (planned with notifications) need a scheduled check.
