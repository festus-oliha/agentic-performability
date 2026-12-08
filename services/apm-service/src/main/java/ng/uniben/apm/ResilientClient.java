package ng.uniben.apm;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;
import io.github.resilience4j.timelimiter.TimeLimiter;
import io.github.resilience4j.timelimiter.TimeLimiterConfig;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;

/**
 * HTTP client for the downstream service, protected by Resilience4j patterns.
 *
 * Call order (outermost first): Retry -> CircuitBreaker -> Bulkhead -> TimeLimiter -> HTTP call.
 * This follows the decoration order recommended by Resilience4j.
 *
 * Patterns can be replaced at runtime (Phase 2 agents) without restarting the service:
 * a new set of instances is built and swapped in atomically; calls already in progress
 * finish with the old set.
 */
public final class ResilientClient {

    /** One immutable set of pattern instances built from one {@link ResilienceSettings}. */
    private record Patterns(ResilienceSettings settings, CircuitBreaker cb, Retry retry,
                            Bulkhead bulkhead, TimeLimiter timeLimiter) { }

    private final HttpClient http = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(2))
            .version(HttpClient.Version.HTTP_1_1)
            .build();

    private final String baseUrl;
    private final FaultInjector faults;
    private final AtomicReference<Patterns> current = new AtomicReference<>();

    private final Counter retries;
    private final Counter rejectedByBreaker;
    private final Counter rejectedByBulkhead;
    private final Counter timeouts;
    private final Counter downstreamFailures;

    public ResilientClient(String baseUrl, ResilienceSettings initial, MeterRegistry registry,
                           FaultInjector faults) {
        this.baseUrl = baseUrl.endsWith("/") ? baseUrl.substring(0, baseUrl.length() - 1) : baseUrl;
        this.faults = faults;

        retries = registry.counter("apm_resilience_retries");
        rejectedByBreaker = registry.counter("apm_resilience_cb_not_permitted");
        rejectedByBulkhead = registry.counter("apm_resilience_bulkhead_rejected");
        timeouts = registry.counter("apm_resilience_timeouts");
        downstreamFailures = registry.counter("apm_downstream_failures");

        // Gauges read whatever instance set is current, so they survive reconfiguration.
        Gauge.builder("apm_resilience_cb_state", current, r -> stateCode(r.get().cb().getState()))
                .description("0=closed, 1=open, 2=half-open, 3=disabled/forced")
                .register(registry);
        Gauge.builder("apm_resilience_cb_failure_rate", current, r -> r.get().cb().getMetrics().getFailureRate())
                .description("Current failure rate seen by the circuit breaker (%, -1 if not yet evaluated)")
                .register(registry);
        Gauge.builder("apm_resilience_bulkhead_available", current,
                        r -> r.get().bulkhead().getMetrics().getAvailableConcurrentCalls())
                .register(registry);
        Gauge.builder("apm_resilience_timeout_ms", current, r -> r.get().settings().timeoutMs())
                .register(registry);
        Gauge.builder("apm_resilience_retries_configured", current, r -> r.get().settings().retries())
                .register(registry);

        apply(initial);
    }

    public ResilienceSettings settings() {
        return current.get().settings();
    }

    /** Builds a fresh set of pattern instances from {@code s} and swaps it in. */
    public void apply(ResilienceSettings s) {
        s.validate();

        CircuitBreaker cb = CircuitBreaker.of("downstream", CircuitBreakerConfig.custom()
                .slidingWindowType(CircuitBreakerConfig.SlidingWindowType.COUNT_BASED)
                .slidingWindowSize(s.cbWindow())
                .minimumNumberOfCalls(s.cbMinCalls())
                .failureRateThreshold(s.cbFailureRate())
                .waitDurationInOpenState(Duration.ofMillis(s.cbOpenMs()))
                .permittedNumberOfCallsInHalfOpenState(3)
                .build());
        if (!s.patternsEnabled()) {
            cb.transitionToDisabledState(); // breaker lets every call through
        }

        Retry retry = Retry.of("downstream", RetryConfig.custom()
                .maxAttempts(s.patternsEnabled() ? s.retries() + 1 : 1)
                .waitDuration(Duration.ofMillis(Math.max(1, s.retryWaitMs())))
                .ignoreExceptions(CallNotPermittedException.class, BulkheadFullException.class)
                .build());

        Bulkhead bulkhead = Bulkhead.of("downstream", BulkheadConfig.custom()
                .maxConcurrentCalls(s.patternsEnabled() ? s.bulkheadMax() : 10_000)
                .maxWaitDuration(Duration.ofMillis(s.bulkheadWaitMs()))
                .build());

        TimeLimiter timeLimiter = TimeLimiter.of(TimeLimiterConfig.custom()
                .timeoutDuration(Duration.ofMillis(s.patternsEnabled() ? s.timeoutMs() : 30_000))
                .cancelRunningFuture(true)
                .build());

        retry.getEventPublisher().onRetry(e -> retries.increment());
        cb.getEventPublisher().onCallNotPermitted(e -> rejectedByBreaker.increment());
        bulkhead.getEventPublisher().onCallRejected(e -> rejectedByBulkhead.increment());
        timeLimiter.getEventPublisher().onTimeout(e -> timeouts.increment());

        current.set(new Patterns(s, cb, retry, bulkhead, timeLimiter));
    }

    /**
     * POSTs {@code jsonBody} to {@code path} on the downstream service.
     * Returns the response body on a 2xx response; throws on any failure after all
     * patterns have been applied (so the caller can fall back).
     */
    public String post(String path, String jsonBody) throws Exception {
        Patterns p = current.get();

        HttpRequest request = HttpRequest.newBuilder(URI.create(baseUrl + path))
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(jsonBody))
                .build();

        // An injected latency fault (FaultInjector) delays the call before it is sent; the delay
        // lies inside the time-limited future, as a slow network link would.
        Supplier<CompletableFuture<String>> futureSupplier = () ->
                faults.beforeCall()
                        .thenCompose(v -> http.sendAsync(request, HttpResponse.BodyHandlers.ofString()))
                        .thenApply(resp -> {
                            if (resp.statusCode() >= 500) {
                                throw new CompletionException(
                                        new IOException("Downstream returned HTTP " + resp.statusCode()));
                            }
                            return resp.body();
                        });

        Callable<String> timed = TimeLimiter.decorateFutureSupplier(p.timeLimiter(), futureSupplier);
        Callable<String> bulkheaded = Bulkhead.decorateCallable(p.bulkhead(), timed);
        Callable<String> broken = CircuitBreaker.decorateCallable(p.cb(), bulkheaded);
        Callable<String> retried = Retry.decorateCallable(p.retry(), broken);

        try {
            return retried.call();
        } catch (Exception e) {
            downstreamFailures.increment();
            throw e;
        }
    }

    private static double stateCode(CircuitBreaker.State state) {
        return switch (state) {
            case CLOSED -> 0;
            case OPEN -> 1;
            case HALF_OPEN -> 2;
            default -> 3;
        };
    }
}
