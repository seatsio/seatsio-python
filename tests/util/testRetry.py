import os
import ssl
import unittest
from unittest import mock

from parameterized import parameterized
import requests
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError, ProxyError, SSLError
import uuid

from seatsio.exceptions import SeatsioException, RateLimitExceededException
from seatsio.httpClient import HttpClient
from tests.util.asserts import assert_that
from tests.util.fakeClock import FakeClock
from tests.util.fakeServer import FakeServer, respond, respond_json, respond_error, reset_connection, \
    close_without_response, truncated_body, hang, stall_mid_body, unused_port, bad_tls_record, TLS_CERTIFICATE, \
    undecodable_body, SilentServer, conflicting_content_length


def connect_timeout():
    reason = ConnectTimeoutError(None, "Connection to 127.0.0.1 timed out")
    return requests.exceptions.ConnectTimeout(MaxRetryError(None, "/x", reason))


def proxy_connect_timeout():
    return failed_to_connect_to_proxy(ConnectTimeoutError(None, "Connection to 10.255.255.1 timed out"))


def proxy_failed_certificate_verification():
    return failed_to_connect_to_proxy(SSLError(ssl.SSLCertVerificationError("certificate verify failed")))


def failed_to_connect_to_proxy(original_error):
    proxy_error = ProxyError("Unable to connect to proxy", original_error)
    proxy_error.__cause__ = original_error
    return requests.exceptions.ProxyError(MaxRetryError(None, "/x", proxy_error))


def fails_on_attempt(attempt, error):
    real_request = requests.request
    calls = []

    def request(*args, **kwargs):
        calls.append(1)
        if len(calls) == attempt:
            raise error
        return real_request(*args, **kwargs)

    return mock.patch("seatsio.httpClient.requests.request", side_effect=request)


def connect_times_out_once():
    return fails_on_attempt(1, connect_timeout())


def executed_server_error(status=500):
    return respond(status, headers={"Idempotency-Key-Status": "executed"})


