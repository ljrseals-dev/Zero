# UASM output contract (ZCC 0.1)

ZCC 0.1 emits source text for the Zero runtime's micro-assembler, with compiler
directives resolved before emission:

- `@const NAME = integer-expression`: compile-time integer constant.
- `@include "relative/path.zero"`: project-root-confined source inclusion.
- `@macro NAME(params)` ... `@end`: compile-time macro expansion.
- Macro parameters use `$parameter` and macro calls use `@NAME(arguments)`.
- Source-map comments are emitted as `; zcc: path:line`; use `--no-map` to
  omit them.

The current runtime mnemonic table includes the following families (the runtime
implementation remains authoritative): `mov`, `movzx`, `movsxd`, `lea`,
`push`, `pop`, `add`, `or`, `and`, `sub`, `xor`, `cmp`, `test`,
`imul`, `inc`, `dec`, `not`, `neg`, `div`, `idiv`, `shl`, `shr`,
`sar`, `jmp`, `call`, conditional jumps, `ret`, `nop`, `pause`,
`cdq`, `cqo`, `ud2`, `int`, and `exit`.

## Scope boundary

The NASM/QEMU smoke test in `tests/e2e/test_pipeline.py` deliberately uses a
small 16-bit BIOS boot sector so it can demonstrate observable execution through
NASM and QEMU. Its directives (`bits`, `org`, `times`, and `dw`) are NASM
boot-image syntax, not a claim that the in-kernel UASM parser accepts those
directives. That test does **not** exercise `src/uasm.asm`.

A separate runtime integration test must feed generated instruction text to
Zero's actual `uasm.asm` implementation and verify its emitted machine code
before claiming the runtime path is proven. Unsupported directives, instructions,
operand forms, or local-label syntax remain outside the ZCC 0.1 promise until
verified against that implementation.
