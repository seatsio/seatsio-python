import unittest

from seatsio.exceptions import SeatsioException
from seatsio.httpClient import HttpClient
from tests.util.asserts import assert_that
from tests.util.fakeServer import FakeServer, respond_json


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
