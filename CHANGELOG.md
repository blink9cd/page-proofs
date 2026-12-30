# Changelog

Notable changes to this project, newest first.

## 0.7.2 - 2026-12-29

### Fixed

- `print_pass`: enforced the 2 GiB memory budget on Windows in `pdf_read` via `bounded_run`
  job objects, handled `MemoryLimitExceeded` and `MemoryWatchFailed` while preserving
  completed reader lines, sanitized `OSError` start diagnostics in `pdf_raster`, handled
  malformed URLs and mixed-case hosts in `print_redirects`, guarded `os.fdopen` in
  `print_report_output`, added a static Content-Security-Policy meta tag to `index.html`,
  and documented `index.html` alongside `report.json` in `print_pass.md`.
- `loopback_site`: rejected percent-encoded backslashes (`%5c`) in raw request targets and
  normalized backslashes before dotfile segment checks.
- `proofs_setup`: matched revisioned Playwright browser folders (`chromium_headless_shell-*`,
  `firefox-*`, `webkit-*`), branched install hints by platform (`darwin`, `win32`, and
  other), reported `print_pass --engine firefox` as macOS-only on non-macOS hosts, rejected
  `--kind` and `--project` in `--mode doctor`, and guarded browser folder reads against
  `OSError`.
- `browser_pass`: hardened `pass_digest` and `pass_shift` against booleans and non-finite
  floats, rejected control characters and whitespace in server paths and control characters
  in action selectors, escaped terminal output through `stdio_utf8.spell_unsafe`, guarded
  empty `PlaywrightError` text, handled `plan.serve is None` in start failures, removed
  empty auto-created `--out` folders on early failure, guarded `os.fdopen` and cleanup in
  atomic writers, added a static Content-Security-Policy meta tag to `index.html`,
  hardened `pass_redirects` against malformed URLs and mixed-case hosts, and hardened
  extension gecko IDs, comma-containing unpacked paths, and `PersistentBrowser.close()`.
- `commit_facts`: stripped inherited `GIT_*` environment variables on both `git` calls.
- `lighthouse_run`: guarded `os.fdopen` on `BaseException` in `write_atomic_text`.
- Packaging: synchronized `package.json` and `package-lock.json` versions with
  `pyproject.toml` (`0.7.2`) and added `proofs_setup` to `mypy_path`.

## 0.7.1 - 2026-12-26

### Fixed

- `proofs_setup`: shell-quoted `web_root` in missing `node_modules` hints, closed the file
  descriptor and cleaned up staging files on `BaseException` during atomic writes, and
  refused directory targets even when `--force` is passed.
- `print_pass`: updated documentation for optional `--out` and Windows job-object memory
  bounds on poppler calls.
- `lighthouse_run`: added branch coverage for unresolved `argv[0]` on Windows in
  `resolve_argv`.

## 0.7.0 - 2026-12-26

### Added

- `proofs_setup`: `init` and `doctor` modes for checking prerequisites and scaffolding
  starter targets files.
- `browser_pass` and `print_pass`: optional auto-temp `--out` default (`browser_pass`
  creates a `0700` temporary folder via `mkdtemp`, and `print_pass` creates a `0700`
  temporary folder and verifies it lies outside git work trees).
- `bounded_run`: Windows `memory_limit=` enforcement via job objects
  (`JOB_OBJECT_LIMIT_JOB_MEMORY`), a per-command output byte limit, and peak resident memory
  on `CpuObserver`.

### Changed

- `lighthouse_run`: hardened Windows launcher resolution (`PATH`/`PATHEXT` without CWD
  hijack), `cmd.exe` metacharacter checks, timeout bounds, and URL backslash validation.
- `browser_pass`: validated derived rendering timeout bounds at parse and plan time,
  hardened port-0, netloc, escaping, and surrogate-write handling, and updated standalone
  export anchors.
- `loopback_site`: hardened redirect handling, short-reply errors, and POSIX server restarts
  on the same port.
