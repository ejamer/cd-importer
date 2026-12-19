# cd-importer

Rips audio CDs into `~/Music`, matching the existing library's folder and
ID3 convention (see README.md for the exact convention and usage). This
file is operating notes for Claude, not user-facing docs.

## How to run an import

```
cd ~/Documents/GitHub/cd-importer
python3 rip_cd.py --dump-tracklist /tmp/plan.json   # identifies disc, no rip
```

1. Read the dumped plan: artist, album, genre, disc N of M, full tracklist.
2. Sanity-check it before touching the drive:
   - Track count matches what `cdparanoia -d /dev/sr0 -Q` reports.
   - Artist spelling isn't a MusicBrainz stylization (fancy Unicode,
     unexpected casing) — the script auto-normalizes to `--artist` when
     you pass one, but the disc-ID auto-path has no such reference, so
     eyeball it.
   - Genre populated, no obvious wrong-edition tell (track count off,
     wildly different date/region than expected).
   - Run `find_fuzzy_duplicate()` mentally / check `~/Music/` — the
     script's own fuzzy-duplicate check catches most of this, but a
     second look doesn't hurt.
3. If it looks right: `python3 rip_cd.py --tracklist-json /tmp/plan.json --yes`.
   That one look at the plan *is* the confirmation checkpoint — don't add
   extra prompts or re-confirm mid-rip. If something's off, fix the JSON
   (or rerun with `--artist`/`--album`/`--mbid` to get a better match)
   before the `--yes` run, not after.
4. Rips run a few minutes; use `run_in_background` for the actual
   `--yes` rip (not the `--dump-tracklist` preview, which is instant) and
   poll with TaskOutput rather than a long foreground wait.
5. Report the result path and track count; don't re-list files or re-dump
   tags unless something looks wrong.
6. `~/Music/library_manifest.json` regenerates automatically after every
   successful rip (`update_manifest()`, called near the end of `main()`)
   — nothing extra to do here; just know it happens, so don't propose
   rebuilding it by hand or writing a duplicate script for the same job.

If MusicBrainz has no DiscID match, the script falls back to needing
`--artist`/`--album` — ask the user for the CD's identity rather than
guessing from track lengths.

## Fallback when MusicBrainz has nothing (self-released/indie CDs)

Small/indie discs are often in neither the DiscID database nor text
search (`--list-candidates` empty). Expected, not a bug — don't retry
searches, move to this process:

1. WebSearch `<artist> "<album>" tracklist` — Bandcamp/Discogs are the
   best sources for small releases. WebFetch the page for the tracklist.
2. **Cross-check track durations against the physical disc** (`cdparanoia
   -d /dev/sr0 -Q` or `get_disc_toc()`) before trusting the source — should
   match to within a second or two, track-for-track. A mismatch means
   wrong edition/tracklist.
3. Hand-write the tracklist JSON (schema: any `--dump-tracklist` output;
   `mbid: null` is fine) and pass via `--tracklist-json`. Including
   `duration_sec` per track (from the source) makes step 2 an automatic
   check instead of eyeballed.
4. **Get explicit user go-ahead before ripping** — no MusicBrainz
   corroboration here, so this is the one case where the plan-review
   checkpoint should come from the user, not your own `--yes` judgment call.
5. Genre: infer from a quick artist search if not obvious, rather than
   leaving it blank.
6. **Cover art — always, don't skip.** No `mbid` means no Cover Art
   Archive lookup. Either set `cover_url` in the plan JSON to a direct
   image URL (Bandcamp: use the `_0` suffix variant of the `f4.bcbits.com`
   image for full resolution) before ripping, or drop a `cover.jpg` into
   the album folder by hand after. The script prints `*** WARNING: this
   album has no cover.jpg ***` if you skip this — treat that as an
   unfinished import, not optional cleanup.

## Multi-CD box sets (`--boxset`/`--save-to-boxset`)

