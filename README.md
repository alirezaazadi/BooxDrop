<p align="center">
  <img src="docs/wallpaper.png" width="300" alt="be Different — the BOOX wallpaper sketch">
</p>

<h1 align="center">BooxDrop</h1>

<p align="center">
  <a href="https://github.com/alirezaazadi/BooxDrop/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/alirezaazadi/BooxDrop/ci.yml?branch=main&label=CI&logo=github" alt="CI"></a>
  <img src="https://img.shields.io/badge/language-Python-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/dependencies-none-brightgreen" alt="No dependencies">
  <a href="https://hub.docker.com/r/alirezaazadi/booxdrop"><img src="https://img.shields.io/badge/docker%20hub-booxdrop-2496ED?logo=docker&logoColor=white" alt="Docker Hub"></a>
  <a href="https://github.com/alirezaazadi/BooxDrop/pkgs/container/booxdrop"><img src="https://img.shields.io/badge/ghcr.io-booxdrop-2496ED?logo=docker&logoColor=white" alt="Docker image on GHCR"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <a href="https://github.com/alirezaazadi/BooxDrop/issues"><img src="https://img.shields.io/badge/PRs%20%26%20issues-welcome-brightgreen" alt="PRs and issues welcome"></a>
</p>

<p align="center">
A third-party library manager for Onyx BOOX e-readers, built on the BOOX Drop
Wi-Fi API. Drag a folder into your browser and it lands on the reader as the same
folder tree; browse what is on the device; remove a folder and everything under it in
one go; mirror a directory from the command line. No cable, no cloud account, no
dependencies beyond Python.
</p>

## Why this exists

I built this because moving a real library onto the reader through BOOX Drop's own
web page was painful. The page only sees the folder you are currently looking at.
Dropping a top-level folder does **not** recreate its subfolders or walk the tree;
you have to open each folder in the UI, create the matching folder on the device by
hand, then drop that folder's files, then go one level deeper and do it again. A
library with `Books/Programming/Rust/…` means a separate trip for every layer.

BooxDrop is the missing walk. Drop the top folder once (or point the CLI at it).
The tool reads the whole tree, creates every folder on the device (or merges into
one that already exists), and uploads each document into the matching place. It also
covers the other traps I hit while doing this by hand: the device stores every
document under one flat name, so a second `notes.pdf` in another folder would
overwrite the first — later copies get a folder-qualified name; characters the
reader rejects (`: ? *` and the rest) are rewritten instead of failing with HTTP 500;
unpacked `.epub` directories from Apple Books are zipped into real EPUBs; files the
reader cannot open are left out and listed.

Once the upload side worked, the rest of managing the library was the same story in
reverse: seeing what is actually on the device, and clearing out a folder tree without
deleting it one level at a time. So BooxDrop also lists the library and removes
folders recursively, from the panel and from the command line. It talks to the same
API the BOOX Drop web page uses; it just walks the tree for you.

**BOOX Drop must be on on the reader** while you work. The steps are below.

## Turn on BOOX Drop on the reader

