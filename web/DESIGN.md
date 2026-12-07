# Agency Studio — design contract

**Product type:** Local immersive writing studio for a non-tech creator. Not a Retool ops console, not a marketing landing page.

**Metaphor:** A calm desk where a manuscript appears. Whisper chrome. Progressive disclosure of harness guts (Insights / Settings only when asked).

**Attribution:** Immersion patterns from Studio mockups (`agency-studio-immersive-v2`, idle compose, writing, memory). Tokens keep bone `#e9ebdf` + accent `#518dd2`.

**Implementers:** Map every token to CSS custom properties in `web/src/app/globals.css`. Consume variables only (no one-off hex except Insights diff syntax).

---

## Scope

| In scope | Out of scope |
|----------|--------------|
| Manuscript-first Studio + Memory gallery | Auth, multi-tenant, hosted deploy |
| Poetic journey + Approve / Tweak / Pass | Marketing hero, illustration-led layouts |
| Insights sheet (diff, judge, costs, trace) | Always-on inspector columns |
| Settings sheet (profile, force, as-of, roles) | Exposing UUIDs / enums / USD on the stage |
| Poll-based run lifecycle (1500ms) | SSE, social/publish APIs |

---

## Design tokens (`:root`)

### Surfaces & chrome

| CSS variable | Value | Usage |
|--------------|-------|--------|
| `--color-bone` | `#e9ebdf` | Page field |
| `--color-bone-muted` | `#dfe2d4` | Soft insets, skeleton shimmer base |
| `--color-paper` | `#fbfbf7` | Floating manuscript page |
| `--color-paper-shadow` | `0 18px 48px rgba(42, 42, 40, 0.10), 0 2px 8px rgba(42, 42, 40, 0.06)` | Page elevation |
| `--color-panel` | `#2a2a28` | Insights charcoal only |
| `--color-panel-elevated` | `#333331` | Nested Insights blocks |
| `--color-panel-text` | `#e8e8e4` | Text on charcoal |
| `--color-panel-text-muted` | `#9b9b96` | Secondary on charcoal |
| `--color-ink` | `#2a2a28` | Primary ink on bone/paper |
| `--color-ink-muted` | `rgba(42, 42, 40, 0.55)` | Whisper labels |
| `--color-ink-faint` | `rgba(42, 42, 40, 0.35)` | Journey inactive |
| `--color-surface-border` | `rgba(42, 42, 40, 0.12)` | Soft outlines |

### Accent & interactive

| CSS variable | Value | Usage |
|--------------|-------|--------|
| `--color-accent` | `#518dd2` | Journey active, Approve, focus |
| `--color-accent-hover` | `#3f7bc4` | Hover on accent |
| `--color-accent-muted` | `rgba(81, 141, 210, 0.18)` | Soft highlights |

### Hairlines, radii, motion

| CSS variable | Value |
|--------------|-------|
| `--hairline` | `1px solid rgba(42, 42, 40, 0.14)` |
| `--hairline-panel` | `1px solid rgba(255, 255, 255, 0.08)` |
| `--radius-sm` | `6px` |
| `--radius-md` | `12px` |
| `--radius-lg` | `20px` |
| `--motion-fast` | `200ms` |
| `--motion-soft` | `280ms` |

### Typography

| CSS variable | Value | Usage |
|--------------|-------|--------|
| `--font-display` | Libre Bodoni | Manuscript titles, Studio wordmark |
| `--font-ui` | Public Sans | Chrome, controls, body UI |
| `--font-mono` | IBM Plex Mono | Insights only |
| `--text-xs` | `11px` / `1.35` | Whisper meta |
| `--text-sm` | `13px` / `1.45` | UI default |
| `--text-base` | `16px` / `1.65` | Manuscript body |
| `--text-title` | `28px` / `1.25` | Page title |
| `--measure` | `65ch` | Manuscript max width |

### Spacing (8px grid)

| CSS variable | Value |
|--------------|-------|
| `--space-1` | `4px` |
| `--space-2` | `8px` |
| `--space-3` | `12px` |
| `--space-4` | `16px` |
| `--space-5` | `24px` |
| `--space-6` | `40px` |
| `--space-7` | `64px` |
| `--control-height` | `40px` |

### Status (soft banners only — never wire enums on stage)

| CSS variable | Value |
|--------------|-------|
| `--banner-soft-bg` | `rgba(42, 42, 40, 0.06)` |
| `--banner-fail-bg` | `rgba(180, 50, 45, 0.08)` |
| `--banner-fail-border` | `#9e2b26` |
| `--health-ok-dot` | `#34a853` |
| `--health-bad-dot` | `#c5221f` |
| `--diff-add` | `#6bbf6b` |
| `--diff-del` | `#e57373` |

---

## Journey map (wire → stage copy)

Never show Tier0 / FAILED_CIRCUIT_BREAKER / UUIDs on the main stage.

| Wire status | Journey step | Stage copy |
|-------------|--------------|------------|
| INIT, CURATED | Gathering | Gathering |
| DRAFTING | Writing | Writing |
| GATED (no tier2 yet) | Checking | Checking |
| GATED (tier2 present, not passed) / scoring | Scoring | Scoring |
| PASSED_GATE | Ready | Ready for you |
| FAILED_* | Rethink | Needs a rethink |
| APPROVED | Kept | Kept |
| REJECTED | Passed | Passed on |

Live region: announce journey step changes politely.

---

## Mode shells

| Mode | Layout |
|------|--------|
| Idle | Centered compose ritual; soft past-pieces rail |
| Running | Journey advances; manuscript skeleton / fading draft |
| Ready | Floating paper page; Approve / Tweak / Pass; whisper score |
| Insights | Sheet with charcoal diff, judge /30, costs, trace |
| Memory | Full-bleed moment gallery + covered topics |

---

## Component inventory

- `StudioChrome` — Agency wordmark, Studio/Memory, profile chip, health pulse, Settings
- `JourneyRail` — Gathering → Writing → Checking → Scoring → Ready
- `PastPiecesRail` — content queue (Drafting → Gated → Approved → Exported → Published-logged) + profile/stage filters
- `ComposeRitual` — brief + source URLs + surface toggles + quality tier
- `ManuscriptPage` — floating paper, title, body, moment chips
- `PackSurfaces` — pack tabs/cards with copy, hash-verify, exclude-from-export, zip download
- `ReviewActions` — one Approve / Tweak / Pass for the whole pack
- `InsightsSheet` — progressive QC + cost-per-accepted-pack / surface acceptance
- `SettingsSheet` — profile, force, as-of, roles
- `MemoryGallery` — moments + topics

Primitives: studio Button / Sheet / Textarea (shadcn-shaped a11y; themed to bone/paper). No Retool-dense tables on stage.

---

## A11y & polish

- Focus rings use `--color-accent`
- Sheets: Escape closes, focus trap, `aria-modal`
- `prefers-reduced-motion`: disable page fade / journey crossfade
- Hydrate prefs client-only (SSR defaults)
- Skeletons while writing; soft banners for rethink / API down
