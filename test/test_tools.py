import base64, json, os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../tools"))
import adopt, catalog, update


class Versions(unittest.TestCase):
    old = [{"version": "1.1", "added": "2026-01-02", "images": {"main": "b"}}, {"version": "1.0", "images": {"main": "a"}}]

    def test_newer_version_comes_first(self):
        got = update.merged(self.old, [{"version": "1.2", "images": {"main": "c"}}], "2027-01-01")
        self.assertEqual([v["version"] for v in got], ["1.2", "1.1"])
        self.assertEqual(got[0]["added"], "2027-01-01")

    def test_same_version_built_again_takes_its_place(self):
        got = update.merged(self.old, [{"version": "1.1", "images": {"main": "b2"}}], "2027-01-01")
        self.assertEqual(got, [{"version": "1.1", "added": "2026-01-02", "images": {"main": "b2"}}, self.old[1]])

    def test_nothing_new_changes_nothing(self):
        self.assertEqual(update.merged(self.old, [{"version": "1.1", "images": {"main": "b"}}], "2027-01-01"), self.old)

    def test_plain_versions(self):
        self.assertEqual([update.plain(t) for t in ("v6.3.3-ls310", "2.5.14-slim", "6.4.0.57", "alpine-8.0.1", "2026-07-14")],
                         ["6.3.3", "2.5.14", "6.4.0.57", "8.0.1", "2026-07-14"])

    def test_files_stay_as_they_are(self):
        for n in catalog.names():
            with tempfile.TemporaryDirectory() as d, open(os.path.join(catalog.ROOT, "apps", n, "versions.yaml")) as f:
                catalog.write_versions(d, catalog.load(n)[1])
                with open(d + "/versions.yaml") as g:
                    self.assertEqual(f.read(), g.read())


class Changed(unittest.TestCase):
    def test_only_what_matters(self):
        before = json.loads(catalog.build())
        self.assertEqual(catalog.changed(before), {"containers": [], "machines": []})
        for a in before["apps"]:
            a["about"] = "something else"
            if a["name"] == "ntfy":
                a["versions"][0]["images"]["main"] = "other"
            if a["name"] == "ubuntu":
                a["versions"] = a["versions"][1:]
            if a["name"] == "debian":
                a["machine"]["cpus"] = 9
        got = catalog.changed(before)
        self.assertEqual(got["containers"], ["ntfy"])
        self.assertEqual(got["machines"], ["debian=" + catalog.load("debian")[1][0]["version"], "ubuntu=" + catalog.load("ubuntu")[1][0]["version"]])


class Adopt(unittest.TestCase):
    def test_every_start_has_to_work(self):
        works = {"works-a-ubuntu-24.04", "works-a-ubuntu-24.04-arm", "works-b-ubuntu-24.04", "works-u=26", "works-d=13"}
        self.assertEqual(adopt.results(works, ["a", "b"], ["u=26", "u=24", "d=13"]), {"a": True, "b": False, "u": False, "d": True})


class Signature(unittest.TestCase):
    def test_signature_is_for_the_exact_text(self):
        with tempfile.TemporaryDirectory() as d:
            run = lambda *a: subprocess.run(a, check=True, capture_output=True, cwd=d)
            run("openssl", "genpkey", "-algorithm", "ed25519", "-out", "key")
            run("openssl", "pkey", "-in", "key", "-pubout", "-out", "pub")
            file = json.loads(catalog.sign("häß", d + "/key"))
            with open(d + "/text", "wb") as f:
                f.write(catalog.SIGNED_AS + file["catalogue"].encode())
            with open(d + "/sig", "wb") as f:
                f.write(base64.b64decode(file["signature"]))
            run("openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", "pub", "-in", "text", "-sigfile", "sig")


if __name__ == "__main__":
    unittest.main()
