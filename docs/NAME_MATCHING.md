# Name observations and reversible matching hypotheses

## Scope

This document describes the **implemented** independent experiment. It is not a reconstruction of Matchware, a clinical matching algorithm, or a claim that culturally specific naming conventions have been learned. No ethnicity, language, religion, gender, or origin inference is performed.

Synthetic fixture strings are invented examples, not identity claims. Common given-name words in the generator are ordinary inputs, not an asserted nickname equivalence table. No third-party nickname or transliteration table is bundled.

## Implemented now

- `Person` preserves the declared name strings. `NameObservation` has FHIR HumanName/core-use-shaped `text`, `given`, `family`, `use`, `period_start`, `period_end`, `observed_at` and required `provenance`. Name history is persisted in `person_name_observation`; database triggers prohibit in-place rewriting.
- `normalize()` derives additional Unicode comparison keys. NFC/casefold and NFKD accent-stripped keys never replace the observed strings. CJK, Cyrillic, Korean, accented Latin and other Unicode code points remain present in normalized keys.
- Generic contiguous token partitions and explicitly enabled given/family order interpretations coexist as `NameParse` alternatives. Alternatives retain provenance and reversible parse metadata.
- `pass5_name_token_hypothesis` proposes candidates for reversible token-key matches. The pair keeps every applicable pass label. It is a blocking proposal, not an identity conclusion.
- Comparison preserves independent given/family agreements or disagreements and emits a separately designated weak `name_order` or `name_alternative` hypothesis when supported. The extra hypothesis cannot manufacture automatic execution; there is no automatic execution adapter.
- Exact configured suffix and transliteration alternatives exist via `MatchConfig`. A configured alternative is an explicit weak hypothesis, not unconditional suffix stripping or claimed transliteration equivalence. Both source and configured histories remain available.
- The optional NYSIIS-inspired partial surname agreement additionally requires identical given names and ASCII name keys; non-Latin names cannot be promoted to surname agreement through that code.
- Mutable nickname tables must pass `validate_table()` with nonblank version, provenance, SPDX license, coverage and known false-link failure modes. Blank or NOASSERTION licensing is rejected rather than guessed.
- The generator has separate shape strata for Unicode form compatibility, token boundaries, order hypotheses, alias-history labels, unrelated near-name controls, and distinct shared-token controls. The shape metrics use intentionally generated identity truth, not cultural inference.
- `calibrate_representative()` implements a separate `m`-from-labeled positives and `u`-from-generated representative non-matches helper with per-field smoothing and deterministic group-broad sampling. Its additive-comparison rows must not be confused with scored results. See limitations below for integration status.

## Deliberately incomplete or deferred

- **The headline baseline uses the original fully labeled smoothed EM on generated pairwise labels.** Representative non-match u estimation exists but does not yet alter that baseline fitting path; production use requires representative population samples and reviewed identity labels.
- No independent gold alias pairs resolve an arbitrary `Elizabeth`/`Liz` observation. Current preservation is not automatic nickname linkage. Additional alias-history observations are durable and generate parse keys but need explicit source review and licensed table lookup before score equivalence.
- Given/family labels, particles, transliteration alternatives and suffix treatment can be wrong. Token partitions are combinatorial; one small scoring contribution is not a distinct comparison field with an independent probability estimate.
- Repeated generation copies make the strata shape tests, not prevalence estimates or population coverage claims. Alias, multilingual and distinctive-name examples remain specifically limited to listed test cases.
- Blank-string name provenance is rejected by data validation, but provenance is only as meaningful as its submitting source. Generic `synthetic:<source>` provenance does not establish historical chronology or authenticity.
- Short protected identifiers do not generate full-coverage global blocks; adding such a pass needs bounded blocks and a written policy. Do not equate a scoped token with an external/global protected identity. Placeholder, partial, malformed, and other non-scoring identifiers are omitted from the exact identifier block. See `docs/IDENTIFIER_SAFEGUARDS.md`.
- Full-cluster whole-composition rescoring is not implemented. Merges after any previous edge or involving a non-singleton require a future explicit fresh whole-cluster review/algorithm, not an incremental candidate pair score.
- A genuinely multilingual, code-point-safe, frequency-aware comparator remains future work. A small table of documented, license-cleared, source-observed alternatives can be explored later; it cannot be silently downloaded and assumed redistributable.
- A future optional MIT-licensed Splink comparison may be useful, but no Splink-derived pipeline or equivalence claim is implemented.
- Clinical deployment needs a representative evaluation, false-link-first threshold review, reviewer UX, audit/privacy controls, explicit non-Latin test sets, and a policy for downstream unlink relationship recovery. None is established by this branch.
