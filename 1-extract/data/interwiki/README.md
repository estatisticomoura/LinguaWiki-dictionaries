# Optional pinned MediaWiki interwiki metadata

These JSON tables are the public interwiki namespace/link metadata cached by
the stage 7 Wikitextprocessor runs for the Polish and English editions (the Czech one follows the Polish one)
(December 2026). They contain only prefix/URL/boolean metadata, not
dictionary definitions or morphology. They are included so the stage 8
offline parser can reproduce the tested environment with no live API call.
Each file is optional; an empty map is permitted but may change expansion
of interwiki links. The prepared-run manifest hashes the canonical data
actually used. No live Wikidata lookup is permitted by the offline runner;
unavailable values are reported in page diagnostics.
