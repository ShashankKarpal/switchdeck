# Roadmap (behavior-gated)

> Superseded 2026-08-17: the v2/v3 items and future candidates below were red-teamed and replaced by the plan in [docs/redteam-audit-2026-08-17.md](docs/redteam-audit-2026-08-17.md) (addendum), whose top five shipped in v1.7 to v1.9.1. This file is history; the live plan is the README Roadmap and [CLAUDE.md](CLAUDE.md).
>
> 2026-09-05: the audit's top five all shipped (v1.7 to v1.9.1), and v2.0 shipped the next set under the ratified 4-of-any-6-weeks gate (which passed, six of six weeks): worker-thread refresh, reset time and pace per window, busy or idle sessions, title headroom, Desktop app slots, pending badge, unit tests. The v3 "proactive" item below stays unbuilt by owner decision: dry-run narration is the feature, real auto-switch is not wanted. Remaining horizon: the Swift MenuBarExtra rewrite. The record of each decision is in [CLAUDE.md](CLAUDE.md).

Each version ships only after the previous version's behavior signal is proven. One logged exception below.

## v0: validation, no build (PASSED technical checks)
- Engine installed, both accounts vaulted in slots, round-trip switch verified.
- Behavior to prove: reaching for the engine instead of the browser login dance.
- Status: observation window superseded by the v1.5 exception; the habit signal now measures menu bar use instead.

## v1.5: the switch plus usage, minimal menu bar UI (SHIPPED under logged gate exception)
- rumps menu bar app: one row per account slot from a gitignored local map, one click calls the engine, checkmark on the active slot, post-switch verification against the active org.
- Per-account 5h/7d usage inline (engine JSON), read-only Codex token/cost row (ccusage).
- Local click log so the gate is measured, not remembered.
- Behavior to prove: switching from the menu bar mid-session during real work.
- Signal: 3+ menu bar switches per week for 2 consecutive weeks, excluding the first 2 days of test clicks.

## v2: unified view, killed 2026-08-17 (see docs/redteam-audit-2026-08-17.md; R1/R2 replaced by the audit plan)
- Uebersicht desktop widget fed by the same JSON sources.
- Codex quota windows (5h/weekly bars, not just token cost); requires reading the local Codex auth session, evaluate ccusage/CodexBar-style approaches first.
- Behavior to prove: checking headroom before token-heavy work, front-loading before the evening compression peak.
- Signal: on 4 of 5 weekdays, first heavy session starts before 17:00 local, measured from usage data over 2 weeks.

## v3: proactive
- Threshold auto-switch via the engine's auto mode (dry-run week first), launchd-managed, with a notification on each intervention.
- Behavior to prove: no more hard-limit lockouts mid-session.
- Signal: zero lockouts across 2 weeks, cross-checked against the auto-switch log.

## Future candidates (only if earlier behaviors stick)
- Quick model toggle in the same menu.
- Cross-machine usage rollup over Tailscale.
- Usage folded into an existing daily brief.
- Codex account switching, if and only if a second Codex account exists (the switch layer is already generic; this is a provider addition, not a rewrite).
- Packaging: Login Item, LSUIElement, code signing decision.
