#!/usr/bin/env python3
"""Find propellers in the UIUC wind tunnel database and download their data for power.py.

    props.py apc electric 11x5.5                       # list matches; words in any order
    props.py --get apce_11x5.5 apce_10x7 --out props   # writes props/apce_11x5.5.json and its data files

Needs a network connection. The list is kept for 30 days in ~/.cache/aircraft-skills.
"""
import argparse
import html
import http.client
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import power

SITE = "https://m-selig.ae.illinois.edu/props"
CATALOG = Path.home() / ".cache/aircraft-skills/uiuc-props.json"
CITATION = ("J.B. Brandt, R.W. Deters, G.K. Ananda, O.D. Dantsker, and M.S. Selig (downloaded {date}), UIUC Propeller "
            "Database, Vols 1-4, University of Illinois at Urbana-Champaign, " + SITE + "/propDB.html")
SIZE = re.compile(r"([\d.]+) ?(mm)? ?x ?([\d.]+) ?(?:mm)?", re.I)


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "aircraft-skills"})
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            return reply.read().decode("utf-8", "replace")
    except (OSError, http.client.HTTPException) as error:  # Network errors are OSErrors.
        raise SystemExit(f"could not download {url}: {error}")


def parse(page, volume):
    """Propellers on one volume's page: makers are headings, series and sizes are bold, data files are links."""
    found, maker, series, size = {}, "", "", ""
    for heading, bold, link in re.findall(
            r'<h3><span>(.*?)</span>|<font color=.#047.><b>(.*?)</b></font>|href="data/([\w.+-]+)\.txt"', page, re.S):
        if heading:
            maker, series, size = html.unescape(heading).strip(), "", ""
        elif bold:
            text = " ".join(html.unescape(re.sub(r"<[^>]+>", "", bold)).split())
            # A size, or a blade angle in place of one. "29 Free Flight" is a series.
            if SIZE.match(text) or re.match(r"\d+ deg", text):
                size = text
            else:
                series, size = text, ""
        else:
            name = re.sub(r"_(geom|static(_\w+)?|[a-z]*\d+[a-z]*_\d+)$", "", link, flags=re.I)
            measured = SIZE.match(size)
            if link.endswith("_geom") or not measured:  # A few research blades are listed without a diameter.
                continue
            scale = 1 / 25.4 if measured[2] else 1
            entry = found.setdefault(name, {
                "name": name, "title": " ".join(filter(None, (maker.replace("_", " "), series, size))),
                "diameter_in": round(float(measured[1]) * scale, 3), "volume": volume, "files": []})
            if link not in entry["files"]:
                entry["files"].append(link)
    return list(found.values())


def distinct(props):
    """Tell apart propellers that were tested again in a later volume, under the same name."""
    names = [prop["name"] for prop in props]
    return [prop | {"name": f"{prop['name']}-v{prop['volume']}", "title": f"{prop['title']} (volume {prop['volume']})"}
            if names.count(prop["name"]) > 1 else prop for prop in props]


def save(path, text):
    """Write a file whole or not at all, so that an interrupted run leaves nothing half done."""
    part = path.with_name(path.name + ".part")
    part.write_text(text)
    part.replace(path)


def catalog():
    try:
        if time.time() - CATALOG.stat().st_mtime < 30 * 86400:
            return json.loads(CATALOG.read_text())
    except (OSError, ValueError):  # No list yet, or a damaged one.
        pass
    props = [prop for volume in (1, 2, 3, 4)
             for prop in parse(fetch(f"{SITE}/volume-{volume}/propDB-volume-{volume}.html"), volume)]
    if len(props) < 100:
        raise SystemExit(f"found only {len(props)} propellers: the site's layout may have changed. See {SITE}/propDB.html")
    props = distinct(props)
    try:
        CATALOG.parent.mkdir(parents=True, exist_ok=True)
        save(CATALOG, json.dumps(props))
    except OSError:  # Nowhere to keep it, so the next run downloads it again.
        pass
    return props


def search(props, words):
    """Propellers whose name or title has every word. '11x5.5' also finds '11 X 5.5'."""
    def text(prop):
        return f"{prop['name']} {prop['title']} {prop['title'].replace(' ', '')}".lower()
    return [prop for prop in props if all(word.lower() in text(prop) for word in words)]


def rpms(prop):
    return sorted(int(name.rsplit("_", 1)[1]) for name in prop["files"] if "static" not in name)


def download(prop, out):
    """Save a propeller's data files and a description that power.py reads. Returns the description's path.

    Anything the user added to an existing description, such as max_rpm, is kept.
    """
    folder = out / prop["name"]
    folder.mkdir(parents=True, exist_ok=True)

    def get(name):
        path = folder / f"{name}.txt"
        if not path.is_file():
            save(path, fetch(f"{SITE}/volume-{prop['volume']}/data/{name}.txt"))
            try:
                power.read_uiuc(path)
            except SystemExit:
                path.unlink()
                raise
        return f"{prop['name']}/{name}.txt"

    with ThreadPoolExecutor(4) as pool:
        files = list(pool.map(get, prop["files"]))
    description = out / f"{prop['name']}.json"
    try:
        old = json.loads(description.read_text()) if description.is_file() else {}
    except ValueError:
        raise SystemExit(f"{description} is not valid JSON: correct or delete it")
    save(description, json.dumps(old | {
        "name": prop["title"], "diameter_in": prop["diameter_in"], "files": files,
        "source": CITATION.format(date=time.strftime("%Y-%m-%d"))}, indent=2) + "\n")
    return description


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="*", help="maker, series or size to look for")
    parser.add_argument("--get", nargs="+", default=[], metavar="NAME", help="download these, by the name in the list")
    parser.add_argument("--out", type=Path, help="folder for --get")
    args = parser.parse_args()
    if bool(args.words) == bool(args.get):
        parser.error("give words to look for, or --get NAME")
    if args.get and not args.out:
        parser.error("--get needs --out FOLDER")
    props = catalog()
    if args.words:
        matches = search(props, args.words)
        for prop in matches:
            runs = rpms(prop)
            tested = f"{runs[0]}-{runs[-1]} RPM" if runs else "static only"
            print(f"{prop['name']:<24}{prop['title']:<52}{tested}")
        print(f"{len(matches)} of {len(props)} propellers")
        return
    known = {prop["name"]: prop for prop in props}
    unknown = [name for name in args.get if name not in known]
    if unknown:
        raise SystemExit(f"not in the database: {', '.join(unknown)}. Search for the size first, such as: props.py 10x7")
    for name in args.get:
        print(download(known[name], args.out))
    print("Cite as: " + CITATION.format(date=time.strftime("%Y-%m-%d")))


if __name__ == "__main__":
    main()
