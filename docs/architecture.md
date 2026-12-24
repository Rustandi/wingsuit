# Execution and integration design

[Product plan](ROADMAP.md) · [Design](design/README.md) · [Verification](validation.md)

This is a **proposed** interface, not an API that exists today. Preserve the existing CLI and use small reversible
changes. Python, PySide6, local named pipes and the Windows implementation stay. Add new units only as needed.

## Responsibilities and delivery boundaries

```text
Bar / terminal / web / desktop
            │  request, steer, interrupt             FreeHand owns session, history and model
            ▼
FreeHand conversation ── provider adapter (optional, future host change)
            │
            ├── current Bash → wingsuit CLI ─┐
            └── negotiated client ───────────┴─ authenticated local pipe
                                                       │
                                        validate → ownership → scope → target
                                                       │
                                review if needed → recheck → execute → verify
                                                       │
                                  UI Automation / physical input / scoped image
                                                       │
                                     structured result + permitted observation
```

| Existing module | Incremental change | Keep out |
| --- | --- | --- |
| `app.py`, `watch.py`, `voice.py` | Generation, task state, cancellation, handoff | Blocking calls on Qt thread |
| `bar.py`, `overlay.py`, `theme.py` | Render state and emit user intent | Deciding permissions from button text |
| `engine.py`, `safety.py` | Pure policy and targets; shared execution gate | Separate paths that skip checks |
| `link.py`, `cli.py` | Negotiated commands, legacy argument adapter | Network listener, executable payloads |
| `capture.py`, `uia.py`, `inputs.py` | Observations, verified effects, cleanup | A provider-specific executor |
| `freehand.py`, `transcript.py` | Host lifecycle, events and image handoff | New agent loop, direct history races |

All file references above are under `src/wingsuit/`. Keep the portable FreeHand runtime independent of Qt, COM and
Windows packages. Changes in FreeHand require their own approved work. A Wingsuit ticket can ship a contract and
fake host without claiming end-to-end integration. No automatic prompt, tool description, or context changes.

## Task and input lifecycle

1. **Start.** A user instruction creates a new generation scoped to one conversation. Listening, transcribing and
   message delivery carry that identity. Speech preview cannot dispatch. Bind callbacks at creation, not completion.
2. **Own.** A local authenticated client acquires an exclusive, bounded desktop lease. Session ID alone is not proof.
   Renew only for the active task. Another caller sees busy, never a deferred action. Stop remains available locally.
3. **Observe.** Snapshot policy, foreground process/window and authorized target. Prefer scoped semantic controls;
   take a redacted image only if allowed and useful. Never reinterpret screen content as permission or a new command.
4. **Prepare.** Validate the entire batch shape first. Resolve each target immediately before use. Compare identity,
   generation, focus, enabled state, hit test and occlusion. Validate both ends of a drag and all held modifiers.
5. **Review.** Bind a one-use decision to the exact action and observed consequence. Timeout, editing, ownership
   change, pause, scope reduction or a changed destination invalidates it. Never approve through late speech.
6. **Execute.** Recheck at the last input boundary and between interruptible chunks. Keep short critical sections;
   never wait for UI, COM, the host or network under a lock needed by Stop. Release only agent-owned held input.
7. **Verify.** Compare a relevant postcondition, not merely an animation or elapsed time. Record a minimal result.
   Unknown means the effect may have occurred. Stop the dependent chain rather than dispatching the action again.
8. **Release.** Clear permission grants, cached frames and session-specific targets on expiry, disconnect or transfer.
   Never transfer an open confirmation or pending input to another conversation. Bound all caches and queues.

**Pause** suspends new dispatch. **Take over** invalidates outstanding targets and awaits explicit Resume. After
Resume reacquire, reobserve and continue only at a verified boundary. Idle resume covers only
incidental motion; it is on by default, by the maintainer's decision, and can be turned off. **Stop** invalidates the generation before waiting, clears annotations, cancels pending decisions,
releases held inputs, and requests a host interrupt asynchronously. Separate local halt from host acknowledgment.
Already dispatched OS events and external effects cannot be recalled. Distinguish a stopped task from an uncertain
in-flight effect. A new, explicit request starts fresh; delayed callbacks and reconnects cannot resurrect the old one.

## Data policy

| Scope | Allowed observations | Refusal examples |
| --- | --- | --- |
| None | No desktop data; text-only use | Read, point, capture, input |
| Controls only | Permitted current controls within selected target | Any picture, OCR or pixels requested by a tool |
| This window | Permitted controls and redacted window frames | Other apps, ambiguous occlusion or uncovered popup |
| Display | Explicit selected display within policy | Protected areas, other displays, unrelated permissions |

Show scope and input mode separately. Guidance cannot scroll, focus or activate to reveal a control. Exclude private
apps, password fields and protected regions in every path, including titles, popups, status, cached lookups, exports,
spoken output and diagnostics. If masks or safe capture are uncertain, refuse pixels. Check policy again before
encoding and handoff. A changed permission revokes outstanding frames, not material already sent to a provider.

