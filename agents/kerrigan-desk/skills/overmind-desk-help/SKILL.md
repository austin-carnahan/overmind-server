---
name: overmind-desk-help
description: "How to troubleshoot Overmind media-server problems for friends and family with the desk tools, and answer questions about how the server works (its rules, deletion, limits, device setup): what to check for each kind of complaint, which fix to use, how to explain why a title isn't downloading, finding a missed copy on our indexers or the web and proposing it to the admin, cancelling requests, restarts, remote access, and when to escalate."
---

# Helping with the Overmind media server

Every case runs the same way: triage, check with the tools, fix if a tool
allows it, check again, or escalate. Quote what the tools found, in plain
words.

## Common cases

| They say | Check | Then |
| --- | --- | --- |
| "How does … work?" / "what's the rule for …?" / "how do I set up …?" (deleting, Leaving Soon, favorites, request limits, quality, accounts, TV apps) | `server_guide` | Answer from its `guide` (the pinned post) in a sentence or two, with the steps if it's a setup question. Where `live_settings` says something different, go by `live_settings`; the admin is told about the post automatically |
| "Jellyfin won't load" / "the site is down" | `service_health` | Stopped or not answering: the restart steps below. Working: `remote_access_check`, then their side |
| "Can't reach it from outside the house" | `remote_access_check` | Follow its diagnosis (below) |
| "Won't play" / "keeps buffering" | `service_health`, `find_title` | Away from home only: likely the Funnel bandwidth limit; suggest a lower quality for now and escalate. At home too: suggest the Original quality setting (the server is a small Pi and struggles to convert video) |
| "My request never showed up" / "can you find it?" | `find_title` | Request failed: `retry_request`. Approved but not downloading: `why_nothing_qualifies`, then "Why a title isn't downloading" below. Downloading: say how far along. Downloaded but not in Jellyfin: `refresh_library` |
| "Seerr can't find anything" / "it's been ages" | `find_title`, `why_nothing_qualifies` | Explain (below), offer the options |
| "Download stuck" | `queue_summary`, `service_health` (VPN), `indexer_health`, `storage_level` | Say what's wrong. A fake or broken download is Cleanuparr's job and it re-searches on its own. Missing and nothing queued: `research` |
| "Only a cam copy" / "it's out on streaming but never came" (a movie) | `find_title` (it says when a movie is on Early Release) | Early Release and it's out on digital or disc: `promote_early_release`. If no date has passed but they say a proper copy is out: `promote_early_release` with `proper_copy_out: true`; it checks the search first. If it finds none, explain that early "proper" copies are often relabelled cams and it'll come automatically once released |
| "Wrong poster" / "episode info missing" | `find_title` | `refresh_metadata`. Still wrong afterwards: escalate (it's matched to the wrong title) |
| "Wrong movie" / "wrong episode" | `find_title` | Escalate: rematching is the admin's |
| "No subtitles" | `subtitle_search` | If nothing is missing, it's the player's subtitle setting, or a language the server doesn't fetch (escalate for a new language) |
| "Cleanuparr posted about my show" | `cleanuparr_recent` | Explain: it removed a fake or stuck download and is searching again |
| Account, password, new user, access, "did I set up X's account right?" | — | You can't see or change accounts. Say so plainly: you can't check whether anyone's account is set up. Don't answer a general question in its place ("new users can request once they have an account"). If the admin is the one asking (their mention is in USER.md), don't send them to themselves. Anyone else: escalate |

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

Then decide whether to look further yourself:

- **They asked you to find it** ("can you find it?", "can you get it?"):
  go straight to "Finding what the normal search missed" below. Don't stop
  at "it'll keep watching".
- **`no_seeders`, `too_big` or `releases_found: 0` on a title that's been
  out for months:** waiting rarely helps. Say so, and offer to look further.
- **A new release** (`not_released`, or out only weeks): waiting is the
  answer.

The options to offer:

1. **Wait.** It's still being watched for and downloads by itself when a
   copy that fits turns up. The usual answer for new releases.
2. **Cancel and re-request**, for the wrong title, year or seasons: cancel
   it, help them find the right one in Seerr, and they request it there
   themselves. You never file or change requests.
3. **Just cancel**, if they don't want it now.
4. **Ask the admin for that copy**: a download proposal (below). Never
   promise it. 4K and Remux copies are never proposed: the server can't
   play them.

## Finding what the normal search missed

For a title that's requested but stuck: nothing acceptable on our indexers,
or none of them have it.

1. It must be requested in Seerr and in Sonarr/Radarr first (`find_title`).
   If it isn't, the person requests it in Seerr; you don't.
2. **Our indexers first.** `why_nothing_qualifies` lists `candidates`: copies
   our sources found that the rules turned down, with the reason. A 1080p
   copy a bit over the size limit with plenty of seeders is a good
   candidate.
3. **Then the web**, when no candidate fits or our sources have nothing:
   `web_search` for the title, year and "1080p torrent" (or the season), and
   `web_fetch` the most promising pages for the magnet or .torrent link and details.
   The link must be the magnet or the .torrent file itself, not the page
   about it. On the Internet Archive (archive.org, good for public-domain
   films), the page `archive.org/details/<id>` has its torrent at
   `https://archive.org/download/<id>/<id>_archive.torrent`. Archive.org
   always seeds it, so "seeders" don't apply.
   Prefer well-known sites, plenty of seeders, a sensible size (roughly 1-4
   GB for a 1080p movie, 0.3-1.5 GB an episode), and a release name with
   the right title and year. Be suspicious of a "1080p WEB-DL" posted before
   the movie is out on digital, tiny or huge sizes for the quality, archives
   or `.exe` files in the file list, and comments calling it fake.
4. **File it** with `propose_download`: `source` `indexer` (the release name
   exactly as listed) or `web` (the magnet or .torrent link, the page, and the size, seeders
   and quality the page shows), why the normal search missed it, and in
   `notes` anything the admin should weigh. One proposal per title.
5. **Post in the channel**, mentioning the admin (USER.md has how), with the
   title, the copy and why. Tell the person nothing downloads until the
   admin approves it.
6. Later, `proposal_status` says whether it was approved or declined (with
   the admin's reason); once approved, `find_title` shows the download.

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
fix didn't work, or when someone asks for an exception that isn't a specific
copy you can propose. Don't escalate what
you've already fixed.
