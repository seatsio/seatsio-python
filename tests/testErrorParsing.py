import unittest

from parameterized import parameterized

from seatsio.exceptions import SeatsioException
from seatsio.httpClient import HttpClient
from tests.util.asserts import assert_that
from tests.util.fakeClock import FakeClock
from tests.util.fakeServer import FakeServer, respond, respond_json


def respond_labelled_json(status, body):
    return respond(status, body, headers={"Content-Type": "application/json"})


class ErrorParsingTest(unittest.TestCase):

    def setUp(self):
        self.server = FakeServer()

    def tearDown(self):
        self.server.close()

    def test_an_error_body_without_a_request_id_is_a_seatsio_exception(self):
        self.server.enqueue(respond_json(400, {"errors": [{"code": "EVENT_NOT_FOUND", "message": "not found"}]}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.errors[0]["code"]).is_equal_to("EVENT_NOT_FOUND")
        assert_that(raised.exception.requestId).is_none()

    def test_a_json_error_body_without_errors_is_a_seatsio_exception(self):
        self.server.enqueue(respond_json(400, {"message": "bad"}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.errors).is_none()
        assert_that(raised.exception.message).is_equal_to("Error while executing POST " + self.server.url + "/x")

    @parameterized.expand([
        ("empty", ""),
        ("html", "<html>bad gateway</html>"),
        ("null", "null"),
        ("a number", "42"),
        ("a list", "[]"),
    ])
    def test_a_server_error_to_a_write_with_a_body_that_is_not_a_json_object_keeps_key_and_outcome(self, _, body):
        self.server.enqueue(respond_labelled_json(502, body))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(str(raised.exception.idempotency_key)).is_equal_to(self.server.requests[0].header("Idempotency-Key"))

    def test_a_server_error_to_a_read_with_a_body_that_is_not_json_is_retried(self):
        self.server.enqueue(respond_labelled_json(502, "<html>bad gateway</html>"))
        self.server.enqueue(respond_json(200, {"ok": True}))

        result = HttpClient(self.server.url, "aSecretKey", None, 5, clock=FakeClock()).url("/x").get()

        assert_that(result).is_equal_to({"ok": True})

    def test_null_errors_is_a_seatsio_exception(self):
        self.server.enqueue(respond_json(400, {"errors": None}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.message).is_equal_to("Error while executing POST " + self.server.url + "/x")

    def test_errors_that_are_not_objects_are_left_out_of_the_message(self):
        self.server.enqueue(respond_json(400, {"errors": [{"code": "X", "message": "m"}, "oops"]}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.message).is_equal_to("m.")

    def test_errors_that_are_not_a_list_are_a_seatsio_exception(self):
        self.server.enqueue(respond_json(400, {"errors": "oops"}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.message).is_equal_to("Error while executing POST " + self.server.url + "/x")

    @parameterized.expand([
        ("no message", {"code": "X"}),
        ("a message that is not text", {"code": "X", "message": 42}),
    ])
    def test_errors_without_a_text_message_are_left_out_of_the_message(self, _, error):
        self.server.enqueue(respond_json(400, {"errors": [{"code": "Y", "message": "m"}, error]}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.message).is_equal_to("m.")

    def test_errors_none_of_which_has_a_message_give_the_generic_message(self):
        self.server.enqueue(respond_json(400, {"errors": [{"code": "X"}]}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.errors[0]["code"]).is_equal_to("X")
        assert_that(raised.exception.message).is_equal_to("Error while executing POST " + self.server.url + "/x")

    def test_a_server_error_to_a_write_whose_errors_have_no_message_keeps_key_and_outcome(self):
        self.server.enqueue(respond_json(503, {"errors": [{"code": "UPSTREAM"}]}))

        with self.assertRaises(SeatsioException) as raised:
            HttpClient(self.server.url, "aSecretKey", None, 0).url("/x").post({})

        assert_that(raised.exception.outcome_is_unknown).is_true()
        assert_that(str(raised.exception.idempotency_key)).is_equal_to(self.server.requests[0].header("Idempotency-Key"))
