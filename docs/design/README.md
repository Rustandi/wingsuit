# Design specification · a bar for the task at hand

[Plan](../ROADMAP.md) · [Local interactive study](prototype.html) · [Today's example](../demo.png)

Open `prototype.html` in a browser. It is an offline design study, not a replacement for PySide6. Try Light bars,
Pause, Stop, Show steps, the checkbox and each review decision. The five cards are **examples of different moments**,
not a five-panel application. The microphone fills an invented example. No capture, recording or network requests.
The native acceptance criteria below take precedence over the illustration.

![Example bar states: compose, work, takeover, guide and review a synthetic parcel request](preview.png)

## Layout contract

One always-on-top surface near the bottom of the active monitor, plus click-through annotations. Anchor to usable
work area, not the full virtual screen. Maintain at least 12 logical pixels from edges and the taskbar. Start near
520 px wide, adapt between 360 and 620 px, then reflow on smaller work areas. Never shrink below system font size.
Remember placement per monitor. Clamp after unplug. Do not steal focus from the target while status changes.

| State | What the person sees | What the person can do |
| --- | --- | --- |
| Ready | Target alias, sharing scope, composer, mode, actual hotkey | Type, dictate, choose scope, open menu |
| Listening | Microphone indicator and elapsed time | Release to finish, discard or Stop |
| Transcribing | A local processing state, then draft text | Edit, send or discard; no action from partial text |
| Working | Current action, verified count, owner and tiny active ring | Pause, Stop, expand steps or correct |
| Guiding | Nearby label and outline, not a moving agent cursor | Try it, request another hint or exit |
| Waiting for review | Consequence, destination, verified fields and unknowns | Cancel, edit, or one specific action |
| Paused | Who controls input and why it stopped | Resume explicitly, correct, or Stop |
| Recovering | Local input halted; host status unknown | Check connection, inspect task or Stop |
| Complete | Last verified effect or precise uncertainty | Follow up or open the FreeHand session |
| Stopped | Last completed step and any unresolved remote work | Start a new request, never resume old work |

Keep Stop in a stable position; do not move a dangerous action under the pointer. When the target is obstructed,
relocate before showing the decision or offer a manual dock. Hide/focus loss must never confirm. Disclosure toggles
steps in place and restores focus when collapsed. Expand the composer while steering; do not jump to a new chat.
Keep model, reasoning effort, New conversation, Open in FreeHand, settings and diagnostics in an accessible menu.
When invoked externally, show the owning surface rather than the bar's last private conversation.

## Visual language

Build semantic roles in `theme.py`, not inline widget color literals. The study uses these starting values. Verify
contrast on rendered surfaces; adapt borders, focus and disabled states to system high-contrast colors.

| Role | Dark | Light | Non-color cue |
| --- | --- | --- | --- |
| Surface / inset | `#1A1B21` / `#2B2C34` | `#FFFFFF` / `#F1F2F7` | Group and spacing |
| Main / supporting | `#FAFAFF` / `#B7B9C8` | `#232332` / `#5C6172` | Size and weight |
| Accent | `#BDAAFF` | `#6942BC` | Visible focus ring or explicit button |
| Verified | `#83E5BC` | `#177460` | Check and verb |
| Waiting | `#FFCE83` | `#885916` | Shield or pause icon and reason |
| Stop | `#FFA7A4` | `#B3383C` | Square and persistent label |

- Segoe UI / system fallback. Body 14–16 logical px, supporting 12–13, decision title 18–20. Honor font scaling.
- Four-pixel spacing rhythm; usual inset 16, control gap 8, card radius 16–20, button radius 8–10. No blurred text.
- Minimum target 32 by 32 logical px; prefer 40 for frequent actions. Input focus ring 2 px with separation.
- Spectrum ring signals work, not decoration. Keep the wing mark. No flashing or perpetual rainbow border.
- Transitions 120–180 ms; Stop never waits for animation. Reduced motion uses static state changes and no glide.
- Contrast at least 4.5:1 for regular text and 3:1 for meaningful non-text controls. Never depend on color alone.

## Interaction details

**Separate permission from visibility.** Only show me, Ask first and the existing Don't ask preference describe
Wingsuit input. None grants additional screen access or bypasses protected targets. Default to Ask first. Expose
visibility alongside the current app; explain controls can contain text. Offer None, Controls only, This window
and explicit Display. A one-time selected region must stay inside the authorized scope. Do not offer a broader scope
as an automatic error fallback. Document any change in Don't ask behavior during settings migration.

**Show me.** Highlight Gift wrap, place “Click here to add gift wrap” beside it and wait. Score four placements by
visible area, target overlap and collisions with other annotations. Track the actual control, not its former bounds.
Hide on disappearance and say “Gift wrap moved. Show it again?” Never focus or scroll an application automatically.

**Confirmation.** “Send this parcel request?” is better than “Click Send?”. A label is not evidence. Bind the
recipient, size and gift wrap to the observed form. Show only permitted details; missing required destination means
review is incomplete, not permission to guess. Cancel is the safe default. A held Enter must not submit a new card.
Edit draft gives control back and invalidates the old decision. A changed destination requires a new review.

**Keyboard and assistive technology.** Tap the actual registered shortcut to toggle; hold for optional dictation.
Enter submits a composer only outside input-method composition. Tab order follows visible reading order and reaches
Stop quickly. Escape dismisses a transient UI safely; Esc twice still halts the task. Provide accessible names for
icons, current scope, target and actions. Announce state transitions once, not animation frames or every word.
Support keyboard-only guidance, high contrast, long localized content, non-Latin input and mixed-DPI monitors.

**First run.** Show a synthetic practice window, what controls and images can contain, and where the provider and
session store them. Offer text first; microphone/model download, speaking replies and startup are separate opt-ins.
Check FreeHand availability and hotkey conflicts without model calls. Provide Skip, retry and removal instructions.
No personal screenshot for onboarding. Keep a typed draft on recoverable errors. No retry of a consequential action.

## What to attach to a UI PR

Use invented data: light/dark, narrow and 200% evidence, keyboard order, accessible labels and one failure state.
Demonstrate that an external session, late callback or moving target cannot leave a misleading button enabled.
Verify real Windows behavior separately from offscreen layout. See [validation](../validation.md).
