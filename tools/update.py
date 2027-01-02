#!/usr/bin/env python3
"""Looks for newer versions of the apps at their makers and writes versions.yaml.

    tools/update.py [APP...]

Prints the apps that changed, one per line. What it noticed besides goes to the error
output. An app that cannot be asked keeps what it has, and the exit code is 1 then.
"""
import datetime, json, os, re, sys, urllib.error, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog

KEEP = 2  # versions of an app: the newest, and the one before in case of trouble
INDEX = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"
say = lambda *text: print(*text, file=sys.stderr)
numbers = lambda tag: [int(n) for n in re.findall(r"\d+", tag)]


def plain(tag):
    """The version in a tag such as v1.2.3-slim, alpine-1.2.3 or 2026-07-14."""
    if re.fullmatch(r"\d{4}-\d\d-\d\d", tag):
        return tag
    return next((p for p in tag.removeprefix("v").split("-") if p[:1].isdigit()), tag)


def get(url, headers={}, method="GET"):
    return urllib.request.urlopen(urllib.request.Request(url, method=method, headers={"User-Agent": "kuvryn-guard-apps", **headers}), timeout=60)


def text(url):
    with get(url) as r:
        return r.read().decode()


def github(path):
    # GitHub answers few questions per hour without a token.
    token = os.environ.get("GH_TOKEN")
    with get("https://api.github.com/" + path, {"Authorization": f"Bearer {token}"} if token else {}) as r:
        return json.load(r)


class Registry:
    """Asks the registry of an image, without an account."""

    def __init__(self, image):
        host, self.name = image.split("/", 1)
        self.base = f"https://{'registry-1.docker.io' if host == 'docker.io' else host}/v2/"
        self.headers = {}

    def ask(self, path, method="GET", accept="application/json"):
        for _ in range(2):
            try:
                return get(path if path.startswith("https://") else self.base + path, {**self.headers, "Accept": accept}, method)
            except urllib.error.HTTPError as e:
                asks = dict(re.findall(r'(\w+)="([^"]*)"', e.headers.get("WWW-Authenticate", "")))
                if e.code != 401 or self.headers or not asks.get("realm", "").startswith("https://"):
                    raise
            with get(f"{asks['realm']}?service={asks.get('service', '')}&scope=repository:{self.name}:pull") as r:
                answer = json.load(r)
            self.headers = {"Authorization": "Bearer " + (answer.get("token") or answer["access_token"])}
        raise OSError("the registry wants an account")

    def tags(self):
        out, path = [], f"{self.name}/tags/list?n=1000"
        while path:
            with self.ask(path) as r:
                out += json.load(r).get("tags") or []
                more = re.search(r'<([^>]+)>;\s*rel="next"', r.headers.get("Link") or "")
            path = more and re.sub(r"^/v2/", "", more[1])
        return out

    def digest(self, tag):
        """The digest for all processors, or nothing if one of ours is missing."""
        with self.ask(f"{self.name}/manifests/{tag}", accept=INDEX) as r:
            digest, index = r.headers.get("Docker-Content-Digest"), json.load(r)
        have = {m["platform"].get("architecture") for m in index.get("manifests", []) if m.get("platform")}
        return digest if {"amd64", "arm64"} <= have else None


def container(name, app, versions):
    """The newest image of each part that its tags allow."""
    images = {}
    for part, p in catalog.parts(app).items():
        registry, now = Registry(p["image"]), versions[0]["images"].get(part, "") if versions else ""
        all = registry.tags()
        fits = sorted((t for t in all if re.fullmatch(p["tags"], t)), key=numbers, reverse=True)
        old = now.split("@")[0].rpartition(":")[2]
        if old and fits and numbers(fits[0]) < numbers(old):
            raise OSError(f"{p['image']}:{old} is newer than all tags the registry has")
        # A tag can be there before the images for all processors are.
        for tag in fits[:5]:
            if digest := registry.digest(tag):
                images[part] = f"{p['image']}:{tag}@{digest}"
                break
        else:
            raise OSError(f"{p['image']} has no image for both processors with a tag like {p['tags']}")
        # A new main version can need more than a new image, so somebody has to look.
        if (fixed := re.sub(r"^(v?)\d+\\\.", r"\1\\d+\\.", p["tags"])) != p["tags"]:
            best = max((t for t in all if re.fullmatch(fixed, t) and numbers(t)[0] < 1000), key=numbers, default="")
            if best and numbers(best)[0] > numbers(images[part].split("@")[0].rpartition(":")[2])[0]:
                say(f"::notice::{name}: {p['image']} also has {best}, which {p['tags']} leaves out")
    main = images["main"].split("@")[0].rpartition(":")[2]
    new = {"version": plain(main), "images": images}
    if app.get("notes"):
        new["notes"] = app["notes"].format(version=plain(main), tag=main)
    return [new]


def there(version):
    for d in version["disks"].values():
        get(d["url"], method="HEAD").close()
    return version


def both(url, **processors):
    return {a: {"url": url.format(p)} for a, p in processors.items()}


