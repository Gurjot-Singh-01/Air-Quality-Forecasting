"""File and HTTP I/O. The only module that talks to the network or touches Parquet.

Two silent failure modes were found while verifying the data source, and both are
guarded here rather than in each collector:

1. **A truncated response is still HTTP 200.** The XKDR demo key caps a query at
   10,000 rows and answers ``200`` with ``x-truncated: true``. Treating that as
   success would silently train on a partial year.
2. **An empty response is still HTTP 200.** A multi-station query
   (``station=a,b,c``) returns 200 with zero rows. Treating that as success would
   silently produce an empty dataset.

There is also one silent *corruption* mode: ``collected_at`` is a **naive**
timestamp in Indian Standard Time. Any code that calls ``tz_localize`` with the
wrong zone, or forgets it entirely, produces timestamps that look plausible and
are 5.5 hours wrong. :func:`to_utc` is the only place allowed to do that
conversion, and it demands an explicit source timezone.

A ``User-Agent`` header is mandatory: Cloudflare answers ``403 error code: 1010``
to requests without one, even when the API key is valid.
"""

from __future__ import annotations

import logging
import os
import time
import warnings
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from airquality.config import PROJECT_ROOT, load_config

logger = logging.getLogger(__name__)

#: Sentinel meaning "use ``api.xkdr_demo_key`` from the config". ``None`` passed
#: explicitly means "no demo key at all", which makes :func:`api_key` raise.
_DEMO_KEY_FROM_CONFIG = object()

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

_API_SETTINGS: dict[str, Any] | None = None


class FetchError(RuntimeError):
    """An HTTP request failed, or returned something we refuse to guess about."""


class TruncatedResponseError(FetchError):
    """The server returned HTTP 200 but flagged the payload as truncated."""


class InsufficientRowsError(FetchError):
    """The server returned fewer rows than the caller requires."""


# --------------------------------------------------------------------------
# settings and keys
# --------------------------------------------------------------------------
def api_settings() -> Mapping[str, Any]:
    """Timeout, retry and identity settings from ``configs/config.yaml``."""
    global _API_SETTINGS
    if _API_SETTINGS is None:
        _API_SETTINGS = dict(load_config().api)
    return _API_SETTINGS


def api_key(
    env_var: str | None = None, *, demo_key: str | None | object = _DEMO_KEY_FROM_CONFIG
) -> str:
    """Return the key named by ``api.xkdr_key_env``, falling back to the demo key.

    Both names come from ``configs/config.yaml`` — ``api.xkdr_key_env`` and
    ``api.xkdr_demo_key`` — so the YAML is the single source of truth and this
    module holds no key literal. The demo key is published on the vendor's front
    page and is **not** a secret, which is why keeping it in the config is fine.

    ``env_var=`` overrides the variable name; ``demo_key=None`` disables the
    fallback so a missing key raises instead of silently going row-capped.

    The fallback is loud on purpose: the demo key is capped at 10,000 rows per
    query and cannot fetch non-2024 bulk Parquet, which is exactly the kind of
    limitation that is easy to forget halfway through a download.
    """
    settings = api_settings()
    name = env_var or str(settings["xkdr_key_env"])
    fallback = settings["xkdr_demo_key"] if demo_key is _DEMO_KEY_FROM_CONFIG else demo_key
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if not fallback:
        raise FetchError(f"{name} is not set and no demo key is allowed for this endpoint")
    warnings.warn(
        f"{name} is not set: falling back to the public XKDR demo key. It is capped at "
        "10,000 rows per query and cannot download non-2024 bulk Parquet. Put a personal "
        "key in .env to fetch full history.",
        RuntimeWarning,
        stacklevel=2,
    )
    return str(fallback)