This tool talks to the same local HTTP API as BOOX's own page. Nothing works until
that app is running and left on screen. Official walkthrough:
[BOOX's BooxDrop article](https://shop.boox.com/blogs/news/booxdrop) and
[Tutorial Ep. 10](https://www.youtube.com/watch?v=YYS3wvm0Nd0).

1. Put the reader and the computer on the **same Wi-Fi**.
2. Open **BOOX Drop**. Either tap the app on the Apps page, or swipe down the
   Control Center (top of the screen) and tap the transfer / BOOX Drop tile. A
   long-press on that tile opens the app itself.
3. **Leave that screen up.** The device only serves the API while Drop is in the
   foreground. If the e-ink screen sleeps, Wi-Fi often drops with it (`No route to
   host`); wake the reader and keep Drop open.

<p align="center">
  <img src="docs/official/control-center.webp" width="280" alt="Control Center with the BOOX Drop transfer tile highlighted">
  &nbsp;&nbsp;
  <img src="docs/official/device-app.webp" width="280" alt="BOOX Drop on the reader, showing the local URL and QR code">
</p>

<p align="center"><em>Left: swipe down and tap the transfer tile (the highlighted one). Right: the app, with the local URL and QR code.</em></p>

The app shows two ways in. The one this tool uses is **Same LAN**: a URL like
`http://192.168.x.x:8085` (and a QR code). You can type that into `booxdrop --url`,
or skip it — the panel and the CLI scan the network for a listener on port 8085.
The other line, `push.boox.com`, is Onyx's cloud page and needs an account; BooxDrop
does not use it.

Open the local URL in a browser and you get **Onyx's original panel**: Library,
Recent files, Internal Storage, *Send to BOOX*. That page only sees the folder you
are currently looking at, which is why this tool exists.

<p align="center">
  <img src="docs/official/original-panel.webp" width="720" alt="The original BOOX Drop web panel in a browser, Library view">
</p>

<p align="center"><em>The original BOOX Drop page, at <code>http://&lt;reader-ip&gt;:8085</code>.</em></p>

Screenshots are from [Onyx's BooxDrop article](https://shop.boox.com/blogs/news/booxdrop).
The tile and the URL screen look the same on current firmware; the Control Center
layout varies a little by model.

## Install

Python 3.11 or newer. No third-party packages.

```sh
uv tool install git+https://github.com/alirezaazadi/BooxDrop
```

With [uv](https://docs.astral.sh/uv/) you can also run it without installing:
`uvx --from git+https://github.com/alirezaazadi/BooxDrop booxdrop web`. If you use
[pipx](https://pipx.pypa.io/), `pipx install` with the same address works too.

Or clone the repository and run it in place with `python -m boox_drop …`. The web
panel is also published as a container image, see [Docker](#docker).

To update, run `uv tool upgrade booxdrop` or `pipx upgrade booxdrop`. If BooxDrop was
installed with Python 3.9 or 3.10, that fails with an error, because version 1.1.0 and
later need Python 3.11. Move the install to a newer Python instead:

```sh
uv tool upgrade --python 3.11 booxdrop         # installed with uv
pipx reinstall --python python3.11 booxdrop    # installed with pipx
```

One command, five subcommands:

| | |
|---|---|
| `booxdrop web` | the web panel: drag-and-drop upload, download, browse, remove |
| `booxdrop sync DIR` | mirror a local directory into the library |
| `booxdrop download DIR` | copy the whole library into a local directory |
| `booxdrop ls [PATH]` | show the library, or one folder of it |
| `booxdrop rm PATH…` | remove folders (with everything below) or documents |

All of them take `--url http://<ip>:8085` (or `$BOOX_URL`) to name the reader;
without it the local network is scanned.

## Web panel

```sh
booxdrop web
```

Opens `http://127.0.0.1:8765`. With **BOOX Drop turned on** on the reader and left
on screen, the panel scans the local network until the device answers. Then drop one
or more folders onto the page — the whole tree, not one folder at a time — or work on
what is already there in the *Library* section below the drop zone.

| | |
|---|---|
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/waiting-dark.webp"><img src="docs/screenshots/waiting.webp" alt="Waiting"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/drop-dark.webp"><img src="docs/screenshots/drop.webp" alt="Drop"></picture> |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/progress-dark.webp"><img src="docs/screenshots/progress.webp" alt="Progress"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/report-dark.webp"><img src="docs/screenshots/report.webp" alt="Report"></picture> |

The page follows the light or dark theme of your system.

**Uploading.** Before anything is sent you get a plan: every folder (create or
merge), every document (upload or already there), every rename and every file left
out, with the reason. During the upload: an overall and a per-file progress bar,
throughput, an expandable log, and a *Stop after current file* button. Afterwards: a
report you can act on. If the reader's Wi-Fi falls asleep mid-transfer the panel
waits for it to come back instead of failing.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/library-dark.webp"><img src="docs/screenshots/library.webp" width="700" alt="Library view with download links and a pending removal"></picture></p>

**Downloading.** *Download library* copies everything on the reader; *download* next to
a folder copies that folder and what is below it. You get the same two progress bars and
stop button as for uploads, then one ZIP file with the folders kept as they are on the
reader. The panel builds the ZIP in its temporary directory, so the computer it runs on
needs that much free space for a while. To copy straight into a directory, and only what
changed, use [`booxdrop download`](#command-line).

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/download-dark.webp"><img src="docs/screenshots/download.webp" width="700" alt="A download with the overall and the per-file progress bar"></picture></p>

**Browsing and removing.** The *Library* section shows the folder tree with document
counts; open a folder to list its documents and sizes. *Remove* on a document deletes
it; *Remove* on a folder deletes the folder, every subfolder and every document
inside, after a one-line confirmation in place. The list refreshes itself after each
upload and removal.

Options: `--url`, `--port` (default 8765), `--host` (default 127.0.0.1), `--wait`
seconds to wait for a sleeping device (default 120), `--no-browser`.

### Docker

The panel is published as `alirezaazadi/booxdrop` on [Docker Hub](https://hub.docker.com/r/alirezaazadi/booxdrop)
and as `ghcr.io/alirezaazadi/booxdrop` on the GitHub Container Registry (amd64 and
arm64, so also Raspberry Pi and most NAS boxes). The [Docker
workflow](.github/workflows/docker.yml) builds both on every push to `main`, on every
`v*` tag, and once a week so that `latest` picks up security fixes.

```sh
docker run --rm -p 8765:8765 -e BOOX_URL=http://192.168.1.50:8085 alirezaazadi/booxdrop
```

then open `http://localhost:8765`. Same image from GHCR if you prefer:
`ghcr.io/alirezaazadi/booxdrop`. On Linux you can drop `BOOX_URL` and let the panel
find the reader by giving the container your network:

```sh
docker run --rm --network host alirezaazadi/booxdrop
```

Docker Desktop on macOS and Windows does not put containers on your LAN, so there
`BOOX_URL` is required. `compose.yaml` in the repository is a ready-made unit for a
home server, restart policy included.

Two things to know before you deploy it somewhere. The panel talks to the reader
directly, so the machine running the container has to be on the same network as the
BOOX; an image on a remote VPS cannot reach a reader in your living room (the hosted
variant in [TODO](#todo) is how that would work). And the panel has no login: keep it
on the LAN, or behind a reverse proxy that authenticates.

## Command line

```sh
booxdrop sync ~/Library --dry-run   # show the plan
booxdrop sync ~/Library             # mirror the folder into the device library
```

Same rules as the panel. Re-running is cheap: files already on the device are skipped,
so the command doubles as an incremental sync. `--force` re-uploads everything,
`--skip-empty` leaves out folders without documents.

```sh
booxdrop download ~/Library --dry-run  # show what would be downloaded
booxdrop download ~/Library            # copy the library, with its folders, into ~/Library
```

`download` is the other direction, and the place to start when the reader already has
books on it: download the library once, then keep working from that directory with
`sync`. It never changes anything on the reader. Files that already have the right size
are skipped, files that differ are replaced by the reader's version (`--force` downloads
everything again), and documents that `sync` renamed go back to their original local file.
An unpacked `.epub` directory is left as it is.

Documents that exist only in the local directory are listed and kept. `--delete` removes
them, after asking, so that the directory mirrors the reader; without it, the next `sync`
uploads them again. Files that are not documents are never touched, and nothing is
deleted if any download failed.

```sh
booxdrop ls                         # folder tree with document counts
booxdrop ls Books/Programming       # one folder: subfolders, then its documents
booxdrop ls -R Books                # every document under Books
```

```sh
booxdrop rm Books/Old               # asks, then deletes the folder and all it contains
booxdrop rm -y Books/Old/draft.pdf  # a single document, no question asked
```

`rm` prints what a folder holds (subfolders, documents) before asking. Paths are the
ones `ls` shows, relative to the library root.

## Tested with

<img src="docs/boox-go7.webp" width="220" align="right" alt="BOOX Go 7">

Developed against a **BOOX Go 7** over Wi-Fi with a 2 GB, 176-document library. The
HTTP API belongs to the BOOX Drop app that ships on current BOOX models, so other
devices should work; if yours behaves differently, open an issue with the model name.

<br clear="right">

## What the tool knows about the device

These came out of reverse-engineering the BOOX Drop web app and watching the device;
they are the reason the tool behaves as it does.

- **Documents are stored flat.** Every upload ends up in `/storage/emulated/0/Books/`
  regardless of the folder you pick, so a file name can exist only once on the device
  and a second upload with the same name replaces the first, even in a different
  folder. Duplicates within one upload are renamed `name (folder).ext`.
- **FAT-invalid characters are rejected** (`: \ / * ? " < > |`) with HTTP 500. Names
  are rewritten (`:` becomes ` -`, `"` becomes `'`, and so on); the plan and the report
  show every rename.
- **Wi-Fi sleeps with the screen.** The first symptom is `Errno 65 No route to host`
  (ARP fails), not a timeout. The client checks liveness with a TCP connect and retries
  for up to `--wait` seconds.
- **Uploads are multipart** with a `parent` folder id and `sender=web`; the file is
  streamed, so multi-gigabyte libraries do not touch RAM.
- **Folder deletes are asynchronous, and a parent delete that lands right after its
  children's is ignored.** The device answers "successful" either way. `rm` and the
  panel delete documents first, then folders from the deepest level up, and re-issue
  each level's delete while polling the tree until it is gone. Now and then the device
  answers HTTP 500 and keeps the folder listed without a name; that is retried as well.

Endpoints used: `GET /api/ping`, `GET /api/device`, `GET /api/library/tree`,
`GET /api/library?args=…`, `POST /api/library`, `POST /api/library/upload`,
`POST /api/library/delete`, `GET /api/storage/file?args=…`,
`DELETE /api/storage/delete?args=…`.

## How the code is laid out

Four packages, bottom up; each one depends only on those below it.

```
boox_drop/
├── device/            the API layer: everything that speaks to the reader
│   ├── transport.py   HTTP requests with wait-and-retry, liveness, streaming multipart
│   ├── api.py         BooxDropClient: one method per BOOX Drop endpoint, nothing else
│   └── discovery.py   find the device on the LAN
├── core/              the domain, independent of any interface
│   ├── model.py       Folder, Document, Item, Plan, Download, DownloadPlan, Removal
│   ├── planner.py     pure rules: which files are documents, folder mapping, safe names, EPUB packaging
│   └── library.py     LibraryService: folders(), documents(), resolve(), ensure_folders(),
│                      upload_item(), plan_download(), download_item(), delete_document(),
│                      delete_folder() (recursive, polls the device)
├── web/               the panel
│   ├── panel.py       Session and Panel: uploads, ZIP downloads, browse and delete
│   ├── server.py      the HTTP server: static files and JSON routes; `booxdrop web`
│   └── static/        index.html, app.js, style.css, artwork
└── cli/               the `booxdrop` command
    ├── main.py        argument parser; COMMANDS maps a name to a module
    ├── console.py     what the subcommands share: connecting, confirmation, progress bar
    └── sync.py, download.py, ls.py, rm.py
```

`device/api.py` is the only place that knows URLs, parameters and response shapes; if
Onyx changes an endpoint, or a firmware adds one, that file changes and nothing above
it needs to. `core` works with the dataclasses in `model.py` and handles the device's
quirks (flat storage, asynchronous deletes, sleeping Wi-Fi) once, so neither the CLI
nor the panel has to. A subcommand is a module with `add_arguments(parser)` and
`run(args)`, registered in `cli/main.py`; `web/server.py` follows the same protocol,
which is how `booxdrop web` is wired in.

Adding a capability means: a method in `device/api.py` if the endpoint is new, an
operation in `core/library.py`, a test against `tests/fake_device.py`, then a
subcommand or a route that calls it.

## Development

```sh
python -m unittest discover -s tests -v
```

`tests/fake_device.py` is an in-memory BOOX Drop you can point the panel at when no
reader is around:

```sh
python tests/fake_device.py          # prints its URL
booxdrop web --url http://127.0.0.1:<port>
```

Static UI files live in `boox_drop/web/static/` and are served straight from disk, so
edits show up on reload. Lint with `ruff check boox_drop tests`; build the container
locally with `docker build -t booxdrop .`.

To release, set the version in `pyproject.toml` and `boox_drop/__init__.py`, write the
message in `docs/releases/v<version>.md`, merge, and push the `v<version>` tag. The
[Release workflow](.github/workflows/release.yml) publishes the message and adds the
list of merged pull requests below it.

## TODO

Plans, not promises. None of these is implemented yet; the layering above is meant to
make them cheap.

- **Android app, on Google Play.** Manage the BOOX library from a phone the same
  way: browse, upload folders, remove. `device/api.py` and `core/library.py` are the
  specification for the Kotlin port; the panel UI could be reused in a WebView on top
  of an in-app implementation of the same API. Whether it lives here or in its own
  repository is not decided yet.
- **Hosted panel at a fixed address** (for instance `booxdrop.a-azadi.blog`). The page
  is served from the web, but every byte still travels on the user's own network: the
  browser talks to a small local agent (this package) that talks to the reader.
  Nothing passes through the server. Needs CORS on the local API, a configurable API
  base in `app.js`, and an install story for the agent.

## Contributing

Pull requests and issues are most welcome — bug reports, device-model notes, UI
tweaks, docs, and tests included. Open an
[issue](https://github.com/alirezaazadi/BooxDrop/issues) or a PR on
[GitHub](https://github.com/alirezaazadi/BooxDrop).

## License

Code is MIT. The *be Different* sketch, the Go 7 product photo, and the BOOX Drop
screenshots in `docs/official/` are Onyx BOOX artwork, used here to show how to turn
the built-in app on and what its own panel looks like.
