#!/usr/bin/env python3
"""Reads the apps, checks them, and builds the catalogue that the firewalls get.

    tools/catalog.py check               says what is wrong in any app
    tools/catalog.py links               says which web addresses are gone
    tools/catalog.py build FILE          writes the catalogue, not signed
    tools/catalog.py sign FILE KEY OUT   signs it with an Ed25519 key in PEM
    tools/catalog.py changed FILE        says what to test, compared with an earlier catalogue

The firewall checks all of this again, and leaves out an app that it does not accept.
"""
import base64, datetime, json, os, re, subprocess, sys, tempfile, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
# A firewall refuses a catalogue with another number. Raise it only when firewalls that are
# in use could do harm with a new one. Something new in an app does not need that: older
# firewalls leave out an app whose container or machine has a key they do not know.
FORMAT = 1
SIGNED_AS = b"Kuvryn Guard catalogue\n"
MAX_LOGO = 64 << 10

TEXTS = {"title": 60, "category": 30, "about": 300, "license": 200, "origin": 300}
APP = {*TEXTS, "website", "docs", "code", "notes", "terms", "logo", "after", "storage", "container", "machine"}
CONTAINER = {"processor", "web", "ports", "settings", "parts"}
PART = {"name", "companion", "image", "tags", "user", "volumes", "arguments", "environment", "memoryMb", "waitFor"}
STORAGE = {"folder", "title", "part"}
SETTING = {"name", "title", "help", "placeholder", "required", "secret"}
MACHINE = {"follow", "processor", "web", "ports", "cpus", "memoryMb", "diskGb", "firmware", "login", "setup"}
VERSION = {"version", "added", "notes", "tested", "images", "disks"}

IMAGE = re.compile(r"(?:docker\.io|ghcr\.io|quay\.io)/[a-z0-9._/-]+")
PINNED = re.compile(r"(" + IMAGE.pattern + r"):([A-Za-z0-9_][A-Za-z0-9._-]{0,127})@sha256:[0-9a-f]{64}")
NAME = re.compile(r"[a-z]([a-z0-9-]{0,28}[a-z0-9])?")
PORT = re.compile(r"(tcp|udp)/\d{1,5}(-\d{1,5})?")


def names():
    return sorted(n for n in os.listdir(os.path.join(ROOT, "apps")) if not n.startswith("."))


def read(name, file):
    with open(os.path.join(ROOT, "apps", name, file)) as f:
        return yaml.safe_load(f)


def load(name):
    return read(name, "app.yaml"), read(name, "versions.yaml")


def write_versions(directory, versions):
    """Writes versions.yaml the same way each time, so a change shows only what changed."""
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    out = "# tools/update.py writes this file. The first version is what people get, unless they choose another.\n"
    for v in versions:
        out += f"- version: {q(v['version'])}\n"
        for k in ("added", "tested", "notes"):
            if v.get(k):
                out += f"  {k}: {q(v[k])}\n"
        if "images" in v:
            out += "  images:\n" + "".join(f"    {k}: {i}\n" for k, i in v["images"].items())
        if "disks" in v:
            out += "  disks:\n"
            for k, d in v["disks"].items():
                out += f"    {k}: {{ url: {q(d['url'])}" + (f", sha256: {d['sha256']}" if d.get("sha256") else "") + " }\n"
    with open(os.path.join(directory, "versions.yaml"), "w") as f:
        f.write(out)


def parts(app):
    """The containers of an app by name. The first one has none and is called main."""
    return {p.get("name", "main"): p for p in app["container"]["parts"]}


def is_web(s):
    u = urllib.parse.urlsplit(s) if isinstance(s, str) else None
    return bool(u and u.scheme == "https" and u.hostname and not u.username and not re.search(r"\s", s))