def request_headers(
    api_key_value: str | None = None, extra: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Headers every request must carry. The User-Agent is not optional."""
    settings = api_settings()
    headers = {
        "User-Agent": str(settings["user_agent"]),
        "Accept": "application/json",
    }
    if api_key_value:
        headers["Authorization"] = f"Bearer {api_key_value}"
    if extra:
        headers.update(extra)
    return headers


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def request(
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    api_key_value: str | None = None,
    extra_headers: Mapping[str, str] | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
    backoff: float | None = None,
    session: requests.Session | None = None,
) -> requests.Response:
    """GET ``url`` with a timeout, a User-Agent, and bounded exponential backoff.

    Retries only on 429 and 5xx. Any other non-200 raises :class:`FetchError`
    with a slice of the body, because the body is usually the error message.
    """
    settings = api_settings()
    timeout = float(settings["timeout_seconds"] if timeout is None else timeout)
    attempts = int(settings["max_retries"] if max_retries is None else max_retries)
    delay = float(settings["backoff_seconds"] if backoff is None else backoff)
    headers = request_headers(api_key_value, extra_headers)
    client = session or requests

    last_error: str | None = None
    for attempt in range(attempts + 1):
        try:
            response = client.get(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt >= attempts:
                break
            logger.warning("request failed (%s), retrying in %.1fs", last_error, delay * 2**attempt)
            time.sleep(delay * 2**attempt)
            continue

        if response.status_code == 200:
            return response
        if response.status_code in RETRYABLE_STATUS and attempt < attempts:
            logger.warning(
                "HTTP %s from %s, retrying in %.1fs", response.status_code, url, delay * 2**attempt
            )
            time.sleep(delay * 2**attempt)
            continue
        raise FetchError(
            f"GET {url} failed with HTTP {response.status_code}: {response.text[:300]}"
        )

    raise FetchError(f"GET {url} failed after {attempts + 1} attempts: {last_error}")


def request_json(url: str, **kwargs: Any) -> tuple[Any, requests.Response]:
    """GET JSON and return ``(payload, response)``.

    The response comes back so callers can run :func:`assert_not_truncated` and
    :func:`assert_rows` on it. Returning only the payload would make the guards
    easy to forget.
    """
    response = request(url, **kwargs)
    try:
        return response.json(), response
    except ValueError as exc:
        raise FetchError(f"GET {url} did not return JSON: {response.text[:300]}") from exc


def request_csv(url: str, **kwargs: Any) -> pd.DataFrame:
    """GET a CSV endpoint and return it as a DataFrame."""
    response = request(url, **kwargs)
    from io import StringIO

    try:
        return pd.read_csv(StringIO(response.text))
    except Exception as exc:  # pandas raises several unrelated types here
        raise FetchError(f"GET {url} did not return parseable CSV") from exc


# --------------------------------------------------------------------------
# response guards
# --------------------------------------------------------------------------
def _headers_of(response: Any) -> Mapping[str, str]:
    headers = getattr(response, "headers", None)
    if headers is None:
        raise FetchError("response has no headers; the guards need a real response object")
    # Case-insensitive lookup without assuming dict type.
    return {str(key).lower(): str(value) for key, value in dict(headers).items()}


def row_count(response: Any) -> int:
    """Rows reported by ``x-row-count``, then ``meta.rows``, then the JSON array."""
    headers = _headers_of(response)
    if "x-row-count" in headers and headers["x-row-count"].strip():
        try:
            return int(headers["x-row-count"])
        except ValueError as exc:
            raise FetchError(f"unparseable x-row-count: {headers['x-row-count']!r}") from exc

    payload: Any = None
    decoder = getattr(response, "json", None)
    if callable(decoder):
        try:
            payload = decoder()
        except Exception:  # noqa: BLE001 - body may not be JSON at all
            payload = None

    if isinstance(payload, dict):
        meta = payload.get("meta")
        if isinstance(meta, dict) and isinstance(meta.get("rows"), int):
            return int(meta["rows"])
        data = payload.get("data")
        if isinstance(data, list):
            return len(data)
    if isinstance(payload, list):
        return len(payload)
    raise FetchError("cannot determine row count: no x-row-count header and no row array")


def assert_not_truncated(response: Any) -> None:
    """Raise if the server flagged the payload as truncated.

    ``x-truncated: true`` on a 200 is the demo-key row cap and the most likely
    way to end up with a silently partial dataset.
    """
    headers = _headers_of(response)
    flag = headers.get("x-truncated", "false").strip().lower()
    if flag == "true":
        reported = headers.get("x-row-count", "unknown")
        raise TruncatedResponseError(
            "response is truncated (x-truncated: true, x-row-count: "
            f"{reported}). Narrow the request or use a key without a row cap."
        )
    if flag not in {"false", ""}:
        raise FetchError(f"unexpected x-truncated value: {flag!r}")


def assert_rows(response: Any, expected_min: int = 1) -> int:
    """Raise unless the response contains at least ``expected_min`` rows.

    Catches the multi-station-query trap: HTTP 200, zero rows, no error.
    """
    count = row_count(response)
    if count < expected_min:
        raise InsufficientRowsError(
            f"expected at least {expected_min} rows, got {count}. "
            "A zero-row 200 usually means the query was malformed (for example "
            "several stations in one request)."
        )
    return count


# --------------------------------------------------------------------------
# time
# --------------------------------------------------------------------------
def to_utc(
    frame_or_series: pd.DataFrame | pd.Series,
    column: str = "collected_at",
    *,
    source_timezone: str = "Asia/Kolkata",
) -> pd.Series:
    """Convert a naive local timestamp column to UTC.

    XKDR ships ``collected_at`` as a **naive** timestamp in Indian Standard Time
    (UTC+05:30). ``tz_localize`` on a naive series attaches a zone without
    shifting the clock; ``tz_convert`` alone raises. Doing either half right
    yields timestamps that look plausible and are 5.5 hours wrong, which would
    shift every feature against the weather data by five and a half hours and be
    almost invisible in a plot.

    The source zone is always explicit, and an already-aware series is rejected
    rather than silently reinterpreted.
    """
    series = (
        frame_or_series[column] if isinstance(frame_or_series, pd.DataFrame) else frame_or_series
    )
    if not pd.api.types.is_datetime64_any_dtype(series):
        raise TypeError(f"{column} must be a datetime column, got {series.dtype}")
    if isinstance(series.dtype, pd.DatetimeTZDtype):
        raise ValueError(
            f"{column} is already timezone-aware ({series.dt.tz}); refusing to reinterpret it"
        )
    if not source_timezone:
        raise ValueError("source_timezone must be explicit: guessing corrupts the data")
    localised = series.dt.tz_localize(
        ZoneInfo(source_timezone), ambiguous="raise", nonexistent="shift_forward"
    )
    return localised.dt.tz_convert("UTC")


def to_local(utc_series: pd.Series, *, timezone: str = "Asia/Kolkata") -> pd.Series:
    """Convert an aware UTC series to local time (for display only)."""
    if not isinstance(utc_series.dtype, pd.DatetimeTZDtype):
        raise ValueError("to_local expects a timezone-aware series; use to_utc first")
    return utc_series.dt.tz_convert(ZoneInfo(timezone))


# --------------------------------------------------------------------------
# Parquet
# --------------------------------------------------------------------------
def resolve_path(path: str | Path) -> Path:
    """Resolve a possibly-relative path against the project root."""
    candidate = Path(path)
    return candidate if candidate.is_absolute() else (PROJECT_ROOT / candidate)


def _raw_root() -> Path:
    return load_config().paths.raw


def write_parquet(
    frame: pd.DataFrame,
    path: str | Path,
    *,
    overwrite: bool = False,
    compression: str = "zstd",
) -> Path:
    """Write a DataFrame to Parquet, creating parent directories.

    The ``data/raw`` layer is immutable: an existing raw file is never replaced,
    whatever ``overwrite`` says. Raw data must be re-fetchable from the source,
    not quietly rewritten by a later run.
    """
    destination = resolve_path(path)
    raw_root = _raw_root()
    if destination.exists() and (raw_root == destination or raw_root in destination.parents):
        raise FileExistsError(
            f"{destination} already exists in the immutable raw layer; "
            "delete it deliberately if it is genuinely wrong"
        )
    if destination.exists() and not overwrite:
        raise FileExistsError(f"{destination} already exists; pass overwrite=True to replace it")
    destination.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(destination, compression=compression, index=False)
    return destination


def read_parquet(path: str | Path, columns: list[str] | None = None) -> pd.DataFrame:
    """Read Parquet, optionally only the named columns (keeps 8 GB usable)."""
    source = resolve_path(path)
    if not source.is_file():
        raise FileNotFoundError(f"{source} does not exist")
    return pd.read_parquet(source, columns=columns)


def downcast(frame: pd.DataFrame) -> pd.DataFrame:
    """Shrink float64/int64 to the smallest safe dtype, to fit in 8 GB of RAM.

    A column is narrowed **only when every value survives the round trip
    exactly**: ``float64 -> float32 -> float64`` must reproduce the original
    value for every row (NaN compares equal to NaN), and ``int64 -> int32`` is
    only allowed when no value is missing and every value fits the int32 range.
    Anything else is left at full width, so a precision loss can never be silent.

    In practice this project's PM2.5 column narrows: µg/m³ values carry two
    decimals and stay far below ``float32``'s ~7 significant digits. Derived
    ratios such as ``pm25 / pm10`` usually do not, and stay float64 — which is
    exactly what the check is for. Datetimes, booleans and object columns are
    never touched.
    """
    result = frame.copy()
    for column in result.select_dtypes(include=["float64"]).columns:
        values = result[column]
        narrowed = values.astype("float32")
        if np.array_equal(narrowed.to_numpy(dtype="float64"), values.to_numpy(), equal_nan=True):
            result[column] = narrowed
    for column in result.select_dtypes(include=["int64"]).columns:
        values = result[column]
        if values.isna().any():
            continue
        if values.min() >= -(2**31) and values.max() < 2**31:
            result[column] = values.astype("int32")
    return result


def ensure_directories() -> None:
    """Create every configured directory that does not exist yet."""
    paths = load_config().paths
    for name in ("raw", "interim", "processed", "app", "models", "reports", "figures"):
        Path(getattr(paths, name)).mkdir(parents=True, exist_ok=True)