def ubuntu(*_):
    products = json.loads(text("https://cloud-images.ubuntu.com/releases/streams/v1/com.ubuntu.cloud:released:download.json"))["products"].values()
    found = {p["version"]: p for p in products if p["arch"] == "amd64" and p["release_title"].endswith("LTS") and p["supported"]}
    return [{"version": p["release_title"], "disks": both(f"https://cloud-images.ubuntu.com/releases/{p['release']}/release/ubuntu-{v}-server-cloudimg-{{}}.img", amd64="amd64", arm64="arm64")}
            for v, p in sorted(found.items(), key=lambda x: numbers(x[0]), reverse=True)[:KEEP]]


def debian(*_):
    says = dict(re.findall(r"(?m)^(Version|Codename): (\S+)$", text("https://deb.debian.org/debian/dists/stable/Release")))
    major = says["Version"].split(".")[0]
    return [{"version": major, "disks": both(f"https://cloud.debian.org/images/cloud/{says['Codename']}/latest/debian-{major}-generic-{{}}.qcow2", amd64="amd64", arm64="arm64")}]


def listed(url):
    """The newest main version in a list of directories."""
    return max((int(n) for n in re.findall(r'href="(?:\./)?(\d+)/"', text(url))))


def almalinux(*_):
    v = listed("https://repo.almalinux.org/almalinux/")
    # Of version 10 there is also one for older processors, which is the better one for all.
    for x86 in ("x86_64_v2", "x86_64"):
        new = {"version": str(v), "disks": {
            "amd64": {"url": f"https://repo.almalinux.org/almalinux/{v}/cloud/{x86}/images/AlmaLinux-{v}-GenericCloud-latest.{x86}.qcow2"},
            "arm64": {"url": f"https://repo.almalinux.org/almalinux/{v}/cloud/aarch64/images/AlmaLinux-{v}-GenericCloud-latest.aarch64.qcow2"}}}
        try:
            return [there(new)]
        except urllib.error.HTTPError as e:
            if e.code != 404 or x86 == "x86_64":
                raise


def rocky(*_):
    v = listed("https://dl.rockylinux.org/pub/rocky/")
    return [{"version": str(v), "disks": {a: {"url": f"https://dl.rockylinux.org/pub/rocky/{v}/images/{p}/Rocky-{v}-GenericCloud-Base.latest.{p}.qcow2"} for a, p in {"amd64": "x86_64", "arm64": "aarch64"}.items()}}]


def fedora(*_):
    files = [f for f in json.loads(text("https://fedoraproject.org/releases.json")) if f["variant"] == "Cloud" and "Generic" in f["link"] and f["link"].endswith(".qcow2") and f["version"].isdigit()]
    v = max((f["version"] for f in files), key=int)
    return [{"version": v, "disks": {a: {"url": f["link"], "sha256": f["sha256"]} for a, p in {"amd64": "x86_64", "arm64": "aarch64"}.items() for f in files if (f["version"], f["arch"]) == (v, p)}}]


def home_assistant_os(app, *_):
    r = github("repos/home-assistant/operating-system/releases/latest")
    files, v = {f["name"]: f for f in r["assets"]}, r["tag_name"]
    found = {a: files[f"haos_{b}-{v}.qcow2.xz"] for a, b in {"amd64": "ova", "arm64": "generic-aarch64"}.items()}
    return [{"version": v, "notes": app["notes"].format(version=v), "disks": {a: {"url": f["browser_download_url"], "sha256": f["digest"].removeprefix("sha256:")} for a, f in found.items()}}]


def unifi_os(_, versions):
    """The machine fetches the newest installer itself. A newer one only has to be tried."""
    found = json.loads(text("https://fw-update.ubnt.com/api/firmware-latest?filter=eq~~product~~unifi-os-server&filter=eq~~platform~~linux-x64"))
    return [{**versions[0], "tested": found["_embedded"]["firmware"][0]["version"].removeprefix("v").split("+")[0]}]


FOLLOW = {"ubuntu": ubuntu, "debian": debian, "almalinux": almalinux, "rocky": rocky, "fedora": fedora, "home-assistant-os": home_assistant_os, "unifi-os": unifi_os}


def merged(old, new, today):
    """New versions before the old ones. One that was built again takes the place of itself."""
    out = []
    for v in new:
        before = next((o for o in old if o["version"] == v["version"]), {})
        known = {k: x for k, x in before.items() if k not in ("images", "disks")}
        out.append({"added": today, **known, **v} if not before else {**known, **v})
    return (out + [o for o in old if o["version"] not in {v["version"] for v in new}])[:KEEP]


def main():
    failed, today = False, datetime.date.today().isoformat()
    for name in sys.argv[1:] or catalog.names():
        app, old = catalog.load(name)
        old = old or []
        try:
            new = container(name, app, old) if "container" in app else [there(v) for v in FOLLOW[app["machine"]["follow"]](app, old)]
        except (OSError, ValueError, KeyError, IndexError, StopIteration) as e:
            say(f"::warning::{name}: {type(e).__name__}: {e}")
            failed = True
            continue
        if (all := merged(old, new, today)) != old:
            catalog.write_versions(os.path.join(catalog.ROOT, "apps", name), all)
            was = old[0] if old else {}
            say(f"{name}: {was.get('version')} -> {all[0]['version']}")
            print(name)
    return failed


if __name__ == "__main__":
    sys.exit(main())
