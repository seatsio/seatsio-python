import unittest
import uuid

from seatsio.httpClient import HttpClient
from tests.util.asserts import assert_that
from tests.util.fakeServer import FakeServer, respond, respond_json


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
