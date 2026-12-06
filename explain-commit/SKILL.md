---
name: explain-commit
description: Explain one git commit line by line in a formatted HTML report, covering what the commit does, what each file and function block does, how the pieces call each other and fit into the codebase, plain explanations of every library API it uses (with references), and alternative designs with trade-offs. Use when the user asks to explain, walk through, break down or help them understand a commit, a SHA, "the last commit" or "HEAD", or says "explain-commit".
---

# Explain a commit

The reader is a capable programmer who did not write this commit and may not know the
libraries it uses. When they finish the report they should be able to explain **every
changed line**: what it does, why it is there, and how it connects to the rest of the
codebase. Write for that reader. Be concrete, short and correct; never pad.

You produce `explanation.json`. `scripts/render.py` combines it with the real diff into
one HTML file and **refuses to render if any changed line is unexplained**. The JSON
format is in `references/schema.md`. Read it before writing the JSON.

## 1. Scope

- Resolve the commit: the user's SHA or ref, otherwise `HEAD`. Use the repo the user
  names, otherwise the current directory.
- `git show --stat <sha>` and read the full commit message.
- Classify each file: source, test, docs, config, generated. A file is generated when
  a tool wrote it: lockfiles, snapshots, compiled output, or a file with a "DO NOT EDIT"
  header or codegen markers (e.g. cog's `[[[cog`, which can sit inside a hand-written
  README). Check the build files (Makefile, Justfile, `pyproject.toml`, CI config) for
  the generator, and run its check mode if it has one (e.g. `cog --check`).
- Generated lines are the one exception to "explain every line": their meaning lives in
  their source. Give each generated file a `skim` block that says what produced it, from
  which input, and what changed in the output. Add line notes only where the output
  shows something the reader should notice.
- If the diff is huge (over ~3000 changed non-generated lines), tell the user and ask
  whether to cover all of it or a subset before going further.

## 2. Understand before you write

Do not explain from the diff alone.

- Read the **whole post-commit version** of each changed source file
  (`git show <sha>:<path>`). Read the pre-commit version (`<sha>^:<path>`) too wherever
  code was changed or removed, so you can say what it replaced.
- For every function or class the commit adds or changes, find its callers and callees
  with `git grep -n <name> <sha>`. Record them as `path:line` so the "who calls whom"
  diagram rests on real call sites. Follow one level outward into unchanged code where
  that is needed to understand how the change is reached, e.g. how a CLI command gets
  registered or how a hook gets invoked.
- Read the tests in the commit. They are the best evidence of intended behaviour.
- Trace one real end-to-end invocation (a CLI command, a request, a function call from
  a test) through the changed code. It becomes the `flow`.
- If the repo can run, running the code or its tests to confirm a claim is better than
  inferring it.

## 3. APIs the reader may not know

For every call into a library, framework or less common language feature (decorators,
context managers, descriptors, metaclasses, `functools`, and so on), make an `apis[]`
entry:

- `plain`: what it does in general, in one sentence without jargon.
- `refs`: evidence the reader can check. The first ref with a URL is where every
  inline mention links, so make it the official docs page. Find the library version
  the repo uses (lockfile first, then `pyproject.toml` / `requirements*.txt` pins). If nothing pins
  it, install the repo into a scratch venv and use the installed version, and say so in
  `library` (e.g. "PyYAML 6.0.4, installed; unpinned"). Then cite:
  1. The official docs page for that exact function, with an anchor where one exists.
  2. Where useful, the library source at the matching tag on GitHub, or the installed
     source as `path:line` (`python -c "import m, inspect; print(inspect.getsourcefile(m.f))"`).
- **Read every page you cite** and confirm it says what you claim. Never cite from
  memory. Before rendering, run `python3 <skill-dir>/scripts/check_refs.py
  explanation.json`: it fetches every URL and confirms each `#anchor` exists (an
  ordinary fetch ignores anchors). Fix or drop whatever fails.
- Where an API's behaviour is surprising or easy to get wrong, say so in the block text
  or a line note where it matters, and check the claim by running it.

The report has no separate API section. Mention APIs inline with `[[api:id]]`: each
mention links straight to the API's docs. List them in each block's `apis` too, which
shows them in that block's sidebar with their sources. Explain what an API does in
this commit in the block text itself.

## 4. Write explanation.json

Work through `references/schema.md`. Then:

- **summary**: lead with user-visible behaviour, then the mechanism. `mental_model` is
  the single idea that makes the rest obvious.
- **files**: in reading order, which is not alphabetical: core source first, then
  callers and wiring, then tests, then docs, then generated files.
- **blocks**: one per function, class, constant group, test or docs section. Split
  anything longer than about 40 changed lines at its natural seams (option
  declarations, validation, the main work, output), so each block fits on a screen
  next to its explanation. In
  `explain`, say what the block does, how (step by step for anything over ~10 lines),
  and why it is written this way. Use `line_notes` for every line a reader might
  question: guards, magic values, odd ordering, error handling, a flag's effect. For
  tests, say what behaviour each test pins down and how it sets up its world (fixtures,
  temporary files, mocks). List the code a test exercises in its `calls`.
- For removed or modified code, say what the old code did and why it changed.
- **calls / called_by**: block ids for code in this commit, `path:line name` for
  existing code.
- **findings**: bugs, unhandled cases, weak tests or duplicated logic you noticed. Put
  them here, not buried in line notes. Reproduce each one before reporting it.
- **alternatives**: 3-6 real decisions, each anchored on code in this commit (`block`
  and `lines`). For each, suggest another way to do it: a different design, or the same
  thing written differently. Include at least one of the second kind. Show it as a short
  sketch, say what it gains and costs compared with the commit's code and when it would
  be the better choice, then explain why the commit's version fits (or admit it does not).

Style: every piece of prose - summary, flow steps, file roles, block explanations, line notes, API text, alternatives (including each gain and cost) and findings - is written in full, natural sentences, the way you would explain it to a colleague. No fragments, no telegraphic noun phrases ("Opt-in overwrite.", "Old: inline path."), no chains of colons and semicolons. Make the logic explicit: say what the code does, then why, with connectives such as "because", "so" and "instead of". Stay concise: one idea per sentence, no filler ("This block is responsible for..."), and no repeating what the code already says plainly.
Use the dash "-", never the em dash. Do not repeat the code back in prose. Explain
what the code alone does not tell you.

## 5. Render and check

```bash
python3 <skill-dir>/scripts/render.py --repo <repo> --commit <sha> \
  --explain <work-dir>/explanation.json --out <out-dir>/<repo-name>-<short-sha>.html
```

Keep `explanation.json` beside the report, not in the user's repo. If the user gave no
output location, use a scratch or temp directory.

- On failure the script lists every problem: uncovered line ranges with their text,
  ranges that match nothing, unknown ids. Fix the JSON and re-run until it prints `ok`.
- Read each warning and either add line notes or confirm the block text already
  explains those lines.
- Look at the result, one part at a time, with Chrome installed:
  ```bash
  <skill-dir>/scripts/screenshot.sh <report> <scratch>/shot.png <anchor> [width] [dark]
  ```
  Anchors: `summary`, `fits`, `files`, `walk`, `alts`, `findings`,
  or `b-<block-id>` for one block. Width 1440 is a desktop; 500 checks phones. Read the
  image and fix what reads badly: a block too long to follow, a note in the wrong
  place, an explanation that repeats the code.
- Re-read your API claims against the sources one last time, then open the report for
  the user (`open <file>` on macOS).

## 6. Hand over

Give the user the report path and a three-line summary of the commit. Offer
`/catchup` if they want to test their understanding afterwards.
