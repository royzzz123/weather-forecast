# ds/ — designs.here components

> **Not included in this repository.** The component folders are licensed by designs.here for use
> in projects, not for redistribution, so they are git-ignored. To build the dashboard, copy each
> free design listed in `index.js` from https://designs.here/designs/<name>/ (React + CSS tab) into
> `web/src/ds/<name>/<name>.jsx` and `<name>.css`, then apply the one local change noted below.

Each folder is a free design from https://designs.here, copied as published (React + CSS).
Licence: use in own and client projects is allowed; redistributing the pieces themselves is not
(https://designs.here/licence/).

Rules for this folder:
- Do not restyle. Theme through the `--dh-*` variables in `../tokens.css` only.
- App code imports from `ds/index.js`, never from a component file directly, so a
  component can be swapped or upgraded in one place.

Local changes (kept minimal and marked in code with `wxp:`):
- prompt-box: the attach button renders only when `onAttach` is passed, and the
  "Deep research" chip only when `research` is true (default true, as upstream).

Pro designs (dashboard sidebar, data table, AI chat) are not used; their roles are
built from the free pieces: side-nav, tabs, segmented-control, select, prompt-box,
ai-orb, notice, accordion.
