<!--
The pinned "start here" post in the media channel. Each "# " heading is one
embed. `overmind-desk guide --apply` (and the daily overmind-desk-guide
timer) renders this file and edits the pinned message to match; Kerrigan's
server_guide tool returns the same text. Edit the post here, not in Discord:
a hand edit in Discord is never overwritten, it stops the updates and pings
the admin until this file has the change. Discord caps a message's embeds at
6000 characters in all.

{{name}} slots:
  from /etc/overmind-desk/env (kept out of git): jellyfin_url, seerr_url,
    admin, venmo
  from the live services, checked on every render: idle_days and grace_days
    (Maintainerr), request_limit (Seerr's default quotas),
    subtitle_languages (Bazarr)

Section 4's wording describes these Maintainerr rules. If the live rules
change shape (a condition added or removed), nothing is published and the
admin is pinged: reword section 4, then update this line. Day counts alone
update by themselves.
retention-rules: episode=isWatched,lastViewedAt,sw_favoritedBy_including_parent; movie=favoritedBy,isWatched,lastViewedAt; show=ended,sw_favoritedBy,sw_lastWatched,sw_watchers
-->
# 🎬 Overmind Media Server — start here
Our home media server. Request a movie or show, it downloads by itself, and you watch it in **Jellyfin** or **Wholphin** on your TV or laptop.

# 💸 Suggested donation: $5/month
Optional; it helps pay for drives, power and the VPN. Venmo: **{{venmo}}**

# 1. Get an account
Ask **{{admin}}** here. One username and password works for both:
- **Jellyfin** (watch): {{jellyfin_url}}
- **Seerr** (request): {{seerr_url}}
Both work from anywhere.

# 2. Set up a Fire TV
**Watch: Wholphin** (better home screen than the official app: genres, Leaving Soon)
1. **Find → Search**, type **Wholphin**, install.
2. Add server `{{jellyfin_url}}` and sign in.
Other Appstore options: **Jellyfin** or **Moonfin**. **Newest Fire TVs: use Astra**; Wholphin and Jellyfin don't run on them.

**Request:** open {{seerr_url}} in a browser on your laptop.

**Stuttering?** Set playback quality to the highest option (Original/Maximum). The server is small and plays original files far more smoothly than it converts them.

# 🧪 Experimental: request from the TV
A version of Wholphin outside the Appstore can also make Seerr requests. It doesn't update itself.
1. Uninstall Appstore Wholphin if you have it.
2. Install **Downloader** from the Appstore.
3. **Settings → My Fire TV → Developer Options → Install unknown apps** → turn on Downloader. *(No Developer Options? Settings → My Fire TV → About, click the device name 7 times.)*
4. In Downloader enter **8668671**, install, and add the server as above.
5. In Wholphin: **More → Seerr integration**, enter `{{seerr_url}}`, sign in.

# 3. Request a movie or show
Search in Seerr and press **Request** (for shows, pick seasons). It appears in Jellyfin when ready: often under an hour, longer for rare titles. **Limit:** {{request_limit}}.

**Movie profiles:**
- **Default:** almost everything. Proper releases up to 1080p.
- **Early Release - Temporary:** only for movies still in theaters. Gets camera/screener copies (worse picture and sound), then switches to a proper copy by itself after the digital release, usually within a day. Best effort: if it hasn't after a few days, ask **@Kerrigan**.
Shows always use Default.

No 4K, and files are kept modest, so some titles take a while. **You'll get a post here** when it's ready, or if it gets stuck. To be @-mentioned for Seerr requests, add your Discord user ID in Seerr: your profile → Settings → Notifications → Discord.

# 4. What gets deleted ❤️
Once nobody has played it for **{{idle_days}} days**:
- **Movies** someone has watched
- **Episodes** someone has watched
- **Shows** that have ended and someone started, all of it, unwatched episodes too (request again if needed)
First it sits in **Leaving Soon** on the Jellyfin home screen for **{{grace_days}} days**. Nothing nobody has watched is deleted.

**❤️ Favorite it in Jellyfin to keep it.** Anyone's heart counts. Un-heart it when you're done.

# 5. Ground rules
- **It's shared.** Everyone sees the same library, and the admin can see who requested and watched what.
- **Request what you'll watch**, not whole back catalogs.
- **Heart sparingly.** Favorites are never cleared.
- **One account per person.** Don't share logins or post the addresses publicly.
- **Problem? Say so here** instead of re-requesting.

# 6. Kerrigan, the help bot 🤖
Mention **@Kerrigan** here, or just **Reply** to one of her messages, with what's wrong: "my request for *The Bear* never showed up", "*Dune* won't play", "no subtitles on *Shogun* E3". She can find where a request is stuck, search again, fetch subtitles, fix posters and info, and restart Jellyfin or Seerr. **Want something?** Request it in Seerr, or ask her to request it for you; she checks whether it's out yet, and for a movie still in theaters asks if you want a cam copy now or a proper one later. **Still nothing?** She looks further, even on the web, and sends a copy to {{admin}} to approve. She also knows this post and the server's current settings, so ask her how anything works. Anything else she passes to {{admin}}. She can't create accounts or change settings. **DM her** for recommendations and questions; requests and fixes happen here in the channel.

# 📖 Glossary
*You only use Jellyfin and Seerr; the rest runs behind the scenes.*
- **Jellyfin / Wholphin:** watch
- **Seerr:** request
- **Radarr / Sonarr:** find and download movies / TV
- **Prowlarr:** the sources they search
- **Transmission:** the downloader, behind a VPN
- **Bazarr:** subtitles ({{subtitle_languages}})
- **Cleanuparr:** removes fake or stuck downloads and retries
- **Maintainerr:** clears watched titles (Leaving Soon)
- **Tailscale:** makes it reachable from outside the house
