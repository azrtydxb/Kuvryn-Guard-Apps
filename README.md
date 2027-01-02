# Apps for Kuvryn Guard

The app catalogue of the firewall Kuvryn Guard: containers and virtual machines that people can
install on it. Each app has a directory of its own. This repository is apart from the firewall, so
apps get newer versions without an update of the firewall.

Nothing here contains the apps themselves. It says where their makers publish them, and how the
firewall runs them.

## An app

| File in `apps/<name>/` | What is in it |
| --- | --- |
| `app.yaml` | Title, description, license and terms, links to the website, documentation and source, and how it runs. People write it |
| `versions.yaml` | The versions to choose from, newest first, each with its exact images. `tools/update.py` writes it |
| `logo.svg` or `logo.png` | Its logo |
| `setup.sh` | Only for some virtual machines: what to do at the first start |

`container:` in `app.yaml` makes it a container, and `machine:` a virtual machine.

- [`apps/uptime-kuma`](apps/uptime-kuma/app.yaml) is a simple container.
- [`apps/unifi`](apps/unifi/app.yaml) has a database in a second one. A part with `companion: true` runs in the same
  pod, where both reach each other at 127.0.0.1. Another part is a container with an address of its own.
- [`apps/debian`](apps/debian/app.yaml) is a system, and [`apps/unifi-os`](apps/unifi-os/app.yaml) a system that installs an app.

An app without a web page has no `web`. `storage` lists the folders for large data, such as downloads, so that the
firewall can offer a disk elsewhere for them. Leave out folders with a database, because many do not work on a network share.

In `web`, `environment` and `waitFor`, `{address}` is the address of the app, `{address/db}` that of its part
`db`, `{secret}` a password made for this installation, and `{NAME}` what the user entered for the setting `NAME`.
In `notes`, `{version}` and `{tag}` are those of the image.

## Add an app

1. Read its license and terms. One that is not open source lists the `terms` that the user has to accept.
   One that may not be used at home or at work without paying does not belong here.
2. It has to run without special rights: as an ordinary user of the firewall that only looks like root inside,
   without raw sockets, devices or the host network. There is no way to ask for more, and the firewall
   leaves out an app that tries.
3. Write `app.yaml`. `tags` is a pattern for the tags of its versions. Leave out a new main version
   if moving to it needs more than a new image.
4. Run `tools/update.py <name>`, `tools/catalog.py check` and `sudo test/containers.py <name>` (or
   `test/machines.py <name>`).
5. Open a pull request. GitHub starts the app on both processors.

A virtual machine names an image that its makers publish for that. `follow` says which function in `tools/update.py`
finds the newest one.

### Logos

Every app shows the logo of its makers, so that people recognize it. Take it from the makers, and say in `logo:`
where it comes from, its license and whose trademark it is. Never redraw or recolour it, only scale it. It must be visible on a dark and on a light page. Without one,
the firewall shows a neutral icon. A file has at most 64 KB.

Grafana, Ubuntu, UniFi, Omada and Frigate do not give a general permission for their logos. They are here only to name the app
itself, as decided by the owner of this project. If a maker asks, remove the file and its `logo:` line: the next
catalogue goes out without it. The logos of UniFi and Omada come from the files of the apps.

All names and logos belong to their owners, who are not connected to this project.

## How a newer version gets to a firewall

```mermaid
flowchart LR
  A[Makers publish<br>a version] --> B[Update looks<br>every night]
  B --> C[It starts on GitHub,<br>also with the data<br>of the version before]
  C -- works --> D[Signed catalogue<br>in a new release]
  C -- does not --> E[Issue here]
  D --> F[Firewalls fetch it<br>every day]
  F --> G[The user installs it]
```

Nothing that runs on a firewall changes by itself. People see that there is a newer version and install it
when they want.

- **Update** (`.github/workflows/update.yml`) runs every night. On Sundays it starts all systems, because
  the images of some change without notice. Two versions of an app stay, in case the newest has trouble.
- **Check** looks at each pull request and starts what it changes.
- **Publish** signs the catalogue with the secret `CATALOGUE_KEY`. Firewalls know the public key, which is in
  `catalogue.pub`, and refuse everything else.

Firewalls fetch `https://github.com/azrtydxb/Kuvryn-Guard-Apps/releases/latest/download/catalogue.json`.

## Another key

The firewall has the public key built in. So for another one, first release a firewall that knows both,
and change the secret and `catalogue.pub` once that is in use.

## License

What is in this repository is under the [Apache License 2.0](LICENSE). Logos have the licenses named in `app.yaml`, and the
apps have their own.
