#!/usr/bin/env python3
"""ZCC: a deterministic, offline source compiler for Zero's UASM runtime."""
from __future__ import annotations

import argparse
import ast
import operator
import re
import sys
from dataclasses import dataclass
from pathlib import Path

VERSION = "0.1.0"
MAX_INCLUDE_DEPTH = 32
MAX_MACRO_DEPTH = 32

class CompileError(Exception):
    pass

@dataclass(frozen=True)
class SourceLine:
    text: str
    path: Path
    number: int

_BINOPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.LShift: operator.lshift, ast.RShift: operator.rshift,
    ast.BitOr: operator.or_, ast.BitAnd: operator.and_, ast.BitXor: operator.xor,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Invert: operator.invert}

def integer_expression(source: str, where: str) -> int:
    try:
        node = ast.parse(source, mode="eval").body
    except SyntaxError as exc:
        raise CompileError(f"{where}: invalid integer expression: {source}") from exc
    def visit(n: ast.AST) -> int:
        if isinstance(n, ast.Constant) and type(n.value) is int:
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _BINOPS:
            left, right = visit(n.left), visit(n.right)
            if isinstance(n.op, (ast.FloorDiv, ast.Mod)) and right == 0:
                raise CompileError(f"{where}: division by zero in constant expression")
            return _BINOPS[type(n.op)](left, right)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UNARY:
            return _UNARY[type(n.op)](visit(n.operand))
        raise CompileError(f"{where}: unsupported expression; only integer literals and + - * // % << >> & | ^ are allowed")
    try:
        value = visit(node)
    except (OverflowError, ValueError) as exc:
        raise CompileError(f"{where}: invalid integer expression") from exc
    if not -(1 << 63) <= value < (1 << 64):
        raise CompileError(f"{where}: constant is outside the supported 64-bit range")
    return value

