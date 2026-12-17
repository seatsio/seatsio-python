import random
import ssl
import time
import uuid
from urllib.parse import quote, urlencode

import jsonpickle
import requests
from urllib3.exceptions import ConnectTimeoutError, InvalidHeader, ReadTimeoutError

from seatsio.exceptions import SeatsioException

try:
    from urllib3.util.ssl_match_hostname import CertificateError
except ImportError:
    from ssl import CertificateError


MAX_RETRY_AFTER_SECONDS = 30
MAX_TOTAL_WAIT_SECONDS = 60
RETRY_DEADLINE_SECONDS = 5 * 60
MAX_RETRIES_AFTER_OTHER_FAILURES = 2
STATUSES_ANSWERED_BEFORE_THE_WRITE = (401, 403, 407, 429)


class RetryClock:

    @staticmethod
    def now():
        return time.monotonic()

    @staticmethod
    def sleep(seconds):
        time.sleep(seconds)


class HttpClient:
    def __init__(self, base_url, secret_key, workspace_key, max_retries, timeout=10, clock=None):
        self.base_url = base_url
        self.secret_key = secret_key
        self.workspace_key = workspace_key
        self.max_retries = max_retries
        self.timeout = timeout
        self.clock = clock or RetryClock()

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
        self.idempotency_key = uuid.uuid4() if self.is_write else None

    def execute(self):
        clock = self.http_client.clock
        started_at = clock.now()
        retry_count = 0
        retries_after_other_failures = 0
        waited = 0
        outcome_is_unknown = False
        while True:
            try:
                response = self.try_execute()
            except SeatsioException as e:
                outcome_is_unknown = outcome_is_unknown or is_lost_response(e.cause)
                if not self.should_retry_failure(e.cause):
                    raise self.with_outcome(e, outcome_is_unknown)
                failure = e
                retry_after = 0
                server_was_not_ready = False
            else:
                if self.is_success(response):
                    return SeatsioResponse(self, response)
                outcome_is_unknown = self.outcome_is_unknown_after(response, outcome_is_unknown)
                failure = SeatsioException.from_response(self, response)
                if not self.should_retry(response) or self.could_run_a_write_that_may_have_run_again(response, outcome_is_unknown):
                    raise self.with_outcome(failure, outcome_is_unknown)
                retry_after = retry_after_seconds(response)
                server_was_not_ready = self.server_was_not_ready(response)
            if not server_was_not_ready and retries_after_other_failures >= self.max_retries_after_other_failures():
                raise self.with_outcome(failure, outcome_is_unknown)
            delay = self.delay_before_retry(retry_count, retry_after, started_at, waited)
            if delay is None:
                raise self.with_outcome(failure, outcome_is_unknown)
            clock.sleep(delay)
            if clock.now() - started_at > RETRY_DEADLINE_SECONDS:
                raise self.with_outcome(failure, outcome_is_unknown)
            waited += delay
            retry_count += 1
            if not server_was_not_ready:
                retries_after_other_failures += 1

    def server_was_not_ready(self, response):
        return response.status_code == 429 or (self.is_write and is_key_in_use(response))

    def max_retries_after_other_failures(self):
        return min(MAX_RETRIES_AFTER_OTHER_FAILURES, self.http_client.max_retries)

    def delay_before_retry(self, retry_count, retry_after, started_at, waited):
        remaining_wait = MAX_TOTAL_WAIT_SECONDS - waited
        if retry_count >= self.http_client.max_retries or remaining_wait <= 0:
            return None
        if retry_after > MAX_RETRY_AFTER_SECONDS or retry_after > remaining_wait:
            return None
        delay = min(max(backoff_delay(retry_count), retry_after), remaining_wait)
        if self.http_client.clock.now() + delay - started_at > RETRY_DEADLINE_SECONDS:
            return None
        return delay

    def is_success(self, response):
        return response.status_code < (300 if self.is_write else 400)

    def outcome_is_unknown_after(self, response, outcome_was_unknown):
        if response.status_code in STATUSES_ANSWERED_BEFORE_THE_WRITE:
            return outcome_was_unknown
        unknown = response.status_code < 400 or response.status_code >= 500 or is_key_in_use(response)
        return unknown or (outcome_was_unknown and not key_was_handled(response))

    def with_outcome(self, exception, outcome_is_unknown):
        return exception.with_outcome(self.idempotency_key, self.is_write and outcome_is_unknown)

    def should_retry(self, response):
        if self.server_was_not_ready(response):
            return True
        if response.status_code < 500:
            return False
        return not self.is_write or key_status(response) == "executed"

    def could_run_a_write_that_may_have_run_again(self, response, outcome_is_unknown):
        return self.is_write and outcome_is_unknown and key_was_ignored(response)

    def should_retry_failure(self, cause):
        return is_never_sent(cause) or (not self.is_write and is_lost_response(cause) and not is_client_read_timeout(cause))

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


