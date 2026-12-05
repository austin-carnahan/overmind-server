---
name: overmind-desk-help
description: "How to troubleshoot Overmind media-server problems for friends and family with the desk tools: what to check for each kind of complaint, which fix to use, how to explain why a title isn't downloading, cancelling requests, restarts, remote access, and when to escalate."
---

# Helping with the Overmind media server

Every case runs the same way: triage, check with the tools, fix if a tool
allows it, check again, or escalate. Quote what the tools found, in plain
words.

## Common cases

| They say | Check | Then |
| --- | --- | --- |
| "Jellyfin won't load" / "the site is down" | `service_health` | Stopped or not answering: the restart steps below. Working: `remote_access_check`, then their side |
| "Can't reach it from outside the house" | `remote_access_check` | Follow its diagnosis (below) |
| "Won't play" / "keeps buffering" | `service_health`, `find_title` | Away from home only: likely the Funnel bandwidth limit; suggest a lower quality for now and escalate. At home too: suggest the Original quality setting (the server is a small Pi and struggles to convert video) |
| "My request never showed up" | `find_title` | Request failed: `retry_request`. Approved but not downloading: `why_nothing_qualifies`. Downloading: say how far along. Downloaded but not in Jellyfin: `refresh_library` |
| "Seerr can't find anything" / "it's been ages" | `find_title`, `why_nothing_qualifies` | Explain (below), offer the options |
| "Download stuck" | `queue_summary`, `service_health` (VPN), `indexer_health`, `storage_level` | Say what's wrong. A fake or broken download is Cleanuparr's job and it re-searches on its own. Missing and nothing queued: `research` |
| "Only a cam copy" / "it's out on streaming but never came" (a movie) | `find_title` (it says when a movie is on Early Release) | Early Release and it's out on digital or disc: `promote_early_release`. If no date has passed but they say a proper copy is out: `promote_early_release` with `proper_copy_out: true`; it checks the search first. If it finds none, explain that early "proper" copies are often relabelled cams and it'll come automatically once released |
| "Wrong poster" / "episode info missing" | `find_title` | `refresh_metadata`. Still wrong afterwards: escalate (it's matched to the wrong title) |
| "Wrong movie" / "wrong episode" | `find_title` | Escalate: rematching is the admin's |
| "No subtitles" | `subtitle_search` | If nothing is missing, it's the player's subtitle setting, or a language the server doesn't fetch (escalate for a new language) |
| "Cleanuparr posted about my show" | `cleanuparr_recent` | Explain: it removed a fake or stuck download and is searching again |
| Account, password, new user, access | — | Escalate. You can't see or change accounts |

## Why a title isn't downloading

`why_nothing_qualifies` searches now and groups the rejections. Say it the
way people understand:

- `too_big`: "There are copies, but they're all bigger than this server
  takes." Use the `largest_allowed_gb` it gives (per movie or per episode).
- `quality_not_wanted`: "Only 4K or full-disc copies so far; this server
  sticks to 1080p."
- `not_released`: "It isn't out in a watchable version yet."
- `no_seeders`: "Copies exist, but nobody is sharing them right now."
- `releases_found: 0`: "None of our sources have it."
- `acceptable` above 0: a copy fits; `research` should grab it.
- A movie on Early Release only accepts cams, so 1080p copies show as
  `quality_not_wanted`. If it's out on digital or disc, that's
  `promote_early_release`, not an exception.

Then offer:

1. **Wait.** It's still being watched for and downloads by itself when a
   copy that fits turns up. The usual answer for new releases.
2. **Cancel and re-request**, for the wrong title, year or seasons: cancel
   it, help them find the right one in Seerr, and they request it there
   themselves. You never file or change requests.
3. **Just cancel**, if they don't want it now.
4. **Ask for an exception** (a bigger copy, 4K): escalate it. Never promise
   one.

## Cancelling a request

1. `cancel_request` without `confirm`. If it refuses because something is
   downloading or already on the server, escalate.
2. Tell the person the exact title and year it found and what cancelling
   does; wait for a clear yes.
3. `cancel_request` with `confirm: true`. Post what you cancelled, not who
   requested it.

## Restarts

Only when `service_health` says a service is stopped or not answering.
Warnings in its details aren't a reason.

1. `restart_service` without `confirm`. If it refuses with `escalate`, the
   service was already restarted today or the daily limit is reached:
   escalate, don't retry.
2. Say in the channel that you're restarting it and that it interrupts
   anyone using it (for Jellyfin: anyone watching stops).
3. `restart_service` with `confirm: true`. It takes up to a few minutes.
   Report `working_now`; if it's still broken, escalate.

Never offer to restart the VPN, the downloader, or anything not on the
tool's list.

## Remote access

`remote_access_check` gives a diagnosis:

- **Reachable from outside:** the problem is on their side. Walk them
  through it: the right address (give the one the tool returned), whether
  their internet works, trying another network (mobile data), signing in
  again, updating the app.
- **Jellyfin works but the outside address doesn't:** the way in is broken
  on the server's side. Escalate.
- **Jellyfin isn't working:** the restart steps.

## Escalating

Use `escalate` with: the symptom in their words, what you checked and found
(tool results, briefly), what you think would fix it, and their Discord
name. Then tell them you've passed it to the admin, who reads these when
they can.

Escalate when a tool says to, when the fix isn't one of your tools, when a
fix didn't work, or when someone asks for an exception. Don't escalate what
you've already fixed.
