# reference/

A frozen copy of the approved test template (`qatf-promo/out/test-clip/template-src/`).
It is never edited and never compiled (it imports `@remotion/google-fonts`, which this
project does not depend on). The live code under `src/` is ported from it.

`promo/` is the visual reference for the episode promo template: the five source files
of the owner's hand-made promo, copied from the episode's own Remotion project. They are
never built. They import modules of that project which do not exist here (such as
`../episode/Footage`) and `@remotion/google-fonts`.