class RetryTest(unittest.TestCase):

    def setUp(self):
        self.server = FakeServer()
        self.clock = FakeClock()

    def tearDown(self):
        self.server.close()
        assert_that(self.server.unexpected_requests).is_equal_to(0)

    def client(self, max_retries=5):
        return HttpClient(self.server.url, "aSecretKey", None, max_retries, clock=self.clock)

    def sent_keys(self):
        return [r.header("Idempotency-Key") for r in self.server.requests]

    def test_every_attempt_of_a_post_sends_the_same_v4_key(self):
        self.server.enqueue(respond(429))
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").post({})

        keys = self.sent_keys()
        assert_that(len(keys)).is_equal_to(2)
        assert_that(uuid.UUID(keys[0]).version).is_equal_to(4)
        assert_that(keys[1]).is_equal_to(keys[0])

    def test_a_delete_sends_a_v4_key(self):
        self.server.enqueue(respond(204))

        self.client().url("/x").delete()

        assert_that(uuid.UUID(self.sent_keys()[0]).version).is_equal_to(4)

    def test_two_calls_send_different_keys(self):
        self.server.enqueue(respond_json(200, {}))
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").post({})
        self.client().url("/x").post({})

        keys = self.sent_keys()
        assert_that(keys[1]).is_not_equal_to(keys[0])

    def test_a_read_sends_no_key(self):
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").get()

        assert_that(self.sent_keys()).is_equal_to([None])

    def test_a_redirect_on_a_write_is_not_followed(self):
        self.server.enqueue(respond(302, headers={"Location": "/elsewhere"}))

        with self.assertRaises(SeatsioException):
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)

    def test_the_http_library_does_not_resend_a_write_itself(self):
        self.server.enqueue(reset_connection())

        with self.assertRaises(SeatsioException):
            self.client(max_retries=0).url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)

    def test_a_server_error_on_a_write_that_the_server_executed_under_its_key_is_retried_with_the_same_key(self):
        self.server.enqueue(respond_error(503, "SERVICE_UNAVAILABLE", headers={"Idempotency-Key-Status": "executed"}))
        self.server.enqueue(respond_json(200, {"ok": True}))

        response = self.client().url("/x").post({})

        assert_that(response.json()).is_equal_to({"ok": True})
        keys = self.sent_keys()
        assert_that(len(keys)).is_equal_to(2)
        assert_that(keys[1]).is_equal_to(keys[0])

    @parameterized.expand([
        ("no key status", respond(500)),
        ("key ignored", respond(500, headers={"Idempotency-Key-Status": "ignored"})),
        ("gateway timeout from a load balancer", respond(504)),
    ])
    def test_a_server_error_on_a_write_that_the_server_did_not_execute_under_its_key_is_not_retried(self, _, server_error):
        self.server.enqueue(server_error)

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(self.clock.sleeps).is_equal_to([])

    def test_a_server_error_on_a_read_is_retried(self):
        self.server.enqueue(respond(500))
        self.server.enqueue(respond_json(200, {"ok": True}))

        assert_that(self.client().url("/x").get()).is_equal_to({"ok": True})

    @parameterized.expand(["GET", "POST", "DELETE"])
    def test_a_request_that_was_never_sent_is_retried(self, method):
        port = unused_port()
        late_servers = []

        def start_server():
            if not late_servers:
                late_servers.append(FakeServer(port))
                late_servers[0].enqueue(respond_json(200, {}))

        self.clock.on_sleep = start_server
        client = HttpClient("http://127.0.0.1:" + str(port), "aSecretKey", None, 5, clock=self.clock)
        try:
            self.call(client, method)
            assert_that(len(late_servers[0].requests)).is_equal_to(1)
        finally:
            for server in late_servers:
                server.close()

    @parameterized.expand([
        ("connection closed", close_without_response()),
        ("connection reset", reset_connection()),
        ("truncated body", truncated_body()),
        ("undecodable body", undecodable_body()),
        ("conflicting Content-Length headers", conflicting_content_length()),
        ("read timeout", hang(1)),
    ])
    def test_a_lost_response_to_a_write_is_not_retried(self, _, lost_response):
        self.server.enqueue(lost_response)

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 5, timeout=0.3, clock=self.clock).url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(str(raised.exception.idempotency_key)).is_equal_to(self.sent_keys()[0])
        assert_that(self.clock.sleeps).is_equal_to([])

    @parameterized.expand([
        ("connection closed", close_without_response()),
        ("connection reset", reset_connection()),
        ("truncated body", truncated_body()),
        ("undecodable body", undecodable_body()),
        ("conflicting Content-Length headers", conflicting_content_length()),
    ])
    def test_a_lost_response_to_a_read_is_retried(self, _, lost_response):
        self.server.enqueue(lost_response)
        self.server.enqueue(respond_json(200, {"ok": True}))

        assert_that(self.client().url("/x").get()).is_equal_to({"ok": True})
        assert_that(len(self.server.requests)).is_equal_to(2)
        assert_that(len(self.clock.sleeps)).is_equal_to(1)

    def test_a_write_with_an_invalid_header_is_never_sent_and_has_a_known_outcome(self):
        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", "bad\nkey", 5, clock=self.clock).url("/x").post({})

        assert_that(raised.exception.cause).is_instance(requests.exceptions.InvalidHeader)
        assert_that(self.server.requests).is_equal_to([])
        assert_that(raised.exception.outcome_is_unknown).is_false()

    @parameterized.expand([
        ("before the response", hang(1)),
        ("while the body streams in", stall_mid_body(1)),
    ])
    def test_a_read_that_times_out_is_not_retried(self, _, timeout):
        self.server.enqueue(timeout)

        with self.assertRaises(SeatsioException):
            HttpClient(self.server.url, "aSecretKey", None, 5, timeout=0.3, clock=self.clock).url("/x").get()

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(self.clock.sleeps).is_equal_to([])

    def tls_server(self):
        server = FakeServer(tls=True)
        self.addCleanup(server.close)
        return server

    @staticmethod
    def trusting_the_tls_server():
        return mock.patch.dict(os.environ, {"REQUESTS_CA_BUNDLE": TLS_CERTIFICATE})

    @parameterized.expand([
        ("an untrusted certificate", "127.0.0.1", False),
        ("a certificate for another host", "localhost", True),
    ])
    def test_a_write_that_failed_certificate_verification_was_never_sent_and_is_retried(self, _, host, trusted):
        server = self.tls_server()
        url = "https://" + host + ":" + str(server.port)

        with mock.patch.dict(os.environ, {"REQUESTS_CA_BUNDLE": TLS_CERTIFICATE} if trusted else {}), \
                self.assertRaises(SeatsioException) as raised:
            HttpClient(url, "aSecretKey", None, 2, clock=self.clock).url("/x").post({})

        assert_that(server.requests).is_equal_to([])
        assert_that(len(self.clock.sleeps)).is_equal_to(2)
        assert_that(raised.exception.outcome_is_unknown).is_false()

    def test_a_tls_error_after_the_handshake_on_a_write_is_not_retried_and_has_an_unknown_outcome(self):
        server = self.tls_server()
        server.enqueue(bad_tls_record())

        with self.trusting_the_tls_server(), self.assertRaises(SeatsioException) as raised:
            HttpClient(server.url, "aSecretKey", None, 5, clock=self.clock).url("/x").post({})

        assert_that(len(server.requests)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(self.clock.sleeps).is_equal_to([])

    @parameterized.expand([("POST",), ("GET",)])
    def test_a_tls_handshake_that_times_out_is_not_retried(self, method):
        server = SilentServer()
        self.addCleanup(server.close)

        with self.assertRaises(SeatsioException) as raised:
            self.call(HttpClient(server.url, "aSecretKey", None, 5, timeout=0.3, clock=self.clock), method)

        assert_that(raised.exception.cause).is_instance(requests.exceptions.ReadTimeout)
        assert_that(raised.exception.outcome_is_unknown).is_equal_to(method == "POST")
        assert_that(self.clock.sleeps).is_equal_to([])

    def test_a_tls_error_after_the_handshake_on_a_read_is_retried(self):
        server = self.tls_server()
        server.enqueue(bad_tls_record())
        server.enqueue(respond_json(200, {"ok": True}))

        with self.trusting_the_tls_server():
            result = HttpClient(server.url, "aSecretKey", None, 5, clock=self.clock).url("/x").get()

        assert_that(result).is_equal_to({"ok": True})
        assert_that(len(server.requests)).is_equal_to(2)
        assert_that(len(self.clock.sleeps)).is_equal_to(1)

    @staticmethod
    def call(client, method):
        resource = client.url("/x")
        if method == "GET":
            return resource.get()
        elif method == "POST":
            return resource.post({})
        else:
            return resource.delete()

    @parameterized.expand([
        ("html", "<html>conflict</html>", "text/html"),
        ("not json, labelled json", "<html>conflict</html>", "application/json"),
        ("null", "null", "application/json"),
        ("errors that are not a list", '{"errors": 1}', "application/json"),
    ])
    def test_a_conflict_whose_body_is_not_a_json_object_is_raised_without_a_retry(self, _, body, content_type):
        self.server.enqueue(respond(409, body, headers={"Content-Type": content_type}))

        with self.assertRaises(SeatsioException):
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)

    def test_a_key_in_use_is_retried_with_the_same_key(self):
        self.server.enqueue(respond_error(409, "IDEMPOTENCY_KEY_IN_USE"))
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").post({})

        keys = self.sent_keys()
        assert_that(len(keys)).is_equal_to(2)
        assert_that(keys[1]).is_equal_to(keys[0])

    @parameterized.expand([
        ("another conflict", 409, "EVENT_KEY_ALREADY_EXISTS"),
        ("bad request", 400, "INVALID_REQUEST"),
        ("not found", 404, "EVENT_NOT_FOUND"),
        ("different request with the same key", 422, "IDEMPOTENCY_KEY_REUSED"),
    ])
    def test_another_client_error_is_not_retried(self, _, status, code):
        self.server.enqueue(respond_error(status, code))

        with self.assertRaises(SeatsioException):
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)

    def test_backoff_delays_are_jittered_within_half_and_full_exponential_delay(self):
        for _ in range(10):
            for _ in range(5):
                self.server.enqueue(respond(429))
            self.server.enqueue(respond_json(200, {}))
            self.client().url("/x").post({})

        full_delays = [0.4, 0.8, 1.6, 3.2, 6.4] * 10
        for delay, full_delay in zip(self.clock.sleeps, full_delays):
            assert_that(full_delay / 2 <= delay <= full_delay).is_true()
        assert_that(self.clock.sleeps).is_not_equal_to(full_delays)

    @parameterized.expand([
        ("rate limited", lambda headers: respond(429, headers=headers)),
        ("server error", lambda headers: respond(500, headers=dict(headers, **{"Idempotency-Key-Status": "executed"}))),
        ("key in use", lambda headers: respond_error(409, "IDEMPOTENCY_KEY_IN_USE", headers=headers)),
    ])
    def test_retry_after_is_honored(self, _, failure):
        self.server.enqueue(failure({"Retry-After": "7"}))
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(2)
        assert_that(len(self.clock.sleeps)).is_equal_to(1)
        assert_that(self.clock.sleeps[0] >= 7).is_true()

    @parameterized.expand([
        ("an HTTP date", "Wed, 21 Oct 2026 07:28:00 GMT"),
        ("negative", "-5"),
    ])
    def test_a_retry_after_that_is_not_a_number_of_seconds_falls_back_to_the_backoff(self, _, retry_after):
        self.server.enqueue(respond(429, headers={"Retry-After": retry_after}))
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(2)
        assert_that(len(self.clock.sleeps)).is_equal_to(1)
        assert_that(self.clock.sleeps[0] <= 0.4).is_true()

    def test_a_retry_after_of_more_than_30_seconds_on_rate_limiting_is_not_waited_for(self):
        self.server.enqueue(respond(429, headers={"Retry-After": "31"}))

        with self.assertRaises(RateLimitExceededException) as raised:
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(self.clock.sleeps).is_equal_to([])
        assert_that(raised.exception.outcome_is_unknown).is_false()

    @parameterized.expand([
        ("server error", respond(500, headers={"Retry-After": "31", "Idempotency-Key-Status": "executed"})),
        ("key in use", respond_error(409, "IDEMPOTENCY_KEY_IN_USE", headers={"Retry-After": "31"})),
    ])
    def test_a_retry_after_of_more_than_30_seconds_on_an_unfinished_write_is_not_waited_for(self, _, failure):
        self.server.enqueue(failure)

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(isinstance(raised.exception, RateLimitExceededException)).is_false()
        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(self.clock.sleeps).is_equal_to([])
        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_rate_limiting_gives_up_after_max_retries(self):
        for _ in range(4):
            self.server.enqueue(respond(429))

        with self.assertRaises(RateLimitExceededException):
            self.client(max_retries=3).url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(4)

    @parameterized.expand([
        ("rate limited", respond(429)),
        ("key in use", respond_error(409, "IDEMPOTENCY_KEY_IN_USE")),
    ])
    def test_a_request_the_server_was_not_ready_for_is_retried_5_times_by_default(self, _, failure):
        for _ in range(6):
            self.server.enqueue(failure)

        with self.assertRaises(SeatsioException):
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(6)

    def test_retries_after_a_key_in_use_do_not_use_up_the_retries_after_other_failures(self):
        self.server.enqueue(respond_error(409, "IDEMPOTENCY_KEY_IN_USE"))
        self.server.enqueue(respond_error(409, "IDEMPOTENCY_KEY_IN_USE"))
        self.server.enqueue(executed_server_error())
        self.server.enqueue(executed_server_error())
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(5)

    @parameterized.expand([
        ("server error on a read", "GET", respond(500)),
        ("executed server error on a write", "POST", executed_server_error()),
        ("lost response to a read", "GET", reset_connection()),
    ])
    def test_a_failure_other_than_rate_limiting_is_retried_at_most_twice(self, _, method, failure):
        for _ in range(3):
            self.server.enqueue(failure)

        with self.assertRaises(SeatsioException):
            self.call(self.client(), method)

        assert_that(len(self.server.requests)).is_equal_to(3)

    def test_a_request_that_is_never_sent_is_retried_at_most_twice(self):
        client = HttpClient("http://127.0.0.1:" + str(unused_port()), "aSecretKey", None, 5, clock=self.clock)

        with self.assertRaises(SeatsioException):
            client.url("/x").get()

        assert_that(len(self.clock.sleeps)).is_equal_to(2)

    def test_a_max_retries_below_2_also_limits_the_retries_after_other_failures(self):
        for _ in range(2):
            self.server.enqueue(respond(500))

        with self.assertRaises(SeatsioException):
            self.client(max_retries=1).url("/x").get()

        assert_that(len(self.server.requests)).is_equal_to(2)

    def test_retries_after_rate_limiting_do_not_use_up_the_retries_after_other_failures(self):
        self.server.enqueue(respond(429))
        self.server.enqueue(respond(429))
        self.server.enqueue(respond(500))
        self.server.enqueue(respond(500))
        self.server.enqueue(respond_json(200, {}))

        self.client().url("/x").get()

        assert_that(len(self.server.requests)).is_equal_to(5)

    def test_retries_after_other_failures_count_towards_max_retries(self):
        self.server.enqueue(respond(500))
        self.server.enqueue(respond(500))
        for _ in range(3):
            self.server.enqueue(respond(429))

        with self.assertRaises(RateLimitExceededException):
            self.client(max_retries=3).url("/x").get()

        assert_that(len(self.server.requests)).is_equal_to(4)

    @parameterized.expand([
        ("server error", respond(500)),
        ("rate limited", respond(429)),
        ("key in use", respond_error(409, "IDEMPOTENCY_KEY_IN_USE")),
        ("lost response", reset_connection()),
    ])
    def test_max_retries_0_turns_off_retries(self, _, failure):
        self.server.enqueue(failure)

        with self.assertRaises(SeatsioException):
            self.client(max_retries=0).url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)

    def test_max_retries_0_turns_off_retries_of_a_request_that_was_never_sent(self):
        client = HttpClient("http://127.0.0.1:" + str(unused_port()), "aSecretKey", None, 0, clock=self.clock)

        with self.assertRaises(SeatsioException):
            client.url("/x").post({})

        assert_that(self.clock.sleeps).is_equal_to([])

    def test_no_retry_starts_more_than_5_minutes_after_the_call_started(self):
        attempt_starts = []

        def slow_server_error(conn, request):
            attempt_starts.append(self.clock.now())
            self.clock.time += 100
            respond(500)(conn, request)

        for _ in range(5):
            self.server.enqueue(slow_server_error)

        with self.assertRaises(SeatsioException):
            self.client(max_retries=100).url("/x").get()

        assert_that(len(attempt_starts)).is_equal_to(3)
        assert_that(attempt_starts[-1] <= 300).is_true()
        assert_that(len(self.clock.sleeps)).is_equal_to(2)

    @parameterized.expand([("30", 30, 60), ("25", 25, 50)])
    def test_the_waits_of_one_call_add_up_to_at_most_60_seconds(self, _, retry_after, expected_total_wait):
        for _ in range(10):
            self.server.enqueue(respond(429, headers={"Retry-After": str(retry_after)}))

        with self.assertRaises(RateLimitExceededException):
            self.client(max_retries=100).url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(3)
        assert_that(sum(self.clock.sleeps)).is_equal_to(expected_total_wait)

    def test_the_last_wait_is_shortened_to_stay_within_60_seconds(self):
        self.server.enqueue(respond(429, headers={"Retry-After": "30"}))
        self.server.enqueue(respond(429, headers={"Retry-After": "29"}))
        self.server.enqueue(respond(429))
        self.server.enqueue(respond_json(200, {}))

        with mock.patch("seatsio.httpClient.random.uniform", side_effect=lambda shortest, longest: longest):
            self.client().url("/x").post({})

        assert_that(self.clock.sleeps).is_equal_to([30, 29, 1])

    def test_a_failure_after_60_seconds_of_waits_is_not_retried(self):
        self.server.enqueue(respond(429, headers={"Retry-After": "30"}))
        self.server.enqueue(respond(429, headers={"Retry-After": "29"}))
        self.server.enqueue(respond(429))
        self.server.enqueue(respond(429))

        with mock.patch("seatsio.httpClient.random.uniform", side_effect=lambda shortest, longest: longest):
            with self.assertRaises(RateLimitExceededException):
                self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(4)
        assert_that(self.clock.sleeps).is_equal_to([30, 29, 1])

    @parameterized.expand([
        ("server error", executed_server_error()),
        ("key in use", respond_error(409, "IDEMPOTENCY_KEY_IN_USE")),
    ])
    def test_a_write_that_keeps_failing_without_a_definite_answer_has_an_unknown_outcome(self, _, failure):
        for _ in range(3):
            self.server.enqueue(failure)

        with self.assertRaises(SeatsioException) as raised:
            self.client(max_retries=2).url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(3)
        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(str(raised.exception.idempotency_key)).is_equal_to(self.sent_keys()[0])

    def test_a_redirected_write_has_an_unknown_outcome(self):
        self.server.enqueue(respond(302, headers={"Location": "/elsewhere"}))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_a_write_rejected_with_another_client_error_has_a_known_outcome(self):
        self.server.enqueue(respond_error(400, "INVALID_REQUEST"))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()
        assert_that(str(raised.exception.idempotency_key)).is_equal_to(self.sent_keys()[0])

    @parameterized.expand([
        ("executed", respond_error(400, "INVALID_REQUEST", headers={"Idempotency-Key-Status": "executed"})),
        ("reused", respond_error(422, "IDEMPOTENCY_KEY_REUSED", headers={"Idempotency-Key-Status": "reused"})),
    ])
    def test_a_client_error_after_a_server_error_makes_the_outcome_known(self, _, client_error):
        self.server.enqueue(executed_server_error())
        self.server.enqueue(client_error)

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()

    @parameterized.expand([("bad request", 400), ("not found", 404)])
    def test_a_client_error_without_a_key_status_after_a_server_error_keeps_the_outcome_unknown(self, _, status):
        self.server.enqueue(executed_server_error())
        self.server.enqueue(respond(status))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()

    @parameterized.expand([
        ("rate limited", respond(429, headers={"Idempotency-Key-Status": "ignored"})),
        ("key in use", respond_error(409, "IDEMPOTENCY_KEY_IN_USE", headers={"Idempotency-Key-Status": " Ignored "})),
    ])
    def test_a_write_with_an_unknown_outcome_is_not_retried_once_the_key_is_ignored(self, _, ignored_reply):
        self.server.enqueue(executed_server_error())
        self.server.enqueue(ignored_reply)
        self.server.enqueue(respond(200))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(2)
        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_a_client_error_from_a_server_that_ignored_the_key_keeps_the_outcome_unknown(self):
        self.server.enqueue(executed_server_error())
        self.server.enqueue(respond_error(400, "INVALID_REQUEST", headers={"Idempotency-Key-Status": "ignored"}))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()

    @parameterized.expand([("unauthorized", 401), ("forbidden", 403), ("proxy authentication required", 407)])
    def test_an_authentication_error_after_a_server_error_keeps_the_outcome_unknown(self, _, status):
        self.server.enqueue(executed_server_error())
        self.server.enqueue(respond(status))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_a_write_that_was_only_refused_authentication_has_a_known_outcome(self):
        self.server.enqueue(respond(401))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()

    def test_rate_limiting_after_a_server_error_keeps_the_outcome_unknown(self):
        self.server.enqueue(executed_server_error())
        self.server.enqueue(respond(429))

        with self.assertRaises(RateLimitExceededException) as raised:
            self.client(max_retries=1).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_a_write_that_was_only_rate_limited_has_a_known_outcome(self):
        self.server.enqueue(respond(429))

        with self.assertRaises(RateLimitExceededException) as raised:
            self.client(max_retries=0).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()

    @parameterized.expand(["GET", "POST", "DELETE"])
    def test_a_request_whose_connect_timed_out_is_retried(self, method):
        self.server.enqueue(respond_json(200, {}))

        with connect_times_out_once():
            self.call(self.client(), method)

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(len(self.clock.sleeps)).is_equal_to(1)

    def test_a_write_whose_connect_timed_out_has_a_known_outcome(self):
        with connect_times_out_once():
            with self.assertRaises(SeatsioException) as raised:
                self.client(max_retries=0).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()
        assert_that(raised.exception.idempotency_key is not None).is_true()

    def test_a_write_whose_proxy_refused_the_connection_is_retried_and_has_a_known_outcome(self):
        client = HttpClient("http://seatsio.invalid", "aSecretKey", None, 1, clock=self.clock)

        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:" + str(unused_port()), "NO_PROXY": ""}):
            with self.assertRaises(SeatsioException) as raised:
                client.url("/x").post({})

        assert_that(len(self.clock.sleeps)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_false()

    @parameterized.expand([
        ("connect timeout", proxy_connect_timeout),
        ("certificate verification", proxy_failed_certificate_verification),
    ])
    def test_a_write_that_could_not_connect_to_its_proxy_is_retried(self, _, failure):
        self.server.enqueue(respond_json(200, {}))

        with fails_on_attempt(1, failure()):
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(len(self.clock.sleeps)).is_equal_to(1)

    @parameterized.expand([
        ("connect timeout", proxy_connect_timeout),
        ("certificate verification", proxy_failed_certificate_verification),
    ])
    def test_a_write_that_could_not_connect_to_its_proxy_has_a_known_outcome(self, _, failure):
        with fails_on_attempt(1, failure()):
            with self.assertRaises(SeatsioException) as raised:
                self.client(max_retries=0).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()

    def test_a_write_that_was_never_sent_has_a_known_outcome(self):
        client = HttpClient("http://127.0.0.1:" + str(unused_port()), "aSecretKey", None, 1, clock=self.clock)

        with self.assertRaises(SeatsioException) as raised:
            client.url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_false()
        assert_that(raised.exception.idempotency_key is not None).is_true()

    def test_a_read_whose_successful_response_is_not_json_is_a_seatsio_exception_with_a_known_outcome(self):
        self.server.enqueue(respond(200, "<html>not json</html>", headers={"Content-Type": "text/html"}))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").get()

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_false()
        assert_that(raised.exception.idempotency_key).is_none()

    def test_a_write_whose_successful_response_is_not_json_is_not_retried_and_has_an_unknown_outcome(self):
        self.server.enqueue(respond(200, "not json", headers={"Content-Type": "application/json"}))

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({}).json()

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(str(raised.exception.idempotency_key)).is_equal_to(self.sent_keys()[0])

    def test_a_read_never_has_an_unknown_outcome(self):
        self.server.enqueue(respond(500))

        with self.assertRaises(SeatsioException) as raised:
            self.client(max_retries=0).url("/x").get()

        assert_that(raised.exception.outcome_is_unknown).is_false()
        assert_that(raised.exception.idempotency_key).is_none()

    def test_a_server_error_stays_unknown_when_the_wait_limit_stops_the_retries(self):
        self.server.enqueue(executed_server_error())
        for _ in range(20):
            self.server.enqueue(respond(429, headers={"Retry-After": "30"}))

        with self.assertRaises(RateLimitExceededException) as raised:
            self.client(max_retries=100).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_a_server_error_stays_unknown_when_the_next_attempt_is_never_sent(self):
        self.server.enqueue(executed_server_error())

        with fails_on_attempt(2, connect_timeout()):
            with self.assertRaises(SeatsioException) as raised:
                self.client(max_retries=1).url("/x").post({})

        assert_that(len(self.clock.sleeps)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_true()

    def test_no_attempt_is_sent_when_the_deadline_passed_during_the_wait(self):
        self.clock.on_sleep = lambda: setattr(self.clock, "time", self.clock.time + 400)
        self.server.enqueue(executed_server_error())

        with self.assertRaises(SeatsioException) as raised:
            self.client().url("/x").post({})

        assert_that(len(self.server.requests)).is_equal_to(1)
        assert_that(raised.exception.outcome_is_unknown).is_true()
