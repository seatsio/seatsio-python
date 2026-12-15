class SeatsioException(Exception):
    idempotency_key = None

    _outcome_is_unknown = False

    @property
    def outcome_is_unknown(self):
        return self._outcome_is_unknown

    def __init__(self, request, response=None, cause=None):
        body = self.__json_body(response)
        self.errors = self.__errors_of(body) or None
        self.requestId = body.get("requestId")
        self.cause = cause
        messages = self.__messages_of(self.errors or [])
        if messages:
            self.message = ", ".join(messages) + "."
        else:
            self.message = "Error while executing " + request.http_method + " " + request.url
        super(SeatsioException, self).__init__(self.message)

    def with_outcome(self, idempotency_key, outcome_is_unknown):
        self.idempotency_key = idempotency_key
        self._outcome_is_unknown = outcome_is_unknown
        return self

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
    def __errors_of(body):
        errors = body.get("errors")
        return [error for error in errors if isinstance(error, dict)] if isinstance(errors, list) else []

    @staticmethod
    def error_codes(response):
        return [error.get("code") for error in SeatsioException.__errors_of(SeatsioException.__json_body(response))]

    @staticmethod
    def __is_best_available_objects_not_found(response):
        return "BEST_AVAILABLE_OBJECTS_NOT_FOUND" in SeatsioException.error_codes(response)

    @staticmethod
    def __messages_of(errors):
        return [error["message"] for error in errors if isinstance(error.get("message"), str)]


class RateLimitExceededException(SeatsioException):

    def __init__(self, request, response=None, cause=None):
        super(RateLimitExceededException, self).__init__(request, response, cause)

class BestAvailableObjectsNotFoundException(SeatsioException):

    def __init__(self, request, response=None, cause=None):
        super(BestAvailableObjectsNotFoundException, self).__init__(request, response, cause)
