# DESIGN.md: P&ID Saathi

The source of truth for how the app looks. It is based on the Linear design language (from
`~/.claude/design-md/linear.app`, MIT): near-black canvas, a four-step surface ladder,
hairline borders, one lavender accent and tight Inter type. Linear documents a dark marketing
site only, so the light theme below is derived from the same ladder. Saathi adds rules for the
plant floor: gloves, sunlight, noise and safety colours. Style only: no Linear name, logo or
imagery is used.

Tokens live as CSS variables in `app/styles.css`. Both themes follow the system setting, and
the sidebar button switches them.

## Principles
1. **Quiet chrome; the drawing is the hero.** Surfaces step up by lightness, not shadow. Like
   Linear's product screenshots, the drawing panel is the largest and most framed element.
2. **One accent.** Lavender `--accent` marks the primary action (the mic, primary buttons),
   focus, selection and links. It is never a fill for sections or cards.
3. **Safety colours mean safety.** Red, amber, green and info blue appear only for state:
   stop/target, waiting/close, done/inside, drain/verify. They are never decoration, and
   never the only signal: each is paired with a word or icon.
4. **Readable at arm's length, usable in gloves.** Field screens use 48 px targets, a 96 px mic
   (64 px docked on phones), 16.5–17 px transcript and 30–42 px step type.
5. **Always show state.** Every step, tool call, wait and refusal is on screen with its status.

## Colour tokens
| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | #f7f8f8 | #08090a | canvas |
| `--sidebar` | #f1f2f3 | #0b0c0d | navigation |
| `--surface` | #ffffff | #0f1011 | panels, cards, buttons |
| `--surface-2` | #f4f5f6 | #151617 | inputs, tracks, hovered rows |
| `--surface-3` | #ebedef | #1c1d1f | selected nav item, tooltip |
| `--line` / `--line-strong` | #e3e4e8 / #d0d3d9 | #222428 / #34363b | hairlines |
| `--ink` / `--ink-2` | #0f1011 / #3c4149 | #f7f8f8 / #d0d6e0 | text / secondary text |
| `--quiet` / `--ink-4` | #6b6f76 / #9a9ea6 | #8a8f98 / #62666d | meta / disabled |
| `--accent` | #5e6ad2 (hover #4b56c0) | #5e6ad2 (hover #828fff) | the single accent |
| `--ok` | #1f8f4e | #4cb782 | done, inside the envelope, approved |
| `--warn` | #b86e00 | #f2a33a | waiting, read-back pending, valves to close, path |
| `--bad` | #d23f3f | #eb5757 | stop, refused, target item, mic while live |
| `--info` | #2f6fdb | #4ea7fc | drains, vents, instrument to prove zero |
| `--m1..--m5` | | | chart series only |

Drawings are black-on-white PNGs. In dark mode they are shown inverted (`--drawing`), so the
sheet sits in the theme; highlights are drawn on top in their true colours.

On the drawing:
- the target is a `--bad` ring;
- valves to close and the path are `--warn`;
- drains and the verify instrument are `--info`;
- closed and locked valves are `--ok`;
- an open boundary gap is `--bad`, dashed.

## Type
- Inter 400/500/600 (Google Fonts); JetBrains Mono for tags, latency and tool names.
- h1 24–30 px, weight 600, tracking −0.028em.
- h2 16 px, weight 600.
- Body 15 px, line height 1.55, tracking −0.006em.
- Captions 12–13 px.
- Eyebrows and section labels: 11.5–13 px, uppercase, +0.04em.
- Tags appear exactly as on the drawing (P-101), in mono, never translated.

## Shape, space, depth
- Radius: 4 (chips), 6 (nav items), 8 (buttons, inputs), 12 (panels, cards), 16 (drawing frame,
  talk dock, voice bar). Pills are only for badges, chips and the trust badge.
- Spacing: 4 · 8 · 12 · 16 · 20 · 24 · 32 · 48. Panels pad 20 px (16 px on phones). Gaps 16 px.
- Depth is the surface ladder and 1 px hairlines. Two exceptions: floating layers (the voice bar,
  the phone talk dock, menus and tooltips) get `--pop`; panels get a faint top edge highlight.

## Components
- **Sidebar.** `--sidebar`, labelled sections (Saathi, Benchmark). The active item is on
  `--surface-3` with a lavender icon. It becomes an icon rail at ≤1100 px and a translucent
  bottom tab bar on phones (≤640 px).
- **Button.** 40 px (48 px on field screens). Primary uses `--accent`. Approve (`.ok`) is green.
  Danger is a red outline.
- **Mic.**
  - At rest: a lavender circle with a soft halo.
  - While live: red, with an expanding ring (none with reduced motion).
  - Labelled "Hold to talk" or "Listening…".
  - Space bar and headset button work too.
- **Language toggle.** A segmented control (EN | TA | HI) on `--surface-2`. The selected segment
  is raised to `--surface`.
- **Voice bar.** A floating command bar at the bottom of every workspace screen: mic, last
  transcript, typed input, language toggle and latency.
- **Conversation.** The operator's turns are lavender bubbles on the right; Saathi's turns are
  `--surface-2` bubbles on the left. Partial text is shown at 65% opacity.
- **Action timeline.** Status dots joined by a rail, then step name, detail, latency (mono) and
  time. Tool calls are hollow dots in mono. Tapping a row re-highlights what it touched.
- **Read-back card.** Amber edge bar and tint, the exact text at 17 px, and Confirm / Cancel
  at 48 px. The spoken "confirm" is the authoritative path; the buttons only send the words.
- **Step card.** Info edge bar, then "Close and lock **HV-404**" at 30–42 px with the tag in
  lavender mono.
- **Trust badge.**
  - Inside the envelope: a green pill with a dot.
  - Outside: red, "escalated".
  - Unmeasured: dashed.
  - Placeholder or synthetic evidence is named in amber inside the badge.
- **Permit.** A status badge with a dot. Isolation steps are numbered amber circles with mono
  tags. Approve and Reject are shown to issuers only.

## Responsive
| Width | Layout |
|---|---|
| ≥1100 px | sidebar 248 px; field view two columns (drawing 1.5fr, side ≥360 px, drawing sticky) |
| 900–1100 px | icon rail 76 px; field view still two columns |
| 641–900 px | rail; one column |
| ≤640 px | top bar + bottom tab bar (blurred); talk dock fixed above the tab bar; voice bar floats above it |

Safe-area insets are respected on phones. The app installs as a PWA (standalone, dark splash).

## Do
- Keep the drawing visible next to the conversation from 900 px up.
- Show every refusal on screen with its reason.
- Label synthetic or placeholder numbers wherever they appear.

## Don't
- No gradients, glows, or a second accent colour.
- Don't use colour as the only signal.
- No text under 11 px and no touch target under 40 px (48 px on field screens).
- No other company's logo, name or product imagery.
