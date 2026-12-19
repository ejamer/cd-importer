#!/usr/bin/env python3
"""audiobooks.py — post-rip tooling for the ~/Audiobooks library (Doctor Who /
Big Finish audio dramas especially). rip_cd.py does the ripping; this does
the parts it can't: series-level tags, cover art, the library's file layout,
and the spreadsheet index.

    python3 audiobooks.py info <bigfinish release URL>      # parsed release info as JSON
    python3 audiobooks.py plan <URL> --series S -o plan.json # rip_cd plan from the URL + disc TOC
    python3 audiobooks.py fixup <album_dir> <plan-or-meta.json>  # normalize one album (+ reindex)
    python3 audiobooks.py index                              # rebuild the index spreadsheet

Convention (one release = one folder, regardless of disc count):

    ~/Audiobooks/<series>/<album>/cover.jpg
    ~/Audiobooks/<series>/<album>/NN Title.mp3        (single disc)
    ~/Audiobooks/<series>/<album>/D-NN Title.mp3      (multi-disc)

    album = "<series> <number> - <title>"   e.g. "Doctor Who - Monthly Adventures 076 - Singularity"
    TPE1 publisher ("Big Finish Productions")   TPE2 series   TALB album
    TCON "Audiobook"   TCOM writer   TDRC year   TRCK n/total (per disc)
    TPOS d/total   COMM:Cast:eng "A/B/C"   COMM::eng release URL
    TIT3 blurb   APIC front cover (embedded, same image as cover.jpg)

meta.json keys (all optional; missing ones keep what the files already
have): series, number, title, album (overrides the composed album name),
publisher (TPE1: "Big Finish Productions" for Big Finish; the author for
books/other dramas, e.g. "J.R.R. Tolkien"), writer (TCOM: script writer /
dramatist), cast (list), year, url, blurb, cover_url, titles (list: one
per track, in order — to replace generic track names).
A standalone title (album == series, e.g. "The Hobbit") lives directly in
~/Audiobooks/<title>/ rather than <series>/<album>/.
"""
import html, json, os, re, shutil, subprocess, sys, tempfile, urllib.request

ROOT = os.path.expanduser("~/Audiobooks")
INDEX_PATH = os.path.join(ROOT, "Audiobooks Index.xlsx")
WORKDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".work")  # snap ffmpeg: no /tmp
UA = {"User-Agent": "Mozilla/5.0"}  # bigfinish.com 403s/500s generic clients
DW_SPINOFFS = ("Dalek Empire", "I, Davros")
APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'"})


def sanitize(name):
    # Same rule as rip_cd.sanitize, plus no trailing dots/spaces (Windows/Plex-safe).
    name = name.replace("/", "-")
    return re.sub(r'[\\:*?"<>|]', "_", name).strip().rstrip(". ")


# ---------------------------------------------------------------- Big Finish

