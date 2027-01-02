import contextlib
import io
import unittest
from unittest import mock

import main


class MainArgsTest(unittest.TestCase):
    def _run(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            main.main(list(argv))
        return out.getvalue()

    def test_dispatches_flags(self):
        with mock.patch.object(main, "run_post") as post, mock.patch.object(main, "run_xsearch") as xsearch:
            self._run("post", "20261207", "--yes")
            self._run("xsearch", "--from-html", "20261207")
        post.assert_called_once_with("20261207", assume_yes=True, restart=False)
        xsearch.assert_called_once_with("20261207", from_html=True)

    def test_date_defaults_to_yesterday(self):
        with mock.patch.object(main, "run_gather") as gather:
            self.assertIn("前日の日付", self._run("gather"))
        self.assertEqual(len(gather.call_args.args[0]), 8)

    def test_six_digit_date_is_normalized_to_eight(self):
        with mock.patch.object(main, "run_merge") as merge:
            self._run("merge", "261216")
        merge.assert_called_once_with("20261216")

    def test_rejects_bad_input(self):
        for argv in ([], ["unknown"], ["gather", "2026-12-07"], ["gather", "--yes"], ["open", "20261207", "extra"],
                     ["gather", "2612161"], ["gather", "26121"], ["gather", "261316"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as ctx:
                self._run(*argv)
            self.assertNotEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