def check(name):
    """Returns what is wrong with an app."""
    bad = []
    app, versions = load(name)
    directory = os.path.join(ROOT, "apps", name)

    def keys(what, d, known, needed=()):
        bad.extend(f"{what} has the unknown key {k}" for k in set(d) - known)
        bad.extend(f"{what} has no {k}" for k in needed if d.get(k) in (None, "", []))

    if not NAME.fullmatch(name):
        bad.append("the directory needs small letters, digits and dashes, 30 at most, and starts with a letter")
    keys("app.yaml", app, APP, {*TEXTS, "website", "docs"})
    for k, most in {**TEXTS, "after": 800}.items():
        if len(str(app.get(k, ""))) > most:
            bad.append(f"{k} is longer than {most} characters")
    for k in ("website", "docs", "code"):
        if app.get(k) and not is_web(app[k]):
            bad.append(f"{k} is not a web address with https")
    for t in app.get("terms", []):
        if set(t) != {"title", "url"} or not is_web(t["url"]):
            bad.append("each of the terms has a title and a url with https")
    if "proprietary" in str(app.get("license", "")).lower() and not app.get("terms"):
        bad.append("it is not open source, so list the terms that the user has to accept")
    if logo := app.get("logo"):
        keys("logo", logo, {"file", "from", "license"}, {"file", "from", "license"})
        try:
            picture(name, logo["file"])
        except (OSError, ValueError, KeyError) as e:
            bad.append(f"logo: {e}")
    if ("container" in app) == ("machine" in app):
        return bad + ["it needs either container or machine"]

    run = app.get("container") or app["machine"]
    for p in run.get("ports", []):
        if not PORT.fullmatch(str(p)):
            bad.append(f"{p} is not a port such as tcp/443")
    if not run.get("ports"):
        bad.append("it has no ports")
    if "web" in run and not re.match(r"https?://\{address\}|\{[A-Z_]+\}$", run["web"]):
        bad.append("web starts with http://{address} or https://{address}, or is a setting")
    if "container" in app:
        keys("container", run, CONTAINER, {"parts"})
        settings = run.get("settings", [])
        for s in settings:
            keys("a setting", s, SETTING, {"name", "title"})
        for i, p in enumerate(run.get("parts", [])):
            what = p.get("name", "the main part")
            keys(what, p, PART, {"image", "tags", "memoryMb"})
            if (i == 0) == ("name" in p):
                bad.append("the first part has no name, and the others have one")
            if not IMAGE.fullmatch(p.get("image", "")):
                bad.append(f"{what}: image is the address on docker.io, ghcr.io or quay.io, without a tag")
            known = {"secret", "address", *(s["name"] for s in settings), *("address/" + q["name"] for q in run["parts"] if "name" in q)}
            for v in [*p.get("environment", {}).values(), p.get("waitFor", "")]:
                if not isinstance(v, str):
                    bad.append(f"{what}: put {v} in quotes, because settings are text")
                bad.extend(f"{what} uses {{{x}}}, which nobody fills in" for x in re.findall(r"\{([A-Za-z_]+(?:/[a-z]+)?)\}", str(v)) if x not in known)
        for s in app.get("storage", []):
            keys("storage", s, STORAGE, {"folder", "title"})
            if s.get("folder") not in parts(app).get(s.get("part", "main"), {}).get("volumes", []):
                bad.append(f"storage: {s.get('folder')} is not one of the volumes of {s.get('part', 'the main part')}")
    else:
        if "storage" in app:
            bad.append("storage is for containers")
        keys("machine", run, MACHINE, {"follow", "cpus", "memoryMb", "diskGb", "login"})
        if run.get("login") not in ("needed", "optional", "none"):
            bad.append("login is needed, optional or none")
        if run.get("firmware") not in (None, "uefi"):
            bad.append("firmware is uefi or missing")
        if run.get("setup") and not os.path.isfile(os.path.join(directory, run["setup"])):
            bad.append("the file of setup is missing")

    if not versions:
        bad.append("versions.yaml is empty. tools/update.py fills it")
    seen = set()
    for v in versions or []:
        what = f"version {v.get('version')}"
        keys(what, v, VERSION, {"version", "images" if "container" in app else "disks"})
        if v.get("version") in seen or not isinstance(v.get("version"), str):
            bad.append(f"{what} is there twice or is not text")
        seen.add(v.get("version"))
        if v.get("notes") and not is_web(v["notes"]):
            bad.append(f"{what}: notes is not a web address with https")
        if "container" in app:
            own, images = parts(app), v.get("images", {})
            if set(own) != set(images):
                bad.append(f"{what} needs an image for each of {', '.join(own)}")
            for k, i in images.items():
                m = PINNED.fullmatch(str(i))
                if not m or k in own and m[1] != own[k]["image"]:
                    bad.append(f"{what}: the image of {k} needs the address in app.yaml, a tag and a digest")
                elif k in own and not re.fullmatch(own[k]["tags"], m[2]):
                    bad.append(f"{what}: the tag {m[2]} does not fit {own[k]['tags']}")
        else:
            disks = v.get("disks", {})
            if not disks or set(disks) - {"amd64", "arm64"}:
                bad.append(f"{what}: disks are for amd64 and arm64")
            for d in disks.values():
                if set(d) - {"url", "sha256"} or not is_web(d.get("url")) or "sha256" in d and not re.fullmatch("[0-9a-f]{64}", d["sha256"]):
                    bad.append(f"{what}: a disk has a url with https, and sha256 if the file never changes")
    return bad