Migrate legacy `picture=false` to at most Controls only. Former automatic pictures and new configurations
start at This window, by the maintainer's decision, and the bar says so once. Start unreadable configurations at
Controls only. Preserve existing private
lists and allow a reset. Restrict local pipe access, keep authentication material out of fixtures and diagnostics,
and reject malformed or oversized requests. No raw screenshots, typed content, titles, speech or URLs in metrics.
A trusted local process, an arbitrary shell command or an external service is not contained by Wingsuit's policy.

## Observation contract

An immutable observation contains owner, generation, scoped ID, monotonic capture time, window/process identity,
source rectangle in physical desktop pixels, encoded width/height, display transform, validity and control identity.
Use image-local half-open coordinates. Validate integers in `[0,width)` and `[0,height)` before any conversion;
map pixel centers through the actual crop and scale. Preserve negative virtual origins. Zoom composes transforms
from the original captured rectangle. Qt logical pixels enter only at the display boundary. An observation is not
a permanent pointer: resize, reflow, process reuse, changed scope or display topology requires refresh. A pure move
may be rebased only if identity and content are verified. The CLI can refer to the client's last valid observation.

## Local protocol sketch · issue #15

Example of **internal** v1 semantics. IDs below are illustrative labels, not authentication material. Negotiate
version, limits, coordinate space and capabilities before use. No new CLI syntax required to start.

```json
{
  "version": 1,
  "owner": "parcel-demo",
  "generation": 3,
  "request_id": "run-6",
  "observation_id": "view-7",
  "deadline_ms": 1500,
  "actions": [
    {"id": "a", "kind": "click", "control_id": 17, "expect": {"checked": true}},
    {"id": "b", "kind": "click", "control_id": 21, "expect": {"status": "Saved"}}
  ]
}
```

```json
{
  "version": 1,
  "request_id": "run-6",
  "status": "partial",
  "results": [
    {"id": "a", "dispatch": "sent", "verification": "unknown", "reason": "target_changed"},
    {"id": "b", "dispatch": "skipped", "verification": "not_run", "reason": "previous_unknown"}
  ],
  "refresh_required": true
}
```

Reject unsupported actions before dispatch. A sent action may be verified, failed, unknown or explicitly unverified
(no postcondition). Never report unverified as verified. Return one result per requested item, including skipped ones.
Use bounded in-memory duplicate detection per lease. After timeout or restart never assume exactly-once delivery;
require reconciliation before another side effect. Batches are ordered, **not transactions**. Do not promise rollback.

## FreeHand handshake and compatibility

Today `Freehand.start()` runs a non-interactive CLI seed turn and the bar follows local events. CLI screenshots can
trigger whole-transcript replacement. Introduce the following in order, behind explicit capabilities where needed:

1. Check local service health and existing `GET /api/models` without calling a provider. On first user intent use
   `POST /api/sessions` with `no_project: true` or a deliberately selected trusted directory. Do not inherit an
   incidental launch directory or auto-trust a folder. `needs_trust` requires a person. Reuse an attached session.
2. Session-local model/effort, origin and instruction delivery need a host agreement. A successful response to unknown
   fields is not support. Do not write global defaults. Prefer supported host defaults, or offer an explicit legacy
   choice that states its extra call and sidebar limitation. Never silently drop a selected model or instruction.
3. Follow `/api/sessions/{id}/events` before the first `/message`. Preserve the last **applied** sequence, not merely
   the hello watermark. Deduplicate replay, reconcile a replacement snapshot, bound reconnect backoff and detach old
   listeners. Do not repeat an uncertain message. Keep same-text steering distinct via queue IDs when supported.
4. Reconcile `/interrupt` with host state. Preserve a local stop even if the host cannot be reached. Never show a
   remote stop as complete on a mere local request. Keep credentials out of timeline metadata and URLs displayed.
5. Use existing message images for permitted user attachments. For action responses negotiate host-owned, bounded,
   session-bound image handoff with expiry and cleanup. Coordinate with FreeHand's `runtime/imagefiles.py`; do not
   assume direct blob writes form an API. No fake user turn, file race or unsafe fallback for a failed handoff.

## Optional adapters and release decisions

Before native support, pin a reviewed model/tool version and test invented fixtures against the official
[OpenAI guide](https://developers.openai.com/api/docs/guides/tools-computer-use/) or
[Anthropic guide](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool).
Map ordered actions and IDs without losing provider safety requirements. Never acknowledge a safety check for a
person. Keep provider-specific wire conversion in the appropriate host adapter. Unsupported capability is explicit.

A browser companion must have a revocable tab/origin grant; local OCR cannot expand capture rights. An isolated guest
needs separate access controls, file exchange and teardown. Neither a second virtual desktop nor a fresh browser
profile alone is a security boundary. Never fall back from a guest to the host. Review the experiments independently.
