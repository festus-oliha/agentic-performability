package ng.uniben.apm;

import com.fasterxml.jackson.databind.JsonNode;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Resilience4j parameters for calls to the downstream service.
 *
 * Initial values come from environment variables (set per experimental run by the harness).
 * In Phase 2 the Resilience Tuner agent changes them at runtime through POST /admin/config.
 * Instances are immutable; an update produces a new instance.
 */
public record ResilienceSettings(
        boolean patternsEnabled,   // false = condition C0: no circuit breaker, retry or bulkhead
        float cbFailureRate,       // circuit breaker opens above this failure rate (%)
        int cbWindow,              // sliding window size (number of calls)
        int cbMinCalls,            // minimum calls before the failure rate is evaluated
        long cbOpenMs,             // time the breaker stays open before half-open
        int retries,               // retries after the first attempt (0 = no retry)
        long retryWaitMs,          // wait between attempts
        long timeoutMs,            // time limit per downstream call
        int bulkheadMax,           // maximum concurrent downstream calls
        long bulkheadWaitMs,       // maximum wait for a bulkhead permit
        boolean fallbackEnabled    // degraded response (alert queued) when the critical path fails
) {

    public static ResilienceSettings fromEnv() {
        return new ResilienceSettings(
                Boolean.parseBoolean(Config.env("PATTERNS_ENABLED", "true")),
                Float.parseFloat(Config.env("CB_FAILURE_RATE", "50")),
                Integer.parseInt(Config.env("CB_WINDOW", "20")),
                Integer.parseInt(Config.env("CB_MIN_CALLS", "10")),
                Long.parseLong(Config.env("CB_OPEN_MS", "5000")),
                Integer.parseInt(Config.env("RETRIES", "1")),
                Long.parseLong(Config.env("RETRY_WAIT_MS", "20")),
                Long.parseLong(Config.env("TIMEOUT_MS", "400")),
                Integer.parseInt(Config.env("BULKHEAD_MAX", "25")),
                Long.parseLong(Config.env("BULKHEAD_WAIT_MS", "0")),
                Boolean.parseBoolean(Config.env("FALLBACK_ENABLED", "true"))
        );
    }

    /** Returns a copy with any fields present in {@code patch} replaced, after validation. */
    public ResilienceSettings merge(JsonNode patch) {
        ResilienceSettings s = new ResilienceSettings(
                patch.path("patternsEnabled").asBoolean(patternsEnabled),
                (float) patch.path("cbFailureRate").asDouble(cbFailureRate),
                patch.path("cbWindow").asInt(cbWindow),
                patch.path("cbMinCalls").asInt(cbMinCalls),
                patch.path("cbOpenMs").asLong(cbOpenMs),
                patch.path("retries").asInt(retries),
                patch.path("retryWaitMs").asLong(retryWaitMs),
                patch.path("timeoutMs").asLong(timeoutMs),
                patch.path("bulkheadMax").asInt(bulkheadMax),
                patch.path("bulkheadWaitMs").asLong(bulkheadWaitMs),
                patch.path("fallbackEnabled").asBoolean(fallbackEnabled)
        );
        s.validate();
        return s;
    }

    /** Bounds also enforced by the safety guard in Phase 2; repeated here as a last line of defence. */
    public void validate() {
        require(cbFailureRate > 0 && cbFailureRate <= 100, "cbFailureRate must be in (0, 100]");
        require(cbWindow >= 1 && cbWindow <= 1000, "cbWindow must be in [1, 1000]");
        require(cbMinCalls >= 1 && cbMinCalls <= cbWindow, "cbMinCalls must be in [1, cbWindow]");
        require(cbOpenMs >= 100 && cbOpenMs <= 600_000, "cbOpenMs must be in [100, 600000]");
        require(retries >= 0 && retries <= 10, "retries must be in [0, 10]");
        require(retryWaitMs >= 0 && retryWaitMs <= 10_000, "retryWaitMs must be in [0, 10000]");
        require(timeoutMs >= 10 && timeoutMs <= 60_000, "timeoutMs must be in [10, 60000]");
        require(bulkheadMax >= 1 && bulkheadMax <= 1000, "bulkheadMax must be in [1, 1000]");
        require(bulkheadWaitMs >= 0 && bulkheadWaitMs <= 10_000, "bulkheadWaitMs must be in [0, 10000]");
    }

    private static void require(boolean ok, String msg) {
        if (!ok) throw new IllegalArgumentException(msg);
    }

    public Map<String, Object> toMap() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("patternsEnabled", patternsEnabled);
        m.put("cbFailureRate", cbFailureRate);
        m.put("cbWindow", cbWindow);
        m.put("cbMinCalls", cbMinCalls);
        m.put("cbOpenMs", cbOpenMs);
        m.put("retries", retries);
        m.put("retryWaitMs", retryWaitMs);
        m.put("timeoutMs", timeoutMs);
        m.put("bulkheadMax", bulkheadMax);
        m.put("bulkheadWaitMs", bulkheadWaitMs);
        m.put("fallbackEnabled", fallbackEnabled);
        return m;
    }
}
