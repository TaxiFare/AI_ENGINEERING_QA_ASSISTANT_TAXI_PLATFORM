"""Metrics for requests, LLM usage, retrieval and review outcomes.
Labels never carry user input: routes are recorded as path templates.
"""

from collections import defaultdict
from datetime import datetime, timezone

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)

# Model calls take seconds, so the buckets reach further than the web defaults.
BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 80)


class Metrics:
    content_type = CONTENT_TYPE_LATEST

    def __init__(self, registry: CollectorRegistry | None = None):
        self.registry = registry or CollectorRegistry()
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.http_requests = Counter(
            "qa_http_requests",
            "HTTP requests handled",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.http_duration = Histogram(
            "qa_http_request_duration_seconds",
            "HTTP request duration",
            ["method", "route"],
            buckets=BUCKETS,
            registry=self.registry,
        )
        self.llm_calls = Counter(
            "qa_llm_calls", "Model calls", ["model", "outcome"], registry=self.registry
        )
        self.llm_duration = Histogram(
            "qa_llm_call_duration_seconds",
            "Model call duration",
            ["model"],
            buckets=BUCKETS,
            registry=self.registry,
        )
        self.llm_tokens = Counter(
            "qa_llm_tokens",
            "Tokens used",
            ["model", "direction"],
            registry=self.registry,
        )
        self.llm_cost = Counter(
            "qa_llm_cost_usd",
            "Estimated cost of priced model calls",
            ["model"],
            registry=self.registry,
        )
        self.llm_unpriced = Counter(
            "qa_llm_unpriced_calls",
            "Model calls without a cost estimate",
            ["model"],
            registry=self.registry,
        )
        self.llm_fallbacks = Counter(
            "qa_llm_fallbacks",
            "Model calls answered by a fallback model of the proxy",
            ["model"],
            registry=self.registry,
        )
        self.reviews = Counter(
            "qa_reviews", "Reviews processed", ["status"], registry=self.registry
        )
        self.rag_searches = Counter(
            "qa_rag_searches", "Retrieval searches", ["kind", "outcome"],
            registry=self.registry,
        )
        self.rag_duration = Histogram(
            "qa_rag_search_duration_seconds", "Retrieval search duration", ["kind"],
            buckets=BUCKETS, registry=self.registry,
        )
        self.rag_results = Histogram(
            "qa_rag_search_results", "Passages returned by successful retrieval searches",
            ["kind"], buckets=(0, 1, 2, 3, 5, 10, 20, 50, 100),
            registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)

    def summary(self) -> dict:
        """Aggregate the counters of this process for the UI."""
        samples: dict[str, list] = defaultdict(list)
        for family in self.registry.collect():
            for sample in family.samples:
                samples[sample.name].append(sample)

        def total(name: str, **labels: str) -> float:
            return sum(
                sample.value
                for sample in samples[name]
                if all(sample.labels.get(key) == value for key, value in labels.items())
            )

        def average_ms(prefix: str, **labels: str) -> float | None:
            count = total(f"{prefix}_count", **labels)
            return (
                round(1000 * total(f"{prefix}_sum", **labels) / count, 1)
                if count
                else None
            )

        routes = sorted(
            {
                (s.labels["method"], s.labels["route"])
                for s in samples["qa_http_requests_total"]
            }
        )
        calls = total("qa_llm_calls_total")
        unpriced = total("qa_llm_unpriced_calls_total")
        priced = total("qa_llm_calls_total", outcome="success") - unpriced
        kinds = sorted({s.labels["kind"] for s in samples["qa_rag_searches_total"]})
        return {
            "since": self.started_at,
            "requests": {
                "total": int(total("qa_http_requests_total")),
                "routes": [
                    {
                        "method": method,
                        "route": route,
                        "count": int(
                            total("qa_http_requests_total", method=method, route=route)
                        ),
                        "errors": int(
                            sum(
                                s.value
                                for s in samples["qa_http_requests_total"]
                                if s.labels["method"] == method
                                and s.labels["route"] == route
                                and s.labels["status"].startswith(("4", "5"))
                            )
                        ),
                        "average_ms": average_ms(
                            "qa_http_request_duration_seconds",
                            method=method,
                            route=route,
                        ),
                    }
                    for method, route in routes
                ],
            },
            "llm": {
                "calls": int(calls),
                "errors": int(total("qa_llm_calls_total", outcome="error")),
                "input_tokens": int(total("qa_llm_tokens_total", direction="input")),
                "output_tokens": int(total("qa_llm_tokens_total", direction="output")),
                "average_ms": average_ms("qa_llm_call_duration_seconds"),
                "cost_usd": (
                    round(total("qa_llm_cost_usd_total"), 6) if priced > 0 else None
                ),
                "unpriced_calls": int(unpriced),
                "fallbacks": int(total("qa_llm_fallbacks_total")),
            },
            "reviews": {
                s.labels["status"]: int(s.value) for s in samples["qa_reviews_total"]
            },
            "rag": {
                "searches": int(total("qa_rag_searches_total")),
                "empty": int(total("qa_rag_searches_total", outcome="empty")),
                "errors": int(total("qa_rag_searches_total", outcome="error")),
                "fallbacks": int(total("qa_rag_searches_total", outcome="fallback")),
                "returned_passages": int(total("qa_rag_search_results_sum")),
                "average_ms": average_ms("qa_rag_search_duration_seconds"),
                "by_kind": [
                    {
                        "kind": kind,
                        "searches": int(total("qa_rag_searches_total", kind=kind)),
                        "empty": int(total("qa_rag_searches_total", kind=kind, outcome="empty")),
                        "errors": int(total("qa_rag_searches_total", kind=kind, outcome="error")),
                        "fallbacks": int(total("qa_rag_searches_total", kind=kind, outcome="fallback")),
                        "returned_passages": int(total("qa_rag_search_results_sum", kind=kind)),
                        "average_ms": average_ms("qa_rag_search_duration_seconds", kind=kind),
                    }
                    for kind in kinds
                ],
            },
        }


metrics = Metrics()
