import os
import subprocess
import sys
import tempfile
import unittest

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "env_hosts.py")
SECRET = "s3cretPW"


class EnvHosts(unittest.TestCase):
    def run_on(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write(text)
        try:
            out = subprocess.run([sys.executable, HELPER, f.name], capture_output=True, text=True)
        finally:
            os.unlink(f.name)
        return out

    def test_quoted_url_shows_host_and_never_the_password(self):
        out = self.run_on(f"DB_URL='db+driver://admin:{SECRET}@db.example.com:4406/app_users'\n")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("DB_URL db+driver db.example.com 4406 /app_users", out.stdout)
        self.assertNotIn(SECRET, out.stdout + out.stderr)
        self.assertNotIn("admin", out.stdout + out.stderr)

    def test_unparsable_value_prints_nothing_of_it(self):
        for value in [f"'{SECRET}://x", f"{SECRET}", f"\"//{SECRET}@\"", f"db://:{SECRET}@/db?password={SECRET}"]:
            with self.subTest(value=value):
                out = self.run_on(f"X_URL={value}\n")
                self.assertNotIn(SECRET, out.stdout + out.stderr)

    def test_query_string_is_dropped(self):
        out = self.run_on(f"STORAGE_URL=https://storage.example.com/c?token={SECRET}\n")
        self.assertIn("STORAGE_URL https storage.example.com", out.stdout)
        self.assertNotIn(SECRET, out.stdout + out.stderr)

    def test_lines_checked_count(self):
        out = self.run_on("A=1\nB_URL=https://h.example.org/p\n# c\nexport C_URL=\"http://u:p@h2:9100\"\n")
        self.assertIn("B_URL https h.example.org", out.stdout)
        self.assertIn("C_URL http h2 9100", out.stdout)
        self.assertNotIn("u:p", out.stdout)


if __name__ == "__main__":
    unittest.main()
