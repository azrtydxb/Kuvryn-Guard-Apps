#!/usr/bin/env python3
"""Starts apps the way the firewall does, and opens their web pages: with the memory they get
there, as root of a user namespace, without raw sockets, and with empty directories that only
this root may write.

    test/containers.py [--before FILE] [APP...]

With --before, each app starts first with the version in FILE, which has one catalogue of an
earlier state, and then gets the newest version with the same data, as on a firewall where
somebody updates it.

Needs root, docker and python3-yaml. Starts a docker of its own. Set HTTPS_PROXY where only a
proxy leads to the internet.
"""
import argparse, json, os, re, secrets, shutil, socket, ssl, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../tools"))
import catalog

WORK = "/var/lib/kuvryn-test-apps"
SOCKET = f"unix://{WORK}/docker.sock"
FIRST = 100000  # root of the containers
SECONDS = 180
NAMES = {}  # what a name server would know


def look_up(host, *rest, ask=socket.getaddrinfo, **more):
    return ask(NAMES.get(host, host), *rest, **more)


socket.getaddrinfo = look_up


def docker(*args, check=True):
    p = subprocess.run(["docker", "-H", SOCKET, *args], capture_output=True, text=True)
    if check and p.returncode:
        raise RuntimeError(f"docker {' '.join(args[:3])}: {p.stderr.strip()[-600:]}")
    return p.stdout.strip() if check else p.stdout + p.stderr


def opens(url):
    ctx = ssl._create_unverified_context()
    web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
    try:
        with web.open(url, timeout=10) as r:
            return r.status == 200 and len(r.read()) > 100
    except urllib.error.HTTPError as e:
        # A page behind a password is there too.
        return e.code == 401 and "WWW-Authenticate" in e.headers
    except OSError:
        return False


def answers(place, pod):
    host, port = place.rsplit(":", 1)
    if host == "127.0.0.1":
        pid = docker("inspect", "-f", "{{.State.Pid}}", pod)
        return subprocess.run(["nsenter", "-t", pid, "-n", "bash", "-c", f"exec 3<>/dev/tcp/{host}/{port}"], capture_output=True).returncode == 0
    try:
        socket.create_connection((host, int(port)), 2).close()
        return True
    except OSError:
        return False


def until(what, names, yes):
    start = time.time()
    while not yes():
        if time.time() - start > SECONDS:
            raise RuntimeError(f"{what}. The end of its log:\n" + "\n".join(docker("logs", "--tail", "25", n, check=False) for n in names))
        time.sleep(1)
    return time.time() - start


def begin(app, images, values):
    """Starts the containers of an app and returns their names."""
    fill = lambda t: re.sub(r"\{([\w/]+)\}", lambda m: values[m[1]], str(t))
    names, pod = [], ""
    # Parts first, because the main one can wait for them.
    for p in reversed(app["container"]["parts"]):
        part = p.get("name", "")
        name = app["name"] + ("-" + part if part else "")
        names.append(name)
        # The first one of a pod makes its network, and the others join it.
        shared = p.get("companion") or not part
        if shared and pod:
            network = ["--network", "container:" + pod]
        else:
            network = ["--network", "apps", "--ip", values["address" if shared else "address/" + part], "--sysctl", "net.ipv4.ping_group_range=0 65535"]
        if shared:
            pod = pod or name
        cmd = ["run", "-d", "--name", name, *network, "--cap-drop", "NET_RAW", "--memory", f"{p['memoryMb']}m", "--restart", "always"]
        for v in p.get("volumes", []):
            d = os.path.join(WORK, "volumes", name, v.strip("/").replace("/", "_"))
            if not os.path.isdir(d):
                os.makedirs(d)
                # The firewall gives it to the user that the container runs as.
                os.chown(d, FIRST + p.get("user", 0), FIRST)
            cmd += ["-v", f"{d}:{v}"]
        for k, v in p.get("environment", {}).items():
            cmd += ["-e", f"{k}={fill(v)}"]
        if "user" in p:
            cmd += ["--user", str(p["user"])]
        if "waitFor" in p:
            until("nothing answers at " + fill(p["waitFor"]), names[:-1], lambda: answers(fill(p["waitFor"]), pod))
        docker(*cmd, images[part or "main"], *p.get("arguments", []))
    return names


def sample(name, address, port):
    """What somebody could enter for a setting that does not take any text."""
    host = address.replace(".", "-") + ".test"  # some do not take an address
    NAMES[host] = address
    return {"DOMAIN": f"http://{host}" + ("" if port == "80" else ":" + port), "HOST": host, "EMAIL": "admin@example.com", "BASE_DN": "dc=example,dc=com"}.get(name)


