---
name: "DAEP Control Plane"
description: "An airy, pure-white modern SaaS design system for the Distributed Agentic Engineering Platform (DAEP), featuring crisp white cards, neutral slate hairline borders, royal blue accents, soft pastel status pills, and Plus Jakarta Sans typography."
---

## Overview

DAEP Control Plane adopts an **Airy Pure-White SaaS Task-Board** aesthetic: pure white sidebars, top bars, and elevated cards (`#FFFFFF`) floating over an ultra-light neutral canvas (`#F8FAFC`) with crisp hairline borders (`#E2E8F0`), friendly **Royal Blue** (`#2563EB`) for primary actions and active states, and soft **Pastel Status Pills** (mint green, warm amber, rose pink, soft lavender) for effortless visual scanning.

## Colors

The palette pairs a crisp **Royal Blue** primary and **Soft Violet** secondary accent over **Pure White & Neutral Slate** surfaces. Semantic pastel pills (`success-container`, `warning-container`, `error-container`) communicate operational status gently without visual harshness.

- **Primary (`#2563EB`):** Active navigation tint, primary CTAs, and verified ownership indicators.
- **Secondary (`#7C3AED`):** Active collaboration sessions and governance highlights.
- **Surfaces (`#F8FAFC` → `#FFFFFF` / `#F1F5F9`):** Ultra-light neutral canvas with pure white cards and subtle hairline borders (`#E2E8F0`).

```yaml
colors:
  success: "#15803D"
  on-success: "#FFFFFF"
  success-container: "#DCFCE7"
  on-success-container: "#166534"
  warning: "#B45309"
  on-warning: "#FFFFFF"
  warning-container: "#FEF3C7"
  on-warning-container: "#92400E"
  light:
    primary: "#2563EB"
    on-primary: "#FFFFFF"
    primary-container: "#1D4ED8"
    on-primary-container: "#EFF6FF"
    secondary: "#7C3AED"
    on-secondary: "#FFFFFF"
    secondary-container: "#F3E8FF"
    on-secondary-container: "#6B21A8"
    tertiary: "#943700"
    on-tertiary: "#FFFFFF"
    tertiary-container: "#BC4800"
    on-tertiary-container: "#FFEDE6"
    error: "#DC2626"
    on-error: "#FFFFFF"
    error-container: "#FFE4E6"
    on-error-container: "#BE123C"
    background: "#F8FAFC"
    on-background: "#1E293B"
    surface: "#F8FAFC"
    surface-dim: "#E2E8F0"
    surface-bright: "#FFFFFF"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#F1F5F9"
    surface-container: "#EEF2F6"
    surface-container-high: "#E2E8F0"
    surface-container-highest: "#CBD5E1"
    on-surface: "#1E293B"
    surface-variant: "#E2E8F0"
    on-surface-variant: "#475569"
    outline: "#64748B"
    outline-variant: "#E2E8F0"
    inverse-surface: "#1E293B"
    inverse-on-surface: "#F8FAFC"
    inverse-primary: "#93C5FD"
  dark:
    primary: "#B7C4FF"
    on-primary: "#002682"
    primary-container: "#1D4ED8"
    on-primary-container: "#CAD3FF"
    secondary: "#6CD3F7"
    on-secondary: "#003543"
    secondary-container: "#269DBE"
    on-secondary-container: "#001F29"
    tertiary: "#FFB59C"
    on-tertiary: "#5C1900"
    tertiary-container: "#A73400"
    on-tertiary-container: "#FFC9B7"
    error: "#FFB4AB"
    on-error: "#690005"
    error-container: "#93000A"
    on-error-container: "#FFDAD6"
    background: "#11131B"
    on-background: "#E2E1ED"
    surface: "#11131B"
    surface-dim: "#11131B"
    surface-bright: "#373942"
    surface-container-lowest: "#0C0E16"
    surface-container-low: "#1A1B23"
    surface-container: "#1E1F27"
    surface-container-high: "#282932"
    surface-container-highest: "#33343D"
    on-surface: "#E2E1ED"
    surface-variant: "#434655"
    on-surface-variant: "#C4C5D7"
    outline: "#8E90A0"
    outline-variant: "#434655"
    inverse-surface: "#E2E1ED"
    inverse-on-surface: "#2E3039"
    inverse-primary: "#2151DA"
```

## Typography

