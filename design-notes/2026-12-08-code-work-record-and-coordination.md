# Code work: record, coordination and workers

**PARTIAL.** Decided 2026-12-08. The GitHub dashboard, its Agent field and the
`austin-claude` App are live. Ceremonies run from Overmind aren't built yet.

## Decision

**GitHub issues and pull requests are the record for code work.** Paperclip
and the agent harnesses on Overmind coordinate that work; they don't replace
it. This narrows the
[orchestration research](overmind_agent_orchestration_research.md), which
proposed Paperclip as the canonical work system of record. For code, that
record is GitHub. Paperclip can still own execution state (runs, assignments,
reviews in flight) and non-code work. That matches the
[work-item convention](../services/paperclip/README.md#work-item-convention):
durable intent and results stay outside Paperclip.

## Roles

| Role | Who | Where |
| --- | --- | --- |
| Work record | GitHub issues and PRs, one repo per project | GitHub |
| Developer coordination | Austin's Dashboard (a GitHub Project) and its Agent field (Ready, Needs answer), issues and PRs | GitHub |
| Main worker | Claude Code on the work Claude seat: a daily scheduled run picks up issues whose Agent field is Ready, works them in parallel worktrees, and opens PRs as `austin-claude[bot]` | Austin's Mac (awake at the scheduled time) |
| Reviewer | Copilot code review or another review agent (to be chosen) | GitHub |
| Ceremonies and org-level coordination | An OpenClaw/Hermes agent and/or Paperclip routines: standup, refinement prompts, sprint review and retro notes | Overmind, always on |

Light scheduling of the main worker stays in the vendor apps (the Claude
desktop app's scheduled tasks) because frontier subscriptions restrict use
from other harnesses: Anthropic's terms have barred third-party harnesses
from subscription logins since February 2026. Coding agents can join Paperclip
later if those terms loosen or another coding agent joins the workforce.

Details of the dashboard, sync and App live in Substrate
(`~/Code/substrate/board/`), because they serve every project; where agents
run and why is in `board/agent-runner.md` there.

## Open items

- **Dashboard access for Overmind agents.** GitHub Apps and fine-grained
  tokens can't read or write a *personal* GitHub Project, so an Overmind agent
  with its own credential (AGENTS.md rule 11) could see issues and PRs but not
  the board's Status, Sprint or Effort. Planned fix: move the dashboard to the
  beep-boop-labs organization, where Apps and scoped tokens work and project
  item webhooks exist.
- Choose the reviewer.
- Remote Control (steering the Mac's sessions from the phone) waits on the
  work Claude organization's Owner.