class SeatsioResponse:

    def __init__(self, request, response):
        self._request = request
        self._response = response

    def json(self, **kwargs):
        try:
            return self._response.json(**kwargs)
        except ValueError as cause:
            raise self._request.with_outcome(SeatsioException(self._request, cause=cause), True)

    def __getattr__(self, name):
        return getattr(self._response, name)


def is_lost_response(cause):
    return not is_never_sent(cause) and (isinstance(cause, (
        requests.exceptions.ConnectionError,
        requests.exceptions.ReadTimeout,
        requests.exceptions.ChunkedEncodingError,
        requests.exceptions.ContentDecodingError
    )) or failed_to_parse_the_response_headers(cause))


def failed_to_parse_the_response_headers(cause):
    return any(isinstance(error, InvalidHeader) for error in causes_of(cause))


def is_client_read_timeout(cause):
    return isinstance(cause, requests.exceptions.ReadTimeout) or timed_out_reading_the_body(cause)


def timed_out_reading_the_body(cause):
    return isinstance(cause, requests.exceptions.ConnectionError) and \
        any(isinstance(error, ReadTimeoutError) for error in causes_of(cause))


def failed_certificate_verification(cause):
    return any(isinstance(error, (ssl.SSLCertVerificationError, CertificateError)) for error in causes_of(cause))


def causes_of(error):
    while isinstance(error, BaseException):
        yield error
        error = next((candidate for candidate in direct_causes(error) if isinstance(candidate, BaseException)), None)


def direct_causes(error):
    yield getattr(error, "reason", None)
    yield error.__cause__
    yield error.args[0] if error.args else None


def is_never_sent(cause):
    if isinstance(cause, requests.exceptions.ConnectTimeout):
        return True
    if isinstance(cause, requests.exceptions.SSLError):
        return failed_certificate_verification(cause)
    if isinstance(cause, requests.exceptions.ProxyError):
        return failed_to_connect(cause) or failed_certificate_verification(cause)
    if isinstance(cause, requests.exceptions.ConnectionError):
        return failed_to_connect(cause)
    return False


def failed_to_connect(cause):
    return any(isinstance(error, ConnectTimeoutError) for error in causes_of(cause))


def key_status(response):
    return response.headers.get("Idempotency-Key-Status", "").strip().lower()


def key_was_ignored(response):
    return key_status(response) == "ignored"


def key_was_handled(response):
    return key_status(response) != "" and not key_was_ignored(response)


def is_key_in_use(response):
    return response.status_code == 409 and "IDEMPOTENCY_KEY_IN_USE" in SeatsioException.error_codes(response)


def backoff_delay(retry_count):
    full_delay = (2 ** (retry_count + 2)) / 10.0
    return random.uniform(full_delay / 2, full_delay)


def retry_after_seconds(response):
    try:
        return max(int(response.headers.get("Retry-After", "0")), 0)
    except ValueError:
        return 0