Large budget box sets (seen: a 50-CD "Classica d'Oro" classical
anthology) are frequently catalogued badly per individual disc — even a
correct DiscID match can point at wrong track counts/durations for that
specific disc (see the gotcha below). Once a disc from a set is
correctly identified by hand:

1. Save it: `--save-to-boxset boxsets/<slug>.json` (plus `--volume-label`
   if you know the printed volume number). This stores the disc's real
   per-track durations as a TOC fingerprint alongside the confirmed
   tracklist — `boxsets/*.json`, plain JSON, safe to inspect/hand-edit.
2. Every later disc from the *same* set: try `--boxset boxsets/<slug>.json`
   first. If the physical disc's TOC matches a cached volume (track
   count + durations, ~3s tolerance), the plan comes straight from the
   cache — no network call, no re-identification risk. Falls through to
   normal identification if it's an unseen disc, so this is always safe
   to try first for a set you've started caching.
3. **Cover art**: budget box sets commonly have zero per-disc art, only
   a photo of the outer box (confirmed on the Classica d'Oro set —
   searched specifically for one disc's exact track combination, found
   nothing disc-specific). Don't assume this from the box's cheapness
   alone — check per volume the way indie CDs get checked — but once
   confirmed, set the box's cover as `default_cover_url` at the JSON's
   top level so every cached volume inherits it without repeating the
   URL (`volume_to_plan()` falls back to it when a volume has no
   `cover_url` of its own).

## Audiobooks / radio dramas (`--root ~/Audiobooks`)

Audiobooks live in `~/Audiobooks/`, a separate library from `~/Music`,
and **not** artist-nested: each title (or series) gets its own top-level
folder, matching what was already there (Doctor Who, Dalek Empire, Star
Wars...). First done for the BBC radio *The Hobbit* (5 CDs, 2026-10-22).

```
python3 rip_cd.py --root ~/Audiobooks --subfolder "" --tracklist-json plan.json --yes
```

- `--root` swaps the library root (`MUSIC_ROOT`) for this run and implies
  `--no-manifest` — the manifest describes `~/Music` only. `--subfolder ""`
  rips a multi-disc set to `~/Audiobooks/<Title>/Disc N/`.
- **Every audiobook rip ends with `audiobooks.py fixup`**, not just Big
  Finish ones (see the next section for the full key list). It flattens
  `Disc N/` into `D-NN Title.mp3`, applies the shared tag convention, and
  rebuilds the index. For non-Big-Finish titles, pass a meta JSON by hand:
  - TPE1 (`publisher`) = the author, e.g. "J.R.R. Tolkien" or "George
    Lucas";
  - TCOM (`writer`) = the dramatist/script writer, e.g. Michael Kilgarriff
    or Brian Daley;
  - `cast`, the original production `year`, and a reference `url`
    (Wikipedia, or the LibriVox catalog page);
  - `titles` to replace generic track names. Radio drama episodes become
    "Episode N - <Title>".

  A standalone title (`album` == `series`, e.g. The Hobbit) stays at
  `~/Audiobooks/<Title>/`. A series of them (Star Wars, H. P. Lovecraft)
  goes in `<Series>/<Series> NN - <Title>/` or `<Series>/<Series> - <Title>/`.
  All non-Doctor Who audiobooks were cleaned up this way on 2026-11-14,
  using `.work/normalize_other.py` as the worked example.
- Hand-edit the dumped plan before ripping: `genre` → `"Audiobook"` (same
  `TCON` as the pre-existing Star Wars set), and `artist` (album + every
  track) → the author alone. MusicBrainz credits audiobooks/dramatisations
  as e.g. "J.R.R. Tolkien dramatised by Michael Kilgarriff", which makes a
  bad grouping key.
- **Multi-disc sets: pin every disc to one release with `--mbid <id>
  --disc N`** once disc 1 has identified it. DiscID auto-ID matched
  *different editions* per disc on *The Hobbit* (disc 3 → a 4-disc German
  release, tagged "3 of 4"), since the same discs got pressed into several
  releases. Exception: if the pinned release's track count for a disc
  doesn't match the physical disc (`print_plan()`'s MISMATCH flag), fall
  back to plain DiscID auto-ID for that disc and take its tracklist if
  durations match — *The Hobbit*'s disc 5 had 9 tracks (music + a Tolkien
  interview) where the pinned release listed only 4. `mbid` then only
  affects cover lookup, which is skipped once `cover.jpg` exists from disc 1.
