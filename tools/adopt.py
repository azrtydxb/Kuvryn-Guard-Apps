#!/usr/bin/env python3
"""Takes over the new versions.yaml files of the apps that started, for the workflow Update.

    tools/adopt.py NEW WORKS

NEW has a versions.yaml per app, and WORKS a directory for each start that went well. What
was to start stands in CONTAINERS and MACHINES. Writes the commit message, and keeps one open
issue for each app that does not work.
"""
import json, os, shutil, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog

SYSTEMS = ("ubuntu-24.04", "ubuntu-24.04-arm")


def results(works, containers, machines):
    """Says for each app that was to start whether all its starts went well."""
    out = {}
    for c in containers:
        out[c] = all(f"works-{c}-{s}" in works for s in SYSTEMS)
    for m in machines:
        name = m.partition("=")[0]
        out[name] = out.get(name, True) and f"works-{m}" in works
    return out


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def report(name, works):
    title = f"{name}: the newest version does not start"
    numbers = [str(i["number"]) for i in json.loads(gh("issue", "list", "--state", "open", "--limit", "200", "--json", "number,title")) if i["title"] == title]
    run = os.environ["RUN"]
    if works and numbers:
        gh("issue", "close", numbers[0], "--comment", f"It starts again: {run}")
    elif not works and not numbers:
        gh("issue", "create", "--title", title, "--body", f"Firewalls keep getting the version before. What went wrong: {run}\n\nThis is tried again every day, and the issue is closed once it works.")


def main():
    new, works = sys.argv[1:]
    did = results(set(os.listdir(works)), json.loads(os.environ["CONTAINERS"]), json.loads(os.environ["MACHINES"]))
    lines = []
    for name in catalog.names():
        source, to = os.path.join(new, name, "versions.yaml"), os.path.join(catalog.ROOT, "apps", name, "versions.yaml")
        # What changed without a need to start it, such as a link, is fine too.
        if did.get(name, True) and os.path.exists(source):
            old = catalog.load(name)[1]
            shutil.copyfile(source, to)
            if (now := catalog.load(name)[1]) != old:
                was = (old or [{}])[0].get("version")
                lines.append(f"{name}: " + (f"{was} -> {now[0]['version']}" if was != now[0]["version"] else f"newer build of {was}"))
    for name, ok in did.items():
        print(name, "works" if ok else "does not work")
        report(name, ok)
    with open(os.path.join(os.environ["RUNNER_TEMP"], "message"), "w") as f:
        f.write((lines[0] if len(lines) == 1 else f"Newer versions of {len(lines)} apps") + "\n\n" + "\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