class Compiler:
    def __init__(self, root: Path, emit_map: bool = True):
        self.root = root.resolve()
        self.emit_map = emit_map
        self.constants: dict[str, int] = {}
        self.macros: dict[str, tuple[tuple[str, ...], tuple[SourceLine, ...]]] = {}
        self.include_stack: list[Path] = []

    def error(self, line: SourceLine, message: str) -> CompileError:
        return CompileError(f"{line.path}:{line.number}: {message}")

    def resolve(self, parent: Path, name: str, line: SourceLine) -> Path:
        candidate = (parent / name).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise self.error(line, "include escapes the project root") from exc
        if not candidate.is_file():
            raise self.error(line, f"included file not found: {name}")
        return candidate

    @staticmethod
    def split_args(raw: str) -> list[str]:
        args, current, depth, quote = [], [], 0, None
        for char in raw:
            if quote:
                current.append(char)
                if char == quote:
                    quote = None
            elif char in "'\"":
                quote = char
                current.append(char)
            elif char == "(":
                depth += 1
                current.append(char)
            elif char == ")":
                depth -= 1
                current.append(char)
            elif char == "," and depth == 0:
                args.append("".join(current).strip())
                current = []
            else:
                current.append(char)
        if current or raw.strip():
            args.append("".join(current).strip())
        return args

    def load(self, path: Path, depth: int = 0) -> list[SourceLine]:
        if depth >= MAX_INCLUDE_DEPTH:
            raise CompileError(f"{path}: include nesting exceeds {MAX_INCLUDE_DEPTH}")
        path = path.resolve()
        if path in self.include_stack:
            chain = " -> ".join(str(p) for p in self.include_stack + [path])
            raise CompileError(f"include cycle: {chain}")
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise CompileError(f"{path}: source is outside project root {self.root}") from exc
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as exc:
            raise CompileError(f"{path}: cannot read UTF-8 source: {exc}") from exc
        self.include_stack.append(path)
        output: list[SourceLine] = []
        i = 0
        while i < len(lines):
            line = SourceLine(lines[i], path, i + 1)
            stripped = line.text.strip()
            inc = re.fullmatch(r'@include\s+"([^"\n]+)"\s*', stripped)
            if inc:
                output.extend(self.load(self.resolve(path.parent, inc.group(1), line), depth + 1))
                i += 1
                continue
            const = re.fullmatch(r"@const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)", stripped)
            if const:
                name, expr = const.groups()
                if name in self.constants:
                    raise self.error(line, f"constant already defined: {name}")
                self.constants[name] = integer_expression(expr, f"{path}:{i + 1}")
                i += 1
                continue
            macro = re.fullmatch(r"@macro\s+([A-Za-z_][A-Za-z0-9_]*)\(([^)]*)\)\s*", stripped)
            if macro:
                name = macro.group(1)
                params = tuple(p.strip() for p in self.split_args(macro.group(2)) if p.strip())
                if len(set(params)) != len(params) or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p) for p in params):
                    raise self.error(line, "macro parameters must be unique identifiers")
                if name in self.macros:
                    raise self.error(line, f"macro already defined: {name}")
                body: list[SourceLine] = []
                i += 1
                while i < len(lines) and lines[i].strip() != "@end":
                    body.append(SourceLine(lines[i], path, i + 1))
                    i += 1
                if i == len(lines):
                    raise self.error(line, f"macro {name} is missing @end")
                self.macros[name] = (params, tuple(body))
                i += 1
                continue
            if stripped == "@end":
                raise self.error(line, "unexpected @end")
            output.append(line)
            i += 1
        self.include_stack.pop()
        return output

    def expand(self, lines: list[SourceLine], depth: int = 0) -> list[SourceLine]:
        if depth >= MAX_MACRO_DEPTH:
            raise CompileError(f"macro expansion exceeds {MAX_MACRO_DEPTH} levels")
        result: list[SourceLine] = []
        for line in lines:
            stripped = line.text.strip()
            call = re.fullmatch(r"@([A-Za-z_][A-Za-z0-9_]*)\((.*)\)\s*", stripped)
            if call:
                name, raw = call.groups()
                if name not in self.macros:
                    raise self.error(line, f"unknown macro: {name}")
                params, body = self.macros[name]
                args = self.split_args(raw)
                if len(args) != len(params):
                    raise self.error(line, f"macro {name} expects {len(params)} arguments, got {len(args)}")
                expanded = []
                for item in body:
                    text = item.text
                    for param, value in zip(params, args):
                        text = re.sub(r"\$" + re.escape(param) + r"\b", lambda _m, v=value: v, text)
                    expanded.append(SourceLine(text, line.path, line.number))
                result.extend(self.expand(expanded, depth + 1))
                continue
            if stripped.startswith("@"):
                raise self.error(line, "unknown compiler directive or malformed macro invocation")
            result.append(line)
        return result

    def substitute_constants(self, text: str, line: SourceLine) -> str:
        code, sep, comment = text.partition(";")
        pattern = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
        def replace(match: re.Match[str]) -> str:
            name = match.group(0)
            if name not in self.constants:
                return name
            value = self.constants[name]
            return str(value) if value < 0 else hex(value)
        parts = re.split(r'("[^"\\]*(?:\\.[^"\\]*)*"|\'[^\'\\]*(?:\\.[^\'\\]*)*\')', code)
        for idx in range(0, len(parts), 2):
            parts[idx] = pattern.sub(replace, parts[idx])
        return "".join(parts) + (sep + comment if sep else "")

    def compile(self, source: Path) -> str:
        loaded = self.load(source)
        expanded = self.expand(loaded)
        output = ["; Generated by ZCC " + VERSION + " — do not edit generated output."]
        for line in expanded:
            converted = self.substitute_constants(line.text, line)
            if self.emit_map and converted.strip() and not converted.lstrip().startswith(";"):
                output.append(f"; zcc: {line.path.relative_to(self.root)}:{line.number}")
            output.append(converted)
        return "\n".join(output).rstrip() + "\n"

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile Zero .zero source into runtime UASM")
    parser.add_argument("source", type=Path, help="input .zero source file")
    parser.add_argument("-o", "--output", type=Path, help="output .uasm file (default: source with .uasm suffix)")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="project root; includes may not escape it")
    parser.add_argument("--no-map", action="store_true", help="omit generated source-map comments")
    parser.add_argument("--version", action="version", version=f"zcc {VERSION}")
    args = parser.parse_args(argv)
    try:
        compiler = Compiler(args.root, emit_map=not args.no_map)
        output = compiler.compile(args.source)
        destination = args.output or args.source.with_suffix(".uasm")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(output, encoding="utf-8", newline="\n")
        print(f"zcc: {args.source} -> {destination} ({len(output.splitlines())} lines)")
        return 0
    except CompileError as exc:
        print(f"zcc: error: {exc}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
