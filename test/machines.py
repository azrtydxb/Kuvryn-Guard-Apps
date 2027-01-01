#!/usr/bin/env python3
"""Starts systems in a virtual machine and looks whether they work: that their user can sign in,
that the first start went well, and that the web page opens, if there is one.

    test/machines.py APP[=VERSION]...

Without a version it takes the newest. Needs KVM, qemu-system-x86, qemu-utils, ovmf, xorriso,
xz-utils and python3-yaml. Uses the image for amd64. Of the one for arm64, tools/update.py and
tools/catalog.py links only know that it is there.
"""
import hashlib, json, os, shutil, socket, ssl, subprocess, sys, tempfile, time, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../tools"))
import catalog

SSH, WEB = 2222, 8443
MINUTES = {"start": 8, "web": 4}


def run(*cmd, **more):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **more).stdout


def until(what, minutes, yes, machine):
    start = time.time()
    while not yes():
        if machine.poll() is not None:
            raise RuntimeError("the machine stopped")
        if time.time() - start > minutes * 60:
            raise RuntimeError(f"{what} did not happen within {minutes} minutes")
        time.sleep(3)
    return time.time() - start


def opens(url):
    try:
        with urllib.request.urlopen(url, timeout=10, context=ssl._create_unverified_context()) as r:
            return r.status == 200 and len(r.read()) > 100
    except OSError:
        return False


def download(disk, to):
    sum = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(disk["url"], headers={"User-Agent": "kuvryn-guard-apps"}), timeout=60) as r, open(to, "wb") as f:
        while b := r.read(1 << 20):
            sum.update(b)
            f.write(b)
    if disk.get("sha256", sum.hexdigest()) != sum.hexdigest():
        raise RuntimeError("the image has another SHA-256")
    if disk["url"].endswith(".xz"):
        os.rename(to, to + ".xz")
        run("xz", "-d", to + ".xz")


def start(app, version, work):
    m, disk, key = app["machine"], work + "/disk", work + "/key"
    download(version["disks"]["amd64"], disk)
    kind = [l.split(": ")[1] for l in run("qemu-img", "info", "-U", disk).splitlines() if l.startswith("file format")][0]
    run("qemu-img", "resize", "-f", kind, disk, f"{m['diskGb']}G")
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    web = app["machine"].get("web", "").replace("{address}", "")
    forward = [f"hostfwd=tcp:127.0.0.1:{SSH}-:22"]
    if web:
        port = web.rpartition(":")[2] if web.rpartition(":")[2].isdigit() else {"http": "80", "https": "443"}[web.split(":")[0]]
        forward.append(f"hostfwd=tcp:127.0.0.1:{WEB}-:{port}")
    # QEMU offers IPv6 even where the host has none, as at GitHub. Downloads then wait for nothing.
    cmd = ["qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", str(m["cpus"]), "-m", str(m["memoryMb"]), "-display", "none", "-chardev", f"socket,id=console,path={work}/keyboard,server=on,wait=off,logfile={work}/console", "-serial", "chardev:console",
           "-drive", f"file={disk},format={kind},if=virtio,cache=unsafe", "-nic", "user,ipv6=off,model=virtio-net-pci," + ",".join(forward)]
    if m.get("firmware") == "uefi":
        shutil.copy("/usr/share/OVMF/OVMF_VARS_4M.fd", work + "/vars")
        cmd += ["-drive", "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd", "-drive", f"if=pflash,format=raw,file={work}/vars"]
    if m["login"] != "none":
        os.mkdir(work + "/seed")
        with open(key + ".pub") as f:
            user = {"users": [{"name": "me", "sudo": "ALL=(ALL) NOPASSWD:ALL", "shell": "/bin/bash", "ssh_authorized_keys": [f.read().strip()]}]}
        if "setup" in m:
            user |= {"write_files": [{"path": "/var/lib/setup", "permissions": "0700", "content": m["setup"]}], "runcmd": [["/var/lib/setup"]]}
        # JSON is also YAML.
        with open(work + "/seed/user-data", "w") as f:
            f.write("#cloud-config\n" + json.dumps(user))
        with open(work + "/seed/meta-data", "w") as f:
            f.write(json.dumps({"instance-id": "test", "local-hostname": app["name"]}))
        run("xorriso", "-as", "genisoimage", "-quiet", "-V", "cidata", "-J", "-r", "-o", work + "/seed.iso", work + "/seed")
        cmd += ["-drive", f"file={work}/seed.iso,format=raw,if=virtio,readonly=on"]
    return subprocess.Popen(cmd), web and f"{web.split(':')[0]}://127.0.0.1:{WEB}"


def ask(work):
    """Has Home Assistant OS say on its console what is wrong. It lets root in there without a password."""
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(work + "/keyboard")
        s.settimeout(8)
        for line in ["root", "stty cols 200; systemctl --failed --plain --no-pager; systemctl list-jobs --plain --no-pager; ip -br address; docker ps -a", "docker logs --tail 25 hassio_supervisor; curl -sSI http://127.0.0.1:8123 | head -5"]:
            s.sendall(line.encode() + b"\n")
            try:
                while s.recv(4096):  # It waits until somebody reads. QEMU writes it down too.
                    pass
            except TimeoutError:
                pass


def one(app, version):
    with tempfile.TemporaryDirectory(dir=os.environ.get("WORK")) as work:
        machine, web = start(app, version, work)
        inside = lambda command: subprocess.run(["ssh", "-i", work + "/key", "-p", str(SSH), "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=no",
                                                 "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "me@127.0.0.1", command], capture_output=True, text=True)
        said = []
        try:
            if app["machine"]["login"] != "none":
                took = until("signing in", MINUTES["start"], lambda: inside("sudo true").returncode == 0, machine)
                system = inside(". /etc/os-release; echo \"$PRETTY_NAME\"").stdout.strip()
                status = inside("sudo cloud-init status --wait").stdout
                if "error" in status:
                    raise RuntimeError("the first start went wrong: " + inside("sudo cloud-init status --long; sudo tail -30 /var/log/cloud-init-output.log").stdout)
                said.append(f"{system} lets its user in after {took:.0f} s")
            if web:
                said.append(f"its web page opens {until('opening ' + web, MINUTES['web'], lambda: opens(web), machine):.0f} s later")
            return ", ".join(said)
        except RuntimeError as e:
            if app["machine"]["login"] == "none" and machine.poll() is None:
                ask(work)
            with open(work + "/console", errors="replace") as f:
                more = inside("sudo journalctl -n 60 --no-pager -u install-unifi-os").stdout if "setup" in app["machine"] else ""
                raise RuntimeError(f"{e}\n{more}\nThe end of its console:\n{f.read()[-6000:]}") from None
        finally:
            machine.terminate()
            machine.wait()


def main():
    bad = 0
    for arg in sys.argv[1:] or sys.exit(__doc__):
        name, _, want = arg.partition("=")
        app = catalog.built(name)
        version = next(v for v in app["versions"] if want in ("", v["version"]))
        try:
            print(f"{name} {version['version']}: {one(app, version)}", flush=True)
        except (RuntimeError, OSError, subprocess.CalledProcessError) as e:
            bad += 1
            print(f"{name} {version['version']}: FAILED: {e} {getattr(e, 'stderr', '') or ''}", flush=True)
    return bad


if __name__ == "__main__":
    sys.exit(main())
