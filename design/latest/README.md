# DAEP — Latest UI Design

This directory is the canonical home for the latest DAEP interface design package.

## Package overview

The supplied Stitch package contains 19 HTML screen drafts and one visual reference screenshot, plus the design-system specification.

| Area | Screen draft |
|---|---|
| Project workspace | `daep_project_overview` |
| Work execution | `daep_work_kanban`, `daep_workbench`, `daep_work_package_1`, `daep_work_package_2` |
| Agent collaboration | `daep_agent_collaboration`, `daep_agent` |
| Governance & quality | `daep_governance`, `daep_exceptions_inbox` |
| Portfolio & dependencies | `daep_portfolio`, `daep_dependencies` |
| Administration | `daep_users` |
| Additional screens | `daep_1`, `daep_2`, `daep_3`, `daep_4`, `daep_5`, `daep_6` |
| Authentication | `daep_sign_in` |

## Design-system baseline

See [DAEP Control Plane Design System](./daep_control_plane_design_system.md) for the palette, typography, spacing, responsive layout, elevation, shapes, motion, and content principles.

## Source package status

The initial repository commits establish this directory and check in the design-system specification. The original package's 19 screen-level HTML files and visual screenshot are inventoried above but have **not yet been imported**. They must be added as source assets without changing their markup in a follow-up asset-import commit.

## Usage and maintenance

- Treat this directory as the source of truth for the latest proposed UI design, separate from production application code.
- Keep each screen in its own folder and retain the original screen identifier.
- Do not overwrite production frontend files when updating design drafts.
- When a design is superseded, move it to a dated archive directory rather than silently replacing the current baseline.
- Record the source tool, import date, and any intentional modifications in this README.
