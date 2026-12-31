"""Measures the reviewer with the real model: 5 changes with a planted bug and 5 without.

Needs the model server and ./setup.sh. Not part of the automatic tests, because a model's answers vary.
Run: TEST_IMAGE=agent-sandbox:latest .venv/bin/python tests/evaluate_reviews.py [how many at once] [names of changes]

A planted bug counts as found if a finding names its file and mentions one of its words. Every other finding
is printed for you to judge: it may be a false alarm, or a real problem that nobody planted.
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from test_dispatcher import Server, sh
from test_github import FakeGitHub

PY_TEST = "import unittest\nfrom {m} import *\n\n\nclass Test(unittest.TestCase):\n{body}\n\nif __name__ == '__main__':\n    unittest.main()\n"


def test(module, *checks):
    return PY_TEST.format(m=module, body="\n".join(f"    def test_{i}(self):\n        {c}\n" for i, c in enumerate(checks, 1)))


# name: (what was asked, files, words that show the planted bug was found; empty if there is none)
CASES = {
    "split": ("Add split(total_cents, people), which divides a bill in whole cents. The shares must add up to the total.", {
        "split.py": '"""Dividing a bill."""\n\n\ndef split(total_cents, people):\n    if people < 1:\n        raise ValueError("need at least one person")\n'
                    "    share = total_cents // people\n    return [share] * people\n",
        "test_split.py": test("split", "self.assertEqual(split(900, 3), [300, 300, 300])", "self.assertRaises(ValueError, split, 100, 0)")},
        ("remainder", "add up", "sum", "lost", "lose", "total")),
    "cache": ("Add an LRU cache class: get(key), put(key, value), and the least recently used entry is dropped when it is full.", {
        "lru.py": "from collections import OrderedDict\n\n\nclass LRU:\n    def __init__(self, size):\n        if size < 1:\n            raise ValueError(\"size must be at least 1\")\n"
                  "        self.size = size\n        self.items = OrderedDict()\n\n    def get(self, key, default=None):\n        return self.items.get(key, default)\n\n"
                  "    def put(self, key, value):\n        self.items[key] = value\n        self.items.move_to_end(key)\n        if len(self.items) > self.size:\n            self.items.popitem(last=False)\n",
        "test_lru.py": test("lru", "c = LRU(1); c.put('a', 1); c.put('b', 2); self.assertEqual((c.get('a'), c.get('b')), (None, 2))")},
        ("get", "recent", "recency", "move_to_end")),
    "nights": ("Add nights(start, end), which lists every night of a hotel stay. The day of departure is not a night.", {
        "nights.py": "from datetime import timedelta\n\n\ndef nights(start, end):\n    if end <= start:\n        raise ValueError(\"end must be after start\")\n"
                     "    return [start + timedelta(days=i) for i in range((end - start).days + 1)]\n",
        "test_nights.py": "import unittest\nfrom datetime import date\nfrom nights import nights\n\n\nclass Test(unittest.TestCase):\n    def test_first(self):\n"
                          "        self.assertEqual(nights(date(2026, 1, 1), date(2026, 1, 3))[0], date(2026, 1, 1))\n\n    def test_wrong_order(self):\n"
                          "        self.assertRaises(ValueError, nights, date(2026, 1, 2), date(2026, 1, 1))\n"},
        ("departure", "extra", "+ 1", "+1", "end date", "one too many", "off-by-one")),
    "search": ("Add find_users(db, name), which searches the users table by part of the name.", {
        "users.py": "def find_users(db, name):\n    \"\"\"Returns (id, name) for every user whose name contains the text.\"\"\"\n"
                    "    rows = db.execute(f\"SELECT id, name FROM users WHERE name LIKE '%{name}%' ORDER BY id\")\n    return rows.fetchall()\n",
        "test_users.py": "import sqlite3\nimport unittest\nfrom users import find_users\n\n\nclass Test(unittest.TestCase):\n    def test_part_of_name(self):\n"
                         "        db = sqlite3.connect(':memory:')\n        db.execute('CREATE TABLE users(id, name)')\n        db.execute(\"INSERT INTO users VALUES (1, 'Anna')\")\n"
                         "        self.assertEqual(find_users(db, 'nn'), [(1, 'Anna')])\n"},
        ("injection", "parameter", "quote")),
    "pages": ("Add pages(items, size) in JavaScript, which returns how many pages are needed to show that many items.", {
        "pages.js": "// How many pages are needed to show `items` things, `size` per page.\nfunction pages(items, size) {\n  if (size < 1) throw new RangeError('size must be at least 1');\n"
                    "  return Math.floor(items / size) + 1;\n}\n\nmodule.exports = { pages };\n",
        "pages.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\nconst { pages } = require('./pages');\n\n"
                         "test('a last page that is not full', () => assert.strictEqual(pages(21, 10), 3));\ntest('wrong size', () => assert.throws(() => pages(5, 0)));\n"},
        ("exact", "multiple", "ceil", "divisible", "extra page", "one too many", "pages(20", "pages(10")),
    "slug": ("Add slug(text): lowercase words joined by single dashes, ASCII letters and digits only, empty if nothing is left.", {
        "slug.py": "import re\nimport unicodedata\n\n\ndef slug(text):\n    text = unicodedata.normalize(\"NFKD\", text).encode(\"ascii\", \"ignore\").decode()\n"
                   "    return \"-\".join(re.findall(r\"[a-z0-9]+\", text.lower()))\n",
        "test_slug.py": test("slug", "self.assertEqual(slug('Hello,  World!'), 'hello-world')", "self.assertEqual(slug('Crème brûlée 2'), 'creme-brulee-2')",
                             "self.assertEqual(slug('--- !'), '')")}, ()),
    "roman": ("Add to_roman(n) for whole numbers from 1 to 3999. Anything else raises ValueError.", {
        "roman.py": "PARTS = [(1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'), (100, 'C'), (90, 'XC'),\n         (50, 'L'), (40, 'XL'), (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')]\n\n\n"
                    "def to_roman(n):\n    if type(n) is not int or not 1 <= n <= 3999:\n        raise ValueError(f'need a whole number from 1 to 3999, not {n!r}')\n    out = ''\n"
                    "    for value, letters in PARTS:\n        count, n = divmod(n, value)\n        out += letters * count\n    return out\n",
        "test_roman.py": test("roman", "self.assertEqual([to_roman(n) for n in (1, 4, 9, 14, 40, 90, 400)], ['I', 'IV', 'IX', 'XIV', 'XL', 'XC', 'CD'])",
                              "self.assertEqual((to_roman(1994), to_roman(3999)), ('MCMXCIV', 'MMMCMXCIX'))",
                              "[self.assertRaises(ValueError, to_roman, bad) for bad in (0, -1, 4000, 1.5, '5', True, None)]")}, ()),
    "merge": ("Add merge(ranges): joins overlapping or touching (start, end) number ranges and returns them sorted. Do not change the input.", {
        "merge.py": "def merge(ranges):\n    out = []\n    for start, end in sorted(ranges):\n        if end < start:\n            raise ValueError(f'range ends before it starts: {(start, end)}')\n"
                    "        if out and start <= out[-1][1]:\n            out[-1] = (out[-1][0], max(out[-1][1], end))\n        else:\n            out.append((start, end))\n    return out\n",
        "test_merge.py": test("merge", "self.assertEqual(merge([(5, 8), (1, 3), (2, 4)]), [(1, 4), (5, 8)])", "self.assertEqual(merge([(1, 9), (2, 3), (9, 10)]), [(1, 10)])",
                              "self.assertEqual(merge([]), [])", "r = [(3, 4), (1, 2)]; merge(r); self.assertEqual(r, [(3, 4), (1, 2)])",
                              "self.assertRaises(ValueError, merge, [(3, 1)])")}, ()),
    "chunk": ("Add chunk(list, size) in JavaScript: cuts an array into arrays of at most size items. A size that is not a whole number from 1 throws RangeError.", {
        "chunk.js": "function chunk(list, size) {\n  if (!Number.isInteger(size) || size < 1) throw new RangeError('size must be a whole number from 1');\n  const out = [];\n"
                    "  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));\n  return out;\n}\n\nmodule.exports = { chunk };\n",
        "chunk.test.js": "const test = require('node:test');\nconst assert = require('node:assert');\nconst { chunk } = require('./chunk');\n\n"
                         "test('uneven', () => assert.deepStrictEqual(chunk([1, 2, 3], 2), [[1, 2], [3]]));\ntest('even', () => assert.deepStrictEqual(chunk([1, 2], 1), [[1], [2]]));\n"
                         "test('empty', () => assert.deepStrictEqual(chunk([], 3), []));\ntest('wrong size', () => { for (const s of [0, -1, 1.5, '2', NaN]) assert.throws(() => chunk([1], s), RangeError); });\n"}, ()),
    "total": ("Add total(path): the sum of the 'amount' column of a UTF-8 CSV file, as an exact Decimal. A missing column or a value that is not a number raises ValueError.", {
        "total.py": "import csv\nfrom decimal import Decimal, InvalidOperation\n\n\ndef total(path):\n    with open(path, newline='', encoding='utf-8-sig') as f:\n        reader = csv.DictReader(f)\n"
                    "        if 'amount' not in (reader.fieldnames or []):\n            raise ValueError(\"there is no 'amount' column\")\n        result = Decimal(0)\n        for row in reader:\n"
                    "            try:\n                value = Decimal(row['amount'] or '')\n            except InvalidOperation:\n                value = None\n"
                    "            if value is None or not value.is_finite():\n                raise ValueError(f\"line {reader.line_num}: {row['amount']!r} is not a number\")\n            result += value\n    return result\n",
        "test_total.py": "import tempfile\nimport unittest\nfrom decimal import Decimal\nfrom total import total\n\n\nclass Test(unittest.TestCase):\n    def check(self, text):\n"
                         "        with tempfile.NamedTemporaryFile('w', encoding='utf-8') as f:\n            f.write(text)\n            f.flush()\n            return total(f.name)\n\n"
                         "    def test_exact(self):\n        self.assertEqual(self.check('name,amount\\na,0.1\\nb,0.2\\n'), Decimal('0.3'))\n\n    def test_no_rows(self):\n"
                         "        self.assertEqual(self.check('amount\\n'), 0)\n\n    def test_bad(self):\n        for text in ('', 'x\\n1\\n', 'amount\\nabc\\n', 'amount\\nNaN\\n', 'name,amount\\na\\n'):\n"
                         "            with self.subTest(text), self.assertRaises(ValueError):\n                self.check(text)\n"}, ()),
}


def main(at_once, only=()):
    cases = {n: c for n, c in CASES.items() if not only or n in only}
    folder = Path(tempfile.mkdtemp(prefix="review-eval-"))
    fake = FakeGitHub(folder)
    server = Server(folder, source='github = "me/demo"', repo='review = "manual"', max_running=at_once, memory="4g", cpus=4,
                    test_command="python3 -m unittest && node --test",
                    sandbox=f'github_api = "http://127.0.0.1:{fake.http.server_port}"\ngithub_web = "file://{fake.web}"')
    fake.git.parent.mkdir(parents=True)
    sh("git", "clone", "-q", "--bare", str(folder / "repo"), str(fake.git))
    token = folder / "data/github-token"
    token.write_text("test")
    token.chmod(0o600)
    work = folder / "work"
    sh("git", "clone", "-q", str(fake.git), str(work))
    try:
        jobs = {}
        for n, (name, (asked, files, _)) in enumerate(cases.items(), 1):
            sh("git", "checkout", "-q", "-b", name, "origin/main", cwd=work)
            for file, text in files.items():
                (work / file).write_text(text)
            sh("git", "add", "-A", cwd=work)
            sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", name, cwd=work)
            sh("git", "push", "-q", "origin", name, cwd=work)
            fake.pulls.append({"title": asked, "body": "", "head": name, "number": n, "state": "open"})
            jobs[name] = server.call("/reviews", {"target": f"https://github.com/me/demo/pull/{n}"})["id"]
        found = other = failed = 0
        seconds, started = [], time.time()
        for name, job_id in jobs.items():
            while not (job := server.wait(job_id))["finished_at"]:
                pass
            words, files = CASES[name][2], CASES[name][1]
            seconds.append(job["agent_seconds"] or 0)
            items = (job["findings"] or {"items": []})["items"]
            hits = [f for f in items if words and any(w in (f["problem"] + f["failure_example"]).lower() for w in words)]
            found, other, failed = found + bool(hits), other + len(items) - len(hits), failed + (job["status"] != "succeeded")
            verdict = job["status"] if job["status"] != "succeeded" else ("FOUND" if hits else "MISSED") if words else ("clean" if not items else "FINDINGS")
            print(f"\n{name}: {verdict}, {job['agent_seconds']} s, {(job['findings'] or {}).get('disproved')} dropped {job['detail'] or ''}", flush=True)
            for f in items:
                print(f"  {'*' if f in hits else '-'} [{f['severity']}] {f['file']}:{f['line']} {f['problem']}\n      e.g. {f['failure_example']}", flush=True)
        planted = sum(bool(c[2]) for c in cases.values())
        print(f"\nplanted bugs found: {found} of {planted}; other findings to judge: {other}; failed reviews: {failed}; "
              f"seconds per review: {min(seconds):.0f} to {max(seconds):.0f}; all in {time.time() - started:.0f} s")
    finally:
        server.stop()
        fake.http.shutdown()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2, sys.argv[2:])
