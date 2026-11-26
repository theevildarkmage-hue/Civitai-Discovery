# Optional apps

Import public contracts and SDK only. Do not import other modules or core and shell implementation files. Independent packages must use the same SDK as official packages.

Choose shared artwork presentation through typed SDK blocks. Do not duplicate artwork, media, reaction or following UI within a module. New capabilities must respect `docs/CORE_MODULE_BOUNDARIES.md`.

For an official app, ship and test a standalone package through the same App Manager used by independent authors. When a legacy behavior needs account or storage access, extend a public SDK capability with a regression test before using it from the module. Add the legacy source, replacement test and disposition to the phase parity matrix.
