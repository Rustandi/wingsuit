# Wingsuit · product and development plan

**Proposed, not shipped.** Baseline: 0.1.0, Windows, Python 3.11–3.13, Apache-2.0.
The [public tracker](https://github.com/Rustandi/wingsuit/issues/1) is authoritative for claims and dependencies.
This plan is not a changelog. Version numbers arrange work; they are not release promises.

- [Design specification](design/README.md) · [Interactive local prototype](design/prototype.html)
- [Execution and integration design](architecture.md) · [Validation and release checklist](validation.md)
- [Using Wingsuit today](../README.md) · [Existing illustrated example](demo.png)

## The experience we want

Ask a question in the application at hand. Wingsuit can explain a control, guide the person or act while they watch.
It shows what it can see, who has control, what happened and when it needs help. A person can always take over.
A task started in FreeHand should not require another account, model choice or conversation to finish in Wingsuit.

**Premium means quality, not a paid plan.** One open-source product. No exclusive edition, paywall, data collection
requirement or mandatory Wingsuit account. Publish source, installation instructions, tests and accessibility support
for the same experience. Model providers may have their own costs and data policies. Local speech is optional;
local speech alone does not make a cloud model local. Do not claim a feature works offline unless tested offline.

### Start with three people and one shared workflow

| Person | Goal | Evidence of success |
| --- | --- | --- |
| Learner | Find Gift wrap without losing control. | Guidance points and waits; no generated input. |
| Operator | Prepare a parcel, correct it, then review. | Correct form, one decision, no duplicate send. |
| Developer | Start a GUI check from FreeHand and follow it. | One task, visible owner, verified result, same session. |

Use the invented New parcel form throughout. Select Large, save a draft, show Gift wrap and let the person check it.
Pause, change the recipient, wait, then resume. Review the **current** recipient, size and checkbox before sending.
Cancel once. Repeat with Stop during speech and a simulated disconnect. No live delivery or network is necessary.
A successful send requires fixture evidence; a dispatched click is not proof. See the release checklist for variants.

### Product boundaries

- Keep PySide6, Windows accessibility, the CLI/skill and a single FreeHand agent loop. No replatforming project.
- Supervised Windows use first. No background control of a personal desktop, ambient screen streaming or key logging.
- A selected scope describes Wingsuit, not every program a FreeHand shell might run. Never market it as a sandbox.
- Preserve the ordinary CLI before adding native provider paths. Do not claim provider parity on mock tests alone.
- Optional voice, browser, OCR and guest components must be removable. Failure cannot silently broaden access.
- Do not add analytics, accounts, subscription logic, secret-bearing diagnostics or model-specific core dependencies.

## Delivery order

| Target | Reviewable demonstration | Exit gate |
| --- | --- | --- |
| 0.2 | Guide, review, takeover and Stop on the parcel fixture. | No stale input or private data; keyboard/DPI checks. |
| 0.3 | Begin in the bar and reopen in FreeHand. | One request, safe reconnect, compatibility path, no global edits. |
| 0.4 | Verify a save and explain a rejected save. | Baseline comparison; no false success or safety regressions. |
| 0.5 | Replay provider fixtures, guides and a scoped tab. | Reviewed opt-in prototypes, failure tests and limits. |
| 1.0 | Install, complete and recover a supervised task. | Supported matrix, removal, published gaps and evidence. |

P0 blocks safe input or validation. P1 is core quality. P2 is an optional experiment. A design study is done when its
contract, tests and limitations are reviewed, not when an unreviewed feature becomes enabled. Isolation and teaching
are research tracks, not gates for supervised 1.0. Gate each experimental feature separately before promoting it.

## Parallel work without collisions

Start with #2 cancellation, #3 coordinate transforms, #4 privacy policy, #8 design tokens, #12 Windows CI,
#13 fake FreeHand host and #18 benchmark harness. Start independent pure units and agree interfaces before wiring.
For example, #3 and #4 can write pure fixtures concurrently but should serialize edits to `engine.py`.
Do not have separate agents replace the same file. One owner per integration change, not one giant refactor.

1. Check blockers, issue comments and PRs. Comment with the ticket, unit, shared files, test and planned outcome.
2. Use a dedicated branch/worktree per ticket. Do not depend on unmerged changes without identifying the base.
3. Prefer new modules for independently testable units. Rebase before wiring into `app.py`, `bar.py` or `engine.py`.
4. Deliver one behavior with fixtures, documentation, failure handling and test evidence. Identify remaining gaps.
5. Use `Refs #N` for partials, `Closes #N` for acceptance complete. Do not close #1 or publish a release from a PR.
6. Changes to a separate FreeHand checkout need explicit maintainer agreement. Propose contracts inside Wingsuit first.

## Work breakdown at filing

Check GitHub for current state. The links below identify the implementation boundary; issue bodies contain the tests.

### 0.2 · Reliable control and a native bar

- [#2][W01] P0 · Make Stop final for outstanding speech, messages and callbacks
- [#3][W02] P0 · Bind visual targets to bounded, fresh observations
- [#4][W03] P0 · Centralize privacy rules and make screen sharing scope explicit
- [#5][W04] P0 · Validate the intended target at the last input boundary
  (after #3, #4)
- [#6][W05] P0 · Give one conversation at a time ownership of desktop input
  (after #2)
- [#7][W06] P0 · Separate Pause, human takeover, Resume and Stop
  (after #5, #6)
- [#8][W07] P1 · Build accessible visual tokens and reusable Qt controls
- [#9][W08] P1 · Redesign the floating bar around the current task and target
  (after #7, #8)
- [#10][W09] P1 · Show verified consequences in action review cards
  (after #5, #8)
- [#11][W10] P1 · Keep guidance overlays legible and correctly anchored across monitors
  (after #3, #8)
- [#12][W11] P0 · Run the offline Windows suite on each supported Python version

### 0.3 · One FreeHand session

- [#13][W12] P1 · Create sidebar-visible FreeHand sessions on the first real request
- [#14][W13] P1 · Reconcile FreeHand events, interruptions and queued steering across reconnects
  (after #2, #13)
- [#15][W14] P1 · Specify and implement versioned, local computer action batches
  (after #3, #5, #6)
- [#16][W15] P1 · Design a FreeHand-owned image handoff without competing transcript writes
  (after #4, #13, #15)
- [#17][W16] P1 · Expose a redacted task timeline and cross-interface handoff
  (after #9, #14, #15)

### 0.4 · Verified outcomes and performance

- [#18][W17] P1 · Establish repeatable Windows task and latency benchmarks
- [#19][W18] P1 · Verify action outcomes and safely use direct UI Automation
  (after #15, #18)
- [#20][W19] P1 · Replace unconditional settling waits with bounded UI change signals
  (after #18, #19)
- [#21][W20] P1 · Benchmark adaptive window capture and scoped visual updates
  (after #3, #4, #18)
- [#22][W21] P1 · Add cancellable local voice previews and editable transcription
  (after #2, #9, #18)

### 0.5 · Optional computer-use adapters

- [#23][W22] P2 · Complete bounded pointer and keyboard primitives for provider adapters
  (after #5, #15, #19)
- [#24][W23] P2 · Define and test the OpenAI computer-use adapter contract
  (after #16, #23)
- [#25][W24] P2 · Define and test the Anthropic computer-use adapter contract
  (after #16, #23)
- [#26][W25] P2 · Prototype local OCR and guided region selection
  (after #4, #11, #21)
- [#27][W26] P2 · Design a least-privilege browser companion for a chosen tab
  (after #4, #15, #19)
- [#28][W27] P2 · Prototype event-driven live guidance without continuous screen uploads
  (after #7, #11, #20, #21)

### 1.0 · Stable supervised release and separate research

- [#29][W28] P2 · Specify isolated browser and VM execution boundaries
  (after #6, #15, #27)
- [#30][W29] P2 · Design opt-in teaching from reviewed semantic demonstrations
  (after #19, #28)
- [#31][W30] P1 · Design first-run onboarding and a reproducible Windows distribution
  (after #4, #8, #12, #13)
- [#32][W31] P1 · Publish a reproducible release-readiness matrix and honest support claims
  (after #9, #10, #12, #14, #17, #18, #19, #31)

[W01]: https://github.com/Rustandi/wingsuit/issues/2
[W02]: https://github.com/Rustandi/wingsuit/issues/3
[W03]: https://github.com/Rustandi/wingsuit/issues/4
[W04]: https://github.com/Rustandi/wingsuit/issues/5
[W05]: https://github.com/Rustandi/wingsuit/issues/6
[W06]: https://github.com/Rustandi/wingsuit/issues/7
[W07]: https://github.com/Rustandi/wingsuit/issues/8
[W08]: https://github.com/Rustandi/wingsuit/issues/9
[W09]: https://github.com/Rustandi/wingsuit/issues/10
[W10]: https://github.com/Rustandi/wingsuit/issues/11
[W11]: https://github.com/Rustandi/wingsuit/issues/12
[W12]: https://github.com/Rustandi/wingsuit/issues/13
[W13]: https://github.com/Rustandi/wingsuit/issues/14
[W14]: https://github.com/Rustandi/wingsuit/issues/15
[W15]: https://github.com/Rustandi/wingsuit/issues/16
[W16]: https://github.com/Rustandi/wingsuit/issues/17
[W17]: https://github.com/Rustandi/wingsuit/issues/18
[W18]: https://github.com/Rustandi/wingsuit/issues/19
[W19]: https://github.com/Rustandi/wingsuit/issues/20
[W20]: https://github.com/Rustandi/wingsuit/issues/21
[W21]: https://github.com/Rustandi/wingsuit/issues/22
[W22]: https://github.com/Rustandi/wingsuit/issues/23
[W23]: https://github.com/Rustandi/wingsuit/issues/24
[W24]: https://github.com/Rustandi/wingsuit/issues/25
[W25]: https://github.com/Rustandi/wingsuit/issues/26
[W26]: https://github.com/Rustandi/wingsuit/issues/27
[W27]: https://github.com/Rustandi/wingsuit/issues/28
[W28]: https://github.com/Rustandi/wingsuit/issues/29
[W29]: https://github.com/Rustandi/wingsuit/issues/30
[W30]: https://github.com/Rustandi/wingsuit/issues/31
[W31]: https://github.com/Rustandi/wingsuit/issues/32
