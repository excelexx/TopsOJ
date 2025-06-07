# Design System Overview

This project standardizes its user interface using **Bootstrap&nbsp;5**. The framework provides responsive components and utility classes, allowing us to simplify templates and remove custom styling.

## Color Palette
- `--bs-primary`: `#0d6efd`
- `--bs-secondary`: `#6c757d`
- `--bs-success`: `#198754`
- `--bs-info`: `#0dcaf0`
- `--bs-warning`: `#ffc107`
- `--bs-danger`: `#dc3545`
- `--bs-light`: `#f8f9fa`
- `--bs-dark`: `#212529`

These variables come from Bootstrap and are used throughout the site for a consistent appearance.

## Spacing and Typography
Bootstrap's spacing utilities (`.m-*`, `.p-*`, etc.) are used in place of inline margin or padding values. The default font stack is inherited from Bootstrap and provides good cross‑platform typography.

## Component Usage
Template code should prefer Bootstrap components instead of bespoke CSS. For example, dropdown menus now rely on the built‑in `.dropdown-menu` class instead of custom JavaScript and styles.

Custom styles in `src/assets/css/style.css` will gradually be reduced as templates are refactored to leverage Bootstrap classes.

## Color Modes
Dark mode uses Bootstrap's `data-bs-theme="dark"` attribute. The toggle in `nav.js` applies this attribute to the `<body>` element while preserving the legacy `.dark` class for existing styles.
