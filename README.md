# HM2 Agent Tools

A cross-platform marketplace for reusable Claude Code and Codex plugins.

- Marketplace ID: `hm2`
- Display name: `HM2 Agent Tools`
- Repository: `agents`

## Contents

| Plugin | Skills | Description |
| --- | --- | --- |
| [`content`](plugins/content) | `un-ai` | Content writing skills for drafting, editing, rewriting, and auditing English or Korean prose. |
| [`review`](plugins/review) | `review-pr`, `review-code`, `review-respond`, `review-check` | Evidence-backed review, resumable Pending drafts, claim verification, author responses, and draft-only automation contracts. |
| [`design`](plugins/design) | `design-brief`, `prototype-explore`, `prototype-promote` | Design briefs, interactive HTML exploration, and selected prototypes preserved as implementation references. |
| [`product`](plugins/product) | `problem-frame`, `prd-write`, `prd-gate`, `flow-spec`, `spec` | Problem framing, traceable requirements, readiness review, user flows and frontend implementation specifications. |
| [`build`](plugins/build) | `implement`, `fix`, `dogfood` | Implement features, apply scoped corrections and dogfood real app journeys with current-source evidence. |
| [`learn`](plugins/learn) | `think-through`, `study-loop` | Learn through questions in conversation, or continue structured study with a local learning record. Only `study-loop` needs Python 3.10+. |
| [`hstack`](plugins/hstack) | `hstack` and the imported [pstack skills](plugins/hstack/UPSTREAM-README.md) | Engineering workflows for Claude Code and Codex, with explicit skill selection in Codex. |

## Repository layout

```text
.
├── .claude-plugin/marketplace.json
├── .agents/plugins/marketplace.json
├── codex/hstack/  (generated)
└── plugins/
    ├── hstack/
    ├── content/
    │   └── skills/un-ai/
    ├── review/
    │   └── skills/{review-pr,review-code,review-respond,review-check}/
    ├── product/
    │   └── skills/{problem-frame,prd-write,prd-gate,flow-spec}/
    ├── build/
    │   └── skills/{implement,fix}/
    ├── learn/
    │   └── skills/{think-through,study-loop}/
    └── design/
        ├── references/
        └── skills/{design-brief,prototype-explore,prototype-promote}/
```

Both hosts share the skills under `plugins/<plugin>/skills/<skill>/`. For hstack, edit only `plugins/hstack`. Run `python3 scripts/hstack_codex_preview.py --hm2` with PyYAML installed to regenerate `codex/hstack` and its catalog entry. The upstream release workflow runs this conversion automatically.

A plugin Codex cannot load is published for Claude Code only: leave it out of `.agents/plugins/marketplace.json` and give it no `.codex-plugin/`. `validate.sh` requires a plugin folder and a Codex manifest for every plugin that marketplace lists and rejects a manifest from a plugin it does not list, so a cross-platform plugin cannot lose its manifest unnoticed.

A plugin that imports files from another repository records them in `upstream.lock.json`. Skills the lock marks `verbatim`, `injected` or `patched` keep their source wording, so the description-phrasing tests skip them and their `playbooks/` count as a start for reaching the imported references of the same skill. An imported file may link a file the lock marks `skipped`. Such a plugin supports plugin installation only. Nothing else is relaxed, and a path the lock does not name gets no exemption.

## Local testing

The [Review Harness CLI](tools/review-harness/README.md) packages the four automated
review workflows separately from the interactive plugins. It includes matching
review instructions and supports local reports, authorized Pending drafts, and
portable wheel/sdist distribution with a generated Homebrew service formula.

### Claude Code

From the parent directory of this repository:

```text
/plugin marketplace add ./agents
/plugin install content@hm2
/plugin install review@hm2
/plugin install design@hm2
/plugin install learn@hm2
/plugin install hstack@hm2
```

After publishing to GitHub, replace the local path with `<github-owner>/agents`.

### Codex

Add this repository as an explicit local marketplace, then install the plugins from `HM2 Agent Tools`:

```sh
codex plugin marketplace add /absolute/path/to/agents
codex plugin add hstack@hm2
```

If hm2 is already registered from Git, run `codex plugin marketplace upgrade hm2` before installation. Select `$hstack:hstack` or an individual skill such as `$hstack:why` in a fresh Codex session.

