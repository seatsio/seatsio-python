import random
import time
import uuid
from urllib.parse import quote, urlencode

import jsonpickle
import requests
from urllib3.exceptions import NewConnectionError

from seatsio.exceptions import SeatsioException


MAX_RETRY_AFTER_SECONDS = 30
RETRY_DEADLINE_SECONDS = 5 * 60


class RetryClock:

    @staticmethod
    def now():
        return time.monotonic()

    @staticmethod
    def sleep(seconds):
        time.sleep(seconds)


class HttpClient:
    def __init__(self, base_url, secret_key, workspace_key, max_retries, timeout=10, idempotency_key=None, clock=None):
        self.base_url = base_url
        self.secret_key = secret_key
        self.workspace_key = workspace_key
        self.max_retries = max_retries
        self.timeout = timeout
        self.idempotency_key = idempotency_key
        self.clock = clock or RetryClock()

    def with_idempotency_key(self, idempotency_key):
        if not isinstance(idempotency_key, uuid.UUID) or idempotency_key.variant != uuid.RFC_4122 or idempotency_key.version != 4:
            raise ValueError("The idempotency key must be a version 4 UUID, but was " + repr(idempotency_key))
        return HttpClient(self.base_url, self.secret_key, self.workspace_key, self.max_retries, self.timeout, idempotency_key, self.clock)

    def url(self, relative_url, query_params=None, **path_params):
        if query_params is None:
            query_params = {}
        return ApiResource(self, relative_url, query_params, **path_params)


class ApiResource:
    def __init__(self, http_client, relative_url, query_params, **path_params):
        self.http_client = http_client
        self.url = self.__create_full_url(http_client.base_url, relative_url, query_params, **path_params)

    @staticmethod
    def __create_full_url(base_url, relative_url, query_params, **path_params):
        for key in path_params:
            path_params[key] = quote(str(path_params[key]), safe='')
        full_url = base_url + relative_url.format(**path_params)
        if query_params:
            full_url += "?" + urlencode(query_params, True)
        return full_url

    def get(self):
        return Request("GET", self.url, self.http_client).execute().json()

    def get_raw(self):
        return Request("GET", self.url, self.http_client).execute().content

    def get_as(self, cls):
        return cls(self.get())

    def post(self, body=None):
        return Request("POST", self.url, self.http_client, body).execute()

    def post_empty_and_return(self, cls):
        return cls(self.post().json())

    def delete(self, body=None):
        return Request("DELETE", self.url, self.http_client, body).execute()


class Request:

    def __init__(self, http_method, url, http_client, body=None):
        self.http_method = http_method
        self.url = url
        self.http_client = http_client
        self.body_object = body
        self.is_write = http_method in ("POST", "DELETE")
        self.idempotency_key = (http_client.idempotency_key or uuid.uuid4()) if self.is_write else None

    def execute(self):
        clock = self.http_client.clock
        started_at = clock.now()
        retry_count = 0
        while True:
            try:
                response = self.try_execute()
                if not self.should_retry(response):
                    break
                failure = SeatsioException.from_response(self, response)
                retry_after = retry_after_seconds(response)
            except SeatsioException as e:
                if not is_never_sent_or_lost_response(e.cause):
                    raise
                failure = e
                retry_after = 0
            delay = max(backoff_delay(retry_count), retry_after)
            if retry_count >= self.http_client.max_retries or retry_after > MAX_RETRY_AFTER_SECONDS \
                    or clock.now() + delay - started_at > RETRY_DEADLINE_SECONDS:
                raise failure
            clock.sleep(delay)
            retry_count += 1
        if response.status_code >= 400 or (self.is_write and response.status_code >= 300):
            raise SeatsioException.from_response(self, response)
        return response

    def should_retry(self, response):
        return response.status_code == 429 or response.status_code >= 500 or (self.is_write and is_key_in_use(response))

    def try_execute(self):
        try:
            return requests.request(
                self.http_method,
                self.url,
                auth=(self.http_client.secret_key, ''),
                headers=self.headers(),
                data=jsonpickle.encode(self.body_object, unpicklable=False) if self.is_write else None,
                timeout=self.http_client.timeout,
                allow_redirects=not self.is_write
            )
        except Exception as cause:
            raise SeatsioException(self, cause=cause)

    def headers(self):
        headers = {
            'X-Workspace-Key': str(self.http_client.workspace_key) if self.http_client.workspace_key else None,
            'X-Client-Lib': 'python'
        }
        if self.idempotency_key:
            headers['Idempotency-Key'] = str(self.idempotency_key)
        return headers


def is_never_sent_or_lost_response(cause):
    return is_never_sent(cause) or isinstance(cause, (
        requests.exceptions.ConnectionError,
        requests.exceptions.ReadTimeout,
        requests.exceptions.ChunkedEncodingError,
        requests.exceptions.ContentDecodingError
    ))


def is_never_sent(cause):
    """Connection refused, connect timeout, DNS failure or TLS handshake failure: the server never saw the request."""
    if isinstance(cause, (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError)):
        return True
    if isinstance(cause, requests.exceptions.ConnectionError) and cause.args:
        return isinstance(getattr(cause.args[0], "reason", None), NewConnectionError)
    return False


def is_key_in_use(response):
    return response.status_code == 409 and "IDEMPOTENCY_KEY_IN_USE" in error_codes(response)


def error_codes(response):
    try:
        body = response.json()
    except ValueError:
        return []
    errors = (body.get("errors") if isinstance(body, dict) else None) or []
    return [error.get("code") for error in errors if isinstance(error, dict)]


def backoff_delay(retry_count):
    full_delay = (2 ** (retry_count + 2)) / 10.0
    return random.uniform(full_delay / 2, full_delay)


def retry_after_seconds(response):
    try:
        return max(int(response.headers.get("Retry-After", "0")), 0)
    except ValueError:
        return 0
