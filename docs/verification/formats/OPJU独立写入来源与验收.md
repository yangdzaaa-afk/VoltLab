# Independent OPJU candidate — source and acceptance

## Scope and provenance

The writer is independently implemented for a finite inventory of VoltLab-owned, synthetic OPJU carriers. It does **not** decompile, patch, copy, bundle, install, or invoke OriginLab code or any COM server. Carriers were generated with the existing VoltLab API on the authorized developer machine using synthetic, non-research data and VoltLab's own fixed ProjectEvents script. The stand-alone backend requires only Python and NumPy. Native graph rendering and subsequent editing require Origin on the *recipient* computer, not the instrument computer that produces the project.

The public file-format reference used during implementation is:

- [quantized, documentation of the Origin project file format](https://github.com/pquarterman17/quantized/blob/956528d3ee9ecf23750f44db927a49a075b88208/docs/origin_project_format.md), §2.2/3.5, and its public reader's file-size/record notes. Project license: Apache-2.0 at that commit.

This backend is original implementation and uses documented data-format facts (RLE blocks, column-data framing, literal/repeat float representation, UTF-8 text cells, Fletcher sums and file length). It neither imports the upstream package nor includes copied source from it. File-format evidence was checked against our own synthetic carriers. Keep this attribution with the implementation. The upstream reader is not represented as an OPJU writer or a guarantee of compatibility.

## Approved carrier policy

A manifest contains only carrier SHA256, byte count, container build and ordered worksheet roles. Each manifest and OPJU file is independently pinned in source. A catalog candidate is not approved until the *generated output*, not only the source carrier, is validated independently in an authorized Origin session: all worksheet values, roles, captions, gap handling, first-open graph, native bound data and visual properties. A generated output can be reopened/edited without its source carrier being present. Unknown schema, unknown container build, stale/wrong manifest, altered carrier bytes, incompatible column types or invalid/budget-exceeding input fail before publication; they are not silently exported as incomplete or differently formatted projects.

For existing product route support, use the exact ordered role key rather than a technique name. One single-curve carrier was verified with CP, CV and i-t output. Distinct EIS, Tafel and Cdl schemas and a four-LSV ragged/missing/Unicode case were verified separately. The latter retained native chart binding and editable styling after save/reopen. Separate event-family carriers and typed donors were also verified for multi-column legends (8, 9, 15, 21 lines), Tafel/Cdl associated source+fit dual windows, and a frozen i-t stage with independent raw/result data. Dynamic schema changes are bounded by the validated source/donor column grammar, associated X/Y roles, event and partial record markers, group and cell budgets; unsupported layouts reject rather than omit data. Only builds 4.3835/4.3836 with the observed fixed file header and numeric/text storage subset are accepted.

## Verification and budget

For a generated file the independent Python validator checks complete dataset/property inventory and bindings, exact label/comment and worksheet extents, type/role, UTF-8 data, file and record lengths, checksums, and every numeric value bit-for-bit (including signed zero and the explicit Origin missing sentinel). Native oracle acceptance is separate. The codec cannot claim to validate arbitrary Origin projects or unsupported data layouts.

Standalone writer budget: up to 1,000,000 points in a column, 8,000,000 allocated workbook cells total, and a 96 MiB output. Explicit refusal preserves the VLT/CSV and other format options. This is a safety and memory boundary, not a truncation limit. On the Windows developer PC, a single-curve synthetic benchmark with two plot-only missing values and signed raw data generated and independently decoded 100,000 points per plot (600,169 workbook cells, 6,015,403 bytes) in 0.617 s at 65.7 MB peak process RSS; 1,000,000 points per plot (6,000,169 cells, 59,915,801 bytes) in 6.205 s at 277.3 MB peak RSS. This is a pure Python performance result, not proof of opening a million-point OPJU in Origin.

The complete formal 4-LSV target generated without COM has SHA256 719e35651f657126cf3eee19b8e5923dc2905e0570930f323e0b16d946dcf7a2 and 2,725 workbook values, independently read back in OrgLab1040 and reopened as four editable Origin 2027 curves.