- Apostrophes are always straight (`'`), in tags and filenames — user
  preference. `straighten_apostrophes()` in `main()` normalizes every plan
  (MusicBrainz, boxset cache, or hand-written JSON) before dump/rip, so
  you don't need to fix this by hand.
- The drive can report "can't read a disc yet" right after a disc swap,
  and then `--dump-tracklist` builds the plan with no TOC check. Always do
  the foreground preview (no `--yes`) before ripping. It re-reads the disc
  and catches this.

## Doctor Who / Big Finish audiobooks (`audiobooks.py`)

The user is working through a stack of Doctor Who audio CDs (mostly Big
Finish, plus BBC Radio Collection ones; those differ, see the next
subsection). MusicBrainz is useless for Big Finish: no DiscID matches, at
best an empty 0-track stub. Don't bother with it. The user names the
release; Big Finish tracks are unnamed, so titles
are just `<Title> Track NN`. That makes this a normal checkpoint case, not
the indie fallback's "ask before ripping": the user naming the disc plus a
clean preview is the go-ahead.

```
python3 audiobooks.py plan <bigfinish release URL> --series "Doctor Who - <Series>" \
    [--number 1.04] [--disc N --discs M] -o .work/<slug>.json
python3 rip_cd.py --root ~/Audiobooks/"Doctor Who - <Series>" --subfolder "" --tracklist-json .work/<slug>.json      # preview
python3 rip_cd.py ... --yes                                     # background
python3 audiobooks.py fixup "<album dir rip_cd printed>" .work/<slug>.json
```

- Find the release URL by WebSearch (`bigfinish.com releases <title>`).
  Only the trailing numeric id matters: `/releases/v/x-<id>` resolves even
  when an old slug 500s or 404s. `plan` prints the Big Finish runtime next
  to the disc's; compare the two the way you'd compare durations.
- `--series` / `--number` must match the existing series folder in
  `~/Audiobooks` (`ls` it). Numbering conventions: Monthly Adventures uses a
  3-digit `NNN`; series-based ranges (Lost Stories, Eighth Doctor
  Adventures, Dalek Empire, Companion Chronicles, Destiny of the Doctor)
  use `S.NN`; Stage Plays and I, Davros use `NN`; Short Trips is
  `Volume NN` (pass `--number` explicitly whenever Big Finish's own label
  differs). `plan` turns Big Finish's "1.4" into "1.04". A brand-new series
  folder is fine, but mention it to the user.
- `fixup` does what rip_cd can't. It:
  - moves the album to `~/Audiobooks/<series>/<album>/`;
  - flattens `Disc N/` folders and names files `NN Title.mp3` (single
    disc) or `D-NN Title.mp3` (multi-disc), with TRCK `n/total` per disc;
  - writes the publisher (TPE1), series (TPE2), writer (TCOM), year (TDRC),
    blurb (TIT3), cast (`COMM:Cast:eng`, "/"-joined) and URL (`COMM::eng`);
  - saves the Big Finish WebP cover as a real JPEG `cover.jpg` and embeds
    it as APIC;
  - rebuilds the index.
  It's idempotent, so rerun it per disc on a multi-disc release (disc 2
  rips into `Disc 2/` and gets merged in). rip_cd's "no cover.jpg"
  warning is expected at the end of these rips, because `fixup` supplies
  the cover. The import is only unfinished if `fixup` itself warns.
- **The index is `~/Audiobooks/Audiobooks Index.xlsx`**: one row per
  release (Doctor Who and spin-offs on sheet 1, every other audiobook on
  sheet 2), regenerated from tags by a full rescan. `fixup` rebuilds it
  automatically. After any other change to `~/Audiobooks` (manual edits,
  non-Big-Finish rips like The Hobbit), run `python3 audiobooks.py index`
  so it never goes stale. The user keeps it as the reference for which
  stories they own.
