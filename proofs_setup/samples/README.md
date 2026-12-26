# proofs_setup samples

Generate the committed starter `browser_pass` targets file and compare:

```bash
python proofs_setup/proofs_setup.py --mode init --kind browser --project sample \
  | diff -u proofs_setup/samples/expected_browser_targets.toml -
```