## Validation

Run:

```sh
./scripts/validate.sh
./scripts/load-check.sh
python3 -m unittest discover -s scripts/tests -p 'test_*.py'
node --test plugins/design/evals/tests/fixtures.test.mjs
```

`validate.sh` validates JSON files and requires the official Codex plugin validator.
It defaults to the installed plugin-creator validator under `~/.codex`; set
`CODEX_PLUGIN_VALIDATOR` to use another official checkout. A missing validator is
a failure, never a successful skip. CI checks out OpenAI's validator at commit
`5c5308fc9a9ee789049d646ef11e5400384b9c6f` with its sibling imports and installs
PyYAML explicitly. Claude Code validation runs when the `claude` CLI is installed;
CI installs it and also requires the load check below.

`load-check.sh` installs every plugin from the checkout into a scratch `CLAUDE_CONFIG_DIR` and fails unless each one reaches `enabled` with all of its skills in the loaded inventory. Manifest validation accepts a marketplace entry whose `source` path does not exist, and a skill directory whose `SKILL.md` is missing; the load check does not. It requires the `claude` CLI, touches no installed plugin of its own, and needs no network.

The Python tests cover validation-environment recovery and every skill's SKILL.md
frontmatter: delimiters that parse, a `name` matching its directory, a description that
states both when to use the skill and what to use instead, and no reference file that
nothing reaches. The suite also guards parity between the independently shipped SPEC readers and
checks both against shared accepted/rejected handoffs.
These repository-specific routing and reachability checks supplement
the platform validators. `test_study_loop.py` runs the `study-loop` engine against
its contract fixtures in `scripts/tests/fixtures/study-loop/` (the happy path, protocol
examples and the 44 acceptance cases);
it is skipped on Python older than 3.10. The Node tests check design
evaluation inputs, keyboard behavior, and development/production fixture isolation.
Agent-executed scenarios are described in [the design evaluation guide](plugins/design/evals/README.md).

### Behavioral smoke checks

Structural tests do not establish that an agent follows a skill. Run actual Codex
invocations separately, using a logged-in CLI or `CODEX_API_KEY`:

```sh
python3 scripts/behavioral/run.py --model <model-id> --output /tmp/hm2-behavioral-unique-run
```

For the fix skill, the [export selection regression](evals/build/fix/README.md)
checks that a retained test fails on the original code and that CI discovers
both the regression and its valid control after the correction.

Git-backed code reviews also produce a structured result checked against the current
SHA, full changed-file inventory and source quotations. Pending saves require this
result and retain partial scope explicitly. The focused Codex/Claude
[review completion evaluation](scripts/behavioral/README.md#structured-review-completion-on-both-hosts)
checks actual defect detection, false-positive exclusion and deferred scope; skill
loading or successful Pending persistence alone cannot pass those cases.

This uses model capacity and sends the selected plugin instructions, references and
synthetic fixtures to OpenAI. It runs twenty-one scenarios in disposable workspaces and
checks real artifacts for design-rule preservation, editing fidelity, cross-file review defects, product source preservation, PRD
review dispositions and a connected workflow with a separate reviewer. Failures, timeouts and missing outputs return nonzero;
the output directory retains prompts, traces, snapshots and individual checks.

The separate **behavioral-smoke** workflow runs on explicit dispatch against reviewed
`main`, requires the `CODEX_API_KEY` repository secret and a model ID, and uploads
evidence even on scenario failure. It deliberately does not run credentialed agents
against fork PR code. Before release, require a successful run for the release commit
and inspect its artifacts; the ordinary `validate` job is not a behavioral pass.
Branch protection/release policy must enforce that requirement if publishing is
automated. See [the behavioral runner guide](scripts/behavioral/README.md) for scope
and the remaining human evaluation requirements.

## Publishing note

Resolve the public license and third-party attribution requirements before the first public release.

Build 0.3.1: Require direct frozen SPEC/QUESTIONS coverage, source-bound semantic review and behavior evidence before completion; retain source-backed partial scope and direct inputs.

Product 0.5.0: Add product:spec with bundled SPEC/QUESTIONS templates, source authority and readiness guidance, and a standalone handoff record checker.

Build 0.4.0: Add report-only build:dogfood for actual app journeys, visual inspection and real persistence evidence; separate coverage completion from product findings.
