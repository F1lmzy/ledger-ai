# Did the agent change only the intended text?

**[Latest offline run](latest_results.json): 36 passed, 0 failed, 0 blocked.** The tests took about 6 minutes.

## Why use these tests?

A wrong payment can appear in both the agreement and the agent’s report. A comparison of those two files cannot detect that error.

**E16** makes a new stock purchase agreement from all 38 Helioform files. The tests use this draft, not a saved example.

1. **E30:** Apply the edits in the report to the original agreement. Compare the result with the draft after acceptance.
2. **E36:** Start again with the original. Apply only the [26 expected edits](intended.py). Compare all 407 paragraphs, including table cells. The payment in paragraph 347 must be `$12,000,000`.
3. **E36:** Add extra text to a sentence and a payment cell in separate copies. The test must find both errors.

**E04–E06 and E35:** Reject only the agent’s edits. Check that the original text and earlier revisions remain. Check the signature footer separately.

Other cases check formatting, comments, quotations, Excel formulas and scanned text.

## Run the tests

1. Stop the local demo. It uses the same ports.
2. Run `make eval-docker` from the project root.
3. Run `make down` after the tests, even if a test fails.

**FAIL** means a check failed. **BLOCKED** means a check could not run. Find the ID in the [case list](CASES.md).

The tests use stored scan text. They do not measure live scan accuracy or authorize signing. For legal decisions, use the [drafting tests](drafting/README.md).
