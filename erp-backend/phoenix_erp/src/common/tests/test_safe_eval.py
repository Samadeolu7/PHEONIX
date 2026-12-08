import unittest
from decimal import Decimal

from common.safe_eval import SafeEvalError, safe_eval


class SafeEvalTests(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(safe_eval("1 + 2 * 3"), 7)
        self.assertEqual(safe_eval("(1 + 2) * 3"), 9)
        self.assertEqual(safe_eval("7 // 2"), 3)
        self.assertEqual(safe_eval("7 % 4"), 3)
        self.assertEqual(safe_eval("2 ** 10"), 1024)
        self.assertEqual(safe_eval("-3 + +5"), 2)
        self.assertEqual(safe_eval("10 / 4"), 2.5)

    def test_decimal(self):
        r = safe_eval("a * 1.1", {"a": Decimal("100")})
        self.assertIsInstance(r, Decimal)
        self.assertEqual(r, Decimal("110.0"))
        self.assertEqual(safe_eval("a + b", {"a": "0.1", "b": "0.2"}), Decimal("0.3"))
        self.assertEqual(safe_eval("a + 1", {"a": "2"}), Decimal("3"))

    def test_dotted_variables(self):
        v = {"form": {"amount": 100}, "item": {"line": {"qty": 3}}}
        self.assertEqual(safe_eval("form.amount * item.line.qty", v), 300)

    def test_comparisons_and_bool(self):
        v = {"a": 5, "b": "x"}
        self.assertTrue(safe_eval("a > 3 and b == 'x'", v))
        self.assertFalse(safe_eval("a > 3 and b != 'x'", v))
        self.assertTrue(safe_eval("a < 3 or a >= 5", v))
        self.assertTrue(safe_eval("not (a == 4)", v))
        self.assertTrue(safe_eval("1 < a <= 5", v))
        self.assertTrue(safe_eval("a == '5'", {"a": "5"}))

    def test_missing(self):
        self.assertEqual(safe_eval("x + 1", {}, missing=0), 1)
        self.assertEqual(safe_eval("a.b.c + 2", {"a": {"b": 1}}, missing=0), 2)
        with self.assertRaises(SafeEvalError):
            safe_eval("x + 1", {})

    def test_rejected(self):
        for expr in [
            "().__class__",
            "__import__('os')",
            "[c for c in ()]",
            "lambda: 1",
            "open('x')",
            "a.__class__",
            "9**9**9",
            "1/0",
            "1 % 0",
            "a[0]",
            "'a' * 3",
            "x" * 1001,
        ]:
            with self.assertRaises(SafeEvalError, msg=expr):
                safe_eval(expr, {"a": {"b": 1}})

    def test_string_variable_is_data(self):
        with self.assertRaises(SafeEvalError):
            safe_eval("x * 2", {"x": "__import__('os').system('id')"})

    def test_non_dict_intermediate(self):
        with self.assertRaises(SafeEvalError):
            safe_eval("a.b", {"a": 5})


if __name__ == "__main__":
    unittest.main()
