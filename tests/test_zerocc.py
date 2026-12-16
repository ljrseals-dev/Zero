import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from zerocc import CompileError, Compiler

class ZeroCompilerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_constants_and_source_map(self):
        src = self.write("main.zero", "@const WIDTH = 32 * 5\nmov eax, WIDTH\n")
        out = Compiler(self.root).compile(src)
        self.assertIn("mov eax, 0xa0", out)
        self.assertIn("; zcc: main.zero:2", out)

    def test_macro_parameter_substitution(self):
        src = self.write("main.zero", "@macro SET(reg, value)\nmov $reg, $value\n@end\n@SET(eax, 7)\n")
        out = Compiler(self.root).compile(src)
        self.assertIn("mov eax, 7", out)
        self.assertNotIn("$reg", out)

    def test_include_and_shared_symbols(self):
        self.write("lib/constants.zero", "@const HEIGHT = 12\n")
        src = self.write("main.zero", '@include "lib/constants.zero"\nmov ecx, HEIGHT\n')
        self.assertIn("mov ecx, 0xc", Compiler(self.root).compile(src))

    def test_include_cycle_rejected(self):
        a = self.write("a.zero", '@include "b.zero"\n')
        self.write("b.zero", '@include "a.zero"\n')
        with self.assertRaisesRegex(CompileError, "include cycle"):
            Compiler(self.root).compile(a)

    def test_include_escape_rejected(self):
        src = self.write("main.zero", '@include "../outside.zero"\n')
        with self.assertRaisesRegex(CompileError, "escapes"):
            Compiler(self.root).compile(src)

    def test_unknown_macro_rejected(self):
        src = self.write("main.zero", "@MISSING(1)\n")
        with self.assertRaisesRegex(CompileError, "unknown macro"):
            Compiler(self.root).compile(src)

    def test_bad_integer_expression_rejected(self):
        src = self.write("main.zero", "@const BAD = __import__('os')\nmov eax, BAD\n")
        with self.assertRaisesRegex(CompileError, "unsupported expression"):
            Compiler(self.root).compile(src)

if __name__ == "__main__":
    unittest.main()
