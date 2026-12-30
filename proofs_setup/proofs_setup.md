# proofs_setup

Prerequisite doctor and starter-targets generator for `browser_pass`, `print_pass`, and
`lighthouse_run`.

## Usage

```bash
python proofs_setup/proofs_setup.py --mode doctor
python proofs_setup/proofs_setup.py --mode init --kind browser --project mysite
python proofs_setup/proofs_setup.py --mode init --kind print --project mysite --apply
```

| Option                   | Default   | Meaning                                                                                                                                                                                                                                          |
| ------------------------ | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `--mode {doctor,init}`   | required  | `doctor` checks the full stack (`browser_pass`, `print_pass`, and `lighthouse_run`: Python extras, Playwright browsers, `node`/`npm`/`node_modules`, poppler, and on macOS Firefox/`geckodriver`); `init` scaffolds a starter targets TOML file. |
| `--browsers PATH`        | none      | For `--mode doctor` (rejected in `--mode init`), folder holding Playwright engine builds (falls back to `$PLAYWRIGHT_BROWSERS_PATH`, or Playwright's cache).                                                                                     |
| `--web-root PATH`        | none      | For `--mode doctor` (rejected in `--mode init`), folder holding `package.json` and `node_modules`.                                                                                                                                               |
| `--kind {browser,print}` | `browser` | For `--mode init` (rejected in `--mode doctor`), whether to scaffold a `browser_pass` or `print_pass` targets file.                                                                                                                              |
| `--project NAME`         | `site`    | For `--mode init` (rejected in `--mode doctor`), project slug used in header comment and default filename (`<project>_targets.toml`).                                                                                                            |
| `--output PATH`          | none      | For `--mode init --apply` (rejected in `--mode doctor`), explicit output path (defaults to `<project>_targets.toml`).                                                                                                                            |
| `--apply`                | off       | For `--mode init` (rejected in `--mode doctor`), write the file atomically instead of printing a dry-run to stdout.                                                                                                                              |
| `--force`                | off       | For `--mode init --apply` (rejected in `--mode doctor`), allow overwriting an existing file (directory targets are still refused).                                                                                                               |

`print_pass --engine firefox` is macOS-only, so `--mode doctor` reports it as skipped on
non-macOS hosts.

## Exit codes

| Code | Meaning                                                                                                                         |
| ---- | ------------------------------------------------------------------------------------------------------------------------------- |
| `0`  | All required prerequisites are ready (`doctor`), or starter targets printed/written (`init`).                                   |
| `1`  | One or more required prerequisites are missing (`doctor`), with exact install commands printed.                                 |
| `2`  | Invalid arguments, `--mode init --apply` refused to overwrite an existing file without `--force`, or the target is a directory. |
