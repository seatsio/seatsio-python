# seatsio-python, the official Seats.io Python SDK

[![Build](https://github.com/seatsio/seatsio-python/workflows/Build/badge.svg)](https://github.com/seatsio/seatsio-python/actions/workflows/build.yml)
[![PyPI version](https://badge.fury.io/py/seatsio.svg)](https://badge.fury.io/py/seatsio)

This is the official Python SDK for the [Seats.io V2 REST API](https://docs.seats.io/docs/api-overview), supporting Python 3.10 or newer. 

## Installing

```
pip install seatsio
```

Or:

```
uv add seatsio
```

## Versioning

seatsio-python follows semver since v50.2.0.


## Usage

### General instructions

To use this library, you'll need to create a `seatsio.Client`:

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
...
```

You can find your _workspace secret key_ in the [settings section of the workspace](https://app.seats.io/workspace-settings).

The region should correspond to the region of your account:

- `seatsio.Region.EU()`: Europe
- `seatsio.Region.NA()`: North-America
- `seatsio.Region.SA()`: South-America
- `seatsio.Region.OC()`: Oceania

If you're unsure about your region, have a look at your [company settings page](https://app.seats.io/company-settings).

### Creating a chart and an event

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
chart = client.charts.create()
event = client.events.create(chart.key)
```

### Booking objects

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
client.events.book(event.key, ["A-1", "A-2"])
```

### Releasing objects

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
client.events.release(event.key, ["A-1", "A-2"])
```

### Booking objects that have been held

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
client.events.book(event.key, ["A-1", "A-2"], hold_token="a-hold-token")
```

### Changing object status

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
client.events.change_object_status("<EVENT KEY>", ["A-1", "A-2"], "my-custom-status")
```

### Retrieving object category and status (and other information)

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
object_infos = client.events.retrieve_object_infos(event.key, ["A-1", "A-2"])

print(object_infos["A-1"].category_key)
print(object_infos["A-1"].category_label)
print(object_infos["A-1"].status)

print(object_infos["A-2"].category_key)
print(object_infos["A-2"].category_label)
print(object_infos["A-2"].status)
```

### Listing a chart's categories

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
category_list = client.charts.list_categories(<chart key>)
for category in category_list:
  print(category.label)
```

### Updating a category

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
client.charts.update_category(chart_key=chart.key, category_key=1, label="Updated label", color="#bbbbbb", accessible=True)
```

### Listing all charts

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key")
charts = client.charts.list()
for chart in charts:
  print("Chart: " + chart.key)
```

Note: `list()` returns a `PagedIterator`, which under the hood calls the seats.io API to fetch charts page by page. So multiple API calls may be done underneath to fetch all charts.

### Listing charts page by page

E.g. to show charts in a paginated list on a dashboard.

Each page contains an `items` array of charts, and `next_page_starts_after` and `previous_page_ends_before` properties. Those properties are the chart IDs after which the next page starts or the previous page ends.

```python
# ... user initially opens the screen ...

firstPage = client.charts.list_first_page()
for chart in firstPage.items:
  print("Chart: " + chart.key)
```

```python
# ... user clicks on 'next page' button ...

nextPage = client.charts.list_page_after(firstPage.next_page_starts_after)
for chart in nextPage.items:
  print("Chart: " + chart.key)
```

```python
# ... user clicks on 'previous page' button ...

previousPage = client.charts.list_page_before(nextPage.previous_page_ends_before)
for chart in previousPage.items:
  print("Chart: " + chart.key)
```

### Creating a workspace

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-company-admin-key")
client.workspaces.create("a workspace")
```

### Creating a chart and an event with the company admin key

```python
import seatsio
# company admin key can be found on https://app.seats.io/company-settings
# workspace public key can be found on https://app.seats.io/workspace-settings
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-company-admin-key", workspace_key="my-workspace-public-key")
chart = client.charts.create()
event = client.events.create(chart.key)
```

## Error handling

When an API call results in a 4xx or 5xx error (e.g. when a chart could not be found), a SeatsioException is raised.

This exception contains a message string describing what went wrong, and also two other properties:

- `errors`: a list of errors (containing a code and a message) that the server returned. In most cases, this list will contain only one element. It is `None` when the response had no error objects, for example when no response arrived.
- `requestId`: the identifier of the request you made. Please mention this to us when you have questions, as it will make debugging easier. It is `None` when the response didn't contain one.

For a write, it also has `idempotency_key` (the key that was sent, see [Idempotency](#idempotency)) and `outcome_is_unknown` (see [Unknown outcome](#unknown-outcome)).

## Idempotency

Every write (in this SDK, every `POST` and `DELETE`) is sent with an `Idempotency-Key` header, a v4 UUID generated by the client. When idempotency is turned on for your company, the server executes a request with a given key at most once, and replays the original response when it receives the same request with the same key again. The server keeps a key for 10 minutes. When idempotency is off, the server ignores the key and says so in the `Idempotency-Key-Status: ignored` response header. Idempotency can be turned on or off at any time, so the client never assumes that the server honours the key.

## Automatic retries

The client retries a request automatically, with the same idempotency key, when:

- the request didn't reach the server (for example, the connection was refused, or the connection could not be opened in time);
- the server was rate limiting (`429 - Too Many Requests`);
- an earlier request with the same key was still being executed (`409` with error code `IDEMPOTENCY_KEY_IN_USE`);
- the server had an internal error (`5xx`): a `GET` always, a `POST` or `DELETE` only when the response has `Idempotency-Key-Status: executed`, which means the server ran the write under its key and will replay or run it once on a retry;
- the response to a `GET` was lost (for example, a connection reset). A `GET` that hits the client's read timeout is not retried: a query that took too long once will most likely take too long again.

A `POST` or `DELETE` is not retried after a lost response, or after a `5xx` without `Idempotency-Key-Status: executed` (for example, a `502` or `504` from a load balancer, or a `5xx` marked `ignored`). The write may have run, and if the server didn't honour the key, a retry would run it again. The client raises the exception at once, with `outcome_is_unknown` set to `True`. For the same reason, once a `POST` or `DELETE` may have run, the client stops retrying it as soon as a response says `Idempotency-Key-Status: ignored`, even a `429`.

A TLS handshake that times out is not retried either, for any method: `requests` reports it as a read timeout, the same error as a server that got the request but answered too late. For a `POST` or `DELETE`, `outcome_is_unknown` is `True`.

Other errors are not retried. A redirect on a write is not followed: it results in a `SeatsioException`.

The wait between retries grows exponentially and is randomized (jitter), so that concurrent clients don't retry in lockstep. When the response has a `Retry-After` header in seconds, the client waits at least that long. If `Retry-After` is more than 30 seconds (for example, when a daily limit was reached), the client doesn't wait and raises the exception for that response right away.

By default the client retries 5 times before giving up. Only rate limiting (`429`) and a write whose key is still in use (`409` with `IDEMPOTENCY_KEY_IN_USE`) get all of them: after any other failure, the client retries at most 2 times, so that a call doesn't pile up attempts (each of which can wait the full 10-second timeout) while the server is in trouble. The waits of one call add up to at most 60 seconds: when that limit is reached, the client gives up even if retries are left. When it gives up, it raises the exception for the last attempt, with the underlying `requests` exception as its `cause` when no response arrived: a `RateLimitExceededException` (a subclass of `SeatsioException`) for a `429`, a `SeatsioException` otherwise.

To change the maximum number of retries, create the `Client` as follows. The maximum can't be more than 5: a higher value counts as 5, so every retry of a write is sent well within the 10 minutes the server keeps its key. A value below 2 also lowers the limit for the other failures:

```python
import seatsio
client = seatsio.Client(seatsio.Region.EU(), secret_key="my-workspace-secret-key", max_retries=3)
```

Passing in 0 disables automatic retries completely.

### Unknown outcome

If a `POST` or `DELETE` raises a `SeatsioException` with `e.outcome_is_unknown` set to `True`, it may or may not have been executed. Check whether it was (for example, look the event up) before you call it again: a new call gets a new key, so the server executes it again.

`outcome_is_unknown` is `True` when an attempt's response was lost, or was a `5xx`, a redirect or `IDEMPOTENCY_KEY_IN_USE`, or was a success whose body isn't valid JSON, and no later attempt got a definite answer from a server that honoured the key. It is `False` when the server decided on the request (for example, a validation error), or when the client can tell that no attempt reached the server (a TLS handshake that timed out counts as a lost response, see [Automatic retries](#automatic-retries)). A `401`, `403` or `407` on a retry leaves it `True`: an authentication check or a proxy answered before the request reached the write. So does any other `4xx` on a retry that has no `Idempotency-Key-Status` header, or has it set to `ignored`: such an answer doesn't come from a server that checked the key, so it says nothing about the earlier attempt. For a `GET` it is always `False`.
