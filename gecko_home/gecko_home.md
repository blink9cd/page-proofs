# gecko_home

The Firefox home a Gecko launch is pointed at: one throwaway root, the folders Firefox would
find for itself made under it, the environment that redirects Firefox into them, and the
removal of the whole tree afterward. A library, not a CLI: there is nothing to run.

## Why it exists

Firefox finds its home, its application-data folders and its temporary folder from four
environment variables, `REDIRECTED`:

| Variable             | Folder under the root | What Firefox keeps there                       |
| -------------------- | --------------------- | ---------------------------------------------- |
| `CFFIXED_USER_HOME`  | `home/`               | the home macOS's frameworks resolve            |
| `MOZ_APP_DATA`       | `app-data/`           | profiles, pending pings and crash reports      |
| `MOZ_LOCAL_APP_DATA` | `local-app-data/`     | the local, cache-side counterpart of the above |
| `TMPDIR`             | the root itself       | temporary files                                |

The home redirect covers macOS only. `CFFIXED_USER_HOME` is read by macOS's frameworks;
on any other platform Firefox finds its home from `HOME`, which `gecko_home_env` leaves as
the caller set it, so a launch there still reaches the reader's own home for anything
Firefox keeps under it (not measured off macOS).

A launch that redirects only the two `MOZ_` variables still reaches the reader's own home
and temporary folder. One such launch found a staged Firefox update there and started the
updater against the installed Firefox. So every launch redirects all four, through this one
copy, rather than each launch carrying its own list that can fall short.

## Using it

```python
home = gecko_home.make_gecko_home(Path(tempfile.mkdtemp()))
try:
    env = gecko_home.gecko_home_env(os.environ, home)
    ...  # start the browser, or its driver, with env
finally:
    gecko_home.remove_gecko_home(home.root)
```

- `make_gecko_home(root)` refuses a relative root, a symlinked one, and one that is not a
  folder, before it makes anything; a root not there yet is made. It makes `app-data/`,
  `local-app-data/`, and `Library/`, `Downloads/` and `Documents/` in `home/`. Folders a
  caller needs of its own (a profile root, a log) are the caller's to add under the root.
- `gecko_home_env(base, home)` returns a copy of `base` with the four set after it, so
  nothing in `base` can undo one. First it drops from that copy every key starting with one
  of `DROPPED_PREFIXES` (`MOZ_`, `NSPR_LOG_`, `XRE_`) and each of `DROPPED_KEYS`
  (`SSLKEYLOGFILE`): each would change what Firefox does or where it writes (a log file of
  its own, a crash report's destination, its content sandbox or process separation off, a
  profile to open such as the reader's own through `XRE_PROFILE_PATH`, TLS session keys
  written out). It adds nothing else. A guard a caller sets of its own goes on after this
  returns, so the drop cannot remove it: `print_pass` sets `MOZ_DISABLE_NONLOCAL_CONNECTIONS`
  that way.
- `remove_gecko_home(root)` strips every ACL in the tree on macOS, then removes it. Its `run`
  and `remove` steps and its `platform` are injectable, so a test runs both steps through
  fakes, as on either platform.

Each refusal raises `GeckoHomeError` with one line naming the root. The wording is the one
`print_pass` has always reported its scratch folder with, so it can re-raise the message as
its own error and none of its messages change.

## Why the removal strips ACLs first

macOS makes some folders in a home it is pointed at with an everyone-deny-delete ACL, and a
plain recursive removal of the root then fails on each (measured). Two measures answer it,
and both are kept:

- `make_gecko_home` makes the folders macOS was seen to make first (`Library` and `Downloads`
  as a session starts, `Documents` as one stopped), as ordinary folders, so that a root left
  behind by a run that died can still be removed by hand.
- `remove_gecko_home` names every entry of the tree to `/bin/chmod -h -N`, a batch of paths at
  a time and each strip bounded, then removes the tree; nothing is removed unless every strip
  succeeded. macOS may make another such folder at any point in a session, so a list made
  ahead of time cannot be known to be whole.

The strip never follows a symlink: `-h` changes the link itself, and the walk names a link
without entering it. A recursive `chmod -R -N` would strip the ACL of whatever a link in the
tree points at, outside it too, and a print does leave one such link, to a system file. The
module's docstrings record the rest of what was measured, including why no `--` ends the
strip's options.

The strip runs on macOS alone. On any other platform (its `platform` keyword, which defaults
to `sys.platform`, is not `"darwin"`) the removal checks the root as above and removes the
tree with no strip, reporting a failed removal in the same words. That branch rests on
reasoning, not measurement (not measured): the deny-delete ACL is something macOS gives the
folders it makes in a redirected `CFFIXED_USER_HOME`, so elsewhere there is none to strip, and
GNU's chmod has no `-N` to strip one with.

## Reaching it

Callers put this folder on `sys.path` by its fixed path beside them, and it reaches
`bounded_run/`, the folder beside it, the same way. mypy cannot see that runtime insert, so
the folder is named in the repository's `mypy_path`.

## Tests

`test_gecko_home.py`, beside this file, runs every case with no browser. The make and
environment cases use folders under the temporary folder; the removal cases run the strip and
the removal through fakes over such a tree, and one live case, on macOS, sets the
deny-delete ACL on folders it made and removes them for real.