- The index is written with openpyxl (installed `pip --user`,
  2026-11-14). The last column is a clickable Big Finish link.
- When rerunning `fixup` with partial metadata (or `{}`), anything not in
  the metadata keeps its existing value: cast, URL, blurb, writer, year,
  album name. A bug once dropped URLs on a bare rerun (fixed and
  restored). After bulk changes, verify every file, not just the first
  track of each album.
- Library normalized 2026-11-14 (54 releases, all now pass the convention
  above): Sirens of Time/Phantasmagoria numbers fixed (001/002, they had
  been swapped), DE204X merged into Dalek War Chapter 4 as disc 2, two
  wrong "Track NN" titles fixed, missing year/cast/blurb/art filled from
  Big Finish pages. Phantasmagoria's Big Finish page is gone (404); its
  existing tags are the source of truth.

### BBC Radio Collection (the TV soundtracks)

These *are* on MusicBrainz, with full per-scene tracklists, so they use the
normal `rip_cd.py --dump-tracklist` path, not `audiobooks.py plan`. Folder:
`~/Audiobooks/Doctor Who - BBC Radio Collection/Doctor Who - BBC Radio
Collection - <Title>/`, with no number. Worked examples: `.work/faceless-*`,
`.work/spacepirates-*` (2026-12-19).

- **DiscID can match the wrong release.** The BBC reused the standalone
  2-CD pressings inside the *Lost TV Episodes – Collection N* box sets. On
  *The Space Pirates*, disc 1 auto-matched "Collection Five" disc 13 of 14
  (2012, artist "Various Artists"). If the match is a box set, find the
  standalone release: `musicbrainzngs.search_releases(query='"<Title>" AND
  format:CD')` (the `--list-candidates` text search missed it). Then pin
  every disc with `--mbid <id> --disc N`, and check the track count and
  durations match as usual. The standalone release gives the right year,
  disc numbering (N of 2) and cover from the Cover Art Archive.
- Hand-edit the plan: `artist` (album and every track) → `"BBC
  Audiobooks"`, `album` → the series-folder name above, `genre` →
  `"Audiobook"`. Titles must read `Episode <Word>, <scene>`. Some releases
  already include it, others list bare scene names (*The Faceless Ones*),
  so add the prefix at each "Opening Titles" track. Also fix obvious
  MusicBrainz typos ("Conrol", "Luz") and add the missing space in
  "Telecine:Foo".
- Meta JSON for `fixup`: publisher `"BBC Audiobooks"`, writer = the TV
  serial's writer(s), main cast (the Doctor and companions), year = the
  CD's release year.
- Until disc 2 is ripped, `fixup` names and tags disc 1 as a one-disc
  release ("NN …", disc 1/1). Rerunning `fixup` after disc 2 switches it to
  `1-NN`/`2-NN` and x/2. This is expected, not a bug.

## Artist folders & the library manifest

The library was reorganized on 2026-09-16 from a flat `~/Music/<Album>/`
layout into Plex-compatible `~/Music/<Artist>/<Album>/` (170 albums into
87 artist folders), specifically **excluding** `Classical Music/`, which
stays flat with no artist level. `rip_cd.py` enforces this as the
ongoing default for every rip since — see the `album_dir` computation in
`main()` and `find_fuzzy_duplicate()`. Nothing extra to do for a normal
rip: MusicBrainz already gives a single clean `plan["artist"]` value
(e.g. "Various Artists" for a genuine compilation, the real name
otherwise), which is exactly the folder name used, sanitized the same
way as album names.

The one-time reorg itself had to make judgment calls the script doesn't
need to make going forward, because the *old* library's files (ripped
years ago by Banshee) had per-track `TPE1` only, no release-level
"album artist" tag anywhere — so which folder an album with several
distinct per-track artists belonged in wasn't mechanical:

