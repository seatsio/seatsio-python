class SeatsioException(Exception):
    idempotency_key = None
    """The Idempotency-Key sent with a POST or DELETE, or None for a GET."""

    _outcome_is_unknown = False

    @property
    def outcome_is_unknown(self):
        """True when a POST or DELETE may or may not have been executed. Check whether it was before
        calling it again: a new call gets a new idempotency key, so the server executes it again."""
        return self._outcome_is_unknown

    def __init__(self, request, response=None, cause=None):
        body = self.__json_body(response)
        self.errors = body.get("errors") or None
        self.requestId = body.get("requestId")
        self.cause = cause
        if self.errors:
            self.message = self.__build_exception_message()
        else:
            self.message = "Error while executing " + request.http_method + " " + request.url
        super(SeatsioException, self).__init__(self.message)

    @staticmethod
    def __json_body(response):
        if response is None or "application/json" not in response.headers.get("content-type", ""):
            return {}
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @staticmethod
    def from_response(request, response):
        if response.status_code == 429:
            return RateLimitExceededException(request, response)
        elif SeatsioException.__is_best_available_objects_not_found(response):
            return BestAvailableObjectsNotFoundException(request, response)
        else:
            return SeatsioException(request, response)

    @staticmethod
    def __is_best_available_objects_not_found(response):
        if "application/json" not in response.headers.get("content-type", ""):
            return False
        body = response.json()
        if "errors" not in body:
            return False
        for error in body["errors"]:
            if isinstance(error, dict) and 'code' in error:
                if error['code'] == 'BEST_AVAILABLE_OBJECTS_NOT_FOUND':
                    return True
        return False

    def __build_exception_message(self):
        return ", ".join(self.__map_errors_to_message(self.errors)) + "."

    def __map_errors_to_message(self, errors):
        return list(map(lambda e: e.get("message"), errors))


class RateLimitExceededException(SeatsioException):

    def __init__(self, request, response=None, cause=None):
        super(RateLimitExceededException, self).__init__(request, response, cause)

class BestAvailableObjectsNotFoundException(SeatsioException):

    def __init__(self, request, response=None, cause=None):
        super(BestAvailableObjectsNotFoundException, self).__init__(request, response, cause)