DAEP uses **Plus Jakarta Sans** with softened weights (`600` for display/headlines, `500` for titles/labels, `400` for body copy) to deliver a gentle, approachable, modern SaaS reading experience, paired with **JetBrains Mono** (`400`) for commit SHAs, task IDs, agent tokens, SLA timers, and tabular metrics. All numeric KPIs, progress percentages, and timestamps must use `tabular-nums`.

```yaml
typography:
  display-lg:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 36px
    fontWeight: 600
    lineHeight: 44px
    letterSpacing: -0.35px
  display-lg-mobile:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 34px
    letterSpacing: -0.2px
  headline-lg:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 32px
    letterSpacing: -0.2px
  headline-md:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: -0.1px
  title-md:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 15px
    fontWeight: 500
    lineHeight: 22px
    letterSpacing: 0px
  body-md:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  label-lg:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0.1px
  label-sm:
    fontFamily: "Plus Jakarta Sans"
    fontSize: 11px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0.25px
  mono-sm:
    fontFamily: "JetBrains Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
```

## Layout & Spacing

The workspace uses a **Compact Icon+Label Rail + Top Command/Breadcrumb Bar + 12-Column Fluid Content Grid** (`max-w-[1440px]`). A strict `4px` / `8px` spacing scale governs internal component padding (`16px`–`24px`) and section rhythm (`24px`–`32px`).

- **Desktop (`>=1024px`):** Fixed `232px` left navigation rail grouped into 4 operational domains (*工作空间*, *协作与编排*, *治理与质量*, *平台与消息*), paired with a `56px` top project switcher & command bar, and a 2-column split main canvas.
- **Tablet & Mobile (`<1024px`):** Left rail collapses into a drawer trigger in the top bar; 12-column grids stack cleanly to single-column cards.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 32px
  page-margin: 24px
```

## Elevation & Depth

DAEP relies on **Low-Contrast Structural Borders + Tonal Surface Steps** rather than heavy drop shadows or glassmorphism.
- Base workspace sits on `light-surface` (`#FAF8FF`).
- Primary cards and data panels sit on `light-surface-container-lowest` (`#FFFFFF`) with a crisp `1px` `light-outline-variant` (`#C4C5D7`) border.
- Recessed regions, table headers, and secondary metric wells use `light-surface-container-low` (`#F3F2FE`).
- No `backdrop-blur`, no heavy shadows, and no decorative accent stripes (`border-l-4`).

## Shapes

Modern **8px** default corner radius across cards, panels, inputs, and buttons (`10px`–`12px` for larger containers, `6px` for nested controls) creates a sleek, approachable developer-platform feel. Status pills and avatars use `full` (`9999px`).

```yaml
rounded:
  sm: 6px
  DEFAULT: 8px
  md: 10px
  lg: 12px
  xl: 16px
  full: 9999px
```

## Motion & Micro-interaction

Motion is crisp and functional. Interactive state changes (hover, tab switch, filter toggle) resolve in `100ms` so the control plane feels immediate. Drawers and inspection panels enter with a `200ms` decelerating curve. Nothing loops or pulses decoratively.

```yaml
motion:
  state-change:
    duration: 100ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-exit:
    duration: 150ms
    delay: 0ms
    timingFunction: cubic-bezier(0.3, 0, 1, 1)
```

## Voice & Content Strategy

- **Tone:** Direct, factual, engineering-first. State ownership, authorization, and evidence clearly without marketing buzzwords.
- **Language:** Chinese UI labels paired with canonical English engineering terms (`Work Package`, `MCP`, `SLA`, `ACK`, `Commit SHA`, `Gate`).
- **Action Labels:** Always verb-first and outcome-specific (e.g., `发起验收审批`, `授权本地 Agent`, `查看交付证据`), never generic `确定` or `提交`.
- **Numbers & Timestamps:** Tabular numerals (`tabular-nums`) for all counts, SLA countdowns, percentages, and timestamps (`2026-12-03 17:40`).

## Components

Component implementations live as individual HTML sticker sheet files in `components/`. Each file contains the canonical, styled HTML components with `<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Table** → `@components/table.html` — `table-standard`, `table-interactive`, `table-selectable`

## Do's and Don'ts

- **Do** pair every status color with an icon or explicit text label (never color alone).
- **Do** keep `8px`–`12px` modern rounded corners and `1px` structural borders across all cards and controls.
- **Don't** use generic blue-indigo gradients, `backdrop-blur`, `border-l-4` card stripes, or decorative pulsing dots.
- **Don't** use arbitrary hex colors or generic Tailwind classes (`bg-blue-500`, `text-2xl`) outside `tailwind.config.js` tokens.
