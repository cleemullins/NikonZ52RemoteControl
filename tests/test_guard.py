"""python -m unittest discover tests     (no camera needed)"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nikcontrol.server import Guard  # noqa: E402

HERE = {b"host": b"127.0.0.1:50510"}


class WebPagesAreRefused(unittest.TestCase):
    def test_programs(self):
        self.assertTrue(Guard.allowed(HERE))
        self.assertTrue(Guard.allowed({b"host": b"localhost:50510"}))

    def test_a_page_on_another_site(self):
        self.assertFalse(Guard.allowed({**HERE, b"origin": b"https://example.com"}))
        self.assertFalse(Guard.allowed({**HERE, b"origin": b"null"}))
        self.assertFalse(Guard.allowed({**HERE, b"origin": b"http://127.0.0.1.example.com"}))
        self.assertFalse(Guard.allowed({**HERE, b"sec-fetch-site": b"cross-site"}))      # a link or picture on a page

    def test_a_domain_name_that_points_here(self):
        self.assertFalse(Guard.allowed({b"host": b"example.com:50510"}))
        self.assertFalse(Guard.allowed({}))


if __name__ == "__main__":
    unittest.main()
