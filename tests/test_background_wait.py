"""Wait observation never converts a deadline or interrupt into worker authority."""

import unittest

from agent_extensions.runtime._background_wait import _ReadBusy, _observe


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, amount):
        self.now += amount


def observation(admission="admitted", terminal=None, **kwargs):
    return {"admission": admission, "durable_worker_terminal": terminal,
            "os_process_exit": "not_observed", **kwargs}


class WaitObservationTests(unittest.TestCase):
    def call(self, read, clock=None, deadline=1.0):
        clock = Clock() if clock is None else clock
        return _observe(read, "0"*32, 1, deadline, clock=clock, sleep=clock.sleep)

    def test_durable_terminals_and_denied_admission_have_distinct_outcomes(self):
        pairs = [
            (observation(terminal="drained"), "terminal_observed", 0),
            (observation(terminal="paused"), "terminal_observed", 1),
            (observation(terminal="superseded"), "terminal_observed", 1),
            (observation(admission="denied", denial="revoked"), "admission_denied", 1),
        ]
        for receipt, name, code in pairs:
            result = self.call(lambda: receipt)
            self.assertEqual((result["wait_outcome"], result["exit_code"], result["last_receipt"]),
                             (name, code, receipt))
            self.assertEqual(result["worker_cancellation"], "not_requested")

    def test_expiry_or_unobserved_spawn_is_not_a_durable_terminal(self):
        for receipt in (observation(resident_observation="expired"),
                        observation(admission="issued", spawn_observed=False)):
            result = self.call(lambda: receipt)
            self.assertEqual((result["wait_outcome"], result["exit_code"]), ("timeout", 1))
            self.assertIsNone(result["last_receipt"]["durable_worker_terminal"])

    def test_all_busy_is_no_observation_and_not_a_task_result(self):
        def busy():
            raise _ReadBusy
        result = self.call(busy)
        self.assertEqual((result["wait_outcome"], result["exit_code"]), ("storage_busy", 2))
        self.assertIsNone(result["last_receipt"])

    def test_late_positive_read_does_not_manufacture_on_time_success(self):
        clock = Clock()
        def later():
            clock.now += 1.01
            return observation(terminal="drained")
        result = self.call(later, clock)
        self.assertEqual(result["wait_outcome"], "timeout")
        self.assertIsNone(result["last_receipt"])

    def test_observer_interrupt_retains_the_last_known_receipt(self):
        clock = Clock()
        prior = observation()
        def read():
            if clock() == 0:
                return prior
            raise KeyboardInterrupt
        result = self.call(read, clock)
        self.assertEqual((result["wait_outcome"], result["exit_code"]), ("interrupted", 130))
        self.assertEqual(result["last_receipt"], prior)
        self.assertEqual(result["worker_cancellation"], "not_requested")

    def test_poll_count_uses_fixed_bound_even_if_clock_is_still(self):
        class Frozen(Clock):
            def sleep(self, amount):
                pass
        reads = []
        def read():
            reads.append(1)
            return observation()
        result = _observe(read, "0"*32, 60, 60, clock=Frozen(), sleep=Frozen().sleep)
        self.assertEqual(result["wait_outcome"], "timeout")
        self.assertLessEqual(len(reads), 121)