- **Single artist with guest features baked into per-track `TPE1`**
  (e.g. "Dr. Dre featuring Eminem") **→ filed under the primary artist**
  (Dr. Dre's *2001*, P!nk's *Greatest Hits... So Far!!!*, Jay-Z's *The
  Black Album*, Neil Young's *Decade*, Jack Johnson's *Curious George*
  sing-alongs, *The Fellowship of the Ring* under Howard Shore despite
  one Enya track) — standard practice for artist albums with features,
  confirmed with the user before executing.
- **Genuine multi-artist compilations with no dominant artist → single
  "Various Artists" folder** (movie soundtracks — *Pulp Fiction*,
  *Forrest Gump*, *Boogie Nights*, *Austin Powers*, *The Faculty*, *Fear
  and Loathing in Las Vegas* — the Disney Icon series, the Kosovar
  refugees benefit compilation, *DJ Hero*'s Eminem/Jay-Z bundle with no
  single primary artist) — also confirmed with the user; this is the
  Plex/iTunes standard convention for compilations, and there's no
  `TCMP`/`TPE2` tag anywhere in this library to fall back on instead.
- Existing album folder names with an artist prefix baked in from the
  old flat-namespace disambiguation (e.g. "Queen Greatest Hits") were
  **left exactly as-is**, just nested under the artist folder — the
  user chose not to clean up the redundancy, so don't "fix" this later
  without asking again.

If a *new* rip ever produces a genuinely ambiguous case like these
again (rare — normally only happens with hand-built fallback plans for
indie/uncatalogued discs where you're choosing `plan["artist"]`
yourself), apply the same two rules rather than re-litigating them, but
still flag the choice to the user rather than silently deciding for a
brand-new artist folder.

`~/Music/library_manifest.json` (artists → albums → tracks, with
per-album average bitrate and per-track `title`/`artist`/`album`/
`album_artist`/`composer`/`performer`/`track_number`/`disc_number`/
`genre`/`duration_sec`/`bitrate_kbps`/`sample_rate_hz` — `performer` is
classical-only, read back from the `COMM` comment) is a full rebuild from
scratch every time (`update_manifest()`), not an
incremental update — simpler and can't drift out of sync, and cheap
enough (a few seconds of tag reads) given the library only grows one CD
at a time. It never fails a rip: a manifest error just gets logged, same
pattern as a missing cover.jpg.

## Classical: composer tagging (TPE1 = composer, performer moves to COMM)

Classical rips must have `composer` filled in on the plan — either the
top-level field (whole-album composer) or a per-track `"composer"`
override for a mixed-composer disc. This isn't optional housekeeping:
without it, `TPE1` is the only thing most players (Rhythmbox included)
group/browse by, and if it holds the *performer* — a different
soloist/orchestra/conductor per track — every one of them fragments
into its own "artist". That's the actual findability problem (first
tackled 2026-09-16 with TCOM/TPE2 alone, which turned out insufficient
since most players never look at those fields — fixed properly
2026-09-17 by swapping what TPE1 holds).

So, when `composer` is set: **`TPE1` is written as the composer**, not
the performer. The performer (soloist/orchestra/conductor — whatever
would previously have been in `TPE1`) is written to a comment instead
(`COMM`, English, no description — key ends up as `COMM::eng`) so it
isn't lost, just deprioritized. `TCOM` (per-track override or the
album-level `composer`) and `TPE2` (always the album-level `composer`,
e.g. "Various Composers" for a mixed-composer compilation) are also set,
for the smaller set of players that do look at those. Non-classical
(no `composer`): `TPE1` is the performer, exactly as before — nothing
changed there.