def fetch(url):
    req = urllib.request.Request(url.strip().replace("http://", "https://"), headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse_bigfinish(page_html):
    """Release info from a bigfinish.com/releases/v/<slug>-<id> page. The
    numeric id alone is what matters — old slugs from years-old tags may
    500, but /releases/v/x-<id> resolves."""
    s = page_html
    img = re.search(r'og:image" content="([^"]+)"', s)
    t = re.sub(r"<script.*?</script>", "", s, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    t = re.sub(r"[ \t]*\n\s*\n*", "\n", t)
    d = {"cover_url": img.group(1) if img else None}
    m = re.search(r"\n\(\n([\d.]+)\n\)\n", t)
    d["number"] = m.group(1) if m else None
    m = re.search(r"Released ([A-Za-z]+ (\d{4}))", t)
    d["released"], d["year"] = (m.group(1), m.group(2)) if m else (None, None)
    m = re.search(r"Written By:\n(.*?)\n(?:Starring|Featuring|Narrated|Directed|Duration)", t, re.S)
    d["writer"] = re.sub(r"\s*\n\s*", " ", m.group(1)).replace(" ,", ",").strip() if m else None
    m = re.search(r"(?:Starring|Featuring|Narrated By):\n(.*?)\n(?:Duration|From)", t, re.S)
    d["cast"] = [x.strip() for x in re.sub(r"\s*\n\s*", " ", m.group(1)).split(",") if x.strip()] if m else None
    m = re.search(r"Duration:\n(\d+) minutes", t)
    d["minutes"] = int(m.group(1)) if m else None
    m = re.search(r"Production Info\n(.*?)\n(?:Sign up for the Big Finish|You might also be interested|Buy\n)", t, re.S)
    blurb = None
    if m:
        lines = [l.strip() for l in m.group(1).split("\n")]
        while lines and lines[0] in ("Video", "Reviews and Awards", "Audio", "Trailer"):
            lines.pop(0)
        paras = []
        for l in lines:  # rejoin lines split by inline <i>/<a> tags
            if paras and not re.search(r"[.!?…\"')\]]$", paras[-1]):
                paras[-1] = (paras[-1] + ("" if l[:1] in ",.;:'!?" else " ") + l)
            else:
                paras.append(l)
        blurb = "\n".join(p for p in paras if p) or None
    d["blurb"] = blurb
    # og:image:alt is the clean full name, e.g.
    # "Doctor Who: The Companion Chronicles: The Mahogany Murderers"
    m = re.search(r'og:image:alt" content="([^"]+)"', s)
    d["full_title"] = html.unescape(m.group(1)) if m else None
    d["title"] = d["full_title"].split(": ")[-1].translate(APOSTROPHES) if d["full_title"] else None
    return d


def norm_number(n):
    """Big Finish "1.4" -> "1.04" (library convention); plain numbers unchanged."""
    m = re.fullmatch(r"(\d+)\.(\d+)", n or "")
    return f"{m.group(1)}.{int(m.group(2)):02d}" if m else n


def make_plan(url, series, number=None, title=None, disc=1, discs=1, device="/dev/sr0"):
    """rip_cd.py --tracklist-json plan for one Big Finish disc, with the
    album-level metadata for `fixup` stored under "meta" in the same file."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from rip_cd import get_disc_toc
    info = parse_bigfinish(fetch(url).decode("utf-8", "replace"))
    title = title or info["title"]
    number = number or norm_number(info["number"])
    album = f"{series} {number} - {title}" if number else f"{series} - {title}"
    toc = get_disc_toc(device) or []
    meta = {"series": series, "number": number, "title": title, "publisher": "Big Finish Productions",
            "writer": info["writer"], "cast": info["cast"], "year": info["year"],
            "url": url.replace("http://", "https://"), "blurb": info["blurb"], "cover_url": info["cover_url"]}
    plan = {"mbid": None, "cover_url": None, "artist": "Big Finish Productions", "album": album,
            "genre": "Audiobook", "composer": None, "disc_no": disc, "disc_total": discs,
            "tracks": [{"number": i, "title": f"{title} Track {i:02d}", "artist": "Big Finish Productions",
                        "duration_sec": round(sec, 1)} for i, sec in enumerate(toc, 1)],
            "meta": meta}
    disc_min = sum(toc) / 60
    log(f"{info['full_title']}  ({info['released']})")
    log(f"  album  : {album}")
    log(f"  writer : {info['writer']}\n  cast   : {', '.join(info['cast'] or [])}")
    log(f"  disc   : {len(toc)} tracks, {disc_min:.0f} min   (Big Finish lists {info['minutes']} min for all discs)")
    if not toc:
        log("  *** no disc TOC read — insert the disc and rerun ***")
    if info["number"] and number != info["number"]:
        log(f"  number : Big Finish says {info['number']!r}, using {number!r} — check it matches the series folder")
    return plan


def to_jpeg(data, dest):
    """Write image bytes to dest as a real JPEG (Big Finish serves WebP)."""
    if data[:3] == b"\xff\xd8\xff":
        open(dest, "wb").write(data)
        return
    os.makedirs(WORKDIR, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORKDIR) as tmp:
        src = os.path.join(tmp, "in.img")
        out = os.path.join(tmp, "out.jpg")
        open(src, "wb").write(data)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", src, "-q:v", "2", out], check=True)
        shutil.move(out, dest)


# ---------------------------------------------------------------- fixup

def disc_of(path, tags):
    tpos = str(tags.get("TPOS", "")).split("/")[0]
    if tpos.isdigit():
        return int(tpos)
    m = re.search(r"Disc (\d+)", path) or re.match(r"(\d)-\d+", os.path.basename(path))
    return int(m.group(1)) if m else 1


def file_order(path):
    m = re.match(r"(?:\d-)?(\d+)", os.path.basename(path))
    return int(m.group(1)) if m else 0


def log(msg):
    print(msg, flush=True)


def fixup(album_dir, meta, dry_run=False, reindex=True):
    """Normalize one album folder to the convention in the module docstring.
    Moves/merges the folder to ~/Audiobooks/<series>/<album>/ first. Safe to
    rerun (idempotent). Returns the final album dir."""
    from mutagen.id3 import ID3, APIC, TPE1, TPE2, TALB, TCON, TCOM, TDRC, TRCK, TPOS, TIT2, TIT3, COMM

    album_dir = os.path.abspath(album_dir)
    mp3s = sorted(os.path.join(r, f) for r, _, fs in os.walk(album_dir) for f in fs if f.lower().endswith(".mp3"))
    if not mp3s:
        sys.exit(f"no mp3s under {album_dir}")
    first = ID3(mp3s[0])

    def cur(key):
        v = first.get(key)
        return str(v) if v is not None else None

    series = meta.get("series") or cur("TPE2")
    if meta.get("album"):
        album = meta["album"]
    elif meta.get("title"):
        album = (f"{series} {meta['number']} - {meta['title']}" if meta.get("number")
                 else f"{series} - {meta['title']}")
    else:  # rerun on an already-normalized album: keep its name
        album = cur("TALB")
    album = album.translate(APOSTROPHES)
    # standalone title (album == series, e.g. "The Hobbit"): ~/Audiobooks/<title>/, no nesting
    target = (os.path.join(ROOT, sanitize(series)) if album == series
              else os.path.join(ROOT, sanitize(series), sanitize(album)))

    # 1. Move / merge the folder into place.
    if target != album_dir:
        log(f"move: {album_dir}\n   -> {target}")
        if not dry_run:
            if not os.path.exists(target):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(album_dir, target)
            else:  # merge (e.g. a disc 2 that was filed as its own folder)
                for name in os.listdir(album_dir):
                    dst = os.path.join(target, name)
                    if os.path.exists(dst):
                        if name.lower().endswith((".jpg", ".png")):
                            continue  # keep target's cover
                        sys.exit(f"merge collision: {dst}")
                    shutil.move(os.path.join(album_dir, name), dst)
                shutil.rmtree(album_dir)  # only leftover duplicate cover images remain
            parent = os.path.dirname(album_dir)
            if parent != ROOT and os.path.isdir(parent) and not os.listdir(parent):
                os.rmdir(parent)
        mp3s = [os.path.join(target, os.path.relpath(p, album_dir)) for p in mp3s]
        album_dir = target
    if dry_run:
        return album_dir

    # 2. Disc / track layout: everything flat in album_dir, renumbered per disc.
    mp3s = sorted(os.path.join(r, f) for r, _, fs in os.walk(album_dir) for f in fs if f.lower().endswith(".mp3"))
    entries = []
    for p in mp3s:
        t = ID3(p)
        entries.append((disc_of(os.path.relpath(p, album_dir), t), file_order(p), p, t))
    entries.sort(key=lambda e: (e[0], e[1], e[2]))
    discs = sorted({e[0] for e in entries})
    if discs != list(range(1, len(discs) + 1)):
        sys.exit(f"unexpected disc numbers {discs} in {album_dir}")
    n_discs = len(discs)
    per_disc = {d: [e for e in entries if e[0] == d] for d in discs}

    # 3. Cover: cover.jpg, from folder.jpg / cover_url / embedded art, in that order.
    cover = os.path.join(album_dir, "cover.jpg")
    folder_jpg = os.path.join(album_dir, "folder.jpg")
    if not os.path.exists(cover) and not os.path.exists(folder_jpg):
        others = [f for f in os.listdir(album_dir) if f.lower().endswith((".jpg", ".jpeg"))]
        if len(others) == 1:  # a lone, oddly named cover image
            os.rename(os.path.join(album_dir, others[0]), folder_jpg)
    if not os.path.exists(cover) and os.path.exists(folder_jpg):
        os.rename(folder_jpg, cover)
    elif os.path.exists(cover) and os.path.exists(folder_jpg):
        if open(cover, "rb").read() == open(folder_jpg, "rb").read():
            os.remove(folder_jpg)
        else:
            log(f"  note: both cover.jpg and folder.jpg (different) in {album_dir}; keeping both")
    if not os.path.exists(cover) and meta.get("cover_url"):
        to_jpeg(fetch(meta["cover_url"]), cover)
    if not os.path.exists(cover):
        for _, _, _, t in entries:
            pics = t.getall("APIC")
            if pics:
                to_jpeg(pics[0].data, cover)
                break
    cover_data = open(cover, "rb").read() if os.path.exists(cover) else None
    if not cover_data:
        log(f"  *** WARNING: no cover art for {album_dir} ***")

    # 4. Tags + filenames.
    # Blurb: explicit meta wins; otherwise fill tracks lacking TIT3 from the
    # album's own most common existing one (older rips often tagged only some).
    blurb = meta.get("blurb")
    if not blurb:
        existing = [str(e[3]["TIT3"]) for e in entries if "TIT3" in e[3]]
        fill_blurb = max(set(existing), key=existing.count) if existing else None
    titles = meta.get("titles")  # optional: one title per track, in disc/track order
    if titles and len(titles) != len(entries):
        sys.exit(f"meta has {len(titles)} titles but {album_dir} has {len(entries)} tracks")
    renames = []
    ti = 0  # running track index across discs (for `titles`)
    for d in discs:
        total = len(per_disc[d])
        for n, (_, _, p, t) in enumerate(per_disc[d], start=1):
            title = (titles[ti] if titles else str(t.get("TIT2", f"Track {n:02d}"))).translate(APOSTROPHES)
            ti += 1
            t["TIT2"] = TIT2(encoding=3, text=title)
            t["TPE1"] = TPE1(encoding=3, text=meta.get("publisher") or str(t.get("TPE1", "Big Finish Productions")))
            t["TPE2"] = TPE2(encoding=3, text=series)
            t["TALB"] = TALB(encoding=3, text=album)
            t["TCON"] = TCON(encoding=3, text="Audiobook")
            t["TRCK"] = TRCK(encoding=3, text=f"{n}/{total}")
            t["TPOS"] = TPOS(encoding=3, text=f"{d}/{n_discs}")
            if meta.get("writer"):
                t["TCOM"] = TCOM(encoding=3, text=meta["writer"])
            elif "TCOM" not in t and "TCOM" in first:
                t["TCOM"] = TCOM(encoding=3, text=str(first["TCOM"]))
            if meta.get("year"):
                t["TDRC"] = TDRC(encoding=3, text=str(meta["year"]))
            # Comments: drop stale/duplicate ones, keep iTunes technical ones
            # (iTunNORM/iTunSMPB/iTunPGAP: normalization + gapless info).
            old_cast = next((str(c) for c in t.getall("COMM") if c.desc == "Cast"), None)
            old_url = next((str(c).strip() for c in t.getall("COMM")
                            if c.desc in ("", "c0") and "http" in str(c)), None)
            for c in list(t.getall("COMM")):
                if c.desc in ("", "c0", "Cast", "ID3v1 Comment"):
                    t.delall(c.HashKey)
            cast = "/".join(meta["cast"]) if meta.get("cast") else old_cast
            if cast:
                t.add(COMM(encoding=3, lang="eng", desc="Cast", text=cast))
            url = (meta.get("url") or old_url or "").strip()
            if url:
                t.add(COMM(encoding=3, lang="eng", desc="", text=url.replace("http://", "https://")))
            if blurb:
                t["TIT3"] = TIT3(encoding=3, text=blurb)
            elif "TIT3" not in t and fill_blurb:
                t["TIT3"] = TIT3(encoding=3, text=fill_blurb)
            for k in ("TSOA", "TSOT", "TSOP", "TSO2"):  # stale sort-order tags break sorting
                t.delall(k)
            if cover_data and not t.getall("APIC"):
                t.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_data))
            t.save(p, v2_version=4)
            name = (f"{d}-{n:02d} " if n_discs > 1 else f"{n:02d} ") + sanitize(title) + ".mp3"
            renames.append((p, os.path.join(album_dir, name)))

    # two-phase rename so swaps/renumbering can't collide
    tmp = []
    for i, (src, dst) in enumerate(renames):
        if src != dst:
            mid = os.path.join(album_dir, f".renaming-{i}.mp3")
            os.rename(src, mid)
            tmp.append((mid, dst))
    for mid, dst in tmp:
        if os.path.exists(dst):
            sys.exit(f"rename collision: {dst}")
        os.rename(mid, dst)
    for r, ds, fs in sorted(os.walk(album_dir, topdown=False)):
        if r == album_dir:
            continue
        for f in fs:  # leftover per-disc copies of the album cover
            fp = os.path.join(r, f)
            if f.lower().endswith((".jpg", ".jpeg", ".png")) and cover_data and open(fp, "rb").read() == cover_data:
                os.remove(fp)
        if not os.listdir(r):
            os.rmdir(r)
        else:
            log(f"  note: left non-empty subfolder {r}")
    log(f"ok: {album_dir}  ({n_discs} disc(s), {len(entries)} tracks, {len(tmp)} renamed)")
    if reindex:
        build_index()
    return album_dir


# ---------------------------------------------------------------- index

COLUMNS = ["Range", "Collection", "Number", "Title", "Writer", "Cast", "Year",
           "Discs", "Tracks", "Runtime", "Folder", "Link"]
WIDTHS = [14, 28, 8, 34, 30, 40, 7, 7, 7, 9, 60, 40]


def scan_library():
    from mutagen.mp3 import MP3
    rows = []
    for series in sorted(os.listdir(ROOT)):
        sdir = os.path.join(ROOT, series)
        if not os.path.isdir(sdir):
            continue
        # an album = any folder directly containing mp3s and/or "Disc N"
        # subfolders (its other subfolders are albums of their own)
        is_disc = lambda d: re.match(r"Disc \d+$", d)
        album_dirs = []
        for r, ds, fs in os.walk(sdir):
            ds.sort()
            if any(f.lower().endswith(".mp3") for f in fs) or any(is_disc(d) for d in ds):
                album_dirs.append(r)
            ds[:] = [d for d in ds if not is_disc(d)]
        for adir in album_dirs:
            mp3s = sorted(os.path.join(r, f) for r, _, fs in os.walk(adir) for f in fs
                          if f.lower().endswith(".mp3") and (r == adir or is_disc(os.path.basename(r))))
            if not mp3s:
                continue
            secs, discs = 0.0, set()
            for p in mp3s:
                a = MP3(p)
                secs += a.info.length
                tp = str(a.tags.get("TPOS", "1")).split("/")[0] if a.tags else "1"
                discs.add(tp)
            t = MP3(mp3s[0]).tags or {}
            g = lambda k: str(t.get(k)) if t.get(k) is not None else ""
            ser = g("TPE2") or series
            talb = g("TALB") or os.path.basename(adir)
            number, title = "", talb
            rest = talb[len(ser):].strip() if talb.startswith(ser) else ""
            m = re.match(r"^(?:Volume\s+)?([\d.]+)(?:\s*-\s*(.*))?$", rest)
            if m:
                number, title = m.group(1), (m.group(2) or f"Volume {int(m.group(1))}")
            elif rest.startswith("- "):
                title = rest[2:]
            cast = next((str(c) for c in t.getall("COMM") if c.desc == "Cast"), "") if t else ""
            link = next((str(c).strip() for c in t.getall("COMM") if c.desc == "" and str(c).startswith("http")), "") if t else ""
            if ser.startswith("Doctor Who"):
                rng, coll = "Doctor Who", ser.replace("Doctor Who - ", "", 1)
            elif ser in DW_SPINOFFS:
                rng, coll = "Doctor Who spin-off", ser
            else:
                rng, coll = "Other", ser
            h, mnt = divmod(int(round(secs / 60)), 60)
            rows.append([rng, coll, number, title, g("TCOM").replace("/", ", "), cast.replace("/", ", "),
                         g("TDRC")[:4], len(discs), len(mp3s), f"{h}:{mnt:02d}",
                         os.path.relpath(adir, ROOT), link])
    order = {"Doctor Who": 0, "Doctor Who spin-off": 1, "Other": 2}
    def key(r):
        try:
            n = float(r[2]) if r[2].count(".") <= 1 else 0
        except ValueError:
            n = 0
        return (order[r[0]], r[1].lower(), n, r[3].lower())
    return sorted(rows, key=key)


def write_xlsx(path, sheets):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name)
        ws.append(COLUMNS)
        for r in rows:
            ws.append(r)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        link_col = COLUMNS.index("Link") + 1
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=cell.column in (5, 6))
            link = row[link_col - 1]
            if link.value:
                link.hyperlink = link.value
                link.font = Font(color="0563C1", underline="single")
        for i, w in enumerate(WIDTHS, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
    tmp = path + ".tmp.xlsx"
    wb.save(tmp)
    os.replace(tmp, path)


def build_index():
    """Rebuild ~/Audiobooks/Audiobooks Index.xlsx from scratch (full rescan,
    same philosophy as rip_cd's library manifest). Sheet 1: Doctor Who +
    spin-offs; sheet 2: everything else in ~/Audiobooks."""
    rows = scan_library()
    dw = [r for r in rows if r[0] != "Other"]
    other = [r for r in rows if r[0] == "Other"]
    write_xlsx(INDEX_PATH, [("Doctor Who", dw), ("Other audiobooks", other)])
    log(f"index: {INDEX_PATH} ({len(dw)} Doctor Who, {len(other)} other)")


# ---------------------------------------------------------------- CLI

def main():
    a = sys.argv[1:]
    if a[:1] == ["info"] and len(a) == 2:
        print(json.dumps(parse_bigfinish(fetch(a[1]).decode("utf-8", "replace")), indent=1, ensure_ascii=False))
    elif a[:1] == ["plan"]:
        import argparse
        ap = argparse.ArgumentParser(prog="audiobooks.py plan")
        ap.add_argument("url")
        ap.add_argument("--series", required=True, help='e.g. "Doctor Who - The Companion Chronicles"')
        ap.add_argument("--number")
        ap.add_argument("--title")
        ap.add_argument("--disc", type=int, default=1)
        ap.add_argument("--discs", type=int, default=1)
        ap.add_argument("--device", default="/dev/sr0")
        ap.add_argument("-o", "--out", required=True)
        o = ap.parse_args(a[1:])
        plan = make_plan(o.url, o.series, o.number, o.title, o.disc, o.discs, o.device)
        json.dump(plan, open(o.out, "w"), indent=1, ensure_ascii=False)
        log(f"wrote {o.out}")
    elif a[:1] == ["fixup"] and len(a) == 3:
        j = json.load(open(a[2]))
        fixup(a[1], j.get("meta", j))  # a `plan` file or a bare meta dict
    elif a[:1] == ["index"]:
        build_index()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
