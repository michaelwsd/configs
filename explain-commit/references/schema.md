# explanation.json format

`render.py` reads this file together with the real diff. Line numbers always come from
the diff, so never copy code into the JSON: point at it with line ranges.

## Text fields

Every text field (`what`, `explain`, `note`, `plain`, `desc`, `why`, ...) accepts a
small markup:

| Write | Renders as |
|---|---|
| `` `code` `` | inline code |
| `**bold**` | bold |
| `*italic*` | italic |
| `[label](https://...)` | link |
| `[[api:ID]]` | the API's `short` name (or `name`), linked to its glossary entry, with its plain definition on hover |
| `[[api:ID\|label]]` | the same link with your own label, e.g. `[[api:yaml-safe-dump\|safe_dump()]]` |
| `[[block:ID]]` | the block's title, linked to that block (`[[block:ID\|label]]` also works) |
| blank line | new paragraph |
| a paragraph whose lines all start with `- ` | bullet list |

The renderer rejects an `[[api:..]]` or `[[block:..]]` that names nothing.

## Top level

```jsonc
{
  "title": "Plain-language title for the reader (optional; defaults to the commit subject)",
  "summary": {
    "what": "2-4 sentences: what the commit does, in user-visible terms first.",
    "why": "The problem or need behind it.",
    "before": "How things behaved before this commit.",
    "after": "How they behave now.",
    "mental_model": "One paragraph: the one idea that makes the rest of the change obvious."
  },
  "flow_intro": "Optional sentence introducing the flow.",
  "flow": [
    { "step": "User runs `llm openai endpoint add URL -m gpt-x`. Click routes it to [[block:add-cmd]].",
      "block": "add-cmd",                      // optional: link to the code
      "where": "llm/default_plugins/openai_models.py:610" }   // optional: path:line
  ],
  "files": [ ... ],
  "walk_intro": "Optional: how to read the walkthrough, which file to start with.",
  "blocks": [ ... ],
  "apis": [ ... ],
  "alternatives": [ ... ],
  "findings": [ ... ]                          // optional, see below
}
```

## files[]

One entry for **every** file in the commit, in the order the reader should read them
(usually: core source, then callers, then tests, then docs, then generated files).
The walkthrough follows this order.

```jsonc
{ "path": "llm/default_plugins/openai_models.py",
  "kind": "source",                 // source | test | docs | config | generated (validated)
  "role": "What this file is for in the codebase, whether or not it changed.",
  "change": "What this commit changed in it, in one or two sentences." }
```

## blocks[]

A block is one coherent unit of change: a function, a class, a group of related
constants, one test, one docs section. Every `+` and `-` line in the diff must fall
inside some block, or rendering fails with the list of missed lines.

```jsonc
{ "id": "load-records",                  // unique, kebab-case
  "file": "llm/default_plugins/openai_models.py",
  "new": [512, 540],                     // inclusive range of NEW-file line numbers
  "old": [498, 503],                     // inclusive range of OLD-file line numbers (for removed lines)
  "title": "`_load_records()` reads the YAML file into a list",
  "explain": "What it does, why it exists, how it does it, step by step. ...",
  "line_notes": [
    { "new": 518, "note": "Explains this one line. Use for anything non-obvious." },
    { "old": 500, "note": "Notes on removed lines use the old number." }
  ],
  "apis": ["yaml-safe-load"],            // glossary ids used in this block
  "called_by": ["add-cmd", "llm/cli.py:1234 `models_list()`"],
  "calls": ["dump-records", "`click.ClickException`"],
  "node": "_load_records()",             // optional: short name for this block's box in the call diagram
  "skim": false }                        // true: show only the first 12 rows (generated files, lockfiles)
```

- A row is shown in a block when its new number is in `new` or its old number is in
  `old`. Context lines have both numbers. A block that only adds lines needs only `new`;
  one that only removes lines needs only `old`; a modified function usually needs both.
- `called_by` / `calls` entries are either a block id (becomes a link) or free text
  naming existing code, ideally `path:line` plus the name in backticks
  (`` llm/__init__.py:416 `user_dir()` ``). Only real calls belong here: not imports,
  not "the next part of the same function".
