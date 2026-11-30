import time
import random
import logging
from functools import wraps
from threading import RLock
import requests

# Assuming PolymarketAPIError is defined in client.py, but to avoid circular import,
# we define a base class here or pass the exception type. For simplicity, we'll
# just check for the attribute.
# from .client import PolymarketAPIError 

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

RETRYABLE_EXCEPTIONS = (
    requests.exceptions.HTTPError, 
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.RequestException
)

def is_retryable_http_error(e):
    if isinstance(e, requests.exceptions.HTTPError):
        # Only retry on server-side errors (5xx)
        return 500 <= e.response.status_code < 600
    return True

def retry_with_backoff(retries=5, base_delay=1.0, max_delay=60.0, jitter=True):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            delay = base_delay
            for i in range(retries):
                try:
                    return func(*args, **kwargs)
                except RETRYABLE_EXCEPTIONS as e:
                    if not is_retryable_http_error(e) or i == retries - 1:
                        raise
                    logging.warning(f"Request failed. Retrying in {delay:.2f} seconds. Error: {e}")
                    time.sleep(delay)
                    delay = min(delay * 2, max_delay)
                    if jitter:
                        delay += random.uniform(0, delay * 0.1)
            raise Exception("Retries exceeded") # Should not be reached
        return wrapper
    return decorator

class RateLimiter:
    # ... (no changes needed)
    def __init__(self, requests_per_second: float):
        self.rate = 1.0 / requests_per_second
        self.last_request_time = 0
        self.lock = RLock()

    def wait(self):
        with self.lock:
            current_time = time.monotonic()
            elapsed = current_time - self.last_request_time
            if elapsed < self.rate:
                time.sleep(self.rate - elapsed)
            self.last_request_time = time.monotonic()

class CircuitBreaker:
    def __init__(self, failure_threshold=5, recovery_timeout=30):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.failures = 0
        self.state = "CLOSED"
        self.last_failure_time = 0
        self.lock = RLock()

    def __call__(self, func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            with self.lock:
                if self.state == "OPEN":
                    if time.monotonic() - self.last_failure_time > self.recovery_timeout:
                        self.state = "HALF_OPEN"
                    else:
                        raise Exception("Circuit is open.")

            try:
                result = func(*args, **kwargs)
                with self.lock:
                    self.failures = 0
                    if self.state == "HALF_OPEN":
                        self.state = "CLOSED"
                return result
            except RETRYABLE_EXCEPTIONS as e:
                # Only count retryable errors as failures
                if is_retryable_http_error(e):
                    with self.lock:
                        self.failures += 1
                        if self.failures >= self.failure_threshold:
                            self.state = "OPEN"
                            self.last_failure_time = time.monotonic()
                raise e # Re-raise the original exception
            except Exception as e:
                # For non-retryable exceptions (like our custom API error),
                # just re-raise without affecting the circuit breaker.
                raise e
        return wrapper
