import contextlib
import io
import json
import sys
import unittest
from unittest.mock import patch
import exercise


class Drills(unittest.TestCase):
    def test_load_resumes_after_saturation(self):
        clock = [0.0]
        def advance(delay):
            clock[0] += delay

        with patch.object(exercise.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(exercise.time, "sleep", side_effect=advance), \
             patch.object(exercise.concurrent.futures, "ThreadPoolExecutor") as pool, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            submit = pool.return_value.__enter__.return_value.submit
            submit.return_value.done.side_effect = lambda: clock[0] >= 1.0
            submit.return_value.result.return_value = (True, 1)
            with self.assertRaises(SystemExit):
                exercise.load("local", 2, 10)
            self.assertEqual(submit.call_count, 18)
            self.assertAlmostEqual(clock[0], 1.9)
            report = json.loads(output.getvalue())
            self.assertEqual((report["skipped_busy"], report["skipped_late"]), (2, 0))

    def test_late_wakeup_is_counted_separately(self):
        clock = [0.0]
        def advance(delay):
            clock[0] += delay or (0.15 if not clock[0] else 0)

        with patch.object(exercise.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(exercise.time, "sleep", side_effect=advance), \
             patch.object(exercise.concurrent.futures, "ThreadPoolExecutor") as pool:
            submit = pool.return_value.__enter__.return_value.submit
            submit.return_value.done.return_value = True
            submit.return_value.result.return_value = (True, 1)
            report = exercise.measure_load("local", 1, 10)
            self.assertEqual((report["sent"], report["skipped_busy"], report["skipped_late"]), (9, 0, 1))

    def test_local_http_avoids_opener_and_rejects_redirect(self):
        with patch.object(exercise.urllib.request, "build_opener") as opener, \
             patch.object(exercise.http.client, "HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"status":"ok"}'
            self.assertTrue(exercise.request("http://127.0.0.1:8081")[0])
            response.status = 302
            self.assertFalse(exercise.request("http://127.0.0.1:8081")[0])
            opener.assert_not_called()
            self.assertEqual(connection.return_value.close.call_count, 2)

    def test_approval_guard_precedes_aws(self):
        for args in (["recover", "--env", "dev"], ["load", "--env", "prod"],
                     ["scale", "--env", "dev", "--approve", "load-dev"],
                     ["load", "--rps", "11"]):
            with patch.object(sys, "argv", ["exercise", *args]), patch.object(exercise, "deployment") as deployment:
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    exercise.main()
                deployment.assert_not_called()

    def test_requires_replacement(self):
        before = {"a", "b"}
        self.assertFalse(exercise.recovered(before, {"a", "b", "c"}, "a", 3))
        self.assertFalse(exercise.recovered(before, {"b"}, "a", 2))
        self.assertFalse(exercise.recovered(before, {"b", "c"}, "a", 1))
        self.assertTrue(exercise.recovered(before, {"b", "c"}, "a", 2))

    def simulate(self, mode, minimum=2):
        def state(ids):
            return ({"DesiredCapacity": len(ids), "MinSize": minimum, "MaxSize": 3,
                     "Instances": list(ids)}, set(ids))
        with patch.object(exercise, "fleet", side_effect=[state("ab"),state("ab"),state("abc" if mode=="scale" else "bc")]), \
             patch.object(exercise, "aws", return_value={"InstanceRefreshes":[]}) as aws, \
             patch.object(exercise, "request", return_value=(True, 10)), \
             patch.object(exercise, "load") as load, patch.object(exercise.time, "sleep"), \
             contextlib.redirect_stdout(io.StringIO()):
            exercise.drill({"url":"local","asg":"mock"},mode)
            if mode == "scale":
                load.assert_called_once_with("local",420,6)
                self.assertEqual(aws.call_count, 1)
            else:
                self.assertIn("--no-should-decrement-desired-capacity", aws.call_args.args)

    def test_scale(self):
        self.simulate("scale")

    def test_recover(self):
        self.simulate("recover")

    def test_no_singleton_recovery(self):
        with self.assertRaises(SystemExit):
            self.simulate("recover", minimum=1)