- The renderer draws `calls` / `called_by` as a "who calls whom" diagram, one box per
  block and one dashed box per existing function. A box shows the block's `node`, or its
  title when `node` is missing, so give source blocks a short `node` such as
  `load_extra_models()`. When you split one function into several blocks, give them all
  the same `node`: they become one box, and its edges are the union of theirs. Blocks
  with no calls are left out of the diagram.
- For a test block, list the code it exercises in `calls`. The renderer then shows
  "Tested by" on that code's block. Tests and docs are left out of the "who calls whom"
  diagram, so it stays about the program's structure.
- A line note attaches to one line. For a note about several lines, put it on the first
  and say "lines 1064-1070" in the text.
- A `skim` block shows its first 12 rows plus every row that has a line note.
- The renderer warns when a source or config block has more than 15
  changed lines and no line notes. Treat the warning as a question: is every line really
  explained by the block text?
- Every changed line must be explained by the block text or a line note. If a reader
  could ask "why is this line here?", answer it in a `line_notes` entry.

## apis[]

One entry for every library, framework or language feature a reader new to this stack
may not know. There is no separate glossary section: each `[[api:ID]]` mention links
straight to the API's first reference URL (with `plain` as the hover text), and each
block's sidebar lists the APIs in its `apis` with their sources.

```jsonc
{ "id": "yaml-safe-load",
  "name": "yaml.safe_load(stream)",          // full signature, shown in the block sidebar
  "short": "yaml.safe_load()",               // optional: used for inline mentions
  "library": "PyYAML 6.0.4",
  "plain": "Parses YAML text into plain Python dictionaries, lists, strings and numbers, and refuses anything that would run code. One full sentence, no jargon. Also the hover text (markup is stripped there).",
  "refs": [
    { "label": "PyYAML docs: Loading YAML", "url": "https://pyyaml.org/wiki/PyYAMLDocumentation" },
    { "label": "Installed source: yaml/__init__.py:117 `safe_load`" }   // no url: rendered as text
  ] }
```

Every API needs at least one ref with a `url`, and the first such ref is where inline
mentions link, so put the official docs page for the exact function (with an anchor)
first. Then add the library source on GitHub at the tag the repo pins (with `#L10-L20`
line anchors), then the installed source path. `scripts/check_refs.py` checks every URL
and anchor. What the API does in this commit belongs in the block text, not here.

## alternatives[]

Each entry starts from a specific piece of this commit, quoted from the real diff, and
shows one or more other ways to write it. The report renders it as: the commit's code,
then each alternative with a sketch, what it gains and costs *compared with the commit*,
and when it would be the better choice, then why the commit does it this way.

```jsonc
{ "decision": "How `add` puts a new record into the YAML file",
  "block": "append-extra-model",         // the block whose code this is about (required)
  "lines": [85, 92],                     // new-file lines to quote; default: the block's `new` range
  "commit": "What the quoted code does and why that matters for this decision (1-3 sentences).",
  "options": [
    { "name": "Load, append, dump the whole file",
      "how": "How the alternative would work, in terms of the quoted code: what you would delete, change or call instead.",
      "code": "records = load_extra_models(path)\nrecords.append(record)\n_write_extra_models(path, records)",
      "gains": ["Always produces valid YAML, whatever style the file was in"],
      "costs": ["Every `add` deletes the user's comments"],
      "better_when": "The file is only ever written by LLM, never by hand." }
  ],
  "why": "Why the commit's version fits this codebase, or say plainly if an alternative is better." }
```

- Quote 3-20 lines. Pick the lines the decision is about, not the whole block.
- An alternative can be a different design (another library, another data flow) or the
  same design written differently (a loop instead of a table, a helper instead of inline
  code). Include at least one of the second kind.
- `how` and `code` must be concrete enough that the reader could make the change: name
  the functions and lines it replaces. `code` is captioned as a sketch.
- `gains` and `costs` are relative to the quoted code, not absolute. Give each option at
  least one of each.

## findings[]

Problems noticed while explaining: bugs, unhandled cases, weak tests, duplicated logic.
They get their own section, and the block they point at shows a "Watch out" link.

```jsonc
{ "title": "A flow-style list in the file makes `add` write invalid YAML",
  "severity": "bug",                 // bug | risk | note
  "detail": "What happens, how you reproduced it, and what would fix it.",
  "block": "append-extra-model" }    // optional: one block id or a list of them
```

Only report what you verified: say how in `detail`. The summary links to this section,
so the reader sees there are findings before reading the walkthrough.