MusicBrainz doesn't give you `composer` for free: `release_to_plan()`
deliberately doesn't auto-derive it, because the release-level
artist-credit it already uses for `plan["artist"]` is the *performer*
for classical, and getting the real composer means resolving each
recording's linked work and that work's composer relationship — an
extra API call per track, for data that's already documented as spotty
for classical (see the gotchas below). So: fill in `composer` the same
way you already curate genre/cover for a classical disc — you generally
already know it (it's the whole reason you identified the disc), so
this is rarely extra research, just remembering to put it in the right
field instead of leaving it implicit in the artist/title text.

Retagging existing classical albums (done as a one-time pass twice —
first adding TCOM/TPE2 alongside the old performer-holding TPE1, then
swapping TPE1 to composer and moving the old TPE1 value to COMM once
TCOM/TPE2 alone proved insufficient): both passes worked directly on
the already-ripped files with mutagen, no re-ripping needed, since the
composer was already known/curated at rip time even where it hadn't
been written to the right field yet.

## Known gotchas (don't rediscover these)

- **Rhythmbox shows "Unknown" quality for new V0 VBR rips** (old 128kbps
  CBR files show fine). Not our bug — verified a valid `Xing` header is
  present and `mutagen` reads it correctly. It's a known GStreamer/
  Rhythmbox VBR-header limitation ([Debian #373154](https://bugs.debian.org/cgi-bin/bugreport.cgi?bug=373154),
  [Ubuntu #1654733](https://bugs.launchpad.net/bugs/1654733)), cosmetic
  only. User chose to keep VBR over switching to CBR to fix the display —
  settled, don't re-raise.
- **Multi-disc interleaving in Rhythmbox (`1,1,2,2,3,3...`) means a
  mistagged `TPOS` on one disc, not a Rhythmbox sorting bug.** Verified:
  `BBC Sessions` and the 3-disc *Live at the Gorge* sets use normal
  per-disc `TRCK` with correct `TPOS` (`1/2`/`2/2` etc.) and order fine.
  *Decade*'s Disc 2 had `TPOS=1/1` (original Banshee-rip error, should be
  `2/2`) — both discs claimed to be "disc 1", so it tied and fell back to
  a `TRCK`-only sort. Fix is always: check/correct `TPOS` on the affected
  disc, keep normal per-disc `TRCK`. Do **not** "fix" this with continuous
  cross-disc track numbering — tried that, it's unwanted and unnecessary.
  Decade is retagged correctly now; the other multi-disc albums were
  checked and are fine.
- **Per-track duration vs. MusicBrainz "recording length" routinely
  differs by a constant ~2s on every track** (standard CD inter-track
  pregap) — meaningless. `print_plan()` flags deviation from the disc's
  own median offset, not from zero, so this doesn't trip false positives;
  a genuine wrong-edition problem shows as an outlier relative to the
  rest of the disc.
- **`ffmpeg` here is a snap package** → private `/tmp`, can't see files
  another process wrote to the real `/tmp`. All work happens under
  `./.work` (under `$HOME`). Check `which ffmpeg` before assuming this
  still applies if the environment changes.
- **musicbrainzngs `includes=[...]` are picky per-endpoint**, not what
  the docs suggest: `/release/` wants `artist-credits` (not
  `artist-credit`); `/discid/` 400s on `media`/`tags` (returned by
  default there instead). Check `musicbrainzngs.musicbrainz.VALID_INCLUDES[<entity>]`
  before guessing at a new include.
- **MusicBrainz artist names are sometimes stylized** (e.g. "JAŸ‐Z" for
  "Jay-Z"), or in the artist's **original non-Latin script** (classical/
  international releases — e.g. "Пётр Ильич Чайковский" for Tchaikovsky).
  `normalize_credit()` fixes stylization against `--artist`, and falls
  back to a Latin rendering of `sort-name` when the credit name has no
  Latin letters at all (works even with no `--artist`, e.g. the disc-ID
  auto path) — but still check the dumped plan for anything neither
  handles.
- **Cover Art Archive doesn't have everything, even with a valid `mbid`**
  (404 is normal, not a bug — seen on an obscure classical reissue).
  When it fails: query `get_release_by_id(mbid, includes=["url-rels"])`
  for a linked Discogs release, then Discogs' public API
  (`api.discogs.com/releases/<id>`, no auth needed) for `images[].resource_url`
  — Discogs' own web pages 403 generic fetchers, but the API doesn't.
- **Release-candidate track-count matching** must compare the specific
  medium being ripped, not the sum across all media — a boxset with the
  right total can have the wrong count on disc 1 alone.
- **A DiscID match can point at genuinely bad MusicBrainz data**, not
  just an ambiguous one — seen on a disc in a large (50-CD) budget
  classical box set: matched via DiscID (so the right physical disc),
  but the medium's track-count was wrong (8 vs. 10) *and* the 8 listed
  durations didn't match the disc's real ones either (not the usual ~2s
  pregap offset — genuinely different). Both of `print_plan()`'s
  safeguards (track-count mismatch, duration-outlier flag) caught this
  correctly; trust them over the match. Large/obscure box sets are
  higher-risk for this than mainstream single releases — a third-party
  fallback (Discogs) didn't help either here, since its tracklist grouped
  whole multi-movement works per volume with no clean per-disc/per-track
  structure to map against. When this happens, ask the user for the
  physical liner notes/booklet rather than guessing from online sources.
- **Classical MusicBrainz data can misattribute a work to the wrong
  same-surname composer** — seen on "A Firework of Overtures": the
  recording for "Die Fledermaus" (a Johann Strauss II operetta, common
  knowledge) was linked to the *Richard Strauss* artist entity in raw
  MusicBrainz data — verified via `fetch_release()`'s own
  `artist-credit`, not a bug in this script's handling. Track
  count/duration matched fine (this isn't the wrong-release problem
  above), so `print_plan()`'s safeguards won't catch it — only a
  by-composer sanity read of the tracklist will. Fix confidently when
  the correct composer is well-established, uncontroversial fact (as
  here), not a guess.
- **`best_genre()`'s tie-break (prefer the fuller tag name) only helps
  when tied tags mean the same thing** (e.g. "vgm" vs "video game
  music"). It does nothing useful when tied tags are genuinely different
  competing genres — seen on Big Bad Voodoo Daddy's self-titled album,
  where "alternative/indie rock", "jazz", and "swing" were all tied at
  count=2 and the longest string won by coincidence, despite the band
  being unmistakably swing revival (tracklist: "King of Swing", "Mambo
  Swing", "Minnie the Moocher"...). Don't try to fix this with cleverer
  tie-break logic — genuinely ambiguous folksonomy data has no reliable
  mechanical answer. Just eyeball the genre in the printed plan against
  what you actually know about the artist, same as any other field.
- **A plan field can be computed and shown in `print_plan()` without
  reaching the files** unless also threaded into `encode_and_tag()` —
  happened with `genre`. Verify new fields land in a real output file's
  tags, not just the printed plan.
- **Category subfolders (`GENRE_SUBFOLDERS`) only route classical, on
  purpose, and that's a separate mechanism from artist-folder nesting**
  — user explicitly said only classical should get this flat,
  genre-based `Classical Music/<Album>/` treatment. Don't add more
  entries (Jazz, Soundtrack, etc.) without being asked, even though the
  mechanism generalizes trivially. Everything *not* routed to a genre
  subfolder gets `<Artist>/<Album>/` instead (see "Artist folders & the
  library manifest" above) — don't confuse that default with "flat"; only
  `GENRE_SUBFOLDERS` categories and an explicit `--subfolder ""` are
  flat. `find_fuzzy_duplicate()` searches one level deep inside every
  configured genre subfolder, and two levels deep (`Artist/Album`)
  everywhere else.

## Do NOT

- Commit or push without the user explicitly asking — they review and
  commit this repo themselves.
- Auto-retag or rename folders in the existing (pre-2026) library based
  on fresh MusicBrainz text-search matches — those files were matched by
  exact DiscID at rip time, which a text search can't reproduce reliably.
  If asked to audit the existing library, do it DiscID-based and
  read-only (report a diff, don't write) unless told otherwise.
- Add confirmation prompts beyond the one plan review before `--yes`.
  The point of this tool is one high-level checkpoint per CD, not a
  prompt per track or per pipeline stage.