- `suite_select` and `print_pass`: cross-platform Windows portability fixes and `.cmd` test
  shims.

## 0.6.0 - 2026-12-17

### Added

- `browser_pass`: writes a self-contained, script-free `index.html` gallery beside
  `report.json` and `report.md` whenever `--screenshots` is passed, listing verdict, run
  metadata, cross-engine differences, and every rendering's screenshot tiles.
- `print_pass`: writes a self-contained, script-free `index.html` gallery beside
  `report.json` on every run (`make`, `read`, and `compare`), linking each PDF written in
  `make` mode, rendered page PNGs, and extracted text, and showing per-page comparison tables.
- `bounded_run`: `cpu_observer=` (`CpuObserver`) records a direct child's CPU seconds
  (`ru_utime + ru_stime`) from `os.wait4` at the reap (macOS, BSD, and Linux) for
  `run_bounded` and `run_bounded_bytes`.
- Copy-paste GitHub Actions `browser_pass` workflow snippet in `README.md`.

## 0.5.0 - 2026-12-07

### Added

- `bounded_run`: `memory_limit=` bounds a child's whole process tree in memory on macOS
  and Linux, failing closed (`MemoryLimitExceeded` or `MemoryWatchFailed`) when the tree
  passes the bound or cannot be read. `TreeObserver` names the watched child's pid.
- `bounded_run`: `stream_bounded` adds a streaming entry point under the same process-tree
  kill, deadline, interrupt, and memory-bound guarantees as `run_bounded`.
- `print_pass`: every poppler call (`pdfinfo`, `pdffonts`, `pdfimages`, and `pdftoppm`)
  runs under a 2 GiB process-tree memory bound on macOS and Linux (omitted on Windows,
  where `bounded_run` does not enforce `memory_limit=`).

### Changed

- `bounded_run`: `MemoryWatchdog`'s verdict is public, `tree_footprint` (used only by
  tests) is dropped, and the Windows job-object seam, memory readers, and spawn flags live
  in their own `src/` modules.
- Updated pinned npm devDependencies in `package-lock.json` to clear reported advisories.
- `print_pass` documentation uses templated `mktemp -d "${TMPDIR:-/tmp}/..."` paths in
  examples, and `bounded_run` documentation states behavior in the present tense.

### Fixed

- `browser_pass`: `read_unpacked` now resolves and confines localized `_locales` reads to
  the extension folder and rejects path separators and dot segments in `default_locale`,
  preventing path traversal and symlink escapes when reading an unpacked Chromium
  extension.
- `bounded_run`: hardened `stream_bounded` and the memory watchdog across early exits,
  deadlines, interrupts, missing-root grace timing on the monotonic clock, mid-walk memory
  breaches, and fail-closed `/proc` and process-table reads.
- Cross-platform test and runtime portability fixes for Linux and Windows across the
  bundled libraries and tools.

## 0.4.0 - 2026-11-17

### Added

- `browser_pass --zoom PERCENT ...` renders a desktop window as a visitor sees it with the
  browser zoomed. A level L renders each viewport the targets file marks `zoom_base`
  (W by H) as W x 100 / L by H x 100 / L at a pixel density of L / 100, and reads the
  size and density back in the page before measuring; a disagreement is an instrument
  fault, exit 2. `100`, the default, is every viewport as written. Levels run from 100 to
  500, and a level above 100 with no `zoom_base` viewport is refused.
- `browser_pass --forced-colors none active` adds renderings under the engine's own
  forced-colors emulation. Each page reports whether `(forced-colors: active)` matches
  and whether an author color was actually replaced, and a rendering that is not what was
  asked for is an instrument fault. The pinned WebKit forces no palette, so `active` is
  for Chromium and Firefox.
