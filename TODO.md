# HorseCam TODO

Camera names are `designator-descriptor-last4serial`, e.g. `3E-Seep&Dig-GTMD`.

- [x] Report generation (Reports tab → Word .docx)
- [ ] Add new camera
  - [ ] Validate the name against the designator-descriptor-serial pattern; warn on a
        duplicate designator or serial
- [ ] Review batches
- [ ] Short camera labels on the map and charts (`3E Seep&Dig`); keep the full name in
      tables and CSVs
- [x] Wrong-card check: compare a new card's photos with each camera's usual scene and
      warn if they don't match the camera picked on import (Scan card now picks the camera)
- [ ] Same check for photos copied by hand into a camera folder (Index photos)
- [x] One-step card flow: insert → confirm camera → copy, verify and check automatically
      (Find horses tab removed; checking resumes by itself; also finds people and other
      animals)
