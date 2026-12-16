#!/usr/bin/env python3
"""End-to-end smoke test: .zero -> ZCC -> NASM boot sector -> QEMU -> COM1."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile


ROOT = pathlib.Path(__file__).resolve().parents[2]
ZCC = ROOT / "tools" / "zerocc.py"

# A real BIOS boot sector is required: 16-bit entry at 0x7c00 and 0xaa55
# signature. This verifies the ZCC/NASM/QEMU path, not src/uasm.asm.
ZERO_SRC = """; minimal BIOS boot sector: write 'Z' to COM1 then halt
bits 16
org 0x7c00
@const COM1 = 0x3f8
start:
    mov dx, COM1
    mov al, 'Z'
    out dx, al
halt:
    hlt
    jmp halt
times 510-($-$$) db 0
dw 0xaa55
"""


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        print(
            f"FAIL: {' '.join(map(str, cmd))}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            file=sys.stderr,
        )
        raise RuntimeError(f"command failed with exit code {result.returncode}")
    return result


def main() -> int:
    for tool in ("nasm", "qemu-system-x86_64"):
        if not shutil.which(tool):
            print(f"SKIP: {tool} not installed", file=sys.stderr)
            return 2

    if not ZCC.is_file():
        print(f"FAIL: ZCC compiler not found: {ZCC}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="zero-e2e-") as temp_dir:
        tmp = pathlib.Path(temp_dir)
        source = tmp / "prog.zero"
        assembly = tmp / "prog.asm"
        binary = tmp / "prog.bin"
        serial_log = tmp / "serial.log"
        source.write_text(ZERO_SRC, encoding="utf-8")

        try:
            # 1. Compile using the repository's actual ZCC entry point.
            run([
                sys.executable, str(ZCC), str(source),
                "-o", str(assembly), "--root", str(ROOT),
            ])

            # 2. Assemble a BIOS-bootable 512-byte image.
            run(["nasm", "-f", "bin", str(assembly), "-o", str(binary)])
            image = binary.read_bytes()
            if len(image) != 512 or image[510:512] != b"\x55\xaa":
                print(
                    f"FAIL: invalid boot sector (size={len(image)}, "
                    f"signature={image[510:512].hex()})",
                    file=sys.stderr,
                )
                return 1

            # 3. Boot it and capture the COM1 output. HLT intentionally keeps
            # the guest running; terminate QEMU after a bounded observation.
            command = [
                "qemu-system-x86_64",
                "-drive", f"format=raw,file={binary}",
                "-boot", "order=c",
                "-serial", f"file:{serial_log}",
                "-display", "none",
                "-monitor", "none",
                "-no-reboot",
                "-no-shutdown",
                "-m", "32M",
            ]
            process = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            finally:
                if process.stderr:
                    process.stderr.close()

            # 4. Assert observable guest behavior, not merely successful assembly.
            output = serial_log.read_text(encoding="utf-8", errors="replace") if serial_log.exists() else ""
            if "Z" not in output:
                print(f"FAIL: expected 'Z' on COM1, got {output!r}", file=sys.stderr)
                return 1

        except (OSError, RuntimeError) as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1

    print("PASS: .zero -> ZCC -> NASM -> QEMU -> COM1 'Z'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