- `browser_pass --screenshots` keeps a full-page PNG of every rendering whose page load
  was measured, in a `screenshots` folder in the run folder, taken after the readings and
  before any `--prove` plant. A page past one tile, a tile being at most 16,384 device
  pixels a side, is taken as numbered consecutive tiles. A page density the rendering did
  not ask for (a page's script can set its own) is that rendering's instrument fault, and
  no picture is taken. `report.json` records each rendering's `screenshot` and
  `screenshot_files`.
- A `browser_pass` targets file takes `reduced_motion`, a list of pages measured asking
  for less motion (`prefers-reduced-motion: reduce`) in both loads, for a page whose
  script-drawn motion never ends. The preference is read back in the page, and each
  rendering's record carries it. A page followed to a destination the targets file also
  lists, with only one of the two under `reduced_motion`, stops the run before anything
  renders.
- `browser_pass` follows a page whose script hands the browser on to another address as
  it loads, and measures the page it lands on, in both the page load and the late-script
  load. Requests the abandoned page had in flight, canceled by the engine, are not
  findings. One hand-off is followed, and only on the served site, as a declared meta
  refresh is; one anywhere else is an instrument fault naming its address, and so is a
  second hand-off, naming every address. The report names each hand-off, and `report.json` records each rendering's
  `arrived` address.
- `small_target` counts a `::before` or `::after` tap overlay anchored to its target:
  generated, displayed, visible, taking pointer events, `position: absolute`, and placed
  against a target whose own `position` is not `static`. The target is measured at the
  larger of its own box and the overlay's.
- `lighthouse_run --targets FILE` reads the pages to measure from a TOML file whose one
  key, `pages`, lists them, so a site keeps its list beside itself. It excludes
  `--pages`, and every run prints which pages it measured and where the list came from.
- `gecko_home`, a newly bundled library that every Firefox launch, in `browser_pass` and
  `print_pass` alike, uses to point Firefox's home, data folders, and temporary folder
  into the run's scratch folder and to remove that folder afterward.

### Changed

- Firefox launches with `CFFIXED_USER_HOME`, `MOZ_APP_DATA`, `MOZ_LOCAL_APP_DATA`, and
  `TMPDIR` all pointed into the run's scratch folder, and with any inherited `MOZ_*`,
  `NSPR_LOG_*`, `XRE_*`, and `SSLKEYLOGFILE` dropped. Redirecting only the data folders
  still let Firefox find the real home, where one launch found a staged Firefox update and
  started its updater. The home redirect covers macOS only: elsewhere Firefox finds its
  home from `HOME`, which is left as the caller set it.
- `browser_pass` opens every browser context with service workers blocked, since a
  request route cannot see a service worker's requests.
- `print_pass`: every failure inside a targets-file action is that state's finding, an
  invalid selector or a stale element included. A browser that has gone, inside an
  action or the probe, still ends the run with exit 2, naming the state.
- The pinned development dependency `eslint` moves to 10.15.0, which clears a reported
  vulnerability in its `minimatch` dependency.
- `bounded_run.md` records that the Windows job-object path now passes on a Windows
  runner at 100% branch coverage.
- Tests and comments only otherwise: the property tests load a Hypothesis profile
  renamed `deterministic`, invisible characters in tests are written as escapes, unused
  `noqa` comments are removed, and comments gain serial commas and lose their all-caps
  emphasis.

### Fixed

- `pypdf` is pinned at 6.21.4, which fixes seven reported vulnerabilities in 6.21.2.
- `loopback_site` refuses a followed redirect to an address that cannot be parsed,
  naming the page, never quoting the address.

## 0.3.0 - 2026-11-10

### Added

- `print_pass` targets files take a `set_attribute` action, such as
  `{ set_attribute = { selector = ":root", name = "data-print-theme" } }`. It sets one
  attribute, with an optional `value` that defaults to empty, on the first element the
  selector matches, once and without waiting. It is for a page whose own print button sets
  an attribute and then calls `window.print()`: under Firefox, a WebDriver click on such a
  button does not return while the print dialog is open, so the state takes that first
  step itself. A selector that matches nothing stops the state with the same finding a
  failed click gives, and an attribute name outside XML's Name production, restricted to
  ASCII, is refused when the targets file is read. The report shows the action with its
  value as a JSON string.

### Changed

- A targets file whose action selector or `set_attribute` value holds a control character,
  a newline or tab included, is refused when it is read, naming the key and the character.
- The report passes each action and each stored value through the same scrub as its
  findings, so a home path in one reads as `~` or `<home>`.

## 0.2.3 - 2026-11-10

### Changed

- The license is now two files. `LICENSE` holds the GNU AGPL v3 text exactly as the Free
  Software Foundation publishes it, so GitHub and other tools recognize it. `NOTICE` holds
  the copyright line and the "or any later version" grant. The terms are unchanged:
  AGPL-3.0-or-later.

## 0.2.2 - 2026-11-09

### Added

- `bounded_run`'s `run_bounded` takes `inherit_stderr=True`, which gives the child the
  caller's own stderr instead of a pipe, so a long run's progress lines appear as they
  are written rather than when it ends. The result's `stderr` is then `""`.

### Fixed

- `browser_pass`'s live extension test no longer reads its guarded page before the
  WebRTC probe has a verdict. The probe now changes the page's layout signature until it
  writes one, so the settle waits for it.
- Two of `bounded_run`'s tests failed on Windows and now run only where their subject
  does. The check that an unkillable `ps` is abandoned runs on POSIX alone, as its only
  caller does, and the late-tracking live test waits for a grandchild process on POSIX
  alone, since on Windows the child is still suspended at that point.

## 0.2.1 - 2026-11-02

### Changed

- `browser_pass`, `print_pass`, and `lighthouse_run` no longer show `(default: None)` or
  `(default: False)` in `--help` for an option or flag that has no default to give.

### Fixed

- `print_pass --engine firefox` no longer says in its report that Firefox's PDF is always
  untagged and never carries a `Title`. Firefox 159 on macOS tags the PDF and writes the page's
  title as its `Title`, so the report's `cannot_control` now says that both are the Firefox
  build's choice. `print_pass.md` and the sample's README describe what Firefox 159 was
  measured to print, and `print_pass.md` says that the report's `tagged` is what was
  requested, while each PDF's `metadata.tagged` is what the build did.

### Documentation

- The README starts with an install step into a virtual environment, because Homebrew and
  Debian Python refuse a system-wide `pip install`. The commands in the README, in each tool's
  reference and samples, and in the live suites' install hints run the venv's `python` rather
  than `python3.12`.
- The docs, comments, docstrings, and `--help` text are reworded without dashes: the spaced
  double hyphens used as dashes are gone, and so are the em dashes, most of them in
  `bounded_run.md` and `stdio_utf8.md`, apart from a few that stand for an empty table cell or
  are test data. Scattered bold and capitals are gone from the docs. The shared libraries' docs
  no longer describe the larger repository they came from.
- `pyproject.toml` no longer holds settings for development tools that do not ship here.

## 0.2.0 - 2026-10-27

### Added

- `print_pass`, which prints a site's pages to PDF through Playwright's Chromium or through
  Firefox, reads any PDF back, and compares two.
- The `print` extra, which pins `print_pass`'s PDF readers and Playwright:
  `pip install ".[print]"`.

### Changed

- The `browser` extra also pins `typing-extensions`, which Playwright needs, so pip no
  longer picks its version freely.
- The install steps run `npm ci --ignore-scripts`: no package the lockfile pins needs an
  install script of its own, and a test holds the lockfile to that.

### Fixed

- `browser_pass --loopback-only` now lets a page reach only the served origin in Chromium and
  Firefox. In 0.1.0 a script in the page could reach any other port on 127.0.0.1, such as a
  local development server. WebKit still can, as `browser_pass/browser_pass.md` explains.
- A stop or deadline kill no longer hangs when macOS `ps` is stuck in an uninterruptible
  kernel wait under heavy load: the process snapshot is abandoned after one second, and the
  groups already found are killed as they stand.