def picture(name, file):
    """A logo as a data address, so the firewall loads nothing from outside."""
    if os.path.basename(file) != file:
        raise ValueError("the file has to be in the directory of the app")
    with open(os.path.join(ROOT, "apps", name, file), "rb") as f:
        b = f.read()
    if len(b) > MAX_LOGO:
        raise ValueError(f"{file} is larger than {MAX_LOGO >> 10} KB")
    if file.endswith(".png") and b.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif file.endswith(".svg") and b"<svg" in b:
        # Browsers run nothing in a picture. This keeps the files clean for other uses.
        if re.search(rb"<script|<foreignObject|\son\w+\s*=|(?:href|src)\s*=\s*[\"']\s*(?!#|data:image/)|<!ENTITY", b, re.I):
            raise ValueError(f"{file} has a script or loads something")
        kind = "svg+xml"
    else:
        raise ValueError(f"{file} is not a PNG or SVG picture")
    return f"data:image/{kind};base64," + base64.b64encode(b).decode()


def built(name):
    """An app the way the firewall reads it."""
    app, versions = load(name)
    out = {"name": name, **{k: app[k] for k in (*TEXTS, "website", "docs", "code", "terms", "after", "storage") if app.get(k)}}
    if "logo" in app:
        out["logo"] = picture(name, app["logo"]["file"])
    if "container" in app:
        # How to find newer versions is of no use to a firewall.
        out["container"] = {**app["container"], "parts": [{k: v for k, v in p.items() if k not in ("image", "tags")} for p in app["container"]["parts"]]}
    else:
        m = {k: v for k, v in app["machine"].items() if k != "follow"}
        if "setup" in m:
            with open(os.path.join(ROOT, "apps", name, m["setup"])) as f:
                m["setup"] = f.read()
        out["machine"] = m
    out["versions"] = versions
    return out


def build():
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return json.dumps({"format": FORMAT, "built": now, "apps": [built(n) for n in names()]}, ensure_ascii=False, indent=1, sort_keys=False)


def sign(text, key):
    """One file with the signature and the exact text it is for."""
    with tempfile.NamedTemporaryFile() as f:
        f.write(SIGNED_AS + text.encode())
        f.flush()
        s = subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", f.name], check=True, capture_output=True).stdout
    return json.dumps({"signature": base64.b64encode(s).decode(), "catalogue": text}, ensure_ascii=False)


def addresses(name):
    app, versions = load(name)
    out = [app[k] for k in ("website", "docs", "code") if app.get(k)] + [t["url"] for t in app.get("terms", [])]
    for v in versions:
        out += [v["notes"]] if v.get("notes") else []
        out += [d["url"] for d in v.get("disks", {}).values()]
    return out


def gone(address):
    """Some sites refuse programs, which says nothing about the page."""
    for method in ("HEAD", "GET"):
        try:
            urllib.request.urlopen(urllib.request.Request(address, method=method, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).close()
            return None
        except urllib.error.HTTPError as e:
            if e.code in (404, 410) and method == "GET":
                return str(e.code)
        except OSError as e:
            if method == "GET":
                return str(e)
    return None


def changed(before):
    """Apps and versions that could behave differently than in an earlier catalogue."""
    before = {a["name"]: a for a in before["apps"]}
    counts = lambda v: {k: x for k, x in v.items() if k not in ("added", "notes")}
    out = {"containers": [], "machines": []}
    for app in map(built, names()):
        name, old = app["name"], before.get(app["name"], {"versions": []})
        kind = "container" if "container" in app else "machine"
        new = [v["version"] for v in app["versions"] if counts(v) not in map(counts, old["versions"])]
        if app[kind] != old.get(kind):
            new = new or [app["versions"][0]["version"]]
        if kind == "machine":
            out["machines"] += [f"{name}={v}" for v in new]
        elif new:
            out["containers"].append(name)
    return out


def main():
    what, rest = sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2:]
    if what == "check":
        bad = [f"{n}: {p}" for n in names() for p in check(n)]
        print("\n".join(bad) or f"{len(names())} apps are fine")
        return bool(bad)
    if what == "links":
        all = sorted({(a, n) for n in names() for a in addresses(n)})
        with ThreadPoolExecutor(8) as pool:
            bad = [f"{n}: {a}: {g}" for (a, n), g in zip(all, pool.map(lambda x: gone(x[0]), all)) if g]
        print("\n".join(bad) or f"{len(all)} web addresses are there")
        return bool(bad)
    if what == "build" and len(rest) == 1:
        if bad := [f"{n}: {p}" for n in names() for p in check(n)]:
            sys.exit("\n".join(bad))
        with open(rest[0], "w") as f:
            f.write(build())
        return 0
    if what == "sign" and len(rest) == 3:
        with open(rest[0]) as f:
            text = sign(f.read(), rest[1])
        with open(rest[2], "w") as f:
            f.write(text)
        return 0
    if what == "changed" and len(rest) == 1:
        with open(rest[0]) as f:
            print("\n".join(f"{k}={json.dumps(v)}" for k, v in changed(json.load(f)).items()))
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
