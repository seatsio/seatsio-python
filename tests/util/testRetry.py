import unittest
import uuid

from seatsio.exceptions import SeatsioException
from seatsio.httpClient import HttpClient
from tests.util.asserts import assert_that
from tests.util.fakeServer import FakeServer, respond, respond_json, reset_connection


class RetryTest(unittest.TestCase):

    def setUp(self):
        self.server = FakeServer()

    def tearDown(self):
        self.server.close()
        assert_that(self.server.unexpected_requests).is_equal_to(0)

    def client(self, max_retries=5):
        return HttpClient(self.server.url, "aSecretKey", None, max_retries)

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
