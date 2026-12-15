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
    def __errors_of(body):
        errors = body.get("errors")
        return [error for error in errors if isinstance(error, dict)] if isinstance(errors, list) else []

    @staticmethod
    def __is_best_available_objects_not_found(response):
        errors = SeatsioException.__errors_of(SeatsioException.__json_body(response))
        return any(error.get("code") == "BEST_AVAILABLE_OBJECTS_NOT_FOUND" for error in errors)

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