def run(app, number, before):
    values = {"secret": secrets.token_hex(16)}
    for i, p in enumerate(p for p in app["container"]["parts"] if not p.get("companion")):
        values["address" + ("/" + p["name"] if p.get("name") else "")] = f"10.213.{number}.{10 + i}"
    first = app["container"]["ports"][0].removeprefix("tcp/")
    for s in app["container"].get("settings", []):
        values[s["name"]] = sample(s["name"], values["address"], first) or "test-" + secrets.token_hex(8)
    if web := app["container"].get("web"):
        url = re.sub(r"\{(\w+)\}", lambda m: values[m[1]], web)
        works = lambda: opens(url)
    else:
        url = f"{values['address']}:{first}"
        works = lambda: answers(url, "")
    new, names, told = app["versions"][0], [], ""
    for i in {*new["images"].values(), *(before or {}).get("images", {}).values()}:
        docker("pull", "-q", i)
    try:
        if before and before["images"] != new["images"]:
            names = begin(app, before["images"], values)
            until(f"{before['version']} does not open at {url}", names, works)
            time.sleep(10)
            docker("stop", "-t", "30", *names)
            docker("rm", *names)
            told = f"with the data of {before['version']}, "
        names = begin(app, new["images"], values)
        took = until(f"{url} does not open", names, works)
        # It has to survive the first minute, and a restart with what it stored.
        time.sleep(20)
        stats = [json.loads(docker("stats", "--no-stream", "--format", "{{json .}}", n)) for n in names]
        again = [docker("inspect", "-f", "{{.RestartCount}} {{.State.OOMKilled}}", n) for n in names]
        docker("restart", "-t", "20", *names)
        after = until(f"{url} does not open after a restart", names, works)
        return f"{new['version']} {told}opens after {took:.0f} s, and {after:.0f} s after a restart. Memory: {', '.join(s['MemUsage'] for s in stats)}. Restarts, out of memory: {', '.join(again)}"
    finally:
        if names:
            docker("rm", "-f", *names, check=False)


def main():
    o = argparse.ArgumentParser()
    o.add_argument("--before")
    o.add_argument("apps", nargs="*")
    o = o.parse_args()
    apps = [a for a in map(catalog.built, o.apps or catalog.names()) if "container" in a]
    before = {}
    if o.before:
        with open(o.before) as f:
            before = {a["name"]: a["versions"][0] for a in json.load(f)["apps"]}
    shutil.rmtree(WORK + "/volumes", ignore_errors=True)
    os.makedirs(WORK, exist_ok=True)
    for f in ("/etc/subuid", "/etc/subgid"):
        if "dockremap:" not in open(f).read():
            with open(f, "a") as out:
                out.write(f"dockremap:{FIRST}:65536\n")
    if subprocess.run(["id", "dockremap"], capture_output=True).returncode:
        subprocess.run(["useradd", "-r", "-s", "/usr/sbin/nologin", "dockremap"], check=True)
    with open(WORK + "/log", "w") as out:
        daemon = subprocess.Popen(["dockerd", "--userns-remap", "dockremap", "--data-root", WORK + "/data", "--exec-root", WORK + "/run", "--pidfile", WORK + "/pid",
                                   "-H", SOCKET, "--bridge", "none", "--iptables=false", "--ip6tables=false"], stdout=out, stderr=out)
    try:
        for _ in range(60):
            if subprocess.run(["docker", "-H", SOCKET, "info"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        if left := docker("ps", "-aq").split():
            docker("rm", "-f", *left)
        docker("network", "rm", "apps", check=False)
        docker("network", "create", "--subnet", "10.213.0.0/16", "--gateway", "10.213.255.1", "apps")
        # As on the firewall: traffic inside a bridge does not pass the rules, here those that
        # another docker made.
        subprocess.run(["sysctl", "-qw", "net.bridge.bridge-nf-call-iptables=0"], check=False)

        def one(job):
            number, app = job
            try:
                return True, f"{app['name']}: {run(app, number, before.get(app['name']))}"
            except (RuntimeError, OSError) as e:
                return False, f"{app['name']}: FAILED: {e}"
        bad = 0
        with ThreadPoolExecutor(3) as pool:
            for ok, line in pool.map(one, enumerate(apps)):
                bad += not ok
                print(line, flush=True)
        return bad
    finally:
        daemon.terminate()
        daemon.wait()


if __name__ == "__main__":
    sys.exit(main())
